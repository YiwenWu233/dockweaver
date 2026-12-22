"""Per-repository experiment runner with user-mode and from-scratch modes.

Default user mode starts from an existing Dockerfile (left in place) and only
calls the LLM when build or validation fails.  From-scratch / ignore-existing
mode keeps the original leakage-guard behavior: originals are archived before
any LLM call and a Dockerfile is generated from scratch.
"""
from __future__ import annotations

import hashlib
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
from .checkout import (
    ARCHIVE_META,
    archive_dockerfiles,
    clone_at,
    combined_sha256,
    find_dockerfiles,
    inspect_existing_dockerfile,
    select_existing_entry,
)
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
    build_optimize_prompt,
    build_repair_prompt,
    build_understanding_prompt,
)
from .quality import (
    QUALITY_METHOD,
    decide_optimization,
    dockerfile_quality_metrics,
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
    # "use_existing" validates/repairs the repository's existing Dockerfile;
    # "from_scratch" generates from scratch (no existing Dockerfile);
    # "ignore_existing" archives originals and generates from scratch
    # (evaluation/leakage-controlled mode).
    mode: str = "from_scratch"
    # Optional optimization pass: when the existing Dockerfile passes validation,
    # ask the LLM for an improved candidate and compare quality metrics.
    optimize: bool = False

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


def _empty_existing_info() -> dict[str, Any]:
    return {
        "present": False,
        "used": False,
        "path": None,
        "paths": [],
        "sha256": None,
        "combined_sha256": None,
        "size": None,
        "mode": None,
        "content": None,
        "files": [],
        "archived": False,
        "left_in_place": False,
    }


def existing_info_from_archive(ref_dir: Path) -> dict[str, Any]:
    """Reconstruct existing-Dockerfile metadata from an archive directory."""
    meta_path = ref_dir / ARCHIVE_META
    if not meta_path.is_file():
        return _empty_existing_info()
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return _empty_existing_info()
    files: list[dict[str, Any]] = []
    for entry in data.get("files") or []:
        if not isinstance(entry, dict) or not entry.get("rel_path"):
            continue
        path = ref_dir / str(entry["rel_path"])
        content = ""
        mode = ""
        if path.is_file():
            content = path.read_text(encoding="utf-8", errors="replace")
            try:
                mode = f"{path.stat().st_mode & 0o777:04o}"
            except OSError:
                mode = ""
        files.append(
            {
                "rel_path": str(entry["rel_path"]),
                "sha256": entry.get("sha256"),
                "size": entry.get("size"),
                "mode": mode,
                "content": content,
            }
        )
    files.sort(key=lambda e: str(e["rel_path"]))
    if not files:
        return _empty_existing_info()
    selected = select_existing_entry(files)
    return {
        "present": True,
        "used": False,
        "path": selected["rel_path"] if selected else None,
        "paths": [f["rel_path"] for f in files],
        "sha256": selected.get("sha256") if selected else None,
        "combined_sha256": data.get("combined_sha256") or combined_sha256(files),
        "size": selected.get("size") if selected else None,
        "mode": selected.get("mode") if selected else None,
        "content": selected.get("content") if selected else None,
        "files": files,
        "archived": True,
        "left_in_place": False,
    }


def _normalize_existing_info(info: Any) -> dict[str, Any] | None:
    if not isinstance(info, dict):
        return None
    merged = _empty_existing_info()
    merged.update(info)
    return merged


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


def attempt_status(attempt: dict[str, Any]) -> str:
    """Derive the validation tier for one attempt from its own evidence."""
    build_ok = bool((attempt.get("build") or {}).get("success"))
    if not build_ok:
        return "failed"
    validation = attempt.get("validation") or {}
    smoke = validation.get("smoke") or {}
    runtime_ok = bool(smoke.get("passed")) if smoke else False
    functional = validation.get("functional")
    if runtime_ok and (functional is None or bool(validation.get("functional_passed"))):
        return "functional_verified" if functional is not None else "runtime_verified"
    return "build_only"


def _perform_attempt(
    *,
    builder: Any,
    run_dir: Path,
    round_no: int,
    dockerfile: str,
    source: str,
    original: str,
    repo_dir: Path,
    image_tag: str,
    cfg: RunnerConfig,
    record: RepoRecord,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Write, build, and validate one candidate Dockerfile as an attempt."""
    attempt_dir = run_dir / f"attempt_{round_no:02d}"
    attempt_dir.mkdir(parents=True, exist_ok=True)
    dockerfile_path = attempt_dir / "Dockerfile"
    dockerfile_path.write_text(dockerfile, encoding="utf-8")
    build = builder.build(
        dockerfile_path,
        repo_dir,
        image_tag,
        timeout=cfg.build_timeout,
    )
    (attempt_dir / "build.log").write_text(build.log, encoding="utf-8")
    attempt: dict[str, Any] = {
        "round": round_no,
        "source": source,
        "dockerfile": dockerfile,
        "dockerfile_sha256": hashlib.sha256(dockerfile.encode("utf-8")).hexdigest(),
        "build": build.to_dict(),
    }
    if not build.success:
        attempt["build_failed"] = True
        return attempt, None

    metrics = image_inspect(image_tag)
    attempt["image"] = metrics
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
    smoke = smoke_test(image_tag, duration=cfg.smoke_duration, mode=runtime_mode)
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
    validation["validated"] = bool(smoke.passed and static["match"])
    if validation["functional"] is not None:
        validation["functional_passed"] = bool(validation["functional"]["passed"])
    # New definition: build + runtime + functional (when a probe exists).
    # Static equivalence is diagnostic only and never gates this.
    validation["verification_passed"] = bool(
        smoke.passed
        and (
            validation["functional"] is None
            or validation["functional_passed"]
        )
    )
    attempt["validation"] = validation
    _write_json(attempt_dir / "validation.json", validation)
    return attempt, validation


NO_LLM_KEY_REPAIR_MESSAGE = (
    "LLM key required to repair/generate: no LLM API key configured "
    "(validation of an existing Dockerfile works without a key)"
)


def _add_llm_skipped(result: dict[str, Any], message: str) -> None:
    skipped = result.setdefault("llm_skipped", [])
    if message not in skipped:
        skipped.append(message)



def run_repo(
    record: RepoRecord,
    cfg: RunnerConfig,
    llm_config: LLMConfig | None,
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
        "model": llm_config.model if llm_config is not None else None,
        "run_id": cfg.run_id,
        "commit": record.commit,
        "status": "running",
        "attempts": [],
        "generation": {},
        "validation": None,
        "image": None,
        "llm": {},
        "llm_required": False,
        "llm_skipped": [],
        "errors": [],
    }
    extra = record.extra if isinstance(record.extra, dict) else {}
    probe_cmd = extra.get("functional_probe")
    probe_source = extra.get("functional_probe_source")
    if probe_source is None and probe_cmd:
        probe_source = "user"
    result["functional_probe"] = probe_cmd
    result["functional_probe_source"] = probe_source
    result["functional_probe_rule"] = extra.get("functional_probe_rule")
    result["functional_probe_evidence"] = extra.get("functional_probe_evidence")
    result["functional_probe_reason"] = extra.get("functional_probe_reason")
    started_at = time.time()

    llm_holder: dict[str, LLMClient] = {}

    def get_llm() -> LLMClient:
        """Create the LLM client lazily so user-mode validation can need zero calls."""
        if "client" not in llm_holder:
            if llm_config is None:
                raise RuntimeError(NO_LLM_KEY_REPAIR_MESSAGE)
            llm_holder["client"] = LLMClient(llm_config, log_path=llm_log)
        return llm_holder["client"]

    def llm_summary() -> dict[str, Any]:
        client = llm_holder.get("client")
        if client is not None:
            return client.summary()
        return {
            "model": llm_config.model if llm_config is not None else None,
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }

    try:
        if not (repo_dir / ".git").exists():
            if not record.extra.get("skip_clone", False):
                clone_at(record.repo_url, repo_dir, commit=record.commit)
        elif record.commit:
            clone_at(record.repo_url, repo_dir, commit=record.commit)

        mode = str(record.extra.get("mode") or cfg.mode or "from_scratch")
        if mode not in {"use_existing", "from_scratch", "ignore_existing"}:
            mode = "from_scratch"
        existing_info = _normalize_existing_info(record.extra.get("existing_dockerfile"))
        if mode == "use_existing":
            # Default user mode: keep original Dockerfile(s) in place and use the
            # selected existing Dockerfile (root Dockerfile preferred, else first
            # sorted match) as attempt 1.  Nothing is archived or hidden.
            if existing_info is None or not existing_info.get("present"):
                existing_info = inspect_existing_dockerfile(repo_dir, used=True)
            existing_info["used"] = bool(existing_info.get("present"))
            existing_info["archived"] = False
            existing_info["left_in_place"] = bool(existing_info.get("present"))
            original = str(existing_info.get("content") or "")
            if not original and existing_info.get("path"):
                candidate = repo_dir / str(existing_info["path"])
                if candidate.is_file():
                    original = candidate.read_text(encoding="utf-8", errors="replace")
                    existing_info["content"] = original
            if not original:
                # No existing Dockerfile after all: behave like from-scratch mode.
                mode = "from_scratch"
                existing_info = _empty_existing_info()
        if mode != "use_existing":
            # From-scratch / ignore-existing (evaluation) mode: archive any
            # Dockerfiles still in the working tree before any LLM call.  The
            # runner never writes generated Dockerfiles into the repo, so this is
            # normally a no-op after the CLI archive step.
            if find_dockerfiles(repo_dir):
                archive_dockerfiles(repo_dir, ref_dir)
            original = original_dockerfile_text(ref_dir)
            if existing_info is None or not existing_info.get("present"):
                existing_info = existing_info_from_archive(ref_dir)
            else:
                existing_info["used"] = False
                existing_info["archived"] = bool(existing_info.get("present"))
                existing_info["left_in_place"] = False
        result["mode"] = mode
        result["existing_dockerfile"] = existing_info
        result["original_dockerfile_present"] = bool(original)
        if not original and record.extra.get("require_original", True):
            if mode == "use_existing":  # pragma: no cover - defensive
                mode = "from_scratch"
                result["mode"] = mode
            else:
                raise RuntimeError("no archived original Dockerfile found for repository")

        if mode == "use_existing":
            # Attempt 1 is the existing Dockerfile itself.  No perception or
            # generation LLM call happens unless a repair/optimize round needs it.
            dockerfile = original
            source = "existing"
            result["generation"]["mode"] = "use_existing"
            result["generation"]["profile"] = {
                "language": record.language,
                "notes": "existing Dockerfile used as starting candidate; no LLM perception",
            }
            result["generation"]["selected_files"] = []
            result["generation"]["knowledge"] = {}
        else:
            result["llm_required"] = True
            llm = get_llm()
            profile, contents, selected = perceive_repo(
                repo_dir, record, llm, cfg.llm_perception
            )
            result["generation"]["mode"] = mode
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
            source = "generated"

        image_tag_prefix = f"dw-{cfg.run_id}-{record.id}".replace("__", "-").lower()[:120]
        selected_attempt_index: int | None = None
        optimize_requested = bool(cfg.optimize or extra.get("optimize"))
        with CleanBuild(name=f"{cfg.run_id}-{record.id}".replace("__", "-")[:80]) as builder:
            for round_no in range(1, cfg.max_rounds + 1):
                image_tag = f"{image_tag_prefix}-r{round_no}"
                attempt, validation = _perform_attempt(
                    builder=builder,
                    run_dir=run_dir,
                    round_no=round_no,
                    dockerfile=dockerfile,
                    source=source,
                    original=original,
                    repo_dir=repo_dir,
                    image_tag=image_tag,
                    cfg=cfg,
                    record=record,
                )

                if validation is not None:
                    smoke = validation["smoke"]
                    static = validation["static"]
                    if (
                        cfg.repair_on_validation
                        and not validation["verification_passed"]
                        and round_no < cfg.max_rounds
                    ):
                        result["llm_required"] = True
                        attempt["repair_knowledge"] = {}
                        if llm_config is None:
                            result["errors"].append(
                                "validation repair unavailable: " + NO_LLM_KEY_REPAIR_MESSAGE
                            )
                            _add_llm_skipped(result, NO_LLM_KEY_REPAIR_MESSAGE)
                            attempt["repair_error"] = NO_LLM_KEY_REPAIR_MESSAGE
                            result["attempts"].append(attempt)
                            if not cfg.keep_images:
                                remove_image(image_tag)
                            break
                        functional_info = validation.get("functional") or {}
                        feedback = (
                            f"smoke passed={smoke['passed']}; "
                            f"functional passed={functional_info.get('passed')}; "
                            f"static match={static['match']} (diagnostic only); "
                            f"static checks={json.dumps(static['checks'])}"
                        )
                        failure_log = smoke.get("logs_tail") or ""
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
                                get_llm(),
                                build_repair_prompt(
                                    dockerfile,
                                    failure_log or "validation failed",
                                    repair_knowledge,
                                    validation_feedback=feedback,
                                ),
                                tag=f"repair-validation-{round_no}",
                            )
                            source = "repair"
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
                result["attempts"].append(attempt)
                if round_no < cfg.max_rounds:
                    result["llm_required"] = True
                    repair_knowledge = (
                        kg.query_repair_path(str(attempt["build"].get("error") or ""))
                        if cfg.use_kg_repair and kg
                        else {}
                    )
                    attempt["repair_knowledge"] = repair_knowledge
                    if llm_config is None:
                        result["errors"].append(
                            "repair unavailable: " + NO_LLM_KEY_REPAIR_MESSAGE
                        )
                        _add_llm_skipped(result, NO_LLM_KEY_REPAIR_MESSAGE)
                        attempt["repair_error"] = NO_LLM_KEY_REPAIR_MESSAGE
                        if not cfg.keep_images:
                            remove_image(image_tag)
                        break
                    try:
                        dockerfile = _dockerfile_from_llm(
                            get_llm(),
                            build_repair_prompt(
                                dockerfile,
                                str(attempt["build"].get("error") or ""),
                                repair_knowledge,
                            ),
                            tag=f"repair-{round_no}",
                        )
                        source = "repair"
                    except Exception as exc:  # noqa: BLE001
                        result["errors"].append(f"repair {round_no} failed: {exc}")
                        attempt["repair_error"] = str(exc)
                        if not cfg.keep_images:
                            remove_image(image_tag)
                        break
                else:
                    if cfg.max_rounds > 1:
                        result["errors"].append("max rounds exceeded")
                if not cfg.keep_images:
                    remove_image(image_tag)

            # Optional optimization pass: only when the original existing
            # Dockerfile passed validation on attempt 1 (no repair rounds).
            optimization_info: dict[str, Any] | None = None
            original_attempt = result["attempts"][0] if result["attempts"] else None
            original_status = (
                attempt_status(original_attempt) if original_attempt is not None else None
            )
            main_passed = bool(
                mode == "use_existing"
                and len(result["attempts"]) == 1
                and original_attempt is not None
                and original_attempt.get("source") == "existing"
                and original_status in {"functional_verified", "runtime_verified"}
            )
            if optimize_requested:
                original_metrics = (
                    dockerfile_quality_metrics(
                        str(original_attempt.get("dockerfile") or original),
                        attempt=original_attempt,
                    )
                    if original_attempt is not None
                    else None
                )
                optimization_info = {
                    "requested": True,
                    "applicable": False,
                    "skipped": True,
                    "skip_reason": None,
                    "original_attempt": 1 if original_attempt is not None else None,
                    "candidate_attempt": None,
                    "original_status": original_status,
                    "candidate_status": None,
                    "original_metrics": original_metrics,
                    "candidate_metrics": None,
                    "selected": "original",
                    "selected_attempt": 1 if original_attempt is not None else None,
                    "decision": {
                        "recommended": False,
                        "reasons": [],
                        "improvements": [],
                        "regressions": [],
                    },
                    "quality_metrics_method": dict(QUALITY_METHOD),
                }
                if mode != "use_existing":
                    skip = (
                        "optimization skipped: no existing Dockerfile to optimize "
                        f"in {mode} mode"
                    )
                    optimization_info["skip_reason"] = skip
                    optimization_info["selected"] = "not_applicable"
                    optimization_info["decision"]["reasons"] = [skip]
                elif not main_passed:
                    skip = (
                        "optimization skipped: original Dockerfile did not pass "
                        "validation on attempt 1"
                    )
                    optimization_info["skip_reason"] = skip
                    optimization_info["selected"] = "not_applicable"
                    optimization_info["decision"]["reasons"] = [skip]
                elif llm_config is None:
                    result["llm_required"] = True
                    skip = "optimization skipped: no LLM API key configured"
                    optimization_info["skip_reason"] = skip
                    optimization_info["decision"]["reasons"] = [skip]
                    _add_llm_skipped(result, skip)
                    print(
                        "[dweaver] optimization skipped: no LLM API key configured",
                        flush=True,
                    )
                else:
                    result["llm_required"] = True
                    optimization_info["applicable"] = True
                    optimization_info["skipped"] = False
                    try:
                        selected_files = select_files_deterministic(repo_dir)
                        contents = read_files(repo_dir, selected_files)
                        profile = {
                            "language": record.language,
                            "notes": (
                                "optimization context uses deterministic file selection; "
                                "no extra LLM perception call"
                            ),
                        }
                        optimize_knowledge: dict[str, Any] = {}
                        if cfg.use_kg_generation and kg is not None:
                            optimize_knowledge = kg.query_generation_path(
                                str(record.language)
                            )
                        validation_context = {
                            "status": original_status,
                            "functional_probe": probe_cmd,
                            "smoke_passed": (
                                ((original_attempt or {}).get("validation") or {}).get("smoke")
                                or {}
                            ).get("passed"),
                            "functional_passed": (
                                ((original_attempt or {}).get("validation") or {}).get(
                                    "functional"
                                )
                                or {}
                            ).get("passed")
                            if (
                                ((original_attempt or {}).get("validation") or {}).get(
                                    "functional"
                                )
                                is not None
                            )
                            else None,
                            "original_dockerfile_path": (
                                result.get("existing_dockerfile") or {}
                            ).get("path"),
                        }
                        prompt = build_optimize_prompt(
                            str((original_attempt or {}).get("dockerfile") or original),
                            profile=profile,
                            contents=contents,
                            knowledge=optimize_knowledge,
                            validation_context=validation_context,
                            quality_metrics=original_metrics,
                        )
                        candidate_dockerfile = _dockerfile_from_llm(
                            get_llm(), prompt, tag="optimize"
                        )
                        candidate_round = len(result["attempts"]) + 1
                        candidate_tag = f"{image_tag_prefix}-r{candidate_round}"
                        candidate_attempt, _candidate_val = _perform_attempt(
                            builder=builder,
                            run_dir=run_dir,
                            round_no=candidate_round,
                            dockerfile=candidate_dockerfile,
                            source="optimize",
                            original=original,
                            repo_dir=repo_dir,
                            image_tag=candidate_tag,
                            cfg=cfg,
                            record=record,
                        )
                        result["attempts"].append(candidate_attempt)
                        if not cfg.keep_images:
                            remove_image(candidate_tag)
                        candidate_status = attempt_status(candidate_attempt)
                        candidate_metrics = dockerfile_quality_metrics(
                            candidate_dockerfile, attempt=candidate_attempt
                        )
                        decision = decide_optimization(
                            original_metrics or {},
                            candidate_metrics,
                            original_status=str(original_status or "failed"),
                            candidate_status=candidate_status,
                        )
                        optimization_info["candidate_attempt"] = candidate_round
                        optimization_info["candidate_status"] = candidate_status
                        optimization_info["candidate_metrics"] = candidate_metrics
                        optimization_info["decision"] = decision
                        optimization_info["candidate_failed"] = candidate_status not in {
                            "functional_verified",
                            "runtime_verified",
                        }
                        if decision["recommended"]:
                            optimization_info["selected"] = "improved"
                            optimization_info["selected_attempt"] = candidate_round
                        else:
                            optimization_info["selected"] = "original"
                            optimization_info["selected_attempt"] = 1
                        print(
                            f"[dweaver] optimization candidate attempt {candidate_round}: "
                            f"status={candidate_status} "
                            f"recommended={decision['recommended']}",
                            flush=True,
                        )
                    except Exception as exc:  # noqa: BLE001
                        optimization_info["error"] = str(exc)
                        optimization_info["selected"] = "original"
                        optimization_info["selected_attempt"] = 1
                        optimization_info["decision"] = {
                            "recommended": False,
                            "reasons": [f"optimization candidate failed: {exc}"],
                            "improvements": [],
                            "regressions": [],
                        }
                        result["errors"].append(f"optimization failed: {exc}")
                result["optimization"] = optimization_info
                if optimization_info.get("applicable"):
                    if (
                        optimization_info.get("selected") == "improved"
                        and optimization_info.get("candidate_attempt") is not None
                    ):
                        selected_attempt_index = (
                            int(optimization_info["candidate_attempt"]) - 1
                        )
                    else:
                        original_idx = optimization_info.get("original_attempt")
                        selected_attempt_index = (
                            int(original_idx) - 1 if original_idx is not None else None
                        )
                elif optimization_info.get("selected") == "not_applicable":
                    # The normal validate/repair pipeline's final attempt is the result.
                    selected_attempt_index = None

            if selected_attempt_index is None:
                selected_attempt_index = (
                    len(result["attempts"]) - 1 if result["attempts"] else None
                )
            if (
                optimization_info is not None
                and optimization_info.get("selected") == "not_applicable"
                and selected_attempt_index is not None
            ):
                optimization_info["selected_attempt"] = selected_attempt_index + 1
            selected_attempt = (
                result["attempts"][selected_attempt_index]
                if selected_attempt_index is not None
                and 0 <= selected_attempt_index < len(result["attempts"])
                else {}
            )
            val = selected_attempt.get("validation") or {}
            result["validation"] = selected_attempt.get("validation")
            result["image"] = selected_attempt.get("image")
            build_ok = bool((selected_attempt.get("build") or {}).get("success"))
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
            result["verification_success"] = bool(
                build_ok and val.get("verification_passed")
            )
            result["debug_rounds"] = len(result["attempts"])
            result["status"] = derive_status(result)
        result["llm"] = llm_summary()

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
