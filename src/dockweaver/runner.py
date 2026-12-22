"""Per-repository experiment runner (clean, archived original Dockerfile)."""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .build import (
    CleanBuild,
    hadolint,
    image_inspect,
    remove_image,
    run_cmd,
    trivy_scan,
)
from .checkout import archive_dockerfiles, clone_at, find_dockerfiles
from .extract import extract_dockerfile, extract_json
from .kg import KnowledgeGraph
from .llm import LLMClient, LLMConfig
from .manifest import RepoRecord
from .perception import (
    build_tree_text,
    pack_context,
    read_files,
    select_files_deterministic,
)
from .prompts import (
    build_file_selection_prompt,
    build_generation_prompt,
    build_repair_prompt,
    build_understanding_prompt,
)
from .validate import functional_probe, smoke_test, static_comparison


@dataclass
class RunnerConfig:
    run_id: str
    method: str = "full"
    max_rounds: int = 5
    build_timeout: int = 1200
    smoke_duration: float = 10.0
    llm_perception: bool = True
    use_kg_generation: bool = True
    use_kg_repair: bool = True
    repair_on_validation: bool = False
    runtime_mode: str = "either"
    trivy: bool = True
    hadolint: bool = True
    keep_images: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# Tiered verification statuses.  "verified" is intentionally no longer emitted:
# runtime-only success (L0+L1 without an L2 probe) must not be presented as
# functionally verified.
STATUS_DESCRIPTIONS: dict[str, str] = {
    "functional_verified": "L0 build + L1 runtime + L2 functional probe all passed.",
    "runtime_verified": "L0 build + L1 runtime passed; no L2 functional probe was supplied.",
    "build_only": "L0 build passed, but L1 runtime or L2 functional verification did not pass.",
    "failed": "L0 build failed.",
    "error": "Run aborted with an unexpected exception.",
    "running": "Run is still in progress.",
}


def derive_status(result: dict[str, Any]) -> str:
    """Derive the honest tiered status for a run result.

    New runs already store one of the four tiered values, while legacy saved
    results may still say ``verified`` or ``build_only``.  This helper uses the
    validation evidence (and the top-level boolean fields) rather than trusting
    a legacy status string, so a legacy ``verified`` result without an L2 probe
    maps to ``runtime_verified`` and one with a failed L2 probe maps to
    ``build_only``.
    """
    raw_status = str(result.get("status") or "")
    if raw_status == "error":
        return "error"
    if raw_status == "running" and result.get("build_success") is None and not result.get("attempts"):
        return "running"

    validation = result.get("validation")
    build_ok = result.get("build_success")
    if build_ok is None:
        attempts = result.get("attempts") or []
        if attempts:
            build_ok = bool((attempts[-1].get("build") or {}).get("success"))
        else:
            build_ok = False
    if not bool(build_ok):
        return "failed"

    runtime_passed = bool(result.get("runtime_success"))
    if isinstance(validation, dict):
        smoke = validation.get("smoke")
        if isinstance(smoke, dict) and "passed" in smoke:
            runtime_passed = bool(smoke.get("passed"))
        elif "runtime_success" in validation:
            runtime_passed = bool(validation.get("runtime_success"))

    functional_present = False
    functional_passed = False
    if isinstance(validation, dict) and "functional" in validation:
        functional = validation.get("functional")
        if functional is not None:
            functional_present = True
            if isinstance(functional, dict):
                if "passed" in functional:
                    functional_passed = bool(functional.get("passed"))
                else:
                    functional_passed = bool(validation.get("functional_passed"))
            else:
                functional_passed = bool(functional)
    elif result.get("functional_success") is not None:
        functional_present = True
        functional_passed = bool(result.get("functional_success"))

    if functional_present:
        if runtime_passed and functional_passed:
            return "functional_verified"
        return "build_only"
    return "runtime_verified" if runtime_passed else "build_only"


def environment_info() -> dict[str, Any]:
    def version(cmd: list[str]) -> str:
        try:
            proc = run_cmd(cmd, timeout=30)
            return ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[0] if proc.stdout or proc.stderr else ""
        except Exception:  # noqa: BLE001
            return ""

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "docker": version(["docker", "--version"]),
        "docker_server": version(["docker", "version", "--format", "{{.Server.Version}}"]),
        "buildx": version(["docker", "buildx", "version"]),
        "trivy": version(["trivy", "--version"]),
        "hadolint": version(["hadolint", "--version"]),
        "git": version(["git", "--version"]),
    }


def original_dockerfile_text(reference_dir: Path) -> str:
    """Prefer the root Dockerfile; otherwise the first archived artifact."""
    root = reference_dir / "Dockerfile"
    if root.exists():
        return root.read_text(encoding="utf-8", errors="replace")
    candidates = sorted(reference_dir.rglob("Dockerfile*"))
    if not candidates:
        candidates = sorted(reference_dir.rglob("Containerfile*"))
    return candidates[0].read_text(encoding="utf-8", errors="replace") if candidates else ""


def perceive_repo(
    repo_dir: Path,
    record: RepoRecord,
    llm: LLMClient,
    use_llm: bool,
) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    structure = build_tree_text(repo_dir)
    if use_llm:
        try:
            raw = llm.chat(
                [{"role": "user", "content": build_file_selection_prompt(structure)}],
                temperature=0.1,
                tag="perception:select_files",
            )
            selected = extract_json(raw, expect_array=True)
            if not isinstance(selected, list) or not selected:
                raise ValueError("file selection returned no paths")
            # Never allow archived Dockerfiles back into the context.
            selected = [str(p) for p in selected if not _is_dockerfile(str(p))]
        except Exception:  # noqa: BLE001 - fall back to deterministic selection
            selected = select_files_deterministic(repo_dir)
        contents = read_files(repo_dir, selected)
        try:
            raw = llm.chat(
                [{"role": "user", "content": build_understanding_prompt(structure, contents)}],
                temperature=0.1,
                tag="perception:understand",
            )
            profile = extract_json(raw)
            if not isinstance(profile, dict) or not profile:
                raise ValueError("understanding returned no JSON object")
        except Exception:  # noqa: BLE001
            profile = {"language": record.language, "notes": "LLM perception failed; fallback"}
    else:
        selected = select_files_deterministic(repo_dir)
        contents = read_files(repo_dir, selected)
        profile = {
            "language": record.language,
            "package_manager": None,
            "notes": "deterministic context packing; no LLM perception",
        }
    profile.setdefault("language", record.language)
    return profile, contents, selected


def _is_dockerfile(name: str) -> bool:
    base = os.path.basename(name)
    return base in {"Dockerfile", "Containerfile"} or base.startswith(
        ("Dockerfile.", "Containerfile.")
    )


def _dockerfile_from_llm(
    llm: LLMClient,
    prompt: str,
    *,
    tag: str,
    temperature: float = 0.2,
) -> str:
    """Ask for a Dockerfile and retry with thinking disabled if empty.

    Reasoning models can exhaust ``max_tokens`` before emitting any answer.
    The fallback is logged under a distinct tag so its cost is visible.
    """
    messages = [{"role": "user", "content": prompt}]
    raw = llm.chat(messages, temperature=temperature, tag=tag)
    dockerfile = extract_dockerfile(raw)
    if "FROM " in dockerfile.upper():
        return dockerfile
    raw = llm.chat(
        messages,
        temperature=temperature,
        tag=f"{tag}:nothink",
        reasoning_effort=None,
        extra_body={"thinking": {"type": "disabled"}},
    )
    dockerfile = extract_dockerfile(raw)
    if "FROM " in dockerfile.upper():
        return dockerfile
    raise RuntimeError("LLM did not return a Dockerfile with a FROM instruction")


def run_repo(
    record: RepoRecord,
    cfg: RunnerConfig,
    llm_config: LLMConfig,
    kg: KnowledgeGraph | None,
    *,
    repos_dir: str | Path,
    reference_dir: str | Path,
    out_root: str | Path,
) -> dict[str, Any]:
    repos_dir = Path(repos_dir)
    reference_dir = Path(reference_dir)
    out_root = Path(out_root)
    repo_dir = repos_dir / record.id
    ref_dir = reference_dir / record.id
    run_dir = out_root / record.id
    run_dir.mkdir(parents=True, exist_ok=True)
    llm_log = run_dir / "llm.jsonl"
    if llm_log.exists():
        llm_log.unlink()

    result: dict[str, Any] = {
        "repo_id": record.id,
        "repo_url": record.repo_url,
        "language": record.language,
        "method": cfg.method,
        "model": llm_config.model,
        "run_id": cfg.run_id,
        "commit": record.commit,
        "status": "running",
        "attempts": [],
        "generation": {},
        "validation": None,
        "image": None,
        "llm": {},
        "errors": [],
    }
    started_at = time.time()

    try:
        if not (repo_dir / ".git").exists():
            if not record.extra.get("skip_clone", False):
                clone_at(record.repo_url, repo_dir, commit=record.commit)
        elif record.commit:
            clone_at(record.repo_url, repo_dir, commit=record.commit)

        # Archive any Dockerfiles still in the working tree.  The runner never
        # writes generated Dockerfiles into the repo, so this is normally a
        # no-op after the initial checkout.
        if find_dockerfiles(repo_dir):
            archive_dockerfiles(repo_dir, ref_dir)
        original = original_dockerfile_text(ref_dir)
        result["original_dockerfile_present"] = bool(original)
        if not original and record.extra.get("require_original", True):
            raise RuntimeError("no archived original Dockerfile found for repository")

        llm = LLMClient(llm_config, log_path=llm_log)
        profile, contents, selected = perceive_repo(
            repo_dir, record, llm, cfg.llm_perception
        )
        result["generation"]["profile"] = profile
        result["generation"]["selected_files"] = selected

        knowledge: dict[str, Any] = {}
        if cfg.use_kg_generation and kg is not None:
            language = str(profile.get("language") or record.language)
            knowledge = kg.query_generation_path(language)
        result["generation"]["knowledge"] = knowledge

        dockerfile = _dockerfile_from_llm(
            llm,
            build_generation_prompt(profile, contents, knowledge),
            tag="generate",
        )

        image_tag_prefix = f"dw-{cfg.run_id}-{record.id}".replace("__", "-").lower()[:120]
        last_validation: dict[str, Any] | None = None
        with CleanBuild(name=f"{cfg.run_id}-{record.id}".replace("__", "-")[:80]) as builder:
            for round_no in range(1, cfg.max_rounds + 1):
                attempt_dir = run_dir / f"attempt_{round_no:02d}"
                attempt_dir.mkdir(parents=True, exist_ok=True)
                dockerfile_path = attempt_dir / "Dockerfile"
                dockerfile_path.write_text(dockerfile, encoding="utf-8")
                image_tag = f"{image_tag_prefix}-r{round_no}"

                build = builder.build(
                    dockerfile_path,
                    repo_dir,
                    image_tag,
                    timeout=cfg.build_timeout,
                )
                (attempt_dir / "build.log").write_text(build.log, encoding="utf-8")
                attempt: dict[str, Any] = {
                    "round": round_no,
                    "dockerfile": dockerfile,
                    "dockerfile_sha256": __import__("hashlib").sha256(
                        dockerfile.encode("utf-8")
                    ).hexdigest(),
                    "build": build.to_dict(),
                }

                if build.success:
                    metrics = image_inspect(image_tag)
                    attempt["image"] = metrics
                    result["image"] = metrics
                    if cfg.hadolint:
                        h = hadolint(dockerfile_path, binary=str(_bin("hadolint")))
                        attempt["hadolint"] = {k: v for k, v in h.items() if k != "issues"}
                        (attempt_dir / "hadolint.json").write_text(
                            json.dumps(h, indent=2) + "\n", encoding="utf-8"
                        )
                    if cfg.trivy:
                        t = trivy_scan(
                            image_tag,
                            binary=str(_bin("trivy")),
                            cache_dir=run_dir.parent / ".trivy-cache",
                        )
                        attempt["trivy"] = t

                    runtime_mode = (
                        record.extra.get("runtime_mode")
                        if record.extra and record.extra.get("runtime_mode")
                        else cfg.runtime_mode
                    )
                    smoke = smoke_test(
                        image_tag, duration=cfg.smoke_duration, mode=runtime_mode
                    )
                    static = static_comparison(original, dockerfile)
                    validation: dict[str, Any] = {
                        "smoke": smoke.to_dict(),
                        "runtime_success": smoke.passed,
                        "static": static,
                        "static_match": static["match"],
                        "functional": None,
                    }
                    probe_cmd = record.extra.get("functional_probe") if record.extra else None
                    if probe_cmd:
                        probe = functional_probe(image_tag, probe_cmd)
                        validation["functional"] = probe.to_dict()
                    validation["validated"] = bool(
                        smoke.passed and static["match"]
                    )
                    if validation["functional"] is not None:
                        validation["functional_passed"] = bool(
                            validation["functional"]["passed"]
                        )
                    # New definition: build + runtime + functional (when a probe exists).
                    # Static equivalence is diagnostic only and never gates this.
                    validation["verification_passed"] = bool(
                        smoke.passed
                        and (
                            validation["functional"] is None
                            or validation["functional_passed"]
                        )
                    )
                    last_validation = validation
                    attempt["validation"] = validation
                    result["validation"] = validation
                    _write_json(attempt_dir / "validation.json", validation)

                    if (
                        cfg.repair_on_validation
                        and not validation["verification_passed"]
                        and round_no < cfg.max_rounds
                    ):
                        functional_info = validation.get("functional") or {}
                        feedback = (
                            f"smoke passed={smoke.passed}; "
                            f"functional passed={functional_info.get('passed')}; "
                            f"static match={static['match']} (diagnostic only); "
                            f"static checks={json.dumps(static['checks'])}"
                        )
                        failure_log = smoke.logs or ""
                        if functional_info:
                            failure_log += "\n" + str(functional_info.get("log_tail", ""))
                        repair_knowledge = (
                            kg.query_repair_path(failure_log + "\n" + feedback)
                            if cfg.use_kg_repair and kg
                            else {}
                        )
                        attempt["repair_knowledge"] = repair_knowledge
                        try:
                            dockerfile = _dockerfile_from_llm(
                                llm,
                                build_repair_prompt(
                                    dockerfile,
                                    failure_log or "validation failed",
                                    repair_knowledge,
                                    validation_feedback=feedback,
                                ),
                                tag=f"repair-validation-{round_no}",
                            )
                        except Exception as exc:  # noqa: BLE001
                            result["errors"].append(f"validation repair failed: {exc}")
                            attempt["repair_error"] = str(exc)
                        result["attempts"].append(attempt)
                        if not cfg.keep_images:
                            remove_image(image_tag)
                        if attempt.get("repair_error"):
                            break
                        continue

                    result["attempts"].append(attempt)
                    if not cfg.keep_images:
                        remove_image(image_tag)
                    break

                # Build failed: attempt repair.
                attempt["build_failed"] = True
                if round_no < cfg.max_rounds:
                    repair_knowledge = (
                        kg.query_repair_path(build.error)
                        if cfg.use_kg_repair and kg
                        else {}
                    )
                    attempt["repair_knowledge"] = repair_knowledge
                result["attempts"].append(attempt)
                if round_no < cfg.max_rounds:
                    try:
                        dockerfile = _dockerfile_from_llm(
                            llm,
                            build_repair_prompt(dockerfile, build.error, repair_knowledge),
                            tag=f"repair-{round_no}",
                        )
                    except Exception as exc:  # noqa: BLE001
                        result["errors"].append(f"repair {round_no} failed: {exc}")
                        attempt["repair_error"] = str(exc)
                        break
                else:
                    result["errors"].append("max rounds exceeded")
                if not cfg.keep_images:
                    remove_image(image_tag)

        last = result["attempts"][-1] if result["attempts"] else {}
        build_ok = bool(last.get("build", {}).get("success"))
        val = result.get("validation") or {}
        result["build_success"] = build_ok
        result["runtime_success"] = bool(
            build_ok and (val.get("smoke") or {}).get("passed")
        )
        result["static_match"] = bool(build_ok and val.get("static_match"))
        result["validated"] = bool(build_ok and val.get("validated"))
        validation_functional = val.get("functional")
        result["functional_success"] = (
            bool(val.get("functional_passed"))
            if validation_functional is not None
            else None
        )
        result["verification_success"] = bool(build_ok and val.get("verification_passed"))
        result["debug_rounds"] = len(result["attempts"])
        result["status"] = derive_status(result)
        result["llm"] = llm.summary()

    except Exception as exc:  # noqa: BLE001
        result["status"] = "error"
        result["errors"].append(f"{type(exc).__name__}: {exc}")

    result["elapsed_s"] = round(time.time() - started_at, 1)
    _write_json(run_dir / "result.json", result)
    return result


def _bin(name: str) -> str:
    local = Path(__file__).resolve().parents[2] / "bin" / name
    if local.exists():
        return str(local)
    return shutil.which(name) or name
