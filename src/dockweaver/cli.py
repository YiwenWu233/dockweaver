"""``dweaver`` command line interface for the DockWeaver tool demonstration.

Subcommands:
  * ``dweaver generate`` — check out a repository, archive original Dockerfiles,
    generate/repair a Dockerfile with optional KG knowledge, validate it, and
    write a self-contained HTML report.
  * ``dweaver report``   — render a report from an existing run directory.
  * ``dweaver audit``    — validate a KG and print provenance/overlap statistics.
  * ``dweaver demo``     — run the three built-in demo scenarios in one command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .build import docker_available
from .checkout import archive_dockerfiles, clone_at, find_dockerfiles, git
from .kg import MAX_EVIDENCE_CHARS, KnowledgeGraph
from .kg_docs import graph_stats
from .llm import LLMConfig
from .manifest import RepoRecord, load_manifest, repo_id_from_url
from .oracles import detect_language
from .report import generate_report, resolve_run
from .runner import RunnerConfig, environment_info, run_repo

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KG = "data/kg/docs_kg.json"
DEFAULT_MANIFESTS = (
    "data/manifests/pilot_24_checkedout.jsonl",
    "data/manifests/pilot_24.jsonl",
    "data/manifests/demo_repos.jsonl",
)

# Pinned commits for the reproducible demo scenarios.
DEMO_SCENARIOS: list[dict[str, Any]] = [
    {
        "name": "success",
        "source": "https://github.com/benjaminoakes/moment-strftime",
        "commit": "9b94680e252158709687c93abfdcfc81d1ebc1a9",
        "functional_probe": "npm test",
        "max_rounds": 5,
        "description": "clean build + L2 functional test (npm test)",
    },
    {
        "name": "repair",
        "source": "https://github.com/busgo/pink",
        "commit": "60c0c32b61b2641c2a2cff25d424c28085d2d548",
        "functional_probe": None,
        "max_rounds": 5,
        "description": "build failure -> KG repair -> build success",
    },
    {
        "name": "leakage",
        "source": "https://github.com/nodeSolidServer/node-solid-server",
        "commit": "e023755cf8793ced757d1693bf871639aacc06d7",
        "functional_probe": None,
        "max_rounds": 2,
        "description": "7 original Dockerfiles archived + provenance audit",
    },
]


class CLIError(RuntimeError):
    """A user-facing error that should exit non-zero without a traceback."""


# ---------------------------------------------------------------------------
# Small path / git helpers
# ---------------------------------------------------------------------------


def _resolve_input_path(value: str) -> Path:
    """Resolve a resource path (KG/manifest), falling back to the repo root."""
    p = Path(value).expanduser()
    if p.is_absolute() or p.exists():
        return p.resolve()
    alt = ROOT / value
    if alt.exists():
        return alt.resolve()
    return p


def _sanitize_id(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-_.")
    return cleaned or "repo"


def _try_git(args: list[str], cwd: Path) -> str:
    try:
        return git(args, cwd=cwd)
    except Exception:  # noqa: BLE001 - optional metadata
        return ""


def _safe_remove(path: Path, root: Path) -> None:
    """Remove ``path`` only when it is strictly inside ``root``."""
    path = path.resolve()
    root = root.resolve()
    if root not in path.parents:
        raise CLIError(f"refusing to remove path outside output root: {path}")
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _reset_output(out_dir: Path) -> None:
    for rel in ("work", "runs", "run_meta.json", "command.txt", "report.html", "audit.txt"):
        target = out_dir / rel
        if target.exists():
            _safe_remove(target, out_dir)


def _resolve_source(source: str, commit_arg: str | None) -> dict[str, Any]:
    """Interpret ``source`` as a GitHub URL or a local repository path."""
    is_url = source.startswith(("http://", "https://", "git@", "ssh://", "git://"))
    if is_url:
        try:
            repo_id = repo_id_from_url(source)
        except Exception:  # noqa: BLE001 - generic git URL fallback
            repo_id = _sanitize_id(source.rstrip("/").split("/")[-1].removesuffix(".git"))
        return {
            "source_kind": "url",
            "clone_url": source,
            "local_path": None,
            "repo_url": source,
            "repo_id": repo_id,
            "commit": commit_arg,
            "requested_commit": commit_arg,
        }

    path = Path(source).expanduser()
    if not path.exists():
        raise CLIError(
            f"source is neither a URL nor an existing path: {source!r}\n"
            "Pass a GitHub repository URL or a local checkout directory."
        )
    path = path.resolve()
    has_git = (path / ".git").exists()
    origin = _try_git(["remote", "get-url", "origin"], path) if has_git else ""
    if origin.startswith(("http://", "https://", "git@", "ssh://", "git://")):
        repo_url = origin[:-4] if origin.endswith(".git") else origin
        try:
            repo_id = repo_id_from_url(repo_url)
        except Exception:  # noqa: BLE001
            repo_id = _sanitize_id(path.name)
    else:
        repo_url = path.as_uri()
        repo_id = _sanitize_id(path.name)
    local_commit = _try_git(["rev-parse", "HEAD"], path) if has_git else ""
    commit = commit_arg or local_commit or None
    return {
        "source_kind": "local_path",
        "clone_url": str(path),
        "local_path": path,
        "repo_url": repo_url,
        "repo_id": repo_id,
        "commit": commit,
        "requested_commit": commit_arg,
    }


def _checkout_repo(
    *, clone_url: str, repo_dir: Path, commit: str | None, local_path: Path | None
) -> str | None:
    repo_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        clone_at(clone_url, repo_dir, commit=commit)
    except Exception as first_error:  # noqa: BLE001
        if repo_dir.exists():
            _safe_remove(repo_dir, repo_dir.parent)
        if local_path is not None and not (local_path / ".git").exists():
            # Local directory that is not a git repository: copy the tree.
            shutil.copytree(
                local_path,
                repo_dir,
                ignore=shutil.ignore_patterns(".git", ".venv", "node_modules"),
            )
            return None
        # Retry with a full clone (e.g., fetching an arbitrary pinned SHA).
        try:
            proc = subprocess.run(
                ["git", "clone", "--no-tags", clone_url, str(repo_dir)],
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr[-1500:])
            if commit:
                proc = subprocess.run(
                    ["git", "-C", str(repo_dir), "checkout", "--detach", commit],
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(proc.stderr[-1500:])
        except Exception as second_error:  # noqa: BLE001
            raise CLIError(
                f"failed to check out {clone_url}: {first_error}; retry failed: {second_error}"
            ) from second_error
    return _try_git(["rev-parse", "HEAD"], repo_dir) or commit


def _archive_leakage_guard(repo_dir: Path, ref_dir: Path, out_dir: Path) -> dict[str, Any]:
    before = find_dockerfiles(repo_dir)
    artifacts = archive_dockerfiles(repo_dir, ref_dir)
    after = find_dockerfiles(repo_dir)
    meta_path = ref_dir / "dockerfile_archive.json"
    archive_meta: dict[str, Any] = {}
    if meta_path.is_file():
        try:
            archive_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            archive_meta = {}
    files = archive_meta.get("files")
    if not isinstance(files, list):
        files = [asdict(a) for a in artifacts]
    try:
        archive_dir = str(ref_dir.resolve().relative_to(out_dir.resolve()))
    except ValueError:
        archive_dir = str(ref_dir)
    try:
        worktree = str(repo_dir.resolve().relative_to(out_dir.resolve()))
    except ValueError:
        worktree = str(repo_dir)
    return {
        "archived_count": len(files),
        "archived_files": files,
        "combined_sha256": archive_meta.get("combined_sha256"),
        "worktree_dockerfiles_before": len(before),
        "worktree_dockerfiles_after": len(after),
        "verified_clean": len(after) == 0,
        "archive_dir": archive_dir,
        "repo_worktree": worktree,
    }


def _kg_metadata(kg: KnowledgeGraph, kg_path: Path, repo_url: str | None = None) -> dict[str, Any]:
    errors = kg.validate()
    node_types = Counter(n.get("type", "unknown") for n in kg.nodes)
    retrieved = Counter(
        str((n.get("provenance") or {}).get("retrieved_at", "unknown")) for n in kg.nodes
    )
    meta: dict[str, Any] = {
        "path": str(kg_path),
        "sha256": hashlib.sha256(kg_path.read_bytes()).hexdigest(),
        "valid": not errors,
        "errors": errors[:20],
        "nodes": len(kg.nodes),
        "edges": len(kg.edges),
        "stats": graph_stats(kg),
        "node_types": dict(sorted(node_types.items())),
        "source_type_counts": kg.source_type_counts(),
        "retrieved_at_counts": dict(sorted(retrieved.items())),
    }
    if repo_url:
        meta["overlap_with_repo"] = kg.overlap_with_repos([repo_url])
    manifest_overlap: dict[str, Any] = {}
    for manifest_name in DEFAULT_MANIFESTS:
        manifest_path = _resolve_input_path(manifest_name)
        if not manifest_path.is_file():
            continue
        try:
            records = load_manifest(manifest_path)
        except Exception:  # noqa: BLE001 - audit metadata is best-effort
            continue
        report = kg.overlap_with_repos([r.repo_url for r in records])
        manifest_overlap[manifest_name] = {
            "repos_checked": len(records),
            "overlapping_repos": report["overlapping_repos"],
            "hits": report["hits"][:20],
        }
    meta["manifest_overlap"] = manifest_overlap
    return meta


# ---------------------------------------------------------------------------
# generate
# ---------------------------------------------------------------------------


def _command_hint(args: argparse.Namespace, out_dir: Path, commit: str | None) -> str:
    explicit = getattr(args, "_command", None)
    if explicit:
        return str(explicit)
    parts = ["dweaver", "generate", str(args.source), "--out", str(getattr(args, "out", out_dir))]
    if getattr(args, "kg", None) and not getattr(args, "no_kg", False):
        parts += ["--kg", str(args.kg)]
    if commit:
        parts += ["--commit", commit]
    if getattr(args, "functional_probe", None):
        parts += ["--functional-probe", str(args.functional_probe)]
    parts += ["--max-rounds", str(getattr(args, "max_rounds", 5))]
    if getattr(args, "model", None):
        parts += ["--model", str(args.model)]
    return shlex.join(parts)


def _generate(args: argparse.Namespace) -> dict[str, Any]:
    started = time.time()
    out_dir = Path(str(args.out)).expanduser().resolve()
    if out_dir.exists() and any(out_dir.iterdir()):
        if not getattr(args, "force", False):
            raise CLIError(
                f"output directory {out_dir} is not empty; choose a new --out or pass --force"
            )
        _reset_output(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    source_info = _resolve_source(str(args.source), getattr(args, "commit", None))
    repo_id = source_info["repo_id"]
    work_root = out_dir / "work"
    repos_dir = work_root / "repos"
    reference_dir = work_root / "reference"
    runs_root = out_dir / "runs"
    repo_dir = repos_dir / repo_id
    ref_dir = reference_dir / repo_id

    print(f"[dweaver] checking out {source_info['repo_url']} ...", flush=True)
    actual_commit = _checkout_repo(
        clone_url=source_info["clone_url"],
        repo_dir=repo_dir,
        commit=source_info["commit"],
        local_path=source_info["local_path"],
    )

    # Archive original Dockerfiles *before* any LLM call.
    leakage = _archive_leakage_guard(repo_dir, ref_dir, out_dir)
    print(
        f"[dweaver] archived {leakage['archived_count']} original Dockerfile(s); "
        f"worktree clean={leakage['verified_clean']}",
        flush=True,
    )

    if getattr(args, "language", None):
        language = str(args.language)
        language_evidence: dict[str, Any] = {"override": language}
    else:
        language, language_evidence = detect_language(repo_dir, fallback="unknown")

    # Knowledge graph.
    kg: KnowledgeGraph | None = None
    kg_meta: dict[str, Any] | None = None
    if not getattr(args, "no_kg", False):
        kg_setting = str(getattr(args, "kg", None) or DEFAULT_KG)
        kg_path = _resolve_input_path(kg_setting)
        if not kg_path.is_file():
            raise CLIError(f"knowledge graph not found: {kg_setting}")
        kg = KnowledgeGraph.load(kg_path)
        kg_meta = _kg_metadata(kg, kg_path, repo_url=source_info["repo_url"])
        if not kg_meta["valid"]:
            raise CLIError(
                "KG schema validation failed: " + "; ".join(str(e) for e in kg_meta["errors"][:5])
            )
        overlap = kg_meta.get("overlap_with_repo") or {}
        print(
            f"[dweaver] loaded KG {kg_setting}: {len(kg.nodes)} nodes / {len(kg.edges)} edges, "
            f"overlap with target repo={len(overlap.get('overlapping_repos') or [])}",
            flush=True,
        )
    else:
        print("[dweaver] KG disabled (--no-kg)", flush=True)

    # LLM configuration.
    try:
        llm_config = LLMConfig.from_env()
    except RuntimeError as exc:
        raise CLIError(
            f"{exc}\nHint: run `source scripts/env.sh` (which exports DOCKWEAVER_LLM_API_KEY) "
            "or export the DOCKWEAVER_LLM_* variables before calling dweaver."
        ) from exc
    if getattr(args, "model", None):
        llm_config.model = str(args.model)
    if getattr(args, "base_url", None):
        llm_config.base_url = str(args.base_url)

    if not docker_available():
        raise CLIError(
            "Docker daemon is not available; dweaver needs Docker to build and validate images"
        )

    max_rounds = int(getattr(args, "max_rounds", 5))
    runtime_mode = str(getattr(args, "runtime_mode", "either"))
    functional_probe = getattr(args, "functional_probe", None)

    record = RepoRecord(
        id=repo_id,
        repo_url=source_info["repo_url"],
        language=language,
        split="demo",
        source="dweaver_cli",
        commit=actual_commit,
        original_dockerfile_paths=[f["rel_path"] for f in leakage["archived_files"]],
        original_dockerfile_sha256=leakage.get("combined_sha256"),
        extra={
            "functional_probe": functional_probe,
            "runtime_mode": runtime_mode,
            "require_original": False,
            "skip_clone": not (repo_dir / ".git").exists(),
            "language_detection": language_evidence,
            "source": str(args.source),
        },
    )
    run_id = getattr(args, "run_id", None) or _sanitize_id(out_dir.name.lower())[:40] or "demo"
    cfg = RunnerConfig(
        run_id=run_id,
        method="dweaver",
        max_rounds=max_rounds,
        build_timeout=int(getattr(args, "build_timeout", 1200)),
        smoke_duration=float(getattr(args, "smoke_duration", 10.0)),
        llm_perception=bool(getattr(args, "llm_perception", True)),
        use_kg_generation=kg is not None,
        use_kg_repair=kg is not None,
        repair_on_validation=bool(getattr(args, "repair_on_validation", True)),
        runtime_mode=runtime_mode,
        trivy=bool(getattr(args, "trivy", False)),
        hadolint=bool(getattr(args, "hadolint", True)),
        keep_images=False,
    )

    command = _command_hint(args, out_dir, actual_commit)
    created_at = datetime.now(timezone.utc).isoformat()
    meta: dict[str, Any] = {
        "created_at": created_at,
        "dweaver_version": __version__,
        "command": command,
        "source": str(args.source),
        "source_kind": source_info["source_kind"],
        "repo_id": repo_id,
        "repo_url": source_info["repo_url"],
        "commit": actual_commit,
        "requested_commit": source_info["requested_commit"],
        "language": language,
        "language_detection": language_evidence,
        "probe": {"functional_probe": functional_probe, "runtime_mode": runtime_mode},
        "runner_config": cfg.to_dict(),
        "llm": {
            "base_url": llm_config.base_url,
            "model": llm_config.model,
            "temperature": llm_config.temperature,
            "max_tokens": llm_config.max_tokens,
            "reasoning_effort": llm_config.reasoning_effort,
            "seed": llm_config.seed,
        },
        "environment": environment_info(),
        "kg": kg_meta,
        "leakage": leakage,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "command.txt").write_text(command + "\n", encoding="utf-8")
    (out_dir / "run_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    print(
        f"[dweaver] repo={repo_id} commit={str(actual_commit)[:12]} language={language} "
        f"model={llm_config.model} max_rounds={max_rounds}",
        flush=True,
    )
    result = run_repo(
        record,
        cfg,
        llm_config,
        kg,
        repos_dir=repos_dir,
        reference_dir=reference_dir,
        out_root=runs_root,
    )
    run_dir = runs_root / repo_id

    meta["elapsed_s"] = round(time.time() - started, 1)
    meta["status"] = result.get("status")
    meta["result"] = {
        "build_success": result.get("build_success"),
        "runtime_success": result.get("runtime_success"),
        "functional_success": result.get("functional_success"),
        "verification_success": result.get("verification_success"),
        "debug_rounds": result.get("debug_rounds"),
        "llm": result.get("llm"),
    }
    (out_dir / "run_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    report_path: Path | None = None
    if not getattr(args, "no_report", False):
        try:
            report_path = generate_report(run_dir, out_path=out_dir / "report.html", out_root=out_dir)
        except Exception as exc:  # noqa: BLE001 - keep the run result even if rendering fails
            result.setdefault("errors", []).append(f"report generation failed: {exc}")
            print(f"[dweaver] warning: report generation failed: {exc}", file=sys.stderr)

    print(
        f"[dweaver] status={result.get('status')} build={result.get('build_success')} "
        f"runtime={result.get('runtime_success')} functional={result.get('functional_success')} "
        f"rounds={result.get('debug_rounds')}",
        flush=True,
    )
    print(f"[dweaver] tokens={result.get('llm')}")
    print(f"[dweaver] run dir: {run_dir}")
    if report_path:
        print(f"[dweaver] report:  {report_path}")
    return result


def cmd_generate(args: argparse.Namespace) -> int:
    try:
        result = _generate(args)
    except CLIError as exc:
        print(f"dweaver generate: error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("dweaver generate: interrupted", file=sys.stderr)
        return 130
    return 1 if result.get("status") == "error" else 0


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def cmd_report(args: argparse.Namespace) -> int:
    try:
        run_dir, out_root = resolve_run(args.run_dir)
        if args.out:
            target = Path(args.out).expanduser()
        else:
            p = Path(args.run_dir).expanduser().resolve()
            target = p / "report.html"
        path = generate_report(run_dir, out_path=target, out_root=out_root)
    except (CLIError, FileNotFoundError, ValueError) as exc:
        print(f"dweaver report: error: {exc}", file=sys.stderr)
        return 2
    print(f"[dweaver] report: {path}")
    return 0


# ---------------------------------------------------------------------------
# audit
# ---------------------------------------------------------------------------


def build_audit(args: argparse.Namespace) -> dict[str, Any]:
    kg_setting = str(getattr(args, "kg", None) or DEFAULT_KG)
    kg_path = _resolve_input_path(kg_setting)
    if not kg_path.is_file():
        raise CLIError(f"knowledge graph not found: {kg_setting}")
    kg = KnowledgeGraph.load(kg_path)
    errors = kg.validate()
    nodes = kg.nodes
    edges = kg.edges

    def _prov_present(entry: dict[str, Any]) -> bool:
        prov = entry.get("provenance")
        return isinstance(prov, dict) and {"source_type", "retrieved_at"} <= prov.keys()

    node_source_types = Counter(
        str((n.get("provenance") or {}).get("source_type", "unknown")) for n in nodes
    )
    node_retrieved = Counter(
        str((n.get("provenance") or {}).get("retrieved_at", "unknown")) for n in nodes
    )
    node_extractors = Counter(
        str((n.get("provenance") or {}).get("extractor", "unknown")) for n in nodes
    )
    edge_source_types = Counter(
        str((e.get("provenance") or {}).get("source_type", "unknown")) for e in edges
    )
    edge_retrieved = Counter(
        str((e.get("provenance") or {}).get("retrieved_at", "unknown")) for e in edges
    )
    source_urls = {
        str((n.get("provenance") or {}).get("source_url"))
        for n in nodes
        if (n.get("provenance") or {}).get("source_url")
    }

    def _evidence(entry: dict[str, Any]) -> str:
        prov = entry.get("provenance")
        if not isinstance(prov, dict):
            return ""
        value = prov.get("evidence")
        return value if isinstance(value, str) else ""

    node_evidence = [_evidence(n) for n in nodes]
    edge_evidence = [_evidence(e) for e in edges]
    node_lengths = [len(v) for v in node_evidence if v.strip()]
    edge_lengths = [len(v) for v in edge_evidence if v.strip()]

    manifests = list(getattr(args, "manifest", None) or [])
    explicit_manifests = bool(manifests)
    if not manifests:
        manifests = [
            name for name in DEFAULT_MANIFESTS if _resolve_input_path(name).is_file()
        ]
    overlap: dict[str, Any] = {}
    for manifest_name in manifests:
        manifest_path = _resolve_input_path(manifest_name)
        if not manifest_path.is_file():
            if explicit_manifests:
                raise CLIError(f"manifest not found: {manifest_name}")
            continue
        records = load_manifest(manifest_path)
        report = kg.overlap_with_repos([r.repo_url for r in records])
        overlap[manifest_name] = {
            "path": str(manifest_path),
            "repos_checked": len(records),
            "overlapping_repos": report["overlapping_repos"],
            "hits": report["hits"][:20],
        }

    clean = not errors and all(not r["overlapping_repos"] for r in overlap.values())
    return {
        "kg": {
            "path": str(kg_path),
            "sha256": hashlib.sha256(kg_path.read_bytes()).hexdigest(),
            "nodes": len(nodes),
            "edges": len(edges),
            "stats": graph_stats(kg),
        },
        "validation": {"valid": not errors, "errors": errors[:50]},
        "provenance": {
            "nodes_with_required_provenance": sum(1 for n in nodes if _prov_present(n)),
            "nodes_total": len(nodes),
            "nodes_with_source_url": sum(
                1 for n in nodes if (n.get("provenance") or {}).get("source_url")
            ),
            "unique_node_source_urls": len(source_urls),
            "node_source_types": dict(sorted(node_source_types.items())),
            "node_retrieved_at": dict(sorted(node_retrieved.items())),
            "node_extractors": dict(sorted(node_extractors.items())),
            "edges_with_required_provenance": sum(1 for e in edges if _prov_present(e)),
            "edges_total": len(edges),
            "edge_source_types": dict(sorted(edge_source_types.items())),
            "edge_retrieved_at": dict(sorted(edge_retrieved.items())),
            "nodes_with_evidence": sum(1 for v in node_evidence if v.strip()),
            "edges_with_evidence": sum(1 for v in edge_evidence if v.strip()),
            "nodes_evidence_within_limit": sum(
                1 for v in node_evidence if v.strip() and len(v) <= MAX_EVIDENCE_CHARS
            ),
            "edges_evidence_within_limit": sum(
                1 for v in edge_evidence if v.strip() and len(v) <= MAX_EVIDENCE_CHARS
            ),
            "nodes_evidence_min_chars": min(node_lengths) if node_lengths else 0,
            "nodes_evidence_max_chars": max(node_lengths) if node_lengths else 0,
            "edges_evidence_min_chars": min(edge_lengths) if edge_lengths else 0,
            "edges_evidence_max_chars": max(edge_lengths) if edge_lengths else 0,
            "evidence_max_allowed_chars": MAX_EVIDENCE_CHARS,
        },
        "overlap": overlap,
        "clean": clean,
    }


def format_audit(report: dict[str, Any]) -> str:
    kg = report["kg"]
    prov = report["provenance"]
    lines: list[str] = []
    lines.append("DockWeaver KG provenance & overlap audit")
    lines.append("======================================")
    lines.append(f"KG file: {kg['path']}")
    lines.append(f"sha256:  {kg['sha256']}")
    lines.append(f"Schema validation: {'PASS' if report['validation']['valid'] else 'FAIL'}"
                 f" ({kg['nodes']} nodes, {kg['edges']} edges)")
    for err in report["validation"]["errors"]:
        lines.append(f"  - {err}")
    stats = kg.get("stats") or {}
    node_types = {k.split(":", 1)[1]: v for k, v in stats.items() if k.startswith("node:")}
    rel_types = {k.split(":", 1)[1]: v for k, v in stats.items() if k.startswith("rel:")}
    lines.append("")
    lines.append("Node types:     " + ", ".join(f"{k}={v}" for k, v in sorted(node_types.items())))
    lines.append("Relation types: " + ", ".join(f"{k}={v}" for k, v in sorted(rel_types.items())))
    lines.append("")
    lines.append("Provenance:")
    lines.append(
        f"  nodes with source_type+retrieved_at: {prov['nodes_with_required_provenance']}/{prov['nodes_total']}"
    )
    lines.append(
        f"  nodes with source_url: {prov['nodes_with_source_url']}/{prov['nodes_total']}"
        f" ({prov['unique_node_source_urls']} unique URLs)"
    )
    lines.append("  node source_type: " + ", ".join(f"{k}={v}" for k, v in prov["node_source_types"].items()))
    lines.append("  node extracted_by: " + ", ".join(f"{k}={v}" for k, v in prov["node_extractors"].items()))
    lines.append("  node retrieved_at: " + ", ".join(f"{k}={v}" for k, v in prov["node_retrieved_at"].items()))
    lines.append(
        f"  edges with source_type+retrieved_at: {prov['edges_with_required_provenance']}/{prov['edges_total']}"
    )
    lines.append("  edge source_type: " + ", ".join(f"{k}={v}" for k, v in prov["edge_source_types"].items()))
    lines.append(
        f"  nodes with evidence: {prov['nodes_with_evidence']}/{prov['nodes_total']}"
        f" (length {prov['nodes_evidence_min_chars']}-{prov['nodes_evidence_max_chars']} chars,"
        f" <= {prov.get('evidence_max_allowed_chars', MAX_EVIDENCE_CHARS)}:"
        f" {prov['nodes_evidence_within_limit']}/{prov['nodes_total']})"
    )
    lines.append(
        f"  edges with evidence: {prov['edges_with_evidence']}/{prov['edges_total']}"
        f" (length {prov['edges_evidence_min_chars']}-{prov['edges_evidence_max_chars']} chars,"
        f" <= {prov.get('evidence_max_allowed_chars', MAX_EVIDENCE_CHARS)}:"
        f" {prov['edges_evidence_within_limit']}/{prov['edges_total']})"
    )
    lines.append("")
    lines.append("Overlap audit (KG provenance vs evaluation repositories):")
    if not report["overlap"]:
        lines.append("  (no manifests checked)")
    for name, result in report["overlap"].items():
        status = "CLEAN" if not result["overlapping_repos"] else "OVERLAP"
        lines.append(
            f"  {name}: {result['repos_checked']} repos checked, "
            f"{len(result['overlapping_repos'])} overlapping — {status}"
        )
        for repo in result["overlapping_repos"]:
            lines.append(f"    - {repo}")
    lines.append("")
    lines.append("Result: " + ("CLEAN" if report["clean"] else "ATTENTION NEEDED"))
    return "\n".join(lines)


def cmd_audit(args: argparse.Namespace) -> int:
    try:
        report = build_audit(args)
    except CLIError as exc:
        print(f"dweaver audit: error: {exc}", file=sys.stderr)
        return 2
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_audit(report))
    return 0 if report["clean"] else 1


# ---------------------------------------------------------------------------
# demo
# ---------------------------------------------------------------------------


def _demo_generate_args(
    *,
    scenario: dict[str, Any],
    out_root: Path,
    kg: str,
    model: str | None,
    force: bool,
) -> argparse.Namespace:
    scene_out = out_root / scenario["name"]
    parts = ["dweaver", "generate", scenario["source"], "--out", str(scene_out)]
    if kg:
        parts += ["--kg", kg]
    if scenario.get("commit"):
        parts += ["--commit", scenario["commit"]]
    if scenario.get("functional_probe"):
        parts += ["--functional-probe", scenario["functional_probe"]]
    parts += ["--max-rounds", str(scenario.get("max_rounds", 5))]
    if model:
        parts += ["--model", model]
    return argparse.Namespace(
        source=scenario["source"],
        out=str(scene_out),
        kg=kg,
        no_kg=not kg,
        max_rounds=scenario.get("max_rounds", 5),
        model=model,
        base_url=None,
        functional_probe=scenario.get("functional_probe"),
        runtime_mode="either",
        commit=scenario.get("commit"),
        language=None,
        repair_on_validation=True,
        llm_perception=True,
        trivy=False,
        hadolint=True,
        build_timeout=1200,
        smoke_duration=10.0,
        force=force,
        no_report=False,
        run_id=None,
        _command=shlex.join(parts),
    )


def cmd_demo(args: argparse.Namespace) -> int:
    out_root = Path(str(args.out)).expanduser().resolve()
    if out_root.exists() and any(out_root.iterdir()) and not args.force:
        print(
            f"dweaver demo: error: output directory {out_root} is not empty; "
            "choose a new --out or pass --force",
            file=sys.stderr,
        )
        return 2
    out_root.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    for scenario in DEMO_SCENARIOS:
        scene_out = out_root / scenario["name"]
        if (scene_out / "runs").exists() and not args.force:
            print(f"[demo] {scenario['name']}: already exists at {scene_out}, skipping", flush=True)
            continue
        print(f"[demo] scenario '{scenario['name']}': {scenario['description']}", flush=True)
        gen_args = _demo_generate_args(
            scenario=scenario,
            out_root=out_root,
            kg=str(args.kg),
            model=getattr(args, "model", None),
            force=args.force,
        )
        code = cmd_generate(gen_args)
        if code != 0:
            failures.append(scenario["name"])
    # Audit output is saved next to the demo runs.
    audit_args = argparse.Namespace(kg=args.kg, manifest=[], json=False)
    try:
        report = build_audit(audit_args)
        text = format_audit(report) + "\n"
        (out_root / "audit.txt").write_text(text, encoding="utf-8")
        print(text)
        if not report["clean"]:
            failures.append("audit")
    except CLIError as exc:
        print(f"dweaver demo: audit error: {exc}", file=sys.stderr)
        failures.append("audit")
    if failures:
        print("[demo] failed scenarios: " + ", ".join(failures), file=sys.stderr)
        return 1
    print(f"[demo] all demo scenarios completed under {out_root}")
    return 0


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dweaver",
        description="DockWeaver tool demo: KG-grounded Dockerfile generation, repair, and validation.",
    )
    parser.add_argument("--version", action="version", version=f"dweaver {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser(
        "generate",
        help="generate/repair and validate a Dockerfile for a repository",
        description=(
            "Check out a GitHub URL or local repository path, archive original Dockerfiles "
            "(leakage guard), generate and iteratively repair a Dockerfile, build and validate it, "
            "and write a self-contained HTML report."
        ),
    )
    gen.add_argument("source", help="GitHub repository URL or local repository directory")
    gen.add_argument("--out", required=True, help="output directory for the run")
    gen.add_argument("--kg", default=DEFAULT_KG, help=f"knowledge graph JSON (default: {DEFAULT_KG})")
    gen.add_argument("--no-kg", action="store_true", help="disable KG retrieval (ablation)")
    gen.add_argument("--max-rounds", type=int, default=5, help="maximum generate/repair rounds")
    gen.add_argument("--model", default=None, help="override DOCKWEAVER_LLM_MODEL")
    gen.add_argument("--base-url", default=None, help="override DOCKWEAVER_LLM_BASE_URL")
    gen.add_argument(
        "--functional-probe",
        default=None,
        help="command executed inside the built image for L2 functional validation (e.g. 'npm test')",
    )
    gen.add_argument(
        "--runtime-mode",
        choices=["either", "alive", "exit0"],
        default="either",
        help="L1 runtime smoke test mode (default: either)",
    )
    gen.add_argument("--commit", default=None, help="pin a specific commit SHA")
    gen.add_argument("--language", default=None, help="override detected language")
    gen.add_argument(
        "--no-repair-on-validation",
        dest="repair_on_validation",
        action="store_false",
        default=True,
        help="do not repair after a failed L1/L2 validation",
    )
    gen.add_argument(
        "--no-llm-perception",
        dest="llm_perception",
        action="store_false",
        default=True,
        help="use deterministic file selection instead of LLM perception",
    )
    gen.add_argument("--trivy", action="store_true", default=False, help="run Trivy vulnerability scan")
    gen.add_argument("--no-hadolint", dest="hadolint", action="store_false", default=True, help="skip Hadolint")
    gen.add_argument("--build-timeout", type=int, default=1200, help="per-build timeout in seconds")
    gen.add_argument("--smoke-duration", type=float, default=10.0, help="L1 smoke window in seconds")
    gen.add_argument("--run-id", default=None, help="run identifier used in image tags")
    gen.add_argument("--no-report", action="store_true", help="skip HTML report generation")
    gen.add_argument("--force", action="store_true", help="overwrite an existing output directory")
    gen.set_defaults(func=cmd_generate)

    rep = sub.add_parser(
        "report",
        help="render a self-contained HTML report from a run directory",
    )
    rep.add_argument("run_dir", help="run directory (with result.json) or dweaver generate --out root")
    rep.add_argument("--out", default=None, help="output HTML path (default: <run_dir>/report.html)")
    rep.set_defaults(func=cmd_report)

    aud = sub.add_parser("audit", help="audit KG provenance and overlap with evaluation repositories")
    aud.add_argument("--kg", default=DEFAULT_KG, help=f"knowledge graph JSON (default: {DEFAULT_KG})")
    aud.add_argument(
        "--manifest",
        action="append",
        default=[],
        help="manifest JSONL to audit against (repeatable; defaults to pilot + demo manifests if present)",
    )
    aud.add_argument("--json", action="store_true", help="print the audit as JSON")
    aud.set_defaults(func=cmd_audit)

    demo = sub.add_parser("demo", help="run the built-in demo scenarios in one command")
    demo.add_argument("--out", default="demos", help="output root for the demo scenarios (default: demos)")
    demo.add_argument("--kg", default=DEFAULT_KG, help=f"knowledge graph JSON (default: {DEFAULT_KG})")
    demo.add_argument("--model", default=None, help="override DOCKWEAVER_LLM_MODEL")
    demo.add_argument("--force", action="store_true", help="overwrite existing demo outputs")
    demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if args.command == "generate":
        # Preserve the exact command line for command.txt and the report.
        args._command = "dweaver " + shlex.join(raw_argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
