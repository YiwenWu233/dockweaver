"""Tests for the keyless ``dweaver check`` CI gate (mocked Docker, no LLM)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from dockweaver.cli import _check_exit_code, build_parser, main

REPO_ROOT = Path(__file__).resolve().parents[1]


def _repo(tmp_path: Path, *, dockerfile: str | None = "FROM alpine:3.20\nCMD true\n", tests: bool = True) -> Path:
    src = tmp_path / "widget"
    src.mkdir(parents=True, exist_ok=True)
    if dockerfile is not None:
        (src / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    if tests:
        (src / "package.json").write_text(
            json.dumps({"name": "widget", "scripts": {"test": "mocha"}}),
            encoding="utf-8",
        )
    return src


def _fake_result(
    status: str,
    *,
    probe: str | None,
    functional_reason: str | None = None,
    functional_evidence: str | None = None,
) -> dict:
    build_ok = status in {"functional_verified", "runtime_verified", "build_only"}
    smoke_ok = status in {"functional_verified", "runtime_verified"}
    if probe is None:
        func_passed = None
        validation_status = "runtime_verified" if smoke_ok else "build_only"
    else:
        func_passed = status == "functional_verified"
        validation_status = status
    if status == "failed":
        validation_status = "failed"
    dockerfile = "FROM alpine:3.20\nCMD true\n"
    validation = {
        "smoke": {
            "passed": smoke_ok,
            "still_running": False,
            "exit_code": 0 if smoke_ok else 2,
            "duration_s": 0.1,
            "mode": "either",
            "logs_tail": "ok\n",
        },
        "runtime_success": smoke_ok,
        "static": {
            "available": True,
            "match": True,
            "checks": {"entrypoint": True, "cmd": True},
            "env_diff": {},
        },
        "static_match": True,
        "functional": (
            {
                "passed": func_passed,
                "exit_code": 0 if func_passed else 1,
                "duration_s": 0.1,
                "timed_out": False,
                "log_tail": "tests ok\n" if func_passed else "tests failed\n",
                "reason": None if func_passed else functional_reason,
                "evidence": None if func_passed else functional_evidence,
            }
            if probe is not None
            else None
        ),
        "validated": bool(build_ok and smoke_ok),
        "verification_passed": bool(status in {"functional_verified", "runtime_verified"}),
    }
    if probe is not None:
        validation["functional_passed"] = bool(func_passed)
    attempt = {
        "round": 1,
        "source": "existing",
        "dockerfile": dockerfile,
        "dockerfile_sha256": "a" * 64,
        "build": {
            "success": build_ok,
            "exit_code": 0 if build_ok else 1,
            "duration_s": 0.1,
            "error": "" if build_ok else "build failed",
            "log_tail": "#1 build ok\n" if build_ok else "build failed\n",
            "image_tag": "img-r1",
            "command": ["docker", "build"],
        },
    }
    if build_ok:
        attempt["validation"] = validation
        attempt["hadolint"] = {"total": 0, "by_severity": {}}
        attempt["image"] = {"size_mb": 5.0, "layers": 1}
    result = {
        "repo_id": "widget",
        "repo_url": "https://github.com/acme/widget",
        "language": "Node.js",
        "method": "dweaver",
        "model": None,
        "run_id": "check",
        "commit": None,
        "status": status,
        "mode": "use_existing",
        "original_dockerfile_present": True,
        "build_success": build_ok,
        "runtime_success": smoke_ok,
        "functional_success": func_passed,
        "verification_success": bool(status in {"functional_verified", "runtime_verified"}),
        "debug_rounds": 1,
        "llm": {"model": None, "calls": 0, "prompt_tokens": 0, "completion_tokens": 0},
        "llm_required": False,
        "llm_skipped": [],
        "errors": [],
        "attempts": [attempt],
        "validation": validation if build_ok else None,
    }
    return result


def _install_fake(
    monkeypatch,
    *,
    status: str,
    captured: dict,
    functional_reason: str | None = None,
    functional_evidence: str | None = None,
) -> None:
    def fake_run_repo(record, cfg, llm_config, kg, **kwargs):
        captured.update(
            {
                "record": record,
                "cfg": cfg,
                "llm_config": llm_config,
                "kg": kg,
                "kwargs": kwargs,
            }
        )
        probe = record.extra.get("functional_probe")
        result = _fake_result(
            status,
            probe=probe,
            functional_reason=functional_reason,
            functional_evidence=functional_evidence,
        )
        result["repo_id"] = record.id
        result["repo_url"] = record.repo_url
        result["commit"] = record.commit
        result["language"] = record.language
        result["functional_probe"] = probe
        result["functional_probe_source"] = record.extra.get("functional_probe_source")
        result["functional_probe_rule"] = record.extra.get("functional_probe_rule")
        result["functional_probe_evidence"] = record.extra.get("functional_probe_evidence")
        result["functional_probe_reason"] = record.extra.get("functional_probe_reason")
        result["existing_dockerfile"] = record.extra.get("existing_dockerfile")
        run_dir = Path(kwargs["out_root"]) / record.id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return result

    monkeypatch.setattr("dockweaver.cli.run_repo", fake_run_repo)


def _clear_keys(monkeypatch):
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def test_check_parser_defaults_and_help():
    parser = build_parser()
    args = parser.parse_args(["check", "some/repo"])
    assert args.command == "check"
    assert args.source == "some/repo"
    assert args.out == "check_runs"
    assert args.commit is None
    assert args.functional_probe is None
    assert args.no_functional_probe is False
    assert args.require_functional is False
    assert args.kg is None
    assert args.json is False
    flagged = parser.parse_args(
        [
            "check",
            "some/repo",
            "--out",
            "out",
            "--commit",
            "abc1234",
            "--functional-probe",
            "npm test",
            "--require-functional",
            "--json",
        ]
    )
    assert flagged.out == "out"
    assert flagged.commit == "abc1234"
    assert flagged.functional_probe == "npm test"
    assert flagged.require_functional is True
    assert flagged.json is True
    sub_action = next(a for a in parser._actions if a.dest == "command")
    help_text = sub_action.choices["check"].format_help()
    assert "--require-functional" in help_text
    assert "--json" in help_text
    assert "exit" in help_text.lower()
    gen_help = " ".join(sub_action.choices["generate"].format_help().split())
    assert "--optimize" in gen_help
    assert "without an LLM API key" in gen_help


def test_check_functional_verified_exit_0_keyless_layout(tmp_path: Path, monkeypatch, capsys):
    src = _repo(tmp_path)
    out = tmp_path / "check_out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(monkeypatch, status="functional_verified", captured=captured)
    code = main(["check", str(src), "--out", str(out)])
    assert code == 0
    out_text = capsys.readouterr().out
    assert "[dweaver check]" in out_text
    assert "exit_code=0" in out_text
    # No LLM: llm_config is None, no LLM/repair, single attempt.
    assert captured["llm_config"] is None
    assert captured["kg"] is None
    assert captured["cfg"].max_rounds == 1
    assert captured["cfg"].repair_on_validation is False
    assert captured["cfg"].mode == "use_existing"
    assert captured["cfg"].optimize is False
    assert captured["record"].extra["functional_probe"] == "npm test"
    assert captured["record"].extra["functional_probe_source"] == "auto"
    # Normal run layout: command.txt, run_meta.json, report.html, runs/<repo>/result.json
    assert (out / "command.txt").is_file()
    assert "dweaver check" in (out / "command.txt").read_text(encoding="utf-8")
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["mode"] == "use_existing"
    assert meta["check"]["llm_free"] is True
    assert meta["check"]["exit_code"] == 0
    assert meta["llm"]["configured"] is False
    assert meta["llm"]["used"] is False
    assert meta["functional_probe"] == "npm test"
    assert meta["functional_probe_source"] == "auto"
    assert meta["result"]["initial_source"] == "existing"
    assert meta["result"]["llm_required"] is False
    run_dir = out / "runs" / "widget"
    assert (run_dir / "result.json").is_file()
    assert (out / "report.html").is_file()
    report = (out / "report.html").read_text(encoding="utf-8")
    assert "DockWeaver report" in report
    assert "dweaver check" in report


def test_check_runtime_verified_exit_0_without_probe(tmp_path: Path, monkeypatch):
    src = _repo(tmp_path, tests=False)
    out = tmp_path / "check_out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(monkeypatch, status="runtime_verified", captured=captured)
    code = main(["check", str(src), "--out", str(out)])
    assert code == 0
    assert captured["record"].extra["functional_probe"] is None
    assert captured["record"].extra["functional_probe_source"] == "auto"
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "runtime_verified"
    assert meta["check"]["exit_code"] == 0
    assert "no functional probe required" in meta["check"]["reason"]


def test_check_require_functional_no_probe_exit_2(tmp_path: Path, monkeypatch, capsys):
    src = _repo(tmp_path, tests=False)
    out = tmp_path / "check_out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(monkeypatch, status="runtime_verified", captured=captured)
    code = main(["check", str(src), "--out", str(out), "--require-functional"])
    assert code == 2
    err = capsys.readouterr().err
    assert "no functional probe" in err
    assert "--require-functional" in err
    assert captured == {}


def test_check_build_only_failure_exit_1_and_require_functional_exit_2(tmp_path: Path, monkeypatch):
    src = _repo(tmp_path)
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(monkeypatch, status="build_only", captured=captured)
    out1 = tmp_path / "check_out1"
    code = main(["check", str(src), "--out", str(out1)])
    assert code == 1
    meta = json.loads((out1 / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "build_only"
    assert meta["check"]["exit_code"] == 1
    assert (out1 / "report.html").is_file()

    out2 = tmp_path / "check_out2"
    code = main(["check", str(src), "--out", str(out2), "--require-functional"])
    assert code == 2
    meta2 = json.loads((out2 / "run_meta.json").read_text(encoding="utf-8"))
    assert meta2["status"] == "build_only"
    assert meta2["check"]["exit_code"] == 2
    assert "functional verification did not pass" in meta2["check"]["reason"]


def test_check_no_test_l2_output_exit_1_and_require_functional_exit_2(
    tmp_path: Path, monkeypatch
):
    src = _repo(tmp_path)
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(
        monkeypatch,
        status="build_only",
        captured=captured,
        functional_reason="no_tests_detected",
        functional_evidence="File: /usr/local/npm/spec is missing.",
    )
    out1 = tmp_path / "check_out1"
    code = main(["check", str(src), "--out", str(out1)])
    assert code == 1  # exit-0 no-test probe must NOT pass the gate
    meta = json.loads((out1 / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "build_only"
    assert meta["check"]["exit_code"] == 1
    assert "no_tests_detected" in meta["check"]["reason"]
    result = json.loads((out1 / "runs" / "widget" / "result.json").read_text(encoding="utf-8"))
    functional = result["validation"]["functional"]
    assert functional["passed"] is False
    assert functional["reason"] == "no_tests_detected"
    report = (out1 / "report.html").read_text(encoding="utf-8")
    assert "reason: no_tests_detected" in report

    out2 = tmp_path / "check_out2"
    code = main(["check", str(src), "--out", str(out2), "--require-functional"])
    assert code == 2
    meta2 = json.loads((out2 / "run_meta.json").read_text(encoding="utf-8"))
    assert meta2["status"] == "build_only"
    assert meta2["check"]["exit_code"] == 2
    assert "no_tests_detected" in meta2["check"]["reason"]


def test_check_failed_build_exit_1(tmp_path: Path, monkeypatch):
    src = _repo(tmp_path)
    out = tmp_path / "check_out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(monkeypatch, status="failed", captured=captured)
    code = main(["check", str(src), "--out", str(out)])
    assert code == 1
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["status"] == "failed"
    assert meta["check"]["exit_code"] == 1
    assert "build failed" in meta["check"]["reason"]


def test_check_missing_dockerfile_exit_2(tmp_path: Path, monkeypatch, capsys):
    src = _repo(tmp_path, dockerfile=None)
    out = tmp_path / "check_out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(monkeypatch, status="runtime_verified", captured=captured)
    code = main(["check", str(src), "--out", str(out)])
    assert code == 2
    err = capsys.readouterr().err
    assert "no Dockerfile or Containerfile found" in err
    assert captured == {}


def test_check_invalid_source_and_docker_unavailable_exit_2(tmp_path: Path, monkeypatch, capsys):
    _clear_keys(monkeypatch)
    code = main(["check", str(tmp_path / "does-not-exist"), "--out", str(tmp_path / "o1")])
    assert code == 2
    err = capsys.readouterr().err
    assert "neither a URL nor an existing path" in err

    src = _repo(tmp_path)
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: False)
    code = main(["check", str(src), "--out", str(tmp_path / "o2")])
    assert code == 2
    err = capsys.readouterr().err
    assert "Docker" in err


def test_check_json_summary_is_machine_readable(tmp_path: Path, monkeypatch, capsys):
    src = _repo(tmp_path)
    out = tmp_path / "check_out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(monkeypatch, status="functional_verified", captured=captured)
    code = main(["check", str(src), "--out", str(out), "--json"])
    assert code == 0
    captured_out = capsys.readouterr()
    summary = json.loads(captured_out.out)
    assert summary["check"] == "dweaver check"
    assert summary["status"] == "functional_verified"
    assert summary["exit_code"] == 0
    assert summary["functional_probe"] == "npm test"
    assert Path(summary["result_path"]).is_file()
    assert Path(summary["report_path"]).is_file()
    assert "[dweaver check]" in captured_out.err


def test_check_nonempty_out_uses_sibling_unless_force(tmp_path: Path, monkeypatch):
    src = _repo(tmp_path)
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    captured: dict = {}
    _install_fake(monkeypatch, status="functional_verified", captured=captured)
    out = tmp_path / "check_out"
    out.mkdir()
    (out / "keep.txt").write_text("keep\n", encoding="utf-8")
    code = main(["check", str(src), "--out", str(out), "--json"])
    assert code == 0
    assert (out / "keep.txt").read_text(encoding="utf-8") == "keep\n"
    siblings = sorted(tmp_path.glob("check_out-*"))
    assert len(siblings) == 1
    assert (siblings[0] / "report.html").is_file()

    code = main(["check", str(src), "--out", str(out), "--force", "--json"])
    assert code == 0
    assert (out / "report.html").is_file()
    assert (out / "runs" / "widget" / "result.json").is_file()


def test_check_exit_code_helper_edges():
    assert _check_exit_code({"status": "functional_verified"}, True)[0] == 0
    # A status label must not override an explicit L2 failure (exit-0 no-test).
    no_test = {
        "status": "functional_verified",
        "validation": {
            "functional": {"passed": False, "reason": "no_tests_detected"}
        },
    }
    assert _check_exit_code(no_test, False)[0] == 1
    assert "no_tests_detected" in _check_exit_code(no_test, False)[1]
    assert _check_exit_code(no_test, True)[0] == 2
    build_only_no_test = {
        "status": "build_only",
        "validation": {
            "functional": {"passed": False, "reason": "no_tests_detected"}
        },
    }
    assert _check_exit_code(build_only_no_test, False)[0] == 1
    assert "no_tests_detected" in _check_exit_code(build_only_no_test, False)[1]
    assert _check_exit_code(build_only_no_test, True)[0] == 2
    assert _check_exit_code({"status": "runtime_verified"}, False)[0] == 0
    assert _check_exit_code({"status": "runtime_verified"}, True)[0] == 2
    assert _check_exit_code({"status": "build_only", "validation": {"functional": None}}, False)[0] == 1
    assert _check_exit_code({"status": "build_only", "validation": {"functional": None}}, True)[0] == 2
    assert _check_exit_code({"status": "build_only", "validation": {"functional": {"passed": False}}}, False)[0] == 1
    assert _check_exit_code({"status": "failed"}, True)[0] == 1
    assert _check_exit_code({"status": "error"}, False)[0] == 1
