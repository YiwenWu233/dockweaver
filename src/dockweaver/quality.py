"""Transparent, deterministic Dockerfile quality metrics for ``--optimize``.

The metrics are intentionally simple and easy to audit.  They are parsed from
the candidate Dockerfile text (``FROM``/``USER`` instructions) plus whatever
the build/validation attempt already recorded for Hadolint violations and the
inspected image size.  No LLM is involved in computing or comparing them.

Decision rule for recommending an optimized candidate
------------------------------------------------------
An optimized candidate is recommended only when BOTH hold:

1. **Validation is not weaker.**  The candidate's validation tier is at least
   as strong as the original's using the order
   ``functional_verified > runtime_verified > build_only > failed/error``.
2. **At least one quality metric improves and none regresses.**  Compared
   metrics are base-image pinning (digest / explicit non-``latest`` tag), no
   ``latest``/unpinned base, non-root final ``USER``, multi-stage usage,
   Hadolint violation count (lower is better, only when Hadolint ran on both),
   and image size in MB (smaller is better, only when available on both).
   ``stages`` is recorded for context but an increased stage count alone is
   never treated as an improvement or regression.

If any compared metric regresses, or no metric improves, the original is kept.
"""
from __future__ import annotations

import shlex
from typing import Any

from .validate import dockerfile_instructions

STATUS_RANK: dict[str, int] = {
    "functional_verified": 3,
    "runtime_verified": 2,
    "build_only": 1,
    "failed": 0,
    "error": 0,
}

METRIC_DIRECTIONS: dict[str, str] = {
    "base_image_pinned": "true_better",
    "uses_latest_base": "false_better",
    "non_root_user": "true_better",
    "multi_stage": "true_better",
    "hadolint_issues": "lower_better",
    "image_size_mb": "lower_better",
}

QUALITY_METHOD: dict[str, str] = {
    "parser": "dockweaver.quality.dockerfile_instructions (logical lines, comments dropped)",
    "base_image_pinned": (
        "every external FROM image (stage aliases excluded) has an explicit "
        "tag other than 'latest' or an @digest; 'scratch' counts as pinned"
    ),
    "uses_latest_base": "true when any external FROM image has no tag or tag 'latest'",
    "non_root_user": (
        "last USER instruction is present and its user (before ':') is not "
        "'root' and not uid '0'"
    ),
    "stages": "number of FROM instructions",
    "multi_stage": "stages > 1",
    "hadolint_issues": "Hadolint 'total' from the attempt when Hadolint ran (else null)",
    "image_size_mb": "docker image inspect Size in MB from the attempt when the build succeeded (else null)",
    "decision_rule": (
        "recommend improved only if candidate validation rank >= original validation rank "
        "AND at least one compared metric improves AND no compared metric regresses; "
        "stages is informational"
    ),
}


def parse_from_images(dockerfile_text: str) -> list[str]:
    """Return external base image references from FROM instructions.

    Stage aliases declared with ``AS name`` are tracked and later FROM lines
    that refer to a previous stage are skipped.  Build-arg flags such as
    ``--platform=...`` are ignored.
    """
    images: list[str] = []
    stages: set[str] = set()
    for instr, arg in dockerfile_instructions(dockerfile_text or ""):
        if instr != "FROM":
            continue
        tokens: list[str] = []
        try:
            tokens = shlex.split(arg)
        except ValueError:
            tokens = arg.split()
        tokens = [t for t in tokens if not t.startswith("--")]
        alias: str | None = None
        if len(tokens) >= 3 and tokens[-2].lower() == "as":
            alias = tokens[-1]
            tokens = tokens[:-2]
        elif len(tokens) == 2 and tokens[0].lower() == "as":
            # Malformed FROM (no image); ignore.
            tokens = []
        if tokens:
            ref = tokens[0]
            if ref.lower() not in stages:
                images.append(ref)
        if alias:
            stages.add(alias.lower())
    return images


def _is_pinned(ref: str) -> bool:
    ref = ref.strip()
    if not ref:
        return False
    if ref.lower() == "scratch":
        return True
    if "@" in ref:
        return True
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        tag = last.rsplit(":", 1)[1]
        return bool(tag) and tag.lower() != "latest"
    return False


def _uses_latest(ref: str) -> bool:
    if ref.strip().lower() == "scratch":
        return False
    if "@" in ref:
        return False
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        tag = last.rsplit(":", 1)[1]
        return (not tag) or tag.lower() == "latest"
    return True


def final_user(dockerfile_text: str) -> str | None:
    user: str | None = None
    for instr, arg in dockerfile_instructions(dockerfile_text or ""):
        if instr == "USER":
            value = arg.strip()
            if value:
                user = value
    return user


def _non_root(user: str | None) -> bool:
    if not user:
        return False
    principal = user.strip().split(":", 1)[0].strip().lower()
    return principal not in {"", "root", "0"}


def dockerfile_quality_metrics(
    dockerfile_text: str,
    *,
    attempt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute transparent quality metrics for one Dockerfile candidate."""
    text = dockerfile_text or ""
    images = parse_from_images(text)
    pinned_flags = [_is_pinned(ref) for ref in images]
    unpinned = [ref for ref, ok in zip(images, pinned_flags) if not ok]
    latest = [ref for ref in images if _uses_latest(ref)]
    stages = sum(1 for instr, _ in dockerfile_instructions(text) if instr == "FROM")
    user = final_user(text)

    hadolint_issues: int | None = None
    image_size_mb: float | None = None
    layers: int | None = None
    if isinstance(attempt, dict):
        hadolint_data = attempt.get("hadolint")
        if isinstance(hadolint_data, dict):
            total = hadolint_data.get("total")
            if isinstance(total, (int, float)) and not isinstance(total, bool):
                hadolint_issues = int(total)
        image = attempt.get("image")
        if isinstance(image, dict):
            size = image.get("size_mb")
            if isinstance(size, (int, float)) and not isinstance(size, bool):
                image_size_mb = float(size)
            layer_count = image.get("layers")
            if isinstance(layer_count, (int, float)) and not isinstance(layer_count, bool):
                layers = int(layer_count)

    return {
        "base_images": images,
        "base_image_pinned": bool(images) and all(pinned_flags),
        "uses_latest_base": bool(latest),
        "unpinned_base_images": unpinned,
        "final_user": user,
        "non_root_user": _non_root(user),
        "stages": stages,
        "multi_stage": stages > 1,
        "hadolint_issues": hadolint_issues,
        "image_size_mb": image_size_mb,
        "layers": layers,
        "method": dict(QUALITY_METHOD),
    }


def _metric_better(metric: str, original: Any, candidate: Any) -> bool:
    direction = METRIC_DIRECTIONS.get(metric)
    if direction == "true_better":
        return original is False and candidate is True
    if direction == "false_better":
        return original is True and candidate is False
    if direction == "lower_better":
        if not isinstance(original, (int, float)) or not isinstance(candidate, (int, float)):
            return False
        return candidate < original
    return False


def _metric_worse(metric: str, original: Any, candidate: Any) -> bool:
    direction = METRIC_DIRECTIONS.get(metric)
    if direction == "true_better":
        return original is True and candidate is False
    if direction == "false_better":
        return original is False and candidate is True
    if direction == "lower_better":
        if not isinstance(original, (int, float)) or not isinstance(candidate, (int, float)):
            return False
        return candidate > original
    return False


def decide_optimization(
    original_metrics: dict[str, Any],
    candidate_metrics: dict[str, Any] | None,
    *,
    original_status: str,
    candidate_status: str | None,
) -> dict[str, Any]:
    """Apply the documented recommendation rule and return the decision."""
    reasons: list[str] = []
    improvements: list[str] = []
    regressions: list[str] = []
    compared: list[str] = []
    skipped_metrics: list[str] = []

    original_rank = STATUS_RANK.get(original_status, 0)
    candidate_rank = STATUS_RANK.get(candidate_status or "failed", 0)
    validation_ok = candidate_status is not None and candidate_rank >= original_rank
    if candidate_status is None:
        reasons.append("no optimization candidate was validated")
    elif not validation_ok:
        reasons.append(
            f"candidate validation tier {candidate_status} is weaker than original "
            f"{original_status}"
        )

    if candidate_metrics is None:
        if not reasons:
            reasons.append("no candidate quality metrics available")
    else:
        for metric in (
            "base_image_pinned",
            "uses_latest_base",
            "non_root_user",
            "multi_stage",
            "hadolint_issues",
            "image_size_mb",
        ):
            orig_val = original_metrics.get(metric)
            cand_val = candidate_metrics.get(metric)
            if _metric_missing(metric, orig_val, cand_val):
                skipped_metrics.append(metric)
                continue
            compared.append(metric)
            if _metric_better(metric, orig_val, cand_val):
                improvements.append(metric)
            elif _metric_worse(metric, orig_val, cand_val):
                regressions.append(metric)

    if not improvements and not regressions:
        reasons.append("candidate did not improve any compared quality metric")
    if regressions:
        reasons.append("quality metric(s) regressed: " + ", ".join(regressions))
    if improvements and not regressions:
        reasons.append("improved: " + ", ".join(improvements))
    if validation_ok:
        reasons.insert(
            0,
            f"validation tier preserved ({original_status} -> {candidate_status})",
        )

    recommended = bool(validation_ok and improvements and not regressions)
    return {
        "recommended": recommended,
        "reasons": reasons,
        "improvements": improvements,
        "regressions": regressions,
        "compared_metrics": compared,
        "skipped_metrics": skipped_metrics,
        "validation_ok": validation_ok,
        "original_status": original_status,
        "candidate_status": candidate_status,
        "rule": (
            "recommend improved only if candidate validation is at least as strong as "
            "the original AND at least one quality metric improves AND no compared "
            "quality metric regresses"
        ),
    }


def _metric_missing(metric: str, original: Any, candidate: Any) -> bool:
    """Whether a metric cannot be compared because a value is unavailable."""
    del metric
    return original is None or candidate is None
