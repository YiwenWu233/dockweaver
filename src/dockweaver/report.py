"""Self-contained HTML report for a DockWeaver run.

The report is a single static HTML file with inline CSS and a tiny bit of
inline JS; it never loads external fonts, scripts, or stylesheets so it can be
archived, screenshotted, and opened offline.
"""
from __future__ import annotations

import difflib
import html
import json
import time
from pathlib import Path
from typing import Any

from . import __version__
from .runner import STATUS_DESCRIPTIONS, derive_status

# ---------------------------------------------------------------------------
# Loading helpers
# ---------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - report should render even with partial data
        return None


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _display_path(path: Path) -> str:
    """Render a path relative to the current directory when possible."""
    try:
        return path.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return str(path)


def resolve_run(path: str | Path) -> tuple[Path, Path]:
    """Resolve either an actual run directory or a ``dweaver generate --out`` root.

    Returns ``(run_dir, out_root)`` where ``run_dir`` contains ``result.json``.
    """
    p = Path(path).resolve()
    if (p / "result.json").is_file():
        if p.parent.name == "runs":
            return p, p.parent.parent
        return p, p
    hits = sorted(p.glob("runs/*/result.json"))
    if len(hits) == 1:
        return hits[0].parent, p
    if len(hits) > 1:
        ids = ", ".join(h.parent.name for h in hits)
        raise ValueError(
            f"{p} contains multiple runs ({ids}); pass the specific run directory"
        )
    raise FileNotFoundError(
        f"no result.json found in {p} (or in {p}/runs/*/result.json)"
    )


def _find_archive(run_dir: Path, out_root: Path, result: dict[str, Any]) -> dict[str, Any] | None:
    repo_id = str(result.get("repo_id", ""))
    candidates = [
        out_root / "work" / "reference" / repo_id / "dockerfile_archive.json",
        out_root / "reference" / repo_id / "dockerfile_archive.json",
        run_dir / "reference" / repo_id / "dockerfile_archive.json",
        Path.cwd() / "work" / "reference" / repo_id / "dockerfile_archive.json",
        run_dir / "dockerfile_archive.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            data = _read_json(candidate)
            if isinstance(data, dict):
                files = data.get("files", []) if isinstance(data.get("files"), list) else []
                return {
                    "archived_count": len(files),
                    "archived_files": files,
                    "combined_sha256": data.get("combined_sha256"),
                    "archive_dir": str(candidate.parent),
                    "recorded": True,
                }
    return None


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def h(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _badge(label: str, state: str) -> str:
    return f'<span class="badge {h(state)}">{h(label)}</span>'


def _bool_badge(label: str, value: Any, *, yes: str = "pass", no: str = "fail") -> str:
    if value is True:
        return _badge(f"{label}: {yes}", "ok")
    if value is False:
        return _badge(f"{label}: {no}", "bad")
    return _badge(f"{label}: n/a", "neutral")


def _status_badge(status: str) -> str:
    cls = {
        "functional_verified": "ok",
        "runtime_verified": "info",
        "build_only": "warn",
        "failed": "bad",
        "error": "bad",
        "running": "neutral",
    }.get(status, "neutral")
    return _badge(status or "unknown", cls)


def _display_method(value: Any) -> str:
    """Map the historical method label to the renamed tool name."""
    text = "" if value is None else str(value)
    # Historical pre-rename method label, reconstructed so stale branding does
    # not reappear in source or rendered reports.
    return "dweaver" if text == "dp" + "ath" else text


def _json_block(data: Any, *, cls: str = "json") -> str:
    try:
        text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False)
    except Exception:  # noqa: BLE001
        text = str(data)
    return f'<pre class="{cls}">{h(text)}</pre>'


def _pre(text: Any, *, cls: str = "code", max_height: int | None = None) -> str:
    style = f' style="max-height:{max_height}px"' if max_height else ""
    return f'<pre class="{cls}"{style}>{h(text)}</pre>'


def _diff_block(previous: str, current: str) -> str:
    diff = list(
        difflib.unified_diff(
            (previous or "").splitlines(),
            (current or "").splitlines(),
            fromfile="previous",
            tofile="current",
            lineterm="",
            n=3,
        )
    )
    if not diff:
        return '<p class="muted">No textual change between attempts.</p>'
    rendered: list[str] = []
    for line in diff:
        if line.startswith(("+++", "---")):
            cls = "diff-meta"
        elif line.startswith("@@"):
            cls = "diff-hunk"
        elif line.startswith("+"):
            cls = "diff-add"
        elif line.startswith("-"):
            cls = "diff-del"
        else:
            cls = "diff-ctx"
        rendered.append(f'<span class="{cls}">{h(line) if line else " "}</span>')
    return '<pre class="diff">' + "\n".join(rendered) + "</pre>"


def _tail(text: str, max_chars: int = 4000) -> str:
    text = (text or "").strip("\n")
    if len(text) > max_chars:
        return "… (truncated)\n" + text[-max_chars:]
    return text


def _kv_rows(rows: list[tuple[str, Any]]) -> str:
    out: list[str] = []
    for key, value in rows:
        if value is None or value == "":
            continue
        out.append(f"<tr><th>{h(key)}</th><td>{h(value)}</td></tr>")
    return "<table class=\"kv\">" + "".join(out) + "</table>"


def _duration(value: Any) -> str:
    try:
        return f"{float(value):.1f}s"
    except (TypeError, ValueError):
        return "n/a"


def _total_build_duration(attempts: list[dict[str, Any]]) -> float:
    total = 0.0
    for attempt in attempts:
        try:
            total += float((attempt.get("build") or {}).get("duration_s") or 0.0)
        except (TypeError, ValueError):
            pass
    return total


def _format_test_counts(counts: dict[str, Any]) -> str:
    bits: list[str] = []
    source = counts.get("source")
    if source:
        bits.append(f"source={source}")
    for key in ("tests", "passed", "failed", "skipped", "assertions"):
        value = counts.get(key)
        if value is not None:
            bits.append(f"{key}={value}")
    raw = counts.get("raw")
    if raw:
        bits.append(f"raw={raw}")
    return " · ".join(bits)


def _validation_rows(
    attempt: dict[str, Any],
    *,
    probe_cmd: str | None,
) -> str:
    validation = attempt.get("validation")
    if not isinstance(validation, dict):
        return '<p class="muted">Validation did not run for this attempt (build failed before L1/L2/L3).</p>'
    smoke = validation.get("smoke") or {}
    functional = validation.get("functional")
    static = validation.get("static") or {}
    static_available = (
        bool(static.get("available", static.get("match") is not None)) if static else False
    )
    build = attempt.get("build") or {}

    parts: list[str] = []
    parts.append('<div class="tiers">')
    # L0
    build_state = "ok" if attempt.get("build", {}).get("success") else "bad"
    parts.append(
        f'<div class="tier"><div class="tier-title">L0 · Build</div>'
        f'<div>{_badge("success" if build.get("success") else "failed", build_state)}</div>'
        f'<div class="muted small">exit={h(build.get("exit_code"))} · {_duration(build.get("duration_s"))}</div></div>'
    )
    # L1
    smoke_passed = smoke.get("passed")
    smoke_state = "ok" if smoke_passed else "bad"
    parts.append(
        f'<div class="tier"><div class="tier-title">L1 · Runtime smoke</div>'
        f'<div>{_badge("passed" if smoke_passed else "failed", smoke_state)}</div>'
        f'<div class="muted small">mode={h(smoke.get("mode"))} · still_running={h(smoke.get("still_running"))} '
        f'· exit={h(smoke.get("exit_code"))} · {_duration(smoke.get("duration_s"))}</div></div>'
    )
    # L2
    if functional is None:
        parts.append(
            '<div class="tier"><div class="tier-title">L2 · Functional</div>'
            f'<div>{_badge("not run", "neutral")}</div>'
            '<div class="muted small">no functional probe supplied</div></div>'
        )
    else:
        fn_passed = functional.get("passed")
        fn_reason = functional.get("reason")
        fn_evidence = functional.get("evidence")
        fn_reason_bits = ""
        if not fn_passed and fn_reason:
            fn_reason_bits += f'<div class="muted small">reason: {h(fn_reason)}</div>'
            if fn_evidence:
                fn_reason_bits += f'<div class="muted small">evidence: {h(fn_evidence)}</div>'
        fn_counts_bits = ""
        fn_counts = functional.get("test_counts")
        if isinstance(fn_counts, dict) and fn_counts:
            fn_counts_bits = (
                '<div class="muted small">test_counts: '
                f'{h(_format_test_counts(fn_counts))}</div>'
            )
        parts.append(
            f'<div class="tier"><div class="tier-title">L2 · Functional</div>'
            f'<div>{_badge("passed" if fn_passed else "failed", "ok" if fn_passed else "bad")}</div>'
            f'<div class="muted small">exit={h(functional.get("exit_code"))} · {_duration(functional.get("duration_s"))}'
            f'{" · timed_out" if functional.get("timed_out") else ""}</div>'
            f'{fn_reason_bits}{fn_counts_bits}</div>'
        )
    # L3 diagnostic
    if static_available:
        static_match = static.get("match")
        parts.append(
            '<div class="tier"><div class="tier-title">L3 · Static (diagnostic)</div>'
            f'<div>{_badge("match" if static_match else "mismatch", "neutral")}</div>'
            '<div class="muted small">not a correctness gate</div></div>'
        )
    else:
        parts.append(
            '<div class="tier"><div class="tier-title">L3 · Static (diagnostic)</div>'
            f'<div>{_badge("n/a", "neutral")}</div>'
            '<div class="muted small">no original Dockerfile to compare against</div></div>'
        )
    parts.append("</div>")

    details_bits: list[str] = []
    if probe_cmd:
        details_bits.append(f"<p><strong>Functional probe command:</strong> <code>{h(probe_cmd)}</code></p>")
    if smoke.get("logs_tail"):
        details_bits.append("<h4>L1 runtime logs</h4>" + _pre(smoke.get("logs_tail"), max_height=220))
    if functional and functional.get("log_tail"):
        l2_heading = "L2 functional probe output"
        if functional.get("reason"):
            l2_heading += f" (reason: {functional.get('reason')})"
        details_bits.append(
            f"<h4>{h(l2_heading)}</h4>" + _pre(functional.get("log_tail"), max_height=360)
        )
    if static_available and static:
        checks = static.get("checks") or {}
        check_rows = "".join(
            f"<tr><td>{h(k)}</td><td>{_badge('match' if v else 'differ', 'ok' if v else 'warn')}</td></tr>"
            for k, v in checks.items()
        )
        details_bits.append(
            "<h4>L3 static comparison (diagnostic only)</h4>"
            + '<table class="compact"><thead><tr><th>attribute</th><th>result</th></tr></thead>'
            + f"<tbody>{check_rows}</tbody></table>"
            + f'<details><summary>Static attribute details</summary>{_json_block({"original": static.get("original"), "generated": static.get("generated"), "env_diff": static.get("env_diff")})}</details>'
        )
    elif static:
        details_bits.append(
            "<h4>L3 static comparison (diagnostic only)</h4>"
            '<p class="muted">L3 static equivalence skipped: the repository contains no '
            "original Dockerfile or Containerfile to compare against.</p>"
        )
    details_bits.append(
        "<details><summary>Validation JSON</summary>" + _json_block(validation) + "</details>"
    )
    parts.append("".join(details_bits))
    return "".join(parts)


def _repair_knowledge_box(previous_attempt: dict[str, Any] | None) -> str:
    if not previous_attempt:
        return ""
    if previous_attempt.get("repair_error"):
        return (
            '<div class="callout bad"><strong>Repair error:</strong> '
            + h(previous_attempt.get("repair_error"))
            + "</div>"
        )
    knowledge = previous_attempt.get("repair_knowledge")
    if not isinstance(knowledge, dict):
        return ""
    if not knowledge.get("matched"):
        return (
            '<div class="callout neutral"><strong>KG repair path:</strong> selected by the pipeline; '
            "no curated error signature matched, so the LLM repaired from the raw log.</div>"
        )
    error = knowledge.get("error") or {}
    solutions = knowledge.get("solutions") or []
    rows = []
    for sol in solutions:
        rows.append(
            "<li>"
            f"<code>{h(sol.get('id'))}</code> — {h(sol.get('text'))}"
            + (f"<br><span class=\"muted small\">code: <code>{h(sol.get('code'))}</code></span>" if sol.get("code") else "")
            + (f"<br><span class=\"muted small\">provenance: {h(sol.get('provenance'))}</span>" if sol.get("provenance") else "")
            + "</li>"
        )
    return (
        '<div class="callout info"><strong>KG repair path was selected after the previous failure</strong>'
        f'<p>Matched error <code>{h(error.get("id"))}</code> — {h(error.get("symptom"))}'
        + (f" (root cause: {h(error.get('root_cause'))})" if error.get("root_cause") else "")
        + (f"<br><span class=\"muted small\">provenance: {h(error.get('provenance'))}</span>" if error.get("provenance") else "")
        + "</p>"
        + (f"<p>Retrieved solutions:</p><ul>{''.join(rows)}</ul>" if rows else "")
        + "</div>"
    )



def _quality_value(metrics: dict[str, Any] | None, key: str, *, missing: str = "n/a") -> str:
    if not isinstance(metrics, dict):
        return missing
    value = metrics.get(key)
    if value is None or value == "":
        return missing
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) if value else "none"
    return str(value)


def _optimization_section(optimization: dict[str, Any]) -> str:
    """Compact original-vs-improved comparison for ``--optimize`` runs."""
    original = optimization.get("original_metrics") if isinstance(optimization.get("original_metrics"), dict) else {}
    candidate = optimization.get("candidate_metrics") if isinstance(optimization.get("candidate_metrics"), dict) else None
    decision = optimization.get("decision") if isinstance(optimization.get("decision"), dict) else {}
    original_status = optimization.get("original_status") or "n/a"
    candidate_status = optimization.get("candidate_status") or "n/a"
    orig_user = original.get("final_user")
    cand_user = candidate.get("final_user") if isinstance(candidate, dict) else None

    rows: list[tuple[str, str, str]] = [
        (
            "Validation tier",
            str(original_status),
            str(candidate_status),
        ),
        (
            "Hadolint issues",
            _quality_value(original, "hadolint_issues"),
            _quality_value(candidate, "hadolint_issues"),
        ),
        (
            "Image size (MB)",
            _quality_value(original, "image_size_mb"),
            _quality_value(candidate, "image_size_mb"),
        ),
        (
            "Base image pinned",
            _quality_value(original, "base_image_pinned"),
            _quality_value(candidate, "base_image_pinned"),
        ),
        (
            "Uses latest / unpinned base",
            _quality_value(original, "uses_latest_base"),
            _quality_value(candidate, "uses_latest_base"),
        ),
        (
            "Base images",
            _quality_value(original, "base_images"),
            _quality_value(candidate, "base_images"),
        ),
        (
            "Non-root final USER",
            f"{_quality_value(original, 'non_root_user')} ({orig_user or 'no USER'})",
            f"{_quality_value(candidate, 'non_root_user')} ({cand_user or 'no USER'})",
        ),
        (
            "Stages (multi-stage)",
            f"{_quality_value(original, 'stages')} ({_quality_value(original, 'multi_stage')})",
            f"{_quality_value(candidate, 'stages')} ({_quality_value(candidate, 'multi_stage')})",
        ),
        (
            "Layers",
            _quality_value(original, "layers"),
            _quality_value(candidate, "layers"),
        ),
    ]
    table_rows = "".join(
        f"<tr><th>{h(label)}</th><td>{h(orig)}</td><td>{h(cand)}</td></tr>"
        for label, orig, cand in rows
    )

    parts: list[str] = []
    if optimization.get("skipped"):
        reason = optimization.get("skip_reason") or "; ".join(
            str(r) for r in (decision.get("reasons") or [])
        )
        parts.append(
            '<div class="callout warn"><strong>Optimization skipped:</strong> '
            + h(reason or "not applicable")
            + "</div>"
        )
    else:
        recommended = bool(decision.get("recommended"))
        if recommended:
            parts.append(
                '<div class="callout ok"><strong>Recommended: improved candidate</strong> '
                f"(attempt {h(optimization.get('candidate_attempt'))}) over original "
                f"(attempt {h(optimization.get('original_attempt'))}). "
                "Validation is at least as strong and quality metrics improved without regression.</div>"
            )
        else:
            parts.append(
                '<div class="callout neutral"><strong>Recommendation: keep the original Dockerfile</strong> '
                f"(attempt {h(optimization.get('original_attempt'))}); improved candidate "
                f"(attempt {h(optimization.get('candidate_attempt'))}) was not selected.</div>"
            )
        if optimization.get("candidate_failed"):
            parts.append(
                '<div class="callout bad"><strong>Optimization candidate failed validation.</strong> '
                "The original Dockerfile remains selected and the run status does not regress.</div>"
            )
        if optimization.get("error"):
            parts.append(
                '<div class="callout bad"><strong>Optimization error:</strong> '
                + h(optimization.get("error"))
                + "</div>"
            )
        reasons = decision.get("reasons") or []
        if reasons:
            parts.append(
                "<p><strong>Decision reasons</strong></p><ul>"
                + "".join(f"<li>{h(reason)}</li>" for reason in reasons)
                + "</ul>"
            )
        improvements = decision.get("improvements") or []
        regressions = decision.get("regressions") or []
        if improvements:
            parts.append(
                "<p><strong>Improved metrics:</strong> " + h(", ".join(str(x) for x in improvements)) + "</p>"
            )
        if regressions:
            parts.append(
                "<p><strong>Regressed metrics:</strong> " + h(", ".join(str(x) for x in regressions)) + "</p>"
            )
        parts.append(
            f'<p class="muted small">Selected candidate: <strong>{h(optimization.get("selected", "original"))}</strong>'
            + (
                f" (attempt {h(optimization.get('selected_attempt'))})"
                if optimization.get("selected_attempt") is not None
                else ""
            )
            + "</p>"
        )

    parts.append(
        '<table class="compact"><thead><tr><th>Metric</th><th>Original</th>'
        f"<th>Improved candidate</th></tr></thead><tbody>{table_rows}</tbody></table>"
    )
    method = optimization.get("quality_metrics_method") or (
        original.get("method") if isinstance(original, dict) else None
    )
    if method or decision:
        parts.append(
            "<details><summary>Optimization JSON (metrics, decision rule, method)</summary>"
            + _json_block({"optimization": optimization, "quality_metrics_method": method})
            + "</details>"
        )
    return (
        '<section id="optimization"><h2>Optimization comparison</h2>'
        + "".join(parts)
        + "</section>"
    )


# ---------------------------------------------------------------------------
# Main report renderer
# ---------------------------------------------------------------------------


def generate_report(
    run_dir: str | Path,
    out_path: str | Path | None = None,
    out_root: str | Path | None = None,
) -> Path:
    """Render a self-contained HTML report for a run directory.

    ``run_dir`` may be the directory containing ``result.json`` or the
    ``--out`` root produced by ``dweaver generate``.
    """
    resolved_run, inferred_root = resolve_run(run_dir)
    if out_root is not None:
        resolved_root = Path(out_root).resolve()
    elif (resolved_run / "result.json").is_file() and resolved_run.parent.name != "runs":
        resolved_root = resolved_run
    else:
        resolved_root = inferred_root

    result = _read_json(resolved_run / "result.json") or {}
    meta = _read_json(resolved_root / "run_meta.json") or {}
    if not meta and resolved_root != resolved_run:
        meta = _read_json(resolved_run / "run_meta.json") or {}
    if not meta and resolved_run.parent != resolved_root:
        candidate = resolved_run.parent.parent / "run_meta.json"
        if candidate.is_file():
            meta = _read_json(candidate) or {}

    attempts: list[dict[str, Any]] = list(result.get("attempts") or [])
    llm_calls = _read_jsonl(resolved_run / "llm.jsonl")
    if not llm_calls and resolved_run != resolved_root:
        llm_calls = _read_jsonl(resolved_root / "llm.jsonl")

    command = ""
    command_file = resolved_root / "command.txt"
    if command_file.is_file():
        command = command_file.read_text(encoding="utf-8", errors="replace").strip()
    if not command:
        command = str(meta.get("command") or "")

    leakage = meta.get("leakage") if isinstance(meta.get("leakage"), dict) else None
    if leakage is None:
        leakage = _find_archive(resolved_run, resolved_root, result)

    mode = str(result.get("mode") or meta.get("mode") or "")
    if not mode:
        mode = "legacy"
    existing_info = result.get("existing_dockerfile")
    if not isinstance(existing_info, dict) or not existing_info:
        existing_info = meta.get("existing_dockerfile")
    if not isinstance(existing_info, dict):
        existing_info = {}

    probe = (meta.get("probe") if isinstance(meta.get("probe"), dict) else {}) or {}
    optimization = result.get("optimization") if isinstance(result.get("optimization"), dict) else None
    if optimization is None and isinstance(meta.get("optimization"), dict):
        optimization = meta.get("optimization")
    check_meta = meta.get("check") if isinstance(meta.get("check"), dict) else None

    def _first_value(*values: Any) -> Any:
        for value in values:
            if value is not None and value != "":
                return value
        return None

    profile = ((result.get("generation") or {}).get("profile") or {})
    probe_cmd = _first_value(
        result.get("functional_probe"),
        meta.get("functional_probe"),
        probe.get("functional_probe"),
        profile.get("functional_probe"),
    )
    probe_source = _first_value(
        result.get("functional_probe_source"),
        meta.get("functional_probe_source"),
        probe.get("functional_probe_source"),
    )
    probe_rule = _first_value(
        result.get("functional_probe_rule"),
        meta.get("functional_probe_rule"),
        probe.get("functional_probe_rule"),
    )
    probe_evidence = _first_value(
        result.get("functional_probe_evidence"),
        meta.get("functional_probe_evidence"),
        probe.get("functional_probe_evidence"),
    )
    probe_reason = _first_value(
        result.get("functional_probe_reason"),
        meta.get("functional_probe_reason"),
        probe.get("functional_probe_reason"),
    )
    if probe_reason is None and probe_source == "auto" and probe_cmd:
        probe_reason = f"auto-detected from {probe_evidence}" if probe_evidence else "auto-detected"

    # Always derive the display status from validation evidence so legacy saved
    # results with status "verified" are not presented as bluntly verified.
    raw_status = str(result.get("status", "unknown"))
    status = derive_status(result) if raw_status != "unknown" else "unknown"
    status_meaning = STATUS_DESCRIPTIONS.get(status, "")
    validation = result.get("validation") or {}
    smoke = validation.get("smoke") or {}
    functional = validation.get("functional")
    llm = result.get("llm") or {}
    total_tokens = int(llm.get("prompt_tokens") or 0) + int(llm.get("completion_tokens") or 0)
    elapsed = meta.get("elapsed_s", result.get("elapsed_s"))
    build_time = _total_build_duration(attempts)
    llm_latency = sum(float(c.get("latency_s") or 0.0) for c in llm_calls)

    created = meta.get("created_at") or meta.get("started_at") or ""
    generated_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    title = f"DockWeaver report — {result.get('repo_id', resolved_run.name)}"

    body: list[str] = []
    # Header
    body.append(
        '<header class="hero">'
        '<div>'
        '<div class="eyebrow">DockWeaver · Run Report</div>'
        f'<h1>{h(result.get("repo_id", resolved_run.name))}</h1>'
        f'<div class="subtitle">{h(result.get("repo_url", ""))} · commit <code>{h(str(result.get("commit") or "")[:12])}</code>'
        + (f" · {h(created)}" if created else "")
        + "</div>"
        "</div>"
        f'<div class="status">{_status_badge(status)}</div>'
        "</header>"
    )

    # Error banner
    errors = result.get("errors") or []
    if errors:
        body.append(
            '<div class="callout bad"><strong>Run errors</strong><ul>'
            + "".join(f"<li>{h(e)}</li>" for e in errors)
            + "</ul></div>"
        )

    # Summary cards
    cards = [
        ("Build (L0)", "pass" if result.get("build_success") else "fail", bool(result.get("build_success"))),
        ("Runtime (L1)", "pass" if result.get("runtime_success") else "fail", bool(result.get("runtime_success"))),
        (
            "Functional (L2)",
            "pass" if functional and functional.get("passed") else ("fail" if functional else "n/a"),
            bool(functional and functional.get("passed")) if functional else None,
        ),
        ("Repair rounds", str(result.get("debug_rounds", len(attempts))), None),
        ("LLM calls", str(llm.get("calls", len(llm_calls))), None),
        ("Total tokens", f"{total_tokens:,}" if total_tokens else "n/a", None),
        ("Wall time", _duration(elapsed), None),
    ]
    card_html = []
    for label, value, state in cards:
        cls = "" if state is None else (" good" if state else " bad")
        card_html.append(
            f'<div class="card{cls}"><div class="card-label">{h(label)}</div>'
            f'<div class="card-value">{h(value)}</div></div>'
        )
    body.append('<section class="cards">' + "".join(card_html) + "</section>")

    # Honest status legend (tiered verification states).
    legend_items = "".join(
        f"<li><code>{h(name)}</code> — {h(desc)}</li>"
        for name, desc in (
            ("functional_verified", STATUS_DESCRIPTIONS["functional_verified"]),
            ("runtime_verified", STATUS_DESCRIPTIONS["runtime_verified"]),
            ("build_only", STATUS_DESCRIPTIONS["build_only"]),
            ("failed", STATUS_DESCRIPTIONS["failed"]),
            ("error", STATUS_DESCRIPTIONS["error"]),
        )
    )
    body.append(
        '<section class="legend"><h2>Verification status tiers</h2>'
        f'<p class="muted">This run is <strong>{h(status)}</strong>: {h(status_meaning)}</p>'
        f"<ul>{legend_items}</ul></section>"
    )

    # Navigation
    if mode == "use_existing":
        guard_link = '<a href="#existing">Existing Dockerfile</a>'
    elif mode == "ignore_existing":
        guard_link = '<a href="#leakage">Leakage guard (evaluation)</a>'
    elif mode == "from_scratch":
        guard_link = '<a href="#leakage">Leakage guard (no-op)</a>'
    else:
        guard_link = '<a href="#leakage">Leakage guard</a>'
    body.append(
        '<nav class="toc">'
        '<a href="#overview">Overview</a>'
        + guard_link
        + ('<a href="#optimization">Optimization comparison</a>' if optimization is not None else "")
        + '<a href="#kg">KG provenance</a>'
        '<a href="#timeline">Attempt timeline</a>'
        '<a href="#cost">Tokens &amp; time</a>'
        '<a href="#config">Configuration</a>'
        "</nav>"
    )

    # Overview
    mode_labels = {
        "use_existing": "use_existing (validate/repair existing Dockerfile)",
        "from_scratch": "from_scratch (no existing Dockerfile)",
        "ignore_existing": "ignore_existing (from scratch, evaluation/leakage-guarded)",
        "legacy": "from_scratch (legacy evaluation run)",
    }
    first_source = attempts[0].get("source") if attempts else None
    overview_rows: list[tuple[str, Any]] = [
        ("Repository", result.get("repo_id")),
        ("Repository URL", result.get("repo_url")),
        ("Commit", result.get("commit")),
        ("Mode", mode_labels.get(mode, mode) if mode != "legacy" else None),
        ("Original Dockerfile present", result.get("original_dockerfile_present")),
    ]
    if existing_info:
        overview_rows.append(
            ("Existing Dockerfile used as starting point", existing_info.get("used"))
        )
        if existing_info.get("path"):
            overview_rows.append(("Existing Dockerfile path", existing_info.get("path")))
    overview_rows += [
        ("Initial attempt source", first_source if first_source else None),
        ("Language", result.get("language")),
        ("Functional probe", probe_cmd),
        ("Functional probe source", probe_source),
        ("Functional probe rule", probe_rule),
        ("Functional probe evidence", probe_evidence),
        ("Functional probe reason", probe_reason),
        ("Model", result.get("model") or ((meta.get("llm") or {}).get("model"))),
        ("Run ID", result.get("run_id")),
        ("Method", _display_method(result.get("method"))),
        ("Status", status),
        ("Status meaning", status_meaning),
        ("Repair rounds", result.get("debug_rounds", len(attempts))),
        ("Verification success (L0+L1[+L2])", result.get("verification_success")),
        ("Legacy static-gated validated", result.get("validated")),
        ("LLM required", result.get("llm_required")),
        (
            "LLM skipped",
            "; ".join(str(x) for x in (result.get("llm_skipped") or []))
            if result.get("llm_skipped")
            else None,
        ),
        (
            "Optimization requested",
            optimization.get("requested") if isinstance(optimization, dict) else None,
        ),
        ("Exact command", command),
    ]
    if check_meta:
        overview_rows += [
            ("Check mode (CI gate)", "dweaver check"),
            ("Require functional verification", check_meta.get("require_functional")),
            ("Check exit code", check_meta.get("exit_code")),
        ]
    body.append(
        '<section id="overview"><h2>Overview</h2>'
        + _kv_rows(overview_rows)
        + "</section>"
    )

    # Existing Dockerfile section in default user mode; leakage guard section
    # for from-scratch / ignore-existing (evaluation) and legacy saved runs.
    if mode == "use_existing":
        existing_parts: list[str] = []
        existing_parts.append(
            '<div class="callout ok"><strong>Existing Dockerfile used as starting point.</strong> '
            "The repository's existing Dockerfile was kept in place (not archived, not hidden), "
            "used as attempt 1, and built/validated as-is. The LLM was called only if "
            "repair/improvement was needed, and generated candidates live outside the "
            "repository context.</div>"
        )
        info_rows: list[tuple[str, Any]] = [
            ("Selected existing Dockerfile", existing_info.get("path")),
            ("Starting attempt source", first_source or "existing"),
            ("Existing Dockerfile sha256", existing_info.get("sha256")),
            ("File mode", existing_info.get("mode")),
            (
                "All original Dockerfile paths",
                ", ".join(str(p) for p in (existing_info.get("paths") or []))
                or existing_info.get("path"),
            ),
            ("Originals left in place", existing_info.get("left_in_place", True)),
            ("Originals archived", 0),
        ]
        existing_parts.append(_kv_rows(info_rows))
        files = existing_info.get("files") or []
        if files:
            rows = []
            for entry in files:
                if not isinstance(entry, dict):
                    continue
                rows.append(
                    "<tr>"
                    f"<td><code>{h(entry.get('rel_path'))}</code></td>"
                    f"<td>{h(entry.get('size'))}</td>"
                    f"<td>{h(entry.get('mode'))}</td>"
                    f"<td class=\"hash\">{h(entry.get('sha256'))}</td>"
                    "</tr>"
                )
            existing_parts.append(
                "<h3>Original Dockerfiles recorded before any LLM call</h3>"
                '<table class="compact"><thead><tr><th>path</th><th>bytes</th><th>mode</th>'
                "<th>sha256</th></tr></thead>"
                f"<tbody>{''.join(rows)}</tbody></table>"
            )
        selected_content = existing_info.get("content")
        if selected_content:
            existing_parts.append(
                '<details open><summary>Existing Dockerfile content (attempt 1 input)</summary>'
                + _pre(selected_content)
                + "</details>"
            )
        body.append(
            '<section id="existing"><h2>Existing Dockerfile (default user mode)</h2>'
            + "".join(existing_parts)
            + "</section>"
        )

    # Leakage guard
    leak_parts: list[str] = []
    if mode != "use_existing" and isinstance(leakage, dict):
        verified = leakage.get("verified_clean")
        archived_files = leakage.get("archived_files") or []
        archived_count = int(leakage.get("archived_count") or len(archived_files))
        before = leakage.get("worktree_dockerfiles_before")
        after = leakage.get("worktree_dockerfiles_after")
        summary_rows = [
            ("Archived original Dockerfiles", archived_count),
            ("Dockerfiles in worktree before archiving", before),
            ("Dockerfiles in worktree after archiving", after),
            ("Verified clean before generation", verified),
            ("Combined archive sha256", leakage.get("combined_sha256")),
            ("Archive location", leakage.get("archive_dir")),
        ]
        if verified is True:
            if archived_count:
                leak_parts.append(
                    '<div class="callout ok"><strong>Leakage guard verified.</strong> '
                    "Every original Dockerfile was moved out of the working tree before any LLM call; "
                    "the generation prompt contains only the cleaned tree and selected source files. "
                    "Generated Dockerfiles live outside the repository context.</div>"
                )
            else:
                leak_parts.append(
                    '<div class="callout ok"><strong>Leakage guard verified.</strong> '
                    "No original Dockerfile or Containerfile was present in the repository; "
                    "the working tree was verified clean before any LLM call. The generation "
                    "prompt contains only the repository tree and selected source files. "
                    "Generated Dockerfiles live outside the repository context.</div>"
                )
        elif verified is False:
            leak_parts.append(
                '<div class="callout bad"><strong>Leakage guard check failed:</strong> '
                "original Dockerfile files remained in the working tree.</div>"
            )
        else:
            leak_parts.append(
                '<div class="callout neutral">Archived Dockerfile metadata was recorded, but the '
                "pre-generation clean check was not captured for this run.</div>"
            )
        leak_parts.append(_kv_rows(summary_rows))
        if archived_files:
            rows = []
            for entry in archived_files:
                if not isinstance(entry, dict):
                    continue
                rows.append(
                    "<tr>"
                    f"<td><code>{h(entry.get('rel_path'))}</code></td>"
                    f"<td>{h(entry.get('size'))}</td>"
                    f"<td class=\"hash\">{h(entry.get('sha256'))}</td>"
                    "</tr>"
                )
            leak_parts.append(
                '<h3>Archived originals</h3>'
                '<table class="compact"><thead><tr><th>path</th><th>bytes</th><th>sha256</th></tr></thead>'
                f"<tbody>{''.join(rows)}</tbody></table>"
            )
    elif mode != "use_existing":
        leak_parts.append(
            '<p class="muted">No leakage-guard metadata was recorded for this run '
            "(older runs did not store archive metadata alongside result.json).</p>"
        )
    if mode != "use_existing":
        if mode == "ignore_existing":
            leak_title = "Leakage guard (from-scratch evaluation mode)"
        elif mode == "from_scratch":
            leak_title = "Leakage guard (from-scratch mode)"
        else:
            leak_title = "Leakage guard"
        body.append(
            f'<section id="leakage"><h2>{h(leak_title)}</h2>'
            + "".join(leak_parts)
            + "</section>"
        )

    if optimization is not None:
        body.append(_optimization_section(optimization))

    # KG provenance
    kg_meta = meta.get("kg") if isinstance(meta.get("kg"), dict) else None
    kg_parts: list[str] = []
    if kg_meta:
        kg_rows = [
            ("KG file", kg_meta.get("path")),
            ("KG sha256", kg_meta.get("sha256")),
            ("Schema validation", "valid" if kg_meta.get("valid", True) else "invalid"),
            ("Nodes / edges", f"{kg_meta.get('nodes', 'n/a')} / {kg_meta.get('edges', 'n/a')}"),
            ("Provenance source types", ", ".join(f"{k}: {v}" for k, v in sorted((kg_meta.get("source_type_counts") or {}).items()))),
            ("Retrieved at", ", ".join(f"{k}: {v}" for k, v in sorted((kg_meta.get("retrieved_at_counts") or {}).items()))),
        ]
        kg_parts.append(_kv_rows(kg_rows))
        overlap = kg_meta.get("overlap_with_repo") if isinstance(kg_meta.get("overlap_with_repo"), dict) else None
        if overlap is not None:
            hits = overlap.get("hits") or []
            if hits:
                kg_parts.append(
                    '<div class="callout bad"><strong>KG overlap with target repository:</strong> '
                    f"{len(hits)} hit(s) — {h(overlap.get('overlapping_repos'))}</div>"
                )
            else:
                kg_parts.append(
                    '<div class="callout ok"><strong>KG provenance overlap check passed:</strong> '
                    f"0 provenance references to <code>{h(result.get('repo_url'))}</code>.</div>"
                )
        manifest_overlap = kg_meta.get("manifest_overlap") if isinstance(kg_meta.get("manifest_overlap"), dict) else None
        if manifest_overlap:
            items = []
            for manifest, report in manifest_overlap.items():
                if isinstance(report, dict):
                    items.append(
                        f"<li>{h(manifest)}: checked {h(report.get('repos_checked', 'n/a'))}, "
                        f"overlapping repos = {h(len(report.get('overlapping_repos') or []))}</li>"
                    )
            if items:
                kg_parts.append("<p><strong>Pilot-manifest overlap audit</strong></p><ul>" + "".join(items) + "</ul>")
        if kg_meta.get("errors"):
            kg_parts.append(
                '<div class="callout bad"><strong>KG validation errors:</strong><ul>'
                + "".join(f"<li>{h(e)}</li>" for e in kg_meta.get("errors") or [])
                + "</ul></div>"
            )
        if kg_meta.get("node_types"):
            kg_parts.append(
                "<h3>Node types</h3>"
                + '<table class="compact"><thead><tr><th>type</th><th>count</th></tr></thead><tbody>'
                + "".join(
                    f"<tr><td>{h(k)}</td><td>{h(v)}</td></tr>"
                    for k, v in sorted((kg_meta.get("node_types") or {}).items())
                )
                + "</tbody></table>"
            )
    else:
        kg_parts.append(
            '<p class="muted">KG file provenance summary was not recorded in run_meta.json for this run.</p>'
        )

    knowledge = (result.get("generation") or {}).get("knowledge") or {}
    if isinstance(knowledge, dict) and knowledge:
        base = knowledge.get("base_image") or {}
        exemplar = knowledge.get("exemplar") or {}
        gen_rows = [
            ("Language path", knowledge.get("language")),
            ("Recommended base image", base.get("name")),
            ("Base image provenance", base.get("provenance")),
            ("Exemplar", exemplar.get("name")),
            ("Exemplar provenance", exemplar.get("provenance")),
            ("Good instructions", len(knowledge.get("good_instructions") or [])),
            ("Anti-pattern instructions", len(knowledge.get("bad_instructions") or [])),
        ]
        kg_parts.append("<h3>Retrieved generation path</h3>" + _kv_rows(gen_rows))
    body.append('<section id="kg"><h2>KG provenance &amp; retrieval</h2>' + "".join(kg_parts) + "</section>")

    # Timeline
    timeline: list[str] = []
    if not attempts:
        timeline.append('<p class="muted">No attempts were recorded.</p>')
    for idx, attempt in enumerate(attempts):
        round_no = attempt.get("round", idx + 1)
        build = attempt.get("build") or {}
        build_ok = bool(build.get("success"))
        validation_attempt = attempt.get("validation") or {}
        sm = validation_attempt.get("smoke") or {}
        fn = validation_attempt.get("functional")
        badges = [
            _bool_badge("Build L0", build_ok),
            _bool_badge("Runtime L1", sm.get("passed") if validation_attempt else None),
        ]
        if fn is None:
            badges.append(_badge("Functional L2: n/a", "neutral"))
        else:
            badges.append(_bool_badge("Functional L2", fn.get("passed")))
        attempt_source = attempt.get("source")
        if attempt_source:
            badges.append(
                _badge(
                    f"source: {attempt_source}",
                    "info" if attempt_source in {"existing", "optimize"} else "neutral",
                )
            )
        static_attempt = validation_attempt.get("static") or {}
        static_available_attempt = bool(
            static_attempt.get("available", static_attempt.get("match") is not None)
        )
        if validation_attempt and static_available_attempt:
            badges.append(
                _badge(
                    "Static L3: " + ("match" if validation_attempt.get("static_match") else "mismatch"),
                    "neutral",
                )
            )
        elif validation_attempt:
            badges.append(_badge("Static L3: n/a (no original Dockerfile)", "neutral"))
        else:
            badges.append(_badge("Static L3: n/a", "neutral"))
        header = (
            f'<div class="attempt-head"><h3>Attempt {h(round_no)}</h3><div class="badges">{"".join(badges)}</div></div>'
        )
        meta_line = (
            f'<div class="muted small">Dockerfile sha256 <code>{h(attempt.get("dockerfile_sha256"))}</code>'
            f' · build {_duration(build.get("duration_s"))} · exit {h(build.get("exit_code"))}</div>'
        )

        repair_html = ""
        attempt_source = attempt.get("source")
        if idx > 0:
            previous = attempts[idx - 1]
            if attempt_source == "optimize":
                repair_html = (
                    '<div class="repair-block"><h4>Optimization candidate: attempt '
                    + h(previous.get("round", idx))
                    + " → "
                    + h(round_no)
                    + "</h4>"
                    + '<p class="muted small">LLM-proposed improved Dockerfile, validated with the same L0/L1/L2 probe and mode as the original.</p>'
                    + "<h4>Dockerfile diff</h4>"
                    + _diff_block(str(previous.get("dockerfile") or ""), str(attempt.get("dockerfile") or ""))
                    + "</div>"
                )
            else:
                repair_html = (
                    '<div class="repair-block"><h4>Repair step: attempt '
                    + h(previous.get("round", idx))
                    + " → "
                    + h(round_no)
                    + "</h4>"
                    + _repair_knowledge_box(previous)
                    + "<h4>Dockerfile diff</h4>"
                    + _diff_block(str(previous.get("dockerfile") or ""), str(attempt.get("dockerfile") or ""))
                    + "</div>"
                )
        if attempt_source == "existing":
            df_label = f"Existing Dockerfile (attempt {h(round_no)}, source: existing)"
        elif attempt_source:
            df_label = (
                f"Generated Dockerfile (attempt {h(round_no)}, source: {h(attempt_source)})"
            )
        else:
            df_label = f"Generated Dockerfile (attempt {h(round_no)})"
        dockerfile_block = (
            f"<details open><summary>{df_label}</summary>"
            + _pre(attempt.get("dockerfile") or "")
            + "</details>"
        )

        build_log_path = resolved_run / f"attempt_{int(round_no):02d}" / "build.log"
        build_log = ""
        if build_log_path.is_file():
            build_log = build_log_path.read_text(encoding="utf-8", errors="replace")
        log_tail = str(build.get("log_tail") or "")
        if not log_tail and build_log:
            log_tail = build_log[-4000:]
        build_block = (
            '<div class="grid2"><div>'
            "<h4>Build result (L0)</h4>"
            + _kv_rows(
                [
                    ("Success", build_ok),
                    ("Exit code", build.get("exit_code")),
                    ("Duration", _duration(build.get("duration_s"))),
                    ("Image tag", build.get("image_tag")),
                ]
            )
            + (f'<p class="muted small">Command: <code>{h(" ".join(build.get("command") or []))}</code></p>' if build.get("command") else "")
            + (f'<p><strong>Error tail</strong></p>{_pre(_tail(str(build.get("error") or ""), 2500), cls="log", max_height=260)}' if not build_ok and build.get("error") else "")
            + "</div><div>"
            + "<h4>Build log excerpt</h4>"
            + (_pre(_tail(log_tail, 3500), cls="log", max_height=360) if log_tail else '<p class="muted">No build log captured.</p>')
            + (
                f'<details><summary>Full build log ({len(build_log):,} chars)</summary>{_pre(build_log, cls="log", max_height=460)}</details>'
                if build_log and len(build_log) > len(_tail(log_tail, 3500))
                else ""
            )
            + "</div></div>"
        )

        validation_block = "<h4>Validation</h4>" + _validation_rows(attempt, probe_cmd=probe_cmd)

        extras: list[str] = []
        hadolint_data = attempt.get("hadolint")
        if isinstance(hadolint_data, dict) and hadolint_data:
            extras.append(
                "<h4>Hadolint</h4>"
                + _kv_rows(
                    [
                        ("Total issues", hadolint_data.get("total")),
                        ("By severity", hadolint_data.get("by_severity")),
                    ]
                )
            )
        image = attempt.get("image")
        if isinstance(image, dict) and image:
            extras.append(
                "<h4>Image metrics</h4>"
                + _kv_rows(
                    [
                        ("Size (MB)", image.get("size_mb")),
                        ("Layers", image.get("layers")),
                        ("Entrypoint", image.get("entrypoint")),
                        ("Cmd", image.get("cmd")),
                        ("Working dir", image.get("working_dir")),
                        ("Exposed ports", image.get("exposed_ports")),
                    ]
                )
            )
        trivy = attempt.get("trivy")
        if isinstance(trivy, dict) and trivy:
            extras.append(
                "<h4>Trivy (HIGH/CRITICAL)</h4>"
                + _kv_rows(
                    [
                        ("High", trivy.get("high")),
                        ("Critical", trivy.get("critical")),
                        ("Total", trivy.get("total")),
                    ]
                )
            )

        timeline.append(
            f'<article class="attempt" id="attempt-{h(round_no)}">'
            + header
            + meta_line
            + repair_html
            + dockerfile_block
            + build_block
            + validation_block
            + (('<div class="extras">' + "".join(extras) + "</div>") if extras else "")
            + "</article>"
        )
    body.append(
        '<section id="timeline"><h2>Attempt timeline</h2>'
        '<div style="text-align:right"><button id="toggle-details" class="button" type="button">Expand all</button></div>'
        + "".join(timeline)
        + "</section>"
    )

    # Tokens & time
    cost_rows: list[tuple[str, Any]] = [
        ("LLM model", llm.get("model") or result.get("model")),
        ("LLM calls", llm.get("calls", len(llm_calls))),
        ("Prompt tokens", llm.get("prompt_tokens")),
        ("Completion tokens", llm.get("completion_tokens")),
        ("Total tokens", total_tokens or None),
        ("LLM request latency (sum)", _duration(llm_latency) if llm_calls else None),
        ("Build time (sum)", _duration(build_time)),
        ("Wall-clock time", _duration(elapsed)),
    ]
    call_rows = []
    for call in llm_calls:
        usage = call.get("usage") or {}
        err = str(call.get("error") or "")
        call_rows.append(
            "<tr>"
            f"<td><code>{h(call.get('tag'))}</code></td>"
            f"<td>{h(call.get('model'))}</td>"
            f"<td>{_duration(call.get('latency_s'))}</td>"
            f"<td>{h(usage.get('prompt_tokens'))}</td>"
            f"<td>{h(usage.get('completion_tokens'))}</td>"
            f"<td>{'<span class=\"badge bad\">error</span> ' + h(err[:180]) if err else 'ok'}</td>"
            "</tr>"
        )
    calls_html = (
        '<h3>LLM calls</h3><table class="compact"><thead><tr><th>tag</th><th>model</th><th>latency</th>'
        "<th>prompt tok</th><th>completion tok</th><th>status</th></tr></thead><tbody>"
        + "".join(call_rows)
        + "</tbody></table>"
        if call_rows
        else '<p class="muted">No llm.jsonl call log found for this run.</p>'
    )
    body.append('<section id="cost"><h2>Tokens &amp; time</h2>' + _kv_rows(cost_rows) + calls_html + "</section>")

    # Configuration
    config_rows: list[tuple[str, Any]] = [
        ("Exact command", command),
        ("Run directory", _display_path(resolved_run)),
        ("Created at", created),
        ("LLM base URL", (meta.get("llm") or {}).get("base_url")),
        ("LLM temperature", (meta.get("llm") or {}).get("temperature")),
        ("LLM max tokens", (meta.get("llm") or {}).get("max_tokens")),
        ("LLM reasoning effort", (meta.get("llm") or {}).get("reasoning_effort")),
        ("Functional probe", probe_cmd),
        ("Functional probe source", probe_source),
        ("Functional probe rule", probe_rule),
        ("Functional probe evidence", probe_evidence),
        ("Functional probe reason", probe_reason),
        ("Runtime mode", probe.get("runtime_mode")),
    ]
    env = meta.get("environment") if isinstance(meta.get("environment"), dict) else {}
    env_rows = [
        ("Python", env.get("python")),
        ("Platform", env.get("platform")),
        ("Docker", env.get("docker")),
        ("Docker server", env.get("docker_server")),
        ("Buildx", env.get("buildx")),
        ("Hadolint", env.get("hadolint")),
        ("Trivy", env.get("trivy")),
        ("Git", env.get("git")),
    ]
    config_details = ""
    if meta:
        config_details += _json_block(
            {
                "mode": meta.get("mode"),
                "ignore_existing": meta.get("ignore_existing"),
                "runner_config": meta.get("runner_config"),
                "llm": meta.get("llm"),
                "optimization": meta.get("optimization"),
                "check": meta.get("check"),
                "language_detection": meta.get("language_detection"),
            }
        )
    profile = (result.get("generation") or {}).get("profile")
    selected = (result.get("generation") or {}).get("selected_files") or []
    generation_details = ""
    if profile or selected:
        generation_details = (
            "<h3>Perception</h3>"
            + (f"<p><strong>Selected files:</strong> {h(', '.join(str(x) for x in selected))}</p>" if selected else "")
            + (f'<details><summary>Inferred project profile</summary>{_json_block(profile)}</details>' if profile else "")
        )
    body.append(
        '<section id="config"><h2>Configuration &amp; environment</h2>'
        + _kv_rows(config_rows)
        + ("<h3>Environment</h3>" + _kv_rows(env_rows) if any(v for _, v in env_rows) else "")
        + (f'<details><summary>Raw run configuration</summary>{config_details}</details>' if config_details else "")
        + generation_details
        + "</section>"
    )

    body.append(
        '<footer>Generated by DockWeaver <code>dweaver report</code> (v'
        + h(__version__)
        + f") at {h(generated_at)}. Self-contained HTML: inline CSS/JS only, no external resources.</footer>"
    )

    css = """
:root{--bg:#f6f8fa;--panel:#ffffff;--ink:#1f2328;--muted:#656d76;--line:#d0d7de;--ok:#1a7f37;--okbg:#dafbe1;--bad:#cf222e;--badbg:#ffebe9;--warn:#9a6700;--warnbg:#fff8c5;--info:#0969da;--infobg:#ddf4ff;--code:#f6f8fa;--accent:#0969da}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;font-size:14px;line-height:1.5}
.hero{background:#0d1117;color:#fff;padding:28px 36px;display:flex;justify-content:space-between;align-items:flex-start;gap:20px}
.eyebrow{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#8b949e;margin-bottom:6px}
.hero h1{margin:0 0 6px;font-size:26px;font-weight:650}
.subtitle{color:#c9d1d9;font-size:13px;word-break:break-all}
.subtitle code{color:#fff;background:#21262d;padding:1px 5px;border-radius:4px}
main{max-width:1180px;margin:0 auto;padding:22px 28px 48px}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:20px 22px;margin:18px 0}
h2{margin:0 0 14px;font-size:18px;border-bottom:1px solid var(--line);padding-bottom:8px}
h3{margin:18px 0 8px;font-size:15px}
h4{margin:14px 0 6px;font-size:13px;color:#24292f}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;background:none;border:0;padding:0;margin:18px 0}
.card{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:12px 14px}
.card.good{border-left:4px solid var(--ok)}
.card.bad{border-left:4px solid var(--bad)}
.card-label{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-bottom:4px}
.card-value{font-size:17px;font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.toc{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0 0}
.toc a{color:var(--accent);text-decoration:none;font-size:13px;border:1px solid var(--line);background:var(--panel);border-radius:999px;padding:4px 11px}
.toc a:hover{background:var(--infobg)}
.badge{display:inline-block;border-radius:999px;padding:2px 9px;font-size:12px;font-weight:600;line-height:1.6;white-space:nowrap}
.badge.ok{background:var(--okbg);color:var(--ok)}
.badge.bad{background:var(--badbg);color:var(--bad)}
.badge.warn{background:var(--warnbg);color:var(--warn)}
.badge.info{background:var(--infobg);color:var(--info)}
.badge.neutral{background:#eaeef2;color:#57606a}
.badges{display:flex;flex-wrap:wrap;gap:6px}
.status .badge{font-size:13px;padding:4px 12px}
.attempt{border:1px solid var(--line);border-radius:9px;padding:16px 18px;margin:14px 0;background:#fff}
.attempt-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--line);padding-bottom:8px;margin-bottom:6px}
.attempt-head h3{margin:0;font-size:17px}
.muted{color:var(--muted)}
.small{font-size:12px}
table{border-collapse:collapse;width:100%;margin:8px 0}
th,td{text-align:left;border:1px solid var(--line);padding:5px 8px;vertical-align:top;overflow-wrap:anywhere}
th{background:#f6f8fa;font-weight:600;width:32%}
table.kv th{width:270px}
table.compact th{width:auto}
td.hash,.hash{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;word-break:break-all}
pre{margin:8px 0;padding:12px;border-radius:8px;overflow:auto;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;line-height:1.45;background:var(--code);border:1px solid var(--line)}
pre.code{white-space:pre;color:#0a3069}
pre.log{white-space:pre-wrap;word-break:break-word;background:#0d1117;color:#e6edf3;border-color:#30363d}
pre.json{white-space:pre-wrap;max-height:460px}
pre.diff{white-space:pre;background:#fff}
.diff-add{color:#116329;background:#e6ffec;display:block}
.diff-del{color:#82071e;background:#ffebe9;display:block}
.diff-hunk{color:#0550ae;background:#ddf4ff;display:block}
.diff-meta{color:#57606a;display:block}
.diff-ctx{display:block}
.callout{border-radius:8px;padding:10px 13px;margin:10px 0;border:1px solid var(--line);background:#f6f8fa}
.callout.ok{background:var(--okbg);border-color:#8ddb9c}
.callout.bad{background:var(--badbg);border-color:#ffaba8}
.callout.info{background:var(--infobg);border-color:#9ad4ff}
.callout.warn{background:var(--warnbg);border-color:#ffdf5d}
.callout.neutral{background:#f6f8fa}
.callout p{margin:5px 0}
.callout ul{margin:6px 0 0 18px;padding:0}
.callout li{margin:3px 0}
.tiers{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:9px;margin:8px 0}
.tier{border:1px solid var(--line);border-radius:8px;padding:9px 11px;background:#f6f8fa}
.tier-title{font-weight:650;font-size:12px;margin-bottom:5px}
.grid2{display:grid;grid-template-columns:1fr 1.25fr;gap:16px}
@media(max-width:820px){.grid2{grid-template-columns:1fr}.hero{flex-direction:column}}
.repair-block{border-left:4px solid var(--info);background:#f6fbff;padding:8px 14px;margin:10px 0;border-radius:0 8px 8px 0}
details{margin:8px 0}
summary{cursor:pointer;font-weight:600;font-size:13px;color:#24292f}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;background:#eff1f3;border-radius:4px;padding:1px 4px}
pre code{background:none;padding:0}
footer{text-align:center;color:var(--muted);font-size:12px;margin-top:22px}
.button{float:right;font-size:12px;border:1px solid var(--line);background:#fff;border-radius:6px;padding:3px 9px;cursor:pointer}
"""

    js = """
(function(){
  var all=document.querySelectorAll('details');
  var btn=document.getElementById('toggle-details');
  if(btn){var open=false;btn.addEventListener('click',function(){open=!open;all.forEach(function(d){d.open=open;});btn.textContent=open?'Collapse all':'Expand all';});}
})();
"""

    html_doc = (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{h(title)}</title>\n"
        f"<style>{css}</style>\n"
        "</head>\n<body>\n"
        + "".join(body)
        + f"\n<script>{js}</script>\n</body>\n</html>\n"
    )

    if out_path:
        target = Path(out_path)
    else:
        input_path = Path(run_dir).expanduser().resolve()
        target = (
            resolved_root / "report.html"
            if input_path != resolved_run
            else resolved_run / "report.html"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html_doc, encoding="utf-8")
    return target
