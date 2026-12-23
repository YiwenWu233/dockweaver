"""Validation tiers for generated Dockerfiles.

L0 build success is handled by build.py.  This module implements:
  * L1 runtime smoke test (container stays alive / exits cleanly)
  * L2 functional probes (an explicit command executed in the container)
  * L3 static equivalence with the selected original/existing Dockerfile
    (diagnostic only; unavailable when the repository had no Dockerfile)
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Iterable

from .build import run_cmd


def _logical_lines(text: str) -> list[str]:
    """Join Dockerfile line continuations and drop comment-only lines."""
    lines: list[str] = []
    buf = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not buf and (not stripped or stripped.startswith("#")):
            continue
        if raw.rstrip().endswith("\\"):
            buf += raw.rstrip()[:-1].rstrip() + " "
        else:
            lines.append((buf + raw).strip())
            buf = ""
    if buf.strip():
        lines.append(buf.strip())
    return lines


def dockerfile_instructions(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for line in _logical_lines(text):
        parts = line.split(None, 1)
        if not parts:
            continue
        out.append((parts[0].upper(), parts[1].strip() if len(parts) > 1 else ""))
    return out


def _norm_exec(arg: str) -> list[str]:
    arg = arg.strip()
    if arg.startswith("["):
        try:
            value = json.loads(arg)
            if isinstance(value, list):
                return [str(x) for x in value]
        except json.JSONDecodeError:
            pass
    return ["/bin/sh", "-c", arg]


def _parse_env(arg: str) -> dict[str, str]:
    result: dict[str, str] = {}
    if not arg:
        return result
    # Docker supports both `ENV key=value key2=value2` and `ENV key value`.
    if "=" not in arg.split(None, 1)[0]:
        key, _, value = arg.partition(" ")
        result[key] = value.strip()
        return result
    try:
        tokens = shlex.split(arg)
    except ValueError:
        tokens = arg.split()
    for token in tokens:
        if "=" in token:
            k, v = token.split("=", 1)
            result[k] = v
    return result


@dataclass
class StaticAttrs:
    entrypoint: list[str] | None
    cmd: list[str] | None
    working_dir: str
    exposed_ports: list[str]
    env: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entrypoint": self.entrypoint,
            "cmd": self.cmd,
            "working_dir": self.working_dir,
            "exposed_ports": self.exposed_ports,
            "env": self.env,
        }


def static_attrs(text: str) -> StaticAttrs:
    entrypoint: list[str] | None = None
    cmd: list[str] | None = None
    workdir = "/"
    ports: list[str] = []
    env: dict[str, str] = {}
    for instr, arg in dockerfile_instructions(text):
        if instr == "ENTRYPOINT":
            entrypoint = _norm_exec(arg)
        elif instr == "CMD":
            cmd = _norm_exec(arg)
        elif instr == "WORKDIR":
            workdir = os.path.normpath(arg.strip())
            if not workdir.startswith("/"):
                workdir = os.path.normpath("/" + workdir)
        elif instr == "EXPOSE":
            for token in arg.split():
                port = token.split("/")[0]
                if port not in ports:
                    ports.append(port)
        elif instr == "ENV":
            env.update(_parse_env(arg))
    return StaticAttrs(
        entrypoint=entrypoint,
        cmd=cmd,
        working_dir=workdir,
        exposed_ports=sorted(ports),
        env=env,
    )


def compare_static(
    original_text: str,
    generated_text: str,
    critical_env_keys: Iterable[str] | None = None,
) -> dict[str, Any]:
    a = static_attrs(original_text)
    b = static_attrs(generated_text)

    keys = list(critical_env_keys) if critical_env_keys is not None else sorted(
        set(a.env) | set(b.env)
    )
    env_diff = {
        key: {"original": a.env.get(key), "generated": b.env.get(key)}
        for key in keys
        if a.env.get(key) != b.env.get(key)
    }

    checks = {
        "entrypoint": a.entrypoint == b.entrypoint,
        "cmd": a.cmd == b.cmd,
        "working_dir": a.working_dir == b.working_dir,
        "exposed_ports": a.exposed_ports == b.exposed_ports,
        "env": not env_diff,
    }
    return {
        "match": all(checks.values()),
        "checks": checks,
        "env_diff": env_diff,
        "original": a.to_dict(),
        "generated": b.to_dict(),
    }


def static_comparison(original_text: str, generated_text: str) -> dict[str, Any]:
    """Run L3 static comparison when an original Dockerfile exists.

    Repositories that never contained a Dockerfile/Containerfile have nothing
    to compare against, so L3 is reported as unavailable (``match=None``)
    instead of a misleading mismatch against an empty document.
    """
    if not (original_text or "").strip():
        return {
            "available": False,
            "reason": "no original Dockerfile/Containerfile in repository",
            "match": None,
            "checks": {},
            "env_diff": {},
            "original": None,
            "generated": None,
        }
    diff = compare_static(original_text, generated_text)
    diff["available"] = True
    return diff


@dataclass
class SmokeResult:
    passed: bool
    duration_s: float
    still_running: bool
    exit_code: int | None
    logs: str
    mode: str = "either"
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "duration_s": self.duration_s,
            "still_running": self.still_running,
            "exit_code": self.exit_code,
            "mode": self.mode,
            "logs_tail": self.logs[-4000:],
            "error": self.error,
        }


def smoke_test(
    image_tag: str,
    *,
    duration: float = 10.0,
    name: str | None = None,
    timeout: int = 60,
    mode: str = "either",
) -> SmokeResult:
    """Start the image and validate its basic runtime behaviour.

    ``mode``:
      * ``alive``  — the container must still be running after ``duration``;
      * ``exit0``  — the container must finish within the window with exit 0;
      * ``either`` — alive or a clean exit-0 both count (used for libraries/CLIs
        until an explicit per-repository probe is available).
    """
    import uuid

    if mode not in {"alive", "exit0", "either"}:
        raise ValueError(f"unknown smoke mode: {mode!r}")
    name = name or f"dw-smoke-{uuid.uuid4().hex[:8]}"
    # Do NOT use --rm: we need to inspect the exit code even when the container
    # exits immediately (common for libraries and CLI tools).
    started = run_cmd(
        ["docker", "run", "-d", "--name", name, image_tag],
        timeout=timeout,
    )
    t0 = time.time()
    if started.returncode != 0:
        return SmokeResult(
            passed=False,
            duration_s=0.0,
            still_running=False,
            exit_code=None,
            logs="",
            mode=mode,
            error="docker run failed: " + (started.stderr or started.stdout)[-2000:],
        )
    try:
        deadline = time.time() + max(0.0, duration)
        still_running = True
        exit_code: int | None = None
        while time.time() < deadline and still_running:
            inspect = run_cmd(
                ["docker", "inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", name],
                timeout=30,
            )
            if inspect.returncode != 0:
                still_running = False
                break
            parts = inspect.stdout.strip().split()
            still_running = parts[0].lower() == "true" if parts else False
            exit_code = int(parts[1]) if len(parts) > 1 else None
            if still_running:
                time.sleep(min(1.0, max(0.0, deadline - time.time())))
        if still_running:
            # Refresh the exit code in case we broke out at the deadline.
            inspect = run_cmd(
                ["docker", "inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", name],
                timeout=30,
            )
            if inspect.returncode == 0:
                parts = inspect.stdout.strip().split()
                still_running = parts[0].lower() == "true" if parts else False
                exit_code = int(parts[1]) if len(parts) > 1 else None

        logs_proc = run_cmd(["docker", "logs", name], timeout=30)
        logs = (logs_proc.stdout or "") + (logs_proc.stderr or "")

        if mode == "alive":
            passed = still_running
        elif mode == "exit0":
            passed = (not still_running) and exit_code == 0
        else:
            passed = still_running or exit_code == 0
        return SmokeResult(
            passed=passed,
            duration_s=time.time() - t0,
            still_running=still_running,
            exit_code=exit_code,
            logs=logs,
            mode=mode,
        )
    finally:
        run_cmd(["docker", "rm", "-f", name], timeout=30)


# ---------------------------------------------------------------------------
# L2 probe output classification
# ---------------------------------------------------------------------------
# Some test commands exit 0 even when they ran nothing: e.g. npm maps a missing
# test script/file to a successful no-op (``File: /usr/local/npm/spec is
# missing.``, ``Error: no test specified``) and several runners report zero
# tests with exit 0.  Exit code 0 is therefore necessary but not sufficient for
# L2: the probe must produce non-empty output with no "nothing ran" signature.
_ANSI_ESCAPE_RE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
_POS_TEST_COUNT_RE = re.compile(r"\b[1-9]\d*\s+(?:tests?|specs?)\b", re.I)
_POS_PASSED_RE = re.compile(r"\b[1-9]\d*\s+passed\b", re.I)
_POS_PASSING_RE = re.compile(r"\b[1-9]\d*\s+passing\b", re.I)
_POS_ASSERT_RE = re.compile(r"\b[1-9]\d*\s+assertions?\b", re.I)

_ALWAYS_NO_TEST_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("no test specified", re.compile(r"\bno test specified\b", re.I)),
    ("missing script", re.compile(r"\bmissing script\b", re.I)),
    ("missing test file", re.compile(r"\bfile:\s*\S[^\n]{0,200}?\bis missing\b", re.I)),
    (
        "no tests ran",
        re.compile(
            r"\bno tests?\s+(?:ran|executed|collected|discovered|found|to run|"
            r"were\s+(?:run|executed|collected|discovered|found))\b",
            re.I,
        ),
    ),
    ("collected 0 items", re.compile(r"\bcollected 0 items?\b", re.I)),
    ("ran 0 tests", re.compile(r"\bran 0 tests?\b", re.I)),
    ("tests run: 0", re.compile(r"\btests? run:\s*0\b", re.I)),
    ("no test files found", re.compile(r"\bno test files?\b(?:\s+found)?\b", re.I)),
    ("no specs found", re.compile(r"\bno specs?\s+(?:found|collected|run)\b", re.I)),
    ("0 specs", re.compile(r"\b0\s+specs?\b", re.I)),
    ("0 passing", re.compile(r"\b0\s+passing\b", re.I)),
    ("0 test cases", re.compile(r"\b0\s+test\s+cases?\b", re.I)),
    ("empty test suite", re.compile(r"\bempty (?:test )?suite\b", re.I)),
]
_ZERO_TESTS_RE = re.compile(
    r"\b0\s+tests?\b(?!\s*(?:failed|failing|skipped|pending|ignored|todo|errors?))",
    re.I,
)
_ZERO_PASSED_RE = re.compile(r"\b0\s+passed\b", re.I)
_ZERO_ASSERTIONS_RE = re.compile(r"\b0\s+assertions?\b", re.I)


def _collapse_probe_output(text: str) -> str:
    """Strip ANSI escapes/NULs and collapse whitespace for signature matching."""
    cleaned = _ANSI_ESCAPE_RE.sub("", text or "").replace("\x00", " ")
    cleaned = cleaned.replace("\r", "\n")
    return re.sub(r"\s+", " ", cleaned).strip()


def _probe_evidence(collapsed: str, match: re.Match[str]) -> str:
    start = max(0, match.start() - 30)
    end = min(len(collapsed), match.end() + 30)
    snippet = collapsed[start:end].strip()
    return snippet[:240] + ("..." if len(snippet) > 240 else "")


def detect_no_test_output(log: str) -> tuple[str, str] | None:
    """Return ``(reason, evidence)`` when probe output shows no tests ran.

    ``reason`` is either ``no_tests_detected`` (an empty-success signature was
    found) or ``empty_output`` (the probe produced no output at all).  Returns
    ``None`` when the output looks like a real run.
    """
    collapsed = _collapse_probe_output(log)
    if not collapsed:
        return "empty_output", "probe produced no output"
    for _label, pattern in _ALWAYS_NO_TEST_PATTERNS:
        match = pattern.search(collapsed)
        if match:
            return "no_tests_detected", _probe_evidence(collapsed, match)
    # Conditional zero-count checks: only treat a zero as "nothing ran" when no
    # positive count for the same metric appears elsewhere (e.g. valid
    # ``42 tests, 54 assertions, 0 failures`` or ``47 passing`` must pass).
    if not _POS_TEST_COUNT_RE.search(collapsed):
        match = _ZERO_TESTS_RE.search(collapsed)
        if match:
            return "no_tests_detected", _probe_evidence(collapsed, match)
    if not _POS_PASSED_RE.search(collapsed):
        match = _ZERO_PASSED_RE.search(collapsed)
        if match:
            return "no_tests_detected", _probe_evidence(collapsed, match)
    if not (
        _POS_ASSERT_RE.search(collapsed)
        or _POS_TEST_COUNT_RE.search(collapsed)
        or _POS_PASSED_RE.search(collapsed)
        or _POS_PASSING_RE.search(collapsed)
    ):
        match = _ZERO_ASSERTIONS_RE.search(collapsed)
        if match:
            return "no_tests_detected", _probe_evidence(collapsed, match)
    return None


@dataclass
class ProbeResult:
    passed: bool
    exit_code: int
    log: str
    duration_s: float
    timed_out: bool = False
    reason: str | None = None
    evidence: str | None = None
    test_counts: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "exit_code": self.exit_code,
            "duration_s": self.duration_s,
            "timed_out": self.timed_out,
            "reason": self.reason,
            "evidence": self.evidence,
            "test_counts": self.test_counts,
            "log_tail": self.log[-4000:],
        }


_COUNT_KEYS = ("tests", "assertions", "passed", "failed", "skipped")
_ZERO_TEST_METRICS = ("tests", "passed", "assertions")
_POSITIVE_TEST_METRICS = ("tests", "passed", "assertions", "failed", "skipped")
_COUNT_SUMMARY_HINT_RE = re.compile(
    r"(?<![\d.])\d+\s+(?:passed|failed|failures?|skipped|passing|failing|"
    r"pending|specs?|tests?|assertions?|items?|total|errors?)\b"
    r"|\b(?:tests?|specs?)\s*:\s*\d+"
    r"|\bskipped\s*=\s*\d+|\bfailures?\s*=\s*\d+",
    re.I,
)


def _first_count(pattern: str, text: str) -> int | None:
    match = re.search(pattern, text, re.I)
    return int(match.group(1)) if match else None


def _probe_raw_summary(cleaned: str, collapsed: str) -> str:
    """Return a compact snippet of the lines that look like count summaries."""
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if line and _COUNT_SUMMARY_HINT_RE.search(line):
            lines.append(line)
    raw = " | ".join(lines[-4:]) if lines else collapsed
    raw = raw.strip()
    return raw[:400] + ("..." if len(raw) > 400 else "")


def parse_test_counts(log: str) -> dict[str, Any] | None:
    """Parse test/assertion counts from common runner output summaries.

    Supports pytest, unittest, mocha, jasmine, jest and generic
    ``N tests, M assertions, K failures`` style summaries.  Returns ``None``
    when the output has no recognized numeric summary (e.g. a custom probe
    that only prints ``probe ok``).
    """
    cleaned = _ANSI_ESCAPE_RE.sub("", log or "").replace("\x00", " ").replace("\r", "\n")
    collapsed = re.sub(r"\s+", " ", cleaned).strip()
    if not collapsed:
        return None

    counts: dict[str, int | None] = {key: None for key in _COUNT_KEYS}

    def put(key: str, value: int | None) -> None:
        if value is not None and counts[key] is None:
            counts[key] = value

    unittest_ran = re.search(r"\bran\s+(\d+)\s+tests?\b", collapsed, re.I)
    tests_run = re.search(r"\btests?\s+run:\s*(\d+)\b", collapsed, re.I)
    jest_segment = re.search(
        r"\btests:\s*((?:\d+\s+(?:failed|passed|skipped|pending|todo|total|tests?)\b[,\s]*)+)",
        collapsed,
        re.I,
    )
    jasmine_specs = re.search(r"(?<![\d.])(\d+)\s+specs?\b", collapsed, re.I)
    mocha_marker = re.search(
        r"(?<![\d.])(\d+)\s+(?:passing|failing|pending)\b", collapsed, re.I
    )
    pytest_marker = (
        re.search(r"\bcollected\s+\d+\s+items?\b", collapsed, re.I)
        or re.search(r"(?<![\d.])\d+\s+tests?\s+collected\b", collapsed, re.I)
        or re.search(r"(?<![\d.])\d+\s+(?:passed|failed)\b", collapsed, re.I)
    )

    if unittest_ran or tests_run:
        source = "unittest"
    elif jest_segment:
        source = "jest"
    elif jasmine_specs:
        source = "jasmine"
    elif mocha_marker:
        source = "mocha"
    elif pytest_marker:
        source = "pytest"
    else:
        source = "generic"

    if source == "unittest":
        if unittest_ran:
            put("tests", int(unittest_ran.group(1)))
        if tests_run:
            put("tests", int(tests_run.group(1)))
        failures = _first_count(r"\bfailures?\s*=\s*(\d+)", collapsed)
        errors = _first_count(r"\berrors?\s*=\s*(\d+)", collapsed)
        failures_colon = _first_count(r"\bfailures?\s*:\s*(\d+)", collapsed)
        errors_colon = _first_count(r"\berrors?\s*:\s*(\d+)", collapsed)
        skipped_eq = _first_count(r"\bskipped\s*=\s*(\d+)", collapsed)
        skipped_colon = _first_count(r"\bskipped\s*:\s*(\d+)", collapsed)
        fail_total: int | None = None
        if failures is not None or errors is not None:
            fail_total = (failures or 0) + (errors or 0)
        elif failures_colon is not None or errors_colon is not None:
            fail_total = (failures_colon or 0) + (errors_colon or 0)
        put("failed", fail_total)
        put("skipped", skipped_eq if skipped_eq is not None else skipped_colon)
        status_ok = bool(re.search(r"(?:^|\s)ok(?:\s|\(|$)", collapsed, re.I))
        status_failed = bool(re.search(r"\bfailed\s*\(", collapsed, re.I))
        if fail_total is None and status_ok and not status_failed:
            put("failed", 0)
        if (status_ok or status_failed) and counts["tests"] is not None:
            failed_count = counts["failed"] or 0
            skipped_count = counts["skipped"] or 0
            put("passed", max(0, counts["tests"] - failed_count - skipped_count))
    if jest_segment:
        for num_s, kind in re.findall(
            r"(\d+)\s+(failed|passed|skipped|pending|todo|total|tests?)\b",
            jest_segment.group(1),
            re.I,
        ):
            num = int(num_s)
            kind_l = kind.lower()
            if kind_l in ("tests", "test", "total"):
                put("tests", num)
            elif kind_l == "passed":
                put("passed", num)
            elif kind_l == "failed":
                put("failed", num)
            elif kind_l in ("skipped", "pending", "todo"):
                put("skipped", num)
    if jasmine_specs:
        put("tests", int(jasmine_specs.group(1)))

    # Runner-agnostic fills (only populate fields not already identified).
    put(
        "tests",
        _first_count(
            r"(?<![\d.])(\d+)\s+tests?\b(?!\s*(?:failed|failing|skipped|pending|ignored|todo|errors?))",
            collapsed,
        ),
    )
    put("tests", _first_count(r"\bcollected\s+(\d+)\s+items?\b", collapsed))
    put("tests", _first_count(r"(?<![\d.])(\d+)\s+tests?\s+collected\b", collapsed))
    put(
        "tests",
        _first_count(
            r"\btests?\s*:\s*(\d+)(?!\s*(?:failed|passed|skipped|pending|todo|total|tests?)\b)",
            collapsed,
        ),
    )
    put("assertions", _first_count(r"(?<![\d.])(\d+)\s+assertions?\b", collapsed))
    put("assertions", _first_count(r"\bassertions?\s*:\s*(\d+)\b", collapsed))
    put("passed", _first_count(r"(?<![\d.])(\d+)\s+passed\b", collapsed))
    put("passed", _first_count(r"(?<![\d.])(\d+)\s+passing\b", collapsed))
    put("passed", _first_count(r"\bpassed\s*:\s*(\d+)\b", collapsed))
    put("failed", _first_count(r"(?<![\d.])(\d+)\s+tests?\s+failed\b", collapsed))
    put("failed", _first_count(r"(?<![\d.])(\d+)\s+(?:failed|failures?)\b", collapsed))
    put("failed", _first_count(r"\bfailures?\s*=\s*(\d+)", collapsed))
    put("failed", _first_count(r"\bfailed\s*=\s*(\d+)", collapsed))
    put("failed", _first_count(r"\bfailures?\s*:\s*(\d+)", collapsed))
    put("failed", _first_count(r"\bfailed\s*:\s*(\d+)\b", collapsed))
    put("failed", _first_count(r"(?<![\d.])(\d+)\s+failing\b", collapsed))
    put("skipped", _first_count(r"(?<![\d.])(\d+)\s+skipped\b", collapsed))
    put("skipped", _first_count(r"(?<![\d.])(\d+)\s+pending\b", collapsed))
    put("skipped", _first_count(r"\bskipped\s*=\s*(\d+)", collapsed))
    put("skipped", _first_count(r"\bskipped\s*:\s*(\d+)\b", collapsed))
    put("skipped", _first_count(r"\bpending\s*=\s*(\d+)", collapsed))

    # Derive a total test count from passed/failed/skipped when the runner
    # does not print an explicit total (e.g. mocha "47 passing", pytest
    # "297 passed").  A lone "0 failures" is intentionally not treated as a
    # test run.
    if counts["tests"] is None:
        passed_v = counts["passed"]
        failed_v = counts["failed"]
        skipped_v = counts["skipped"]
        has_run_metric = (
            passed_v is not None
            or (failed_v is not None and failed_v > 0)
            or (skipped_v is not None and skipped_v > 0)
        )
        if has_run_metric:
            counts["tests"] = (passed_v or 0) + (failed_v or 0) + (skipped_v or 0)

    if all(counts[key] is None for key in _COUNT_KEYS):
        return None
    return {
        "tests": counts["tests"],
        "assertions": counts["assertions"],
        "passed": counts["passed"],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "source": source,
        "raw": _probe_raw_summary(cleaned, collapsed),
    }


def _counts_show_zero_tests(test_counts: dict[str, Any] | None) -> bool:
    """True when parsed counts show zero tests/assertions and no positive run."""
    if not isinstance(test_counts, dict):
        return False
    for key in _POSITIVE_TEST_METRICS:
        value = test_counts.get(key)
        if isinstance(value, int) and value > 0:
            return False
    return any(test_counts.get(key) == 0 for key in _ZERO_TEST_METRICS)


def _test_counts_evidence(test_counts: dict[str, Any]) -> str:
    raw = str(test_counts.get("raw") or "").strip()
    if not raw:
        raw = "parsed test counts: " + ", ".join(
            f"{key}={test_counts[key]}"
            for key in _COUNT_KEYS
            if test_counts.get(key) is not None
        )
    return raw[:240] + ("..." if len(raw) > 240 else "")


def run_in_image(
    image_tag: str,
    command: str,
    *,
    timeout: int = 300,
    workdir: str | None = None,
    entrypoint: str = "sh",
    env: dict[str, str] | None = None,
) -> ProbeResult:
    """Run a shell command inside an image with a controlled entrypoint.

    Used to certify repository-provided test commands on the *original* image.
    A named container is used so a timeout can be cleaned up reliably.
    """
    import uuid

    name = f"dw-oracle-{uuid.uuid4().hex[:10]}"
    cmd = ["docker", "run", "--name", name, "--entrypoint", entrypoint]
    if workdir:
        cmd += ["-w", workdir]
    for key, value in (env or {"CI": "1"}).items():
        cmd += ["-e", f"{key}={value}"]
    cmd += [image_tag, "-c", command]
    t0 = time.time()
    try:
        proc = run_cmd(cmd, timeout=timeout)
        log = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return ProbeResult(
            passed=proc.returncode == 0,
            exit_code=proc.returncode,
            log=log,
            duration_s=time.time() - t0,
        )
    except subprocess.TimeoutExpired as exc:
        run_cmd(["docker", "kill", name], timeout=30)
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        return ProbeResult(
            passed=False,
            exit_code=124,
            log=out + "\n" + err,
            duration_s=time.time() - t0,
            timed_out=True,
        )
    finally:
        run_cmd(["docker", "rm", "-f", name], timeout=30)


def functional_probe(
    image_tag: str,
    command: str | list[str],
    *,
    timeout: int = 300,
    expected_exit: int = 0,
    workdir: str | None = None,
) -> ProbeResult:
    """Run an application-specific command inside the container (L2)."""
    cmd = ["docker", "run", "--rm"]
    if workdir:
        cmd += ["-w", workdir]
    cmd.append(image_tag)
    if isinstance(command, str):
        cmd += ["sh", "-c", command]
    else:
        cmd += command
    t0 = time.time()
    try:
        proc = run_cmd(cmd, timeout=timeout)
        log = (proc.stdout or "") + "\n" + (proc.stderr or "")
        test_counts = parse_test_counts(log)
        exit_ok = proc.returncode == expected_exit
        passed = exit_ok
        reason: str | None = None
        evidence: str | None = None
        if exit_ok:
            if _counts_show_zero_tests(test_counts):
                passed = False
                reason = "no_tests_detected"
                evidence = _test_counts_evidence(test_counts)
            else:
                verdict = detect_no_test_output(log)
                if verdict is not None:
                    passed = False
                    reason, evidence = verdict
        else:
            reason = "unexpected_exit_code"
            evidence = f"exit_code={proc.returncode}, expected={expected_exit}"
        return ProbeResult(
            passed=passed,
            exit_code=proc.returncode,
            log=log,
            duration_s=time.time() - t0,
            reason=reason,
            evidence=evidence,
            test_counts=test_counts,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        timed_log = out + "\n" + err
        return ProbeResult(
            passed=False,
            exit_code=124,
            log=timed_log,
            duration_s=time.time() - t0,
            timed_out=True,
            reason="timeout",
            evidence=f"probe timed out after {timeout}s",
            test_counts=parse_test_counts(timed_log),
        )
