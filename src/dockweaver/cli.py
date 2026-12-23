"""``dweaver`` command line interface for the DockWeaver tool demonstration.

Subcommands:
  * ``dweaver generate`` — check out a repository and, by default, use an
    existing Dockerfile as the starting candidate, validate it (L0/L1/L2), and
    repair/improve it with the LLM + KG only when needed.  Validation of an
    existing Dockerfile requires **no LLM API key**; generation, repair and
    ``--optimize`` require one.  Repositories without a Dockerfile are
    generated from scratch.  ``--ignore-existing`` archives original
    Dockerfiles and generates from scratch (evaluation mode).
  * ``dweaver check``    — keyless CI/pre-commit gate for an existing
    Dockerfile (validate L0/L1/L2 only, no LLM, no repair) with exit codes
    0/1/2 and the normal report layout.
  * ``dweaver report``   — render a report from an existing run directory.
  * ``dweaver audit``    — validate a KG and print provenance/overlap statistics.
  * ``dweaver demo``     — run the built-in demo scenarios in one command.
  * ``dweaver web``      — start the local Web UI (offline demo browser plus a
    form that runs ``generate`` as a background job under ``web_runs/``).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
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
from .checkout import (
    archive_dockerfiles,
    clone_at,
    find_dockerfiles,
    git,
    inspect_existing_dockerfile,
)
from .kg import MAX_EVIDENCE_CHARS, KnowledgeGraph
from .kg_docs import graph_stats
from .llm import LLMConfig
from .manifest import RepoRecord, load_manifest, repo_id_from_url
from .oracles import detect_functional_probe, detect_language
from .report import generate_report, resolve_run
from .runner import RunnerConfig, derive_status, environment_info, run_repo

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
        "name": "user_existing",
        "source": "https://github.com/benjaminoakes/moment-strftime",
        "commit": "9b94680e252158709687c93abfdcfc81d1ebc1a9",
        "functional_probe": "npm test",
        "max_rounds": 5,
        "ignore_existing": False,
        "description": "default user mode: existing Dockerfile -> validate/repair -> L2 functional test",
    },
    {
        "name": "success",
        "source": "https://github.com/benjaminoakes/moment-strftime",
        "commit": "9b94680e252158709687c93abfdcfc81d1ebc1a9",
        "functional_probe": "npm test",
        "max_rounds": 5,
        "ignore_existing": True,
        "description": "evaluation/from-scratch mode (--ignore-existing): clean build + L2 functional test",
    },
    {
        "name": "repair",
        "source": "https://github.com/busgo/pink",
        "commit": "60c0c32b61b2641c2a2cff25d424c28085d2d548",
        "functional_probe": None,
        "max_rounds": 5,
        "ignore_existing": True,
        "repair_on_validation": False,
        "description": "evaluation/from-scratch mode: build failure -> KG repair -> build success",
    },
    {
        "name": "leakage",
        "source": "https://github.com/nodeSolidServer/node-solid-server",
        "commit": "e023755cf8793ced757d1693bf871639aacc06d7",
        "functional_probe": None,
        "max_rounds": 2,
        "ignore_existing": True,
        "repair_on_validation": False,
        "build_timeout": 600,
        "description": "evaluation/from-scratch mode: 7 original Dockerfiles archived + provenance audit",
    },
]


class CLIError(RuntimeError):
    """A user-facing error that should exit non-zero without a traceback."""


class CheckError(CLIError):
    """A usage/prerequisite error for ``dweaver check`` (exit code 2)."""

    exit_code = 2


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


def _no_archive_leakage(
    *,
    mode: str,
    repo_dir: Path,
    out_dir: Path,
    dockerfile_count: int,
    verified_clean: bool | None,
    originals_left_in_place: bool,
) -> dict[str, Any]:
    """Honest no-archive metadata for default user mode (no hidden originals)."""
    try:
        worktree = str(repo_dir.resolve().relative_to(out_dir.resolve()))
    except ValueError:
        worktree = str(repo_dir)
    note = (
        "Default user mode: existing Dockerfile(s) left in place and used as the "
        "starting candidate; no archive performed."
        if originals_left_in_place
        else "Default from-scratch mode: no original Dockerfile was present; no archive needed."
    )
    return {
        "mode": mode,
        "guard_applied": False,
        "archived_count": 0,
        "archived_files": [],
        "combined_sha256": None,
        "worktree_dockerfiles_before": dockerfile_count,
        "worktree_dockerfiles_after": dockerfile_count,
        "verified_clean": verified_clean,
        "originals_left_in_place": originals_left_in_place,
        "archive_dir": None,
        "repo_worktree": worktree,
        "note": note,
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
    if getattr(args, "no_functional_probe", False):
        parts += ["--no-functional-probe"]
    elif getattr(args, "functional_probe", None):
        parts += ["--functional-probe", str(args.functional_probe)]
    if getattr(args, "ignore_existing", False):
        parts += ["--ignore-existing"]
    if getattr(args, "optimize", False):
        parts += ["--optimize"]
    parts += ["--max-rounds", str(getattr(args, "max_rounds", 5))]
    if getattr(args, "model", None):
        parts += ["--model", str(args.model)]
    return shlex.join(parts)


def _resolve_probe(args: argparse.Namespace, repo_dir: Path, language: str) -> dict[str, Any]:
    """Resolve the L2 functional probe from overrides or auto-detection."""
    explicit_probe = getattr(args, "functional_probe", None)
    if getattr(args, "no_functional_probe", False):
        return {
            "command": None,
            "source": "disabled",
            "rule": None,
            "evidence": None,
            "reason": "disabled by --no-functional-probe",
        }
    if explicit_probe:
        return {
            "command": str(explicit_probe),
            "source": "user",
            "rule": "user",
            "evidence": "cli:--functional-probe",
            "reason": "explicit --functional-probe",
        }
    return detect_functional_probe(repo_dir, language=language)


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

    # Inspect existing Dockerfiles *before* any LLM call.  Default user mode
    # leaves them in place and starts from the selected existing Dockerfile;
    # --ignore-existing archives them and generates from scratch (evaluation).
    ignore_existing = bool(getattr(args, "ignore_existing", False))
    optimize = bool(getattr(args, "optimize", False))
    if ignore_existing:
        existing_info = inspect_existing_dockerfile(repo_dir, used=False)
        leakage = _archive_leakage_guard(repo_dir, ref_dir, out_dir)
        existing_info["used"] = False
        existing_info["archived"] = bool(leakage.get("archived_count"))
        existing_info["left_in_place"] = False
        mode = "ignore_existing"
        print(
            f"[dweaver] mode=ignore_existing: archived {leakage['archived_count']} "
            f"original Dockerfile(s); worktree clean={leakage['verified_clean']}",
            flush=True,
        )
    else:
        existing_info = inspect_existing_dockerfile(repo_dir, used=True)
        if existing_info["present"]:
            existing_info["used"] = True
            existing_info["archived"] = False
            existing_info["left_in_place"] = True
            mode = "use_existing"
            leakage = _no_archive_leakage(
                mode=mode,
                repo_dir=repo_dir,
                out_dir=out_dir,
                dockerfile_count=len(existing_info.get("paths") or []),
                verified_clean=None,
                originals_left_in_place=True,
            )
            print(
                f"[dweaver] mode=use_existing: using existing {existing_info['path']} "
                f"(sha256 {str(existing_info.get('sha256'))[:12]}...); "
                f"{len(existing_info.get('paths') or [])} original Dockerfile(s) left in place",
                flush=True,
            )
        else:
            existing_info["used"] = False
            existing_info["archived"] = False
            existing_info["left_in_place"] = False
            mode = "from_scratch"
            leakage = _no_archive_leakage(
                mode=mode,
                repo_dir=repo_dir,
                out_dir=out_dir,
                dockerfile_count=0,
                verified_clean=True,
                originals_left_in_place=False,
            )
            print(
                "[dweaver] mode=from_scratch: no existing Dockerfile found; generating from scratch",
                flush=True,
            )

    if getattr(args, "language", None):
        language = str(args.language)
        language_evidence: dict[str, Any] = {"override": language}
    else:
        language, language_evidence = detect_language(repo_dir, fallback="unknown")

    # L2 functional probe: explicit --functional-probe wins; otherwise
    # deterministic auto-detection after checkout, unless explicitly disabled.
    probe_info = _resolve_probe(args, repo_dir, language)
    functional_probe = probe_info.get("command")
    functional_probe_source = probe_info.get("source")
    functional_probe_rule = probe_info.get("rule")
    functional_probe_evidence = probe_info.get("evidence")
    functional_probe_reason = probe_info.get("reason")
    if functional_probe:
        print(
            f"[dweaver] functional_probe={functional_probe} "
            f"source={functional_probe_source} reason={functional_probe_reason}",
            flush=True,
        )
    else:
        print(
            f"[dweaver] functional_probe=none source={functional_probe_source} "
            f"reason={functional_probe_reason}",
            flush=True,
        )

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

    # LLM configuration.  In default user mode an already-passing existing
    # Dockerfile needs zero LLM calls, so a missing key is only fatal when
    # generation/repair is actually required.
    llm_config: LLMConfig | None = None
    llm_error = ""
    try:
        llm_config = LLMConfig.from_env()
    except RuntimeError as exc:
        if mode == "use_existing":
            llm_error = str(exc)
            if optimize:
                print(
                    "[dweaver] no LLM API key configured; validating existing Dockerfile only "
                    "(optimization skipped)",
                    flush=True,
                )
            else:
                print(
                    "[dweaver] no LLM API key configured; running validation-only user mode "
                    "(repair/optimization require a key)",
                    flush=True,
                )
        else:
            raise CLIError(
                f"{exc}\nHint: run `source scripts/env.sh` (which exports DOCKWEAVER_LLM_API_KEY) "
                "or export the DOCKWEAVER_LLM_* variables before calling dweaver."
            ) from exc
    if llm_config is not None:
        if getattr(args, "model", None):
            llm_config.model = str(args.model)
        if getattr(args, "base_url", None):
            llm_config.base_url = str(args.base_url)
        llm_meta: dict[str, Any] = {
            "base_url": llm_config.base_url,
            "model": llm_config.model,
            "temperature": llm_config.temperature,
            "max_tokens": llm_config.max_tokens,
            "reasoning_effort": llm_config.reasoning_effort,
            "seed": llm_config.seed,
        }
        llm_model = llm_config.model
    else:
        llm_model = str(getattr(args, "model", None) or os.environ.get("DOCKWEAVER_LLM_MODEL") or "")
        llm_meta = {
            "configured": False,
            "base_url": None,
            "model": llm_model or None,
            "temperature": None,
            "max_tokens": None,
            "reasoning_effort": None,
            "seed": None,
            "error": llm_error,
        }

    if not docker_available():
        raise CLIError(
            "Docker daemon is not available; dweaver needs Docker to build and validate images"
        )

    max_rounds = int(getattr(args, "max_rounds", 5))
    runtime_mode = str(getattr(args, "runtime_mode", "either"))

    record = RepoRecord(
        id=repo_id,
        repo_url=source_info["repo_url"],
        language=language,
        split="demo",
        source="dweaver_cli",
        commit=actual_commit,
        original_dockerfile_paths=list(existing_info.get("paths") or []),
        original_dockerfile_sha256=existing_info.get("combined_sha256")
        or leakage.get("combined_sha256"),
        extra={
            "mode": mode,
            "existing_dockerfile": existing_info,
            "functional_probe": functional_probe,
            "functional_probe_source": functional_probe_source,
            "functional_probe_rule": functional_probe_rule,
            "functional_probe_evidence": functional_probe_evidence,
            "functional_probe_reason": functional_probe_reason,
            "runtime_mode": runtime_mode,
            "require_original": False,
            "skip_clone": not (repo_dir / ".git").exists(),
            "language_detection": language_evidence,
            "source": str(args.source),
            "optimize": optimize,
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
        mode=mode,
        optimize=optimize,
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
        "mode": mode,
        "ignore_existing": ignore_existing,
        "optimize": optimize,
        "existing_dockerfile": existing_info,
        "functional_probe": functional_probe,
        "functional_probe_source": functional_probe_source,
        "functional_probe_rule": functional_probe_rule,
        "functional_probe_evidence": functional_probe_evidence,
        "functional_probe_reason": functional_probe_reason,
        "probe": {
            "functional_probe": functional_probe,
            "functional_probe_source": functional_probe_source,
            "functional_probe_rule": functional_probe_rule,
            "functional_probe_evidence": functional_probe_evidence,
            "functional_probe_reason": functional_probe_reason,
            "runtime_mode": runtime_mode,
        },
        "runner_config": cfg.to_dict(),
        "llm": llm_meta,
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
        f"mode={mode} model={llm_model or 'n/a'} max_rounds={max_rounds}",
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
    meta["llm_required"] = result.get("llm_required")
    meta["llm_skipped"] = result.get("llm_skipped") or []
    meta["optimization"] = result.get("optimization")
    if isinstance(meta.get("llm"), dict):
        meta["llm"]["required"] = result.get("llm_required")
        meta["llm"]["skipped"] = result.get("llm_skipped") or []
    attempts = result.get("attempts") or []
    meta["result"] = {
        "mode": result.get("mode"),
        "existing_dockerfile": result.get("existing_dockerfile"),
        "functional_probe": functional_probe,
        "functional_probe_source": functional_probe_source,
        "functional_probe_rule": functional_probe_rule,
        "functional_probe_evidence": functional_probe_evidence,
        "functional_probe_reason": functional_probe_reason,
        "initial_source": attempts[0].get("source") if attempts else None,
        "build_success": result.get("build_success"),
        "runtime_success": result.get("runtime_success"),
        "functional_success": result.get("functional_success"),
        "verification_success": result.get("verification_success"),
        "debug_rounds": result.get("debug_rounds"),
        "llm": result.get("llm"),
        "llm_required": result.get("llm_required"),
        "llm_skipped": result.get("llm_skipped") or [],
        "optimization": result.get("optimization"),
        "errors": result.get("errors") or [],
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

    for skipped in result.get("llm_skipped") or []:
        print(f"[dweaver] {skipped}")
    optimization = result.get("optimization")
    if isinstance(optimization, dict):
        if optimization.get("skipped"):
            print(
                f"[dweaver] optimization skipped: {optimization.get('skip_reason')}",
                flush=True,
            )
        else:
            decision = optimization.get("decision") or {}
            print(
                f"[dweaver] optimization recommended={bool(decision.get('recommended'))} "
                f"selected={optimization.get('selected')} "
                f"candidate_status={optimization.get('candidate_status')}",
                flush=True,
            )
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
    if scenario.get("ignore_existing"):
        parts += ["--ignore-existing"]
    parts += ["--max-rounds", str(scenario.get("max_rounds", 5))]
    repair_on_validation = bool(scenario.get("repair_on_validation", True))
    if not repair_on_validation:
        parts += ["--no-repair-on-validation"]
    build_timeout = int(scenario.get("build_timeout", 1200))
    if build_timeout != 1200:
        parts += ["--build-timeout", str(build_timeout)]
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
        no_functional_probe=False,
        runtime_mode="either",
        commit=scenario.get("commit"),
        language=None,
        repair_on_validation=repair_on_validation,
        llm_perception=True,
        trivy=False,
        hadolint=True,
        build_timeout=build_timeout,
        smoke_duration=10.0,
        force=force,
        no_report=False,
        run_id=None,
        ignore_existing=bool(scenario.get("ignore_existing", False)),
        optimize=False,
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
# check (minimal CI gate)
# ---------------------------------------------------------------------------


def _check_command_hint(args: argparse.Namespace, out_dir: Path, commit: str | None) -> str:
    explicit = getattr(args, "_command", None)
    if explicit:
        return str(explicit)
    parts = ["dweaver", "check", str(args.source), "--out", str(getattr(args, "out", out_dir))]
    if commit:
        parts += ["--commit", commit]
    if getattr(args, "kg", None):
        parts += ["--kg", str(args.kg)]
    if getattr(args, "require_functional", False):
        parts += ["--require-functional"]
    if getattr(args, "no_functional_probe", False):
        parts += ["--no-functional-probe"]
    elif getattr(args, "functional_probe", None):
        parts += ["--functional-probe", str(args.functional_probe)]
    parts += ["--runtime-mode", str(getattr(args, "runtime_mode", "either"))]
    return shlex.join(parts)


def _check_exit_code(result: dict[str, Any], require_functional: bool) -> tuple[int, str]:
    status = str(result.get("status") or "error")
    validation = result.get("validation") if isinstance(result.get("validation"), dict) else {}
    functional = validation.get("functional") if isinstance(validation, dict) else None
    l2_reason = (
        functional.get("reason") if isinstance(functional, dict) else None
    )
    l2_detail = f" (L2 reason: {l2_reason})" if l2_reason else ""
    if status == "functional_verified":
        # Never trust the status label alone: an L2 probe that exited 0 but
        # detected no tests (or was an empty run) must not pass the gate.
        if isinstance(functional, dict) and functional.get("passed") is False:
            if require_functional:
                return 2, "--require-functional was set and L2 functional verification did not pass" + l2_detail
            return 1, "validation failed (L2 functional probe did not pass)" + l2_detail
        return 0, "functional validation passed (L0+L1+L2)"
    if status == "runtime_verified":
        if require_functional:
            return 2, "--require-functional was set but no L2 functional probe was available"
        return 0, "runtime validation passed (L0+L1; no functional probe required)"
    if status == "build_only":
        if require_functional and (functional is None or not functional.get("passed")):
            return 2, "--require-functional was set and L2 functional verification did not pass" + l2_detail
        return 1, "validation failed (build_only)" + l2_detail
    if status == "failed":
        return 1, "build failed (L0)"
    return 1, f"validation did not pass (status={status})"


def _check(args: argparse.Namespace) -> int:
    started = time.time()
    use_json = bool(getattr(args, "json", False))

    def log(message: str) -> None:
        print(message, file=sys.stderr if use_json else sys.stdout, flush=True)

    out_arg = Path(str(getattr(args, "out", "check_runs"))).expanduser().resolve()
    out_dir = out_arg
    if out_dir.exists() and any(out_dir.iterdir()):
        if getattr(args, "force", False):
            _reset_output(out_dir)
        else:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            candidate = out_arg.parent / f"{out_arg.name}-{stamp}"
            suffix = 1
            while candidate.exists() and any(candidate.iterdir()):
                candidate = out_arg.parent / f"{out_arg.name}-{stamp}-{suffix}"
                suffix += 1
            log(
                f"[dweaver check] output directory {out_arg} is not empty; "
                f"using {candidate} (pass --force to overwrite)"
            )
            out_dir = candidate
    out_dir.mkdir(parents=True, exist_ok=True)

    source_info = _resolve_source(str(args.source), getattr(args, "commit", None))
    repo_id = source_info["repo_id"]
    work_root = out_dir / "work"
    repos_dir = work_root / "repos"
    reference_dir = work_root / "reference"
    runs_root = out_dir / "runs"
    repo_dir = repos_dir / repo_id
    ref_dir = reference_dir / repo_id

    log(f"[dweaver check] checking out {source_info['repo_url']} ...")
    actual_commit = _checkout_repo(
        clone_url=source_info["clone_url"],
        repo_dir=repo_dir,
        commit=source_info["commit"],
        local_path=source_info["local_path"],
    )

    existing_info = inspect_existing_dockerfile(repo_dir, used=True)
    if not existing_info.get("present"):
        raise CheckError(
            "no Dockerfile or Containerfile found in repository "
            f"({source_info['repo_url']}); dweaver check only validates existing "
            "Dockerfiles (use dweaver generate to create one from scratch)"
        )
    existing_info["used"] = True
    existing_info["archived"] = False
    existing_info["left_in_place"] = True

    if getattr(args, "language", None):
        language = str(args.language)
        language_evidence: dict[str, Any] = {"override": language}
    else:
        language, language_evidence = detect_language(repo_dir, fallback="unknown")

    probe_info = _resolve_probe(args, repo_dir, language)
    functional_probe = probe_info.get("command")
    functional_probe_source = probe_info.get("source")
    functional_probe_rule = probe_info.get("rule")
    functional_probe_evidence = probe_info.get("evidence")
    functional_probe_reason = probe_info.get("reason")
    log(
        f"[dweaver check] functional_probe={functional_probe or 'none'} "
        f"source={functional_probe_source} reason={functional_probe_reason}"
    )

    require_functional = bool(getattr(args, "require_functional", False))
    if require_functional and not functional_probe:
        raise CheckError(
            "--require-functional was set but no functional probe is available; pass "
            "--functional-probe '<command>' (or drop --require-functional)"
        )

    if not docker_available():
        raise CheckError(
            "Docker daemon is not available; dweaver check needs Docker to build and "
            "validate the existing Dockerfile"
        )

    kg: KnowledgeGraph | None = None
    kg_meta: dict[str, Any] | None = None
    kg_setting = getattr(args, "kg", None)
    if kg_setting:
        kg_path = _resolve_input_path(str(kg_setting))
        if not kg_path.is_file():
            raise CheckError(f"knowledge graph not found: {kg_setting}")
        kg = KnowledgeGraph.load(kg_path)
        kg_meta = _kg_metadata(kg, kg_path, repo_url=source_info["repo_url"])
        if not kg_meta["valid"]:
            raise CheckError(
                "KG schema validation failed: " + "; ".join(str(e) for e in kg_meta["errors"][:5])
            )

    leakage = _no_archive_leakage(
        mode="use_existing",
        repo_dir=repo_dir,
        out_dir=out_dir,
        dockerfile_count=len(existing_info.get("paths") or []),
        verified_clean=None,
        originals_left_in_place=True,
    )
    runtime_mode = str(getattr(args, "runtime_mode", "either"))
    record = RepoRecord(
        id=repo_id,
        repo_url=source_info["repo_url"],
        language=language,
        split="demo",
        source="dweaver_check",
        commit=actual_commit,
        original_dockerfile_paths=list(existing_info.get("paths") or []),
        original_dockerfile_sha256=existing_info.get("combined_sha256"),
        extra={
            "mode": "use_existing",
            "existing_dockerfile": existing_info,
            "functional_probe": functional_probe,
            "functional_probe_source": functional_probe_source,
            "functional_probe_rule": functional_probe_rule,
            "functional_probe_evidence": functional_probe_evidence,
            "functional_probe_reason": functional_probe_reason,
            "runtime_mode": runtime_mode,
            "require_original": False,
            "skip_clone": not (repo_dir / ".git").exists(),
            "language_detection": language_evidence,
            "source": str(args.source),
            "optimize": False,
        },
    )
    run_id = getattr(args, "run_id", None) or _sanitize_id(out_dir.name.lower())[:40] or "check"
    cfg = RunnerConfig(
        run_id=run_id,
        method="dweaver",
        max_rounds=1,
        build_timeout=int(getattr(args, "build_timeout", 1200)),
        smoke_duration=float(getattr(args, "smoke_duration", 10.0)),
        llm_perception=False,
        use_kg_generation=False,
        use_kg_repair=False,
        repair_on_validation=False,
        runtime_mode=runtime_mode,
        trivy=False,
        hadolint=bool(getattr(args, "hadolint", True)),
        keep_images=False,
        mode="use_existing",
        optimize=False,
    )
    command = _check_command_hint(args, out_dir, actual_commit)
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
        "mode": "use_existing",
        "ignore_existing": False,
        "optimize": False,
        "existing_dockerfile": existing_info,
        "functional_probe": functional_probe,
        "functional_probe_source": functional_probe_source,
        "functional_probe_rule": functional_probe_rule,
        "functional_probe_evidence": functional_probe_evidence,
        "functional_probe_reason": functional_probe_reason,
        "probe": {
            "functional_probe": functional_probe,
            "functional_probe_source": functional_probe_source,
            "functional_probe_rule": functional_probe_rule,
            "functional_probe_evidence": functional_probe_evidence,
            "functional_probe_reason": functional_probe_reason,
            "runtime_mode": runtime_mode,
        },
        "runner_config": cfg.to_dict(),
        "check": {
            "require_functional": require_functional,
            "no_functional_probe": bool(getattr(args, "no_functional_probe", False)),
            "llm_free": True,
            "exit_code": None,
            "reason": None,
        },
        "llm": {
            "configured": False,
            "used": False,
            "model": None,
            "base_url": None,
            "temperature": None,
            "max_tokens": None,
            "reasoning_effort": None,
            "seed": None,
            "required": False,
            "skipped": [],
            "note": "dweaver check is validation-only: no LLM is used and no API key is required",
        },
        "environment": environment_info(),
        "kg": kg_meta,
        "leakage": leakage,
    }
    (out_dir / "command.txt").write_text(command + "\n", encoding="utf-8")
    (out_dir / "run_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    result = run_repo(
        record,
        cfg,
        None,
        kg,
        repos_dir=repos_dir,
        reference_dir=reference_dir,
        out_root=runs_root,
    )
    run_dir = runs_root / repo_id
    status = str(result.get("status") or "error")
    exit_code, reason = _check_exit_code(result, require_functional)

    meta["elapsed_s"] = round(time.time() - started, 1)
    meta["status"] = status
    meta["llm_required"] = result.get("llm_required")
    meta["llm_skipped"] = result.get("llm_skipped") or []
    meta["optimization"] = result.get("optimization")
    meta["check"]["exit_code"] = exit_code
    meta["check"]["reason"] = reason
    attempts = result.get("attempts") or []
    meta["result"] = {
        "mode": result.get("mode"),
        "existing_dockerfile": result.get("existing_dockerfile"),
        "functional_probe": functional_probe,
        "functional_probe_source": functional_probe_source,
        "functional_probe_rule": functional_probe_rule,
        "functional_probe_evidence": functional_probe_evidence,
        "functional_probe_reason": functional_probe_reason,
        "initial_source": attempts[0].get("source") if attempts else None,
        "build_success": result.get("build_success"),
        "runtime_success": result.get("runtime_success"),
        "functional_success": result.get("functional_success"),
        "verification_success": result.get("verification_success"),
        "debug_rounds": result.get("debug_rounds"),
        "llm": result.get("llm"),
        "llm_required": result.get("llm_required"),
        "llm_skipped": result.get("llm_skipped") or [],
        "optimization": result.get("optimization"),
        "errors": result.get("errors") or [],
    }
    (out_dir / "run_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    report_path: Path | None = None
    try:
        report_path = generate_report(run_dir, out_path=out_dir / "report.html", out_root=out_dir)
    except Exception as exc:  # noqa: BLE001 - keep result/meta even if rendering fails
        print(f"[dweaver check] warning: report generation failed: {exc}", file=sys.stderr)

    summary: dict[str, Any] = {
        "check": "dweaver check",
        "source": str(args.source),
        "repo_id": repo_id,
        "repo_url": source_info["repo_url"],
        "commit": actual_commit,
        "mode": "use_existing",
        "status": status,
        "exit_code": exit_code,
        "reason": reason,
        "require_functional": require_functional,
        "build_success": result.get("build_success"),
        "runtime_success": result.get("runtime_success"),
        "functional_success": result.get("functional_success"),
        "functional_probe": functional_probe,
        "functional_probe_source": functional_probe_source,
        "attempts": len(attempts),
        "resolved_status": derive_status(result),
        "errors": result.get("errors") or [],
        "out_dir": str(out_dir),
        "result_path": str(run_dir / "result.json"),
        "report_path": str(report_path) if report_path else None,
    }
    if use_json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(
            f"[dweaver check] repo={repo_id} commit={str(actual_commit)[:12]} "
            f"mode=use_existing probe={functional_probe or 'none'} ({functional_probe_source})"
        )
        print(
            f"[dweaver check] status={status} build={result.get('build_success')} "
            f"runtime={result.get('runtime_success')} functional={result.get('functional_success')} "
            f"exit_code={exit_code} ({reason})"
        )
        print(f"[dweaver check] result: {run_dir / 'result.json'}")
        if report_path:
            print(f"[dweaver check] report: {report_path}")
    return exit_code


def cmd_check(args: argparse.Namespace) -> int:
    try:
        return _check(args)
    except CLIError as exc:
        print(f"dweaver check: error: {exc}", file=sys.stderr)
        return getattr(exc, "exit_code", 2)
    except KeyboardInterrupt:
        print("dweaver check: interrupted", file=sys.stderr)
        return 130


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def cmd_web(args: argparse.Namespace) -> int:
    if not 0 <= int(args.port) <= 65535:
        print("dweaver web: error: --port must be between 0 and 65535", file=sys.stderr)
        return 2
    from .web import run_server

    return run_server(
        host=args.host,
        port=int(args.port),
        out_root=args.out_root,
        kg=args.kg,
        open_browser=not bool(args.no_browser),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dweaver",
        description=(
            "DockWeaver: validate, repair, or generate Dockerfiles with tiered "
            "verification (L0 build, L1 runtime, L2 functional probe), a "
            "self-contained HTML report, and a local Web UI."
        ),
    )
    parser.add_argument("--version", action="version", version=f"dweaver {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser(
        "generate",
        help="validate/repair an existing Dockerfile or generate one from scratch",
        description=(
            "Check out a GitHub URL or local repository path. By default, if the repository "
            "contains a Dockerfile, use it as the starting candidate, validate it (L0 build, "
            "L1 runtime, L2 functional probe), and repair/improve it with the LLM + KG only "
            "when needed. Validating an existing Dockerfile works without an LLM API key; "
            "generation, repair and --optimize require a key (missing key is reported "
            "clearly). If no Dockerfile exists, generate one from scratch. After "
            "checkout the L2 functional test command is auto-detected from the repository "
            "(or use --functional-probe to override, --no-functional-probe to disable). "
            "Pass --ignore-existing to ignore/archive original Dockerfiles and generate "
            "from scratch (evaluation/from-scratch mode with the leakage guard). Pass "
            "--optimize to also propose and validate an improved candidate Dockerfile and "
            "compare it with the original (recommended only when validation does not weaken "
            "and quality metrics improve without regression). Writes a self-contained HTML report."
        ),
    )
    gen.add_argument("source", help="GitHub repository URL or local repository directory")
    gen.add_argument("--out", required=True, help="output directory for the run")
    gen.add_argument("--kg", default=DEFAULT_KG, help=f"knowledge graph JSON (default: {DEFAULT_KG})")
    gen.add_argument("--no-kg", action="store_true", help="disable KG retrieval (ablation)")
    gen.add_argument(
        "--max-rounds",
        type=int,
        default=5,
        help="maximum total attempts (attempt 1 is the existing Dockerfile in user mode; repairs follow)",
    )
    gen.add_argument("--model", default=None, help="override DOCKWEAVER_LLM_MODEL")
    gen.add_argument("--base-url", default=None, help="override DOCKWEAVER_LLM_BASE_URL")
    gen.add_argument(
        "--functional-probe",
        default=None,
        help=(
            "command executed inside the built image for L2 functional validation "
            "(e.g. 'npm test'); when omitted it is auto-detected from the repository "
            "(package.json test script, pytest/unittest config, go.mod tests, Maven/Gradle tests, Makefile test target)"
        ),
    )
    gen.add_argument(
        "--no-functional-probe",
        dest="no_functional_probe",
        action="store_true",
        default=False,
        help="disable automatic L2 functional-probe detection (L2 is reported as n/a)",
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
        "--ignore-existing",
        dest="ignore_existing",
        action="store_true",
        default=False,
        help=(
            "ignore and archive original Dockerfile(s), then generate from scratch "
            "(evaluation/from-scratch mode; retains the leakage guard/audit)"
        ),
    )
    gen.add_argument(
        "--optimize",
        action="store_true",
        default=False,
        help=(
            "when the existing Dockerfile passes validation, ask the LLM for an improved "
            "candidate, validate it as a new attempt, compare transparent quality metrics "
            "(base pinning, non-root USER, multi-stage, Hadolint issues, image size) and "
            "recommend it only if validation is at least as strong and quality improves "
            "without regression; without an LLM key validation still runs and optimization "
            "is recorded as skipped"
        ),
    )
    gen.add_argument(
        "--no-repair-on-validation",
        dest="repair_on_validation",
        action="store_false",
        default=True,
        help="do not repair after a failed L1/L2 validation (build failures still repair)",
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

    chk = sub.add_parser(
        "check",
        help="CI/pre-commit gate: validate an existing Dockerfile keylessly (exit 0/1/2)",
        description=(
            "Validation-only CI/pre-commit gate for repositories that already contain a "
            "Dockerfile or Containerfile. No LLM and no API key are used and no repair is "
            "attempted. Checks out the GitHub URL or local path, uses the existing "
            "Dockerfile in place, auto-detects the L2 functional probe (unless overridden or "
            "disabled), validates L0 build / L1 runtime / L2 functional, and writes the same "
            "run layout (runs/<repo>/result.json, report.html, command.txt, run_meta.json). "
            "Exit codes: 0 = validation passed (functional_verified, or runtime_verified "
            "when no probe was available and --require-functional is not set); 1 = validation "
            "failed (build_only/failed); 2 = usage/invalid repo/no Dockerfile/missing "
            "prerequisite (including --require-functional without a functional probe or "
            "with a failed functional check). Example: dweaver check <repo> || exit 1"
        ),
    )
    chk.add_argument("source", help="GitHub repository URL or local repository directory")
    chk.add_argument(
        "--out",
        default="check_runs",
        help=(
            "output directory for the check run (default: check_runs under the current "
            "directory; a non-empty directory gets a timestamped sibling unless --force is passed)"
        ),
    )
    chk.add_argument("--commit", default=None, help="pin a specific commit SHA")
    chk.add_argument(
        "--functional-probe",
        default=None,
        help="L2 functional probe command (default: auto-detect from the repository)",
    )
    chk.add_argument(
        "--no-functional-probe",
        dest="no_functional_probe",
        action="store_true",
        default=False,
        help="disable automatic L2 functional-probe detection",
    )
    chk.add_argument(
        "--require-functional",
        dest="require_functional",
        action="store_true",
        default=False,
        help=(
            "require functional_verified (L0+L1+L2); exit 2 if no probe is available or "
            "the functional check fails"
        ),
    )
    chk.add_argument(
        "--kg",
        default=None,
        help="optional KG path to record provenance metadata (no LLM is used)",
    )
    chk.add_argument("--language", default=None, help="override detected language")
    chk.add_argument(
        "--runtime-mode",
        choices=["either", "alive", "exit0"],
        default="either",
        help="L1 runtime smoke test mode (default: either)",
    )
    chk.add_argument("--no-hadolint", dest="hadolint", action="store_false", default=True, help="skip Hadolint")
    chk.add_argument("--build-timeout", type=int, default=1200, help="build timeout in seconds")
    chk.add_argument("--smoke-duration", type=float, default=10.0, help="L1 smoke window in seconds")
    chk.add_argument("--run-id", default=None, help="run identifier used in image tags")
    chk.add_argument("--force", action="store_true", help="overwrite a non-empty --out directory")
    chk.add_argument("--json", action="store_true", help="print a machine-readable JSON summary on stdout")
    chk.set_defaults(func=cmd_check)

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

    web = sub.add_parser(
        "web",
        help="start the local Web UI (offline demo browser + run form)",
        description=(
            "Start a local Web UI (pure Python standard library) with an offline browser "
            "for the saved demo reports and a zero-config form that runs `dweaver generate` "
            "as a background job under the output root: enter a repository URL or local "
            "path and DockWeaver automatically uses the latest commit, detects whether a "
            "Dockerfile exists (validate/repair vs. generate from scratch), auto-detects "
            "the L2 functional test command when available, and validates L0/L1/L2. "
            "Advanced overrides are hidden in a collapsed panel. Binds 127.0.0.1 by default."
        ),
    )
    web.add_argument(
        "--host",
        default="127.0.0.1",
        help="bind address (default: 127.0.0.1; use an SSH tunnel for remote access)",
    )
    web.add_argument("--port", type=int, default=8000, help="port to listen on (default: 8000)")
    web.add_argument(
        "--out-root",
        default="web_runs",
        help="output directory for Web UI jobs (default: web_runs under the current directory)",
    )
    web.add_argument(
        "--kg",
        default=DEFAULT_KG,
        help=f"knowledge graph passed to generate jobs (default: {DEFAULT_KG})",
    )
    web.add_argument(
        "--no-browser",
        action="store_true",
        help="do not try to open a browser window automatically",
    )
    web.set_defaults(func=cmd_web)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if args.command in {"generate", "check"}:
        # Preserve the exact command line for command.txt and the report.
        args._command = "dweaver " + shlex.join(raw_argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
