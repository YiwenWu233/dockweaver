import json
import subprocess

import pytest

from dockweaver.validate import (
    ProbeResult,
    compare_static,
    detect_no_test_output,
    dockerfile_instructions,
    functional_probe,
    parse_test_counts,
    static_attrs,
    static_comparison,
)


def test_dockerfile_instructions_and_continuations():
    text = """
    # comment
    FROM python:3.12 AS base
    RUN apt-get update && \\
        apt-get install -y curl
    ENV A=1 B="two words"
    WORKDIR /app
    """
    ins = dockerfile_instructions(text)
    assert [i for i, _ in ins] == ["FROM", "RUN", "ENV", "WORKDIR"]
    assert "apt-get install -y curl" in ins[1][1]


def test_static_attrs_and_equivalence():
    original = """
    FROM alpine
    WORKDIR /srv
    ENV PORT=8080 MODE=prod
    EXPOSE 8080
    ENTRYPOINT ["/app/run"]
    CMD ["--serve"]
    """
    generated = """
    FROM alpine:3.20
    WORKDIR /srv
    ENV MODE=prod PORT=8080
    EXPOSE 8080/tcp
    ENTRYPOINT ["/app/run"]
    CMD ["--serve"]
    """
    assert static_attrs(original).exposed_ports == ["8080"]
    diff = compare_static(original, generated)
    assert diff["match"] is True

    bad = generated.replace('ENTRYPOINT ["/app/run"]', 'ENTRYPOINT ["/bin/sh", "-c", "run"]')
    diff2 = compare_static(original, bad)
    assert diff2["match"] is False
    assert diff2["checks"]["entrypoint"] is False


def test_static_comparison_unavailable_without_original():
    generated = "FROM python:3.12-slim\nWORKDIR /app\nCMD [\"python\", \"-V\"]\n"
    result = static_comparison("", generated)
    assert result["available"] is False
    assert result["match"] is None
    assert result["checks"] == {}
    assert "no original Dockerfile/Containerfile" in result["reason"]

    present = static_comparison(generated, generated)
    assert present["available"] is True
    assert present["match"] is True


NO_TEST_OUTPUTS = [
    (
        "npm_no_test_specified",
        '> app@1.0.0 test\n> echo "Error: no test specified" && exit 0\n\nError: no test specified\n',
        "no_tests_detected",
    ),
    (
        "npm_missing_script",
        'npm ERR! Missing script: "test"\n',
        "no_tests_detected",
    ),
    (
        "jasmine_missing_spec",
        "\n> moment-strftime@0.5.0 test\n> jasmine-node spec\n\nFile: /usr/local/npm/spec is missing.\n\n",
        "no_tests_detected",
    ),
    ("zero_passing", "0 passing (2ms)\n", "no_tests_detected"),
    ("zero_tests", "Tests: 0 tests\n", "no_tests_detected"),
    ("zero_assertions", "0 assertions, 0 failures\n", "no_tests_detected"),
    ("pytest_no_tests_ran", "no tests ran in 0.01s\n", "no_tests_detected"),
    ("pytest_collected_zero", "collected 0 items\n\nno tests ran\n", "no_tests_detected"),
    ("unittest_ran_zero", "Ran 0 tests in 0.001s\n\nOK\n", "no_tests_detected"),
    ("pytest_zero_passed", "0 passed in 0.01s\n", "no_tests_detected"),
    ("jasmine_zero_specs", "0 specs, 0 failures\n", "no_tests_detected"),
    ("jest_no_tests_found", "No tests found, exiting with code 0\n", "no_tests_detected"),
    ("jest_no_test_files_found", "No test files found\n", "no_tests_detected"),
    ("ansi_colored", "\x1b[31;1mNo tests found\x1b[0m\n", "no_tests_detected"),
    ("whitespace_around", "  \n\t  No   TESTS   FOUND \n\n", "no_tests_detected"),
    ("empty_output", "", "empty_output"),
    ("whitespace_only_output", "   \n\t  \n", "empty_output"),
    ("ansi_only_output", "\x1b[0m\x1b[32m\x1b[0m\n", "empty_output"),
]


@pytest.mark.parametrize(
    "name,log,expected_reason", NO_TEST_OUTPUTS, ids=[c[0] for c in NO_TEST_OUTPUTS]
)
def test_detect_no_test_output_signatures(name, log, expected_reason):
    verdict = detect_no_test_output(log)
    assert verdict is not None
    reason, evidence = verdict
    assert reason == expected_reason
    assert evidence


VALID_OUTPUTS = [
    "42 tests, 54 assertions, 0 failures, 0 skipped",
    "47 passing",
    "297 passed",
    "probe ok",
    "10 passed, 0 failed",
    "42 tests, 0 tests failed",
    "42 tests, 0 failures, 0 skipped",
    "server listening on :8080\nready\n",
    "1 test, 0 failures",
    "\x1b[32m42 tests, 54 assertions, 0 failures\x1b[0m",
]


@pytest.mark.parametrize("log", VALID_OUTPUTS)
def test_detect_no_test_output_accepts_valid_results(log):
    assert detect_no_test_output(log) is None


def _fake_proc(returncode: int, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(["docker", "run"], returncode, stdout=stdout, stderr=stderr)


@pytest.mark.parametrize(
    "name,log,expected_reason", NO_TEST_OUTPUTS, ids=[c[0] for c in NO_TEST_OUTPUTS]
)
def test_functional_probe_fails_exit_zero_without_tests(
    monkeypatch, name, log, expected_reason
):
    monkeypatch.setattr(
        "dockweaver.validate.run_cmd",
        lambda *a, **k: _fake_proc(0, log, ""),
    )
    result = functional_probe("img", "npm test")
    assert result.passed is False
    assert result.exit_code == 0
    assert result.reason == expected_reason
    assert result.evidence
    data = result.to_dict()
    assert data["passed"] is False
    assert data["reason"] == expected_reason
    assert data["evidence"], "evidence should be recorded in validation.json"


@pytest.mark.parametrize("log", VALID_OUTPUTS)
def test_functional_probe_accepts_valid_exit_zero(monkeypatch, log):
    monkeypatch.setattr(
        "dockweaver.validate.run_cmd",
        lambda *a, **k: _fake_proc(0, log, ""),
    )
    result = functional_probe("img", "npm test")
    assert result.passed is True
    assert result.exit_code == 0
    assert result.reason is None
    assert result.evidence is None


def test_functional_probe_output_can_be_on_stderr(monkeypatch):
    monkeypatch.setattr(
        "dockweaver.validate.run_cmd",
        lambda *a, **k: _fake_proc(0, "", "File: /usr/local/npm/spec is missing.\n"),
    )
    result = functional_probe("img", "npm test")
    assert result.passed is False
    assert result.reason == "no_tests_detected"


def test_functional_probe_nonzero_exit_records_reason(monkeypatch):
    monkeypatch.setattr(
        "dockweaver.validate.run_cmd",
        lambda *a, **k: _fake_proc(1, "42 tests, 54 assertions, 1 failure\n", ""),
    )
    result = functional_probe("img", "npm test")
    assert result.passed is False
    assert result.exit_code == 1
    assert result.reason == "unexpected_exit_code"
    assert "expected=0" in (result.evidence or "")


def test_probe_result_to_dict_keeps_legacy_fields():
    data = ProbeResult(passed=True, exit_code=0, log="ok\n", duration_s=0.2).to_dict()
    assert data["passed"] is True
    assert data["exit_code"] == 0
    assert data["duration_s"] == 0.2
    assert data["timed_out"] is False
    assert data["log_tail"] == "ok\n"
    assert data["reason"] is None
    assert data["evidence"] is None
    assert data["test_counts"] is None


PARSED_COUNTS_CASES = [
    (
        "pytest_collected_and_passed",
        "collected 2 items\n\ntest_a.py ..\n2 passed in 0.01s",
        {
            "source": "pytest",
            "tests": 2,
            "passed": 2,
            "failed": None,
            "skipped": None,
            "assertions": None,
        },
    ),
    (
        "pytest_tests_collected",
        "5 tests collected in 0.02s",
        {"source": "pytest", "tests": 5, "passed": None},
    ),
    (
        "pytest_passed_short",
        "297 passed",
        {"source": "pytest", "tests": 297, "passed": 297},
    ),
    (
        "pytest_mixed",
        "3 passed, 1 failed, 2 skipped in 0.10s",
        {"source": "pytest", "tests": 6, "passed": 3, "failed": 1, "skipped": 2},
    ),
    (
        "unittest_ok",
        "Ran 3 tests in 0.002s\n\nOK",
        {"source": "unittest", "tests": 3, "passed": 3, "failed": 0},
    ),
    (
        "unittest_failed",
        "Ran 3 tests in 0.002s\n\nFAILED (failures=1, errors=1)",
        {"source": "unittest", "tests": 3, "failed": 2},
    ),
    (
        "mocha_passing",
        "47 passing",
        {"source": "mocha", "tests": 47, "passed": 47},
    ),
    (
        "mocha_mixed",
        "3 passing, 1 failing, 2 pending",
        {"source": "mocha", "tests": 6, "passed": 3, "failed": 1, "skipped": 2},
    ),
    (
        "jasmine_specs",
        "3 specs, 1 failure",
        {"source": "jasmine", "tests": 3, "failed": 1},
    ),
    (
        "jest_counts",
        "Tests:       1 failed, 2 passed, 3 total",
        {"source": "jest", "tests": 3, "passed": 2, "failed": 1},
    ),
    (
        "generic_assertions",
        "42 tests, 54 assertions, 0 failures, 0 skipped",
        {
            "source": "generic",
            "tests": 42,
            "assertions": 54,
            "failed": 0,
            "skipped": 0,
        },
    ),
    (
        "generic_tests_failed",
        "42 tests, 0 tests failed",
        {"source": "generic", "tests": 42, "failed": 0},
    ),
    (
        "ansi_whitespace",
        "\x1b[32m  42 tests,  54 assertions,\n0 failures \x1b[0m",
        {"source": "generic", "tests": 42, "assertions": 54, "failed": 0},
    ),
]


@pytest.mark.parametrize(
    "name,log,expected",
    PARSED_COUNTS_CASES,
    ids=[c[0] for c in PARSED_COUNTS_CASES],
)
def test_parse_test_counts_recognizes_runner_summaries(name, log, expected):
    counts = parse_test_counts(log)
    assert counts is not None
    for key, value in expected.items():
        assert counts[key] == value, f"{key}: {counts}"
    assert counts["raw"]


@pytest.mark.parametrize(
    "log",
    [
        "probe ok",
        "server listening on :8080\nready\n",
        "",
        "   \n\t  \n",
        "\x1b[0m\n",
    ],
)
def test_parse_test_counts_returns_none_without_numeric_summary(log):
    assert parse_test_counts(log) is None


ZERO_COUNT_OUTPUTS = [
    ("zero_tests", "0 tests"),
    ("zero_passing", "0 passing (2ms)"),
    ("zero_specs", "0 specs, 0 failures"),
    ("ran_zero_tests", "Ran 0 tests in 0.001s\n\nOK"),
    ("collected_zero", "collected 0 items"),
    ("zero_passed", "0 passed in 0.01s"),
    ("zero_assertions", "0 assertions"),
]


@pytest.mark.parametrize(
    "name,log", ZERO_COUNT_OUTPUTS, ids=[c[0] for c in ZERO_COUNT_OUTPUTS]
)
def test_functional_probe_fails_zero_counts_even_with_exit_zero(
    monkeypatch, name, log
):
    counts = parse_test_counts(log)
    assert counts is not None
    assert any(counts[key] == 0 for key in ("tests", "passed", "assertions"))
    monkeypatch.setattr(
        "dockweaver.validate.run_cmd",
        lambda *a, **k: _fake_proc(0, log, ""),
    )
    result = functional_probe("img", "npm test")
    assert result.passed is False
    assert result.exit_code == 0
    assert result.reason == "no_tests_detected"
    assert counts["raw"] in (result.evidence or "")
    assert result.test_counts == counts
    data = result.to_dict()
    assert data["test_counts"] == counts
    assert data["reason"] == "no_tests_detected"


VALID_COUNT_OUTPUTS = [
    ("42 tests, 54 assertions, 0 failures", 42, 54),
    ("47 passing", 47, None),
    ("297 passed", 297, None),
]


@pytest.mark.parametrize(
    "log,expected_tests,expected_assertions", VALID_COUNT_OUTPUTS
)
def test_functional_probe_accepts_valid_counts(
    monkeypatch, log, expected_tests, expected_assertions
):
    monkeypatch.setattr(
        "dockweaver.validate.run_cmd",
        lambda *a, **k: _fake_proc(0, log, ""),
    )
    result = functional_probe("img", "npm test")
    assert result.passed is True
    assert result.reason is None
    assert result.evidence is None
    assert result.test_counts is not None
    assert result.test_counts["tests"] == expected_tests
    assert result.test_counts["assertions"] == expected_assertions
    assert result.to_dict()["test_counts"] == result.test_counts


def test_functional_probe_custom_probe_without_counts_still_passes(monkeypatch):
    monkeypatch.setattr(
        "dockweaver.validate.run_cmd",
        lambda *a, **k: _fake_proc(0, "probe ok\n", ""),
    )
    result = functional_probe("img", "sh -c \"python -c \\\"print('probe ok')\\\"\"")
    assert result.passed is True
    assert result.test_counts is None
    assert result.to_dict()["test_counts"] is None


def test_probe_result_test_counts_persist_in_validation_json(tmp_path):
    log = "42 tests, 54 assertions, 0 failures\n"
    counts = parse_test_counts(log)
    assert counts is not None
    payload = ProbeResult(
        passed=True,
        exit_code=0,
        log=log,
        duration_s=0.1,
        test_counts=counts,
    ).to_dict()
    path = tmp_path / "validation.json"
    path.write_text(json.dumps({"functional": payload}), encoding="utf-8")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["functional"]["test_counts"] == counts
    assert loaded["functional"]["test_counts"]["tests"] == 42
    assert loaded["functional"]["test_counts"]["assertions"] == 54
