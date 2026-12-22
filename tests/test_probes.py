"""Tests for deterministic L2 functional-probe detection and CLI wiring."""
from __future__ import annotations

import json
from pathlib import Path

from dockweaver.cli import main
from dockweaver.oracles import detect_functional_probe
from dockweaver.report import generate_report

from test_report import make_run


def _repo(tmp_path: Path, name: str = "repo") -> Path:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    return root


# ---------------------------------------------------------------------------
# Detection rules (no network / Docker / LLM)
# ---------------------------------------------------------------------------


def test_detects_node_package_json_test_script(tmp_path: Path):
    repo = _repo(tmp_path)
    (repo / "package.json").write_text(
        json.dumps({"name": "widget", "scripts": {"test": "mocha spec"}}),
        encoding="utf-8",
    )
    result = detect_functional_probe(repo, language="Node.js")
    assert result["command"] == "npm test"
    assert result["source"] == "auto"
    assert result["evidence"] == "package.json:scripts.test"
    assert result["rule"]
    assert "package.json" in result["reason"]

    # Without a language hint the manifest is still enough.
    assert detect_functional_probe(repo)["command"] == "npm test"


def test_node_placeholder_or_missing_test_script_is_ignored(tmp_path: Path):
    for name, script in [
        ("placeholder", 'echo "Error: no test specified" && exit 1'),
        ("empty", "   "),
        ("none", None),
    ]:
        repo = _repo(tmp_path, name)
        pkg: dict = {"name": name}
        if script is not None:
            pkg["scripts"] = {"test": script}
        (repo / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
        result = detect_functional_probe(repo, language="Node.js")
        assert result["command"] is None, name
        assert result["source"] == "auto"
        assert result["reason"] == "no recognized tests"


def test_detects_python_pytest_variants(tmp_path: Path):
    # pytest.ini
    repo = _repo(tmp_path, "ini")
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Python")
    assert result["command"] == "python -m pytest -q"
    assert result["source"] == "auto"
    assert result["evidence"].startswith("pytest.ini;")
    assert result["rule"] == "python-pytest"

    # pyproject [tool.pytest.ini_options] + *_test.py
    repo = _repo(tmp_path, "pyproject")
    (repo / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\nminversion = '7.0'\n", encoding="utf-8"
    )
    (repo / "tests").mkdir()
    (repo / "tests" / "app_test.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Python")
    assert result["command"] == "python -m pytest -q"
    assert "pyproject.toml:[tool.pytest.ini_options]" in result["evidence"]

    # setup.cfg
    repo = _repo(tmp_path, "setupcfg")
    (repo / "setup.cfg").write_text("[tool:pytest]\naddopts = -q\n", encoding="utf-8")
    (repo / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Python")
    assert result["command"] == "python -m pytest -q"
    assert "setup.cfg:[tool:pytest]" in result["evidence"]

    # requirements.txt mentioning pytest
    repo = _repo(tmp_path, "requirements")
    (repo / "requirements.txt").write_text("pytest>=8\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Python")
    assert result["command"] == "python -m pytest -q"
    assert "requirements.txt:pytest" in result["evidence"]


def test_python_unittest_fallback_and_conservative_none(tmp_path: Path):
    repo = _repo(tmp_path, "unittest")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
        encoding="utf-8",
    )
    result = detect_functional_probe(repo, language="Python")
    assert result["command"] == "python -m unittest discover -q"
    assert result["rule"] == "python-unittest"
    assert "test_app.py" in result["evidence"]

    # pytest-style test file without any pytest configuration: do not guess.
    repo = _repo(tmp_path, "pytest_style_no_config")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    result = detect_functional_probe(repo, language="Python")
    assert result["command"] is None
    assert result["reason"] == "no recognized tests"

    # No tests at all: never guess even when pytest is configured.
    repo = _repo(tmp_path, "pytest_no_tests")
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (repo / "app.py").write_text("print('hi')\n", encoding="utf-8")
    assert detect_functional_probe(repo, language="Python")["command"] is None


def test_detects_go_and_requires_test_files(tmp_path: Path):
    repo = _repo(tmp_path, "go")
    (repo / "go.mod").write_text("module example.com/app\n", encoding="utf-8")
    (repo / "pkg").mkdir()
    (repo / "pkg" / "log_test.go").write_text("package pkg\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Go")
    assert result["command"] == "go test ./..."
    assert result["source"] == "auto"
    assert "go.mod" in result["evidence"]
    assert "log_test.go" in result["evidence"]

    repo = _repo(tmp_path, "go_no_tests")
    (repo / "go.mod").write_text("module example.com/app\n", encoding="utf-8")
    (repo / "main.go").write_text("package main\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Go")
    assert result["command"] is None
    assert result["reason"] == "no recognized tests"


def test_detects_java_maven_and_gradle(tmp_path: Path):
    repo = _repo(tmp_path, "maven")
    (repo / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    test_dir = repo / "src" / "test" / "java"
    test_dir.mkdir(parents=True)
    (test_dir / "AppTest.java").write_text("class AppTest {}\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Java")
    assert result["command"] == "mvn -B test"
    assert result["source"] == "auto"
    assert "pom.xml" in result["evidence"]
    assert "src/test" in result["evidence"]

    repo = _repo(tmp_path, "gradle")
    (repo / "build.gradle.kts").write_text("plugins {}\n", encoding="utf-8")
    test_dir = repo / "src" / "test" / "kotlin"
    test_dir.mkdir(parents=True)
    (test_dir / "AppTest.kt").write_text("class AppTest\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Java")
    assert result["command"] == "gradle test"

    (repo / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Java")
    assert result["command"] == "./gradlew test"
    assert "gradlew" in result["evidence"]

    # Java manifest but no src/test: do not guess.
    repo = _repo(tmp_path, "maven_no_tests")
    (repo / "pom.xml").write_text("<project/>\n", encoding="utf-8")
    result = detect_functional_probe(repo, language="Java")
    assert result["command"] is None


def test_no_recognized_tests_and_makefile_fallback(tmp_path: Path):
    repo = _repo(tmp_path, "plain")
    (repo / "README.md").write_text("# nothing\n", encoding="utf-8")
    result = detect_functional_probe(repo)
    assert result == {
        "command": None,
        "source": "auto",
        "rule": None,
        "evidence": None,
        "reason": "no recognized tests",
    }

    # Missing directory is handled gracefully too.
    assert detect_functional_probe(tmp_path / "missing")["command"] is None

    # Makefile test target is only used when no language-specific probe matched.
    repo = _repo(tmp_path, "make")
    (repo / "Makefile").write_text("build:\n\techo build\ntest:\n\techo ok\n", encoding="utf-8")
    result = detect_functional_probe(repo)
    assert result["command"] == "make test"
    assert result["evidence"] == "Makefile:test"


# ---------------------------------------------------------------------------
# CLI wiring: auto detection, explicit override, disable flag
# ---------------------------------------------------------------------------


def _fake_run_repo(monkeypatch, captured):
    def fake(record, cfg, llm_config, kg, **kwargs):
        captured.update({"record": record, "cfg": cfg, "kwargs": kwargs})
        return {
            "repo_id": record.id,
            "status": "runtime_verified",
            "mode": record.extra.get("mode"),
            "existing_dockerfile": record.extra.get("existing_dockerfile"),
            "functional_probe": record.extra.get("functional_probe"),
            "functional_probe_source": record.extra.get("functional_probe_source"),
            "functional_probe_rule": record.extra.get("functional_probe_rule"),
            "functional_probe_evidence": record.extra.get("functional_probe_evidence"),
            "functional_probe_reason": record.extra.get("functional_probe_reason"),
            "build_success": True,
            "runtime_success": True,
            "functional_success": None,
            "verification_success": True,
            "debug_rounds": 1,
            "llm": {"model": "test", "calls": 0, "prompt_tokens": 0, "completion_tokens": 0},
            "attempts": [{"round": 1, "source": "existing"}],
        }

    monkeypatch.setattr("dockweaver.cli.run_repo", fake)


def _node_repo(tmp_path: Path) -> Path:
    src = tmp_path / "widget"
    src.mkdir()
    (src / "Dockerfile").write_text("FROM node:20-alpine\n", encoding="utf-8")
    (src / "package.json").write_text(
        json.dumps({"name": "widget", "scripts": {"test": "mocha"}}),
        encoding="utf-8",
    )
    return src


def test_cli_generate_auto_detects_functional_probe(tmp_path: Path, monkeypatch, capsys):
    src = _node_repo(tmp_path)
    out = tmp_path / "out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    captured: dict = {}
    _fake_run_repo(monkeypatch, captured)
    code = main(["generate", str(src), "--out", str(out), "--no-kg", "--no-report"])
    assert code == 0
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["functional_probe"] == "npm test"
    assert meta["functional_probe_source"] == "auto"
    assert meta["functional_probe_rule"] == "node-package-json-scripts-test"
    assert meta["functional_probe_evidence"] == "package.json:scripts.test"
    assert "package.json" in meta["functional_probe_reason"]
    assert meta["probe"]["functional_probe"] == "npm test"
    assert meta["probe"]["functional_probe_source"] == "auto"
    assert meta["result"]["functional_probe"] == "npm test"
    assert meta["result"]["functional_probe_source"] == "auto"
    extra = captured["record"].extra
    assert extra["functional_probe"] == "npm test"
    assert extra["functional_probe_source"] == "auto"
    assert extra["functional_probe_rule"] == "node-package-json-scripts-test"
    assert extra["functional_probe_evidence"] == "package.json:scripts.test"
    assert "functional_probe=npm test" in capsys.readouterr().out


def test_cli_generate_explicit_probe_overrides_detection(tmp_path: Path, monkeypatch):
    src = _node_repo(tmp_path)
    out = tmp_path / "out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    captured: dict = {}
    _fake_run_repo(monkeypatch, captured)
    code = main(
        [
            "generate",
            str(src),
            "--out",
            str(out),
            "--no-kg",
            "--no-report",
            "--functional-probe",
            "custom-test-cmd --flag",
        ]
    )
    assert code == 0
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["functional_probe"] == "custom-test-cmd --flag"
    assert meta["functional_probe_source"] == "user"
    assert meta["functional_probe_rule"] == "user"
    assert meta["functional_probe_evidence"] == "cli:--functional-probe"
    assert meta["probe"]["functional_probe"] == "custom-test-cmd --flag"
    assert captured["record"].extra["functional_probe"] == "custom-test-cmd --flag"
    assert captured["record"].extra["functional_probe_source"] == "user"


def test_cli_generate_no_functional_probe_disables_auto(tmp_path: Path, monkeypatch):
    src = _node_repo(tmp_path)
    out = tmp_path / "out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    captured: dict = {}
    _fake_run_repo(monkeypatch, captured)
    code = main(
        [
            "generate",
            str(src),
            "--out",
            str(out),
            "--no-kg",
            "--no-report",
            "--no-functional-probe",
        ]
    )
    assert code == 0
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["functional_probe"] is None
    assert meta["functional_probe_source"] == "disabled"
    assert meta["functional_probe_rule"] is None
    assert meta["functional_probe_evidence"] is None
    assert "--no-functional-probe" in meta["functional_probe_reason"]
    assert captured["record"].extra["functional_probe"] is None
    assert captured["record"].extra["functional_probe_source"] == "disabled"


def test_cli_parser_functional_probe_flags():
    from dockweaver.cli import build_parser

    parser = build_parser()
    default = parser.parse_args(["generate", "src", "--out", "out"])
    assert default.functional_probe is None
    assert default.no_functional_probe is False
    disabled = parser.parse_args(
        ["generate", "src", "--out", "out", "--no-functional-probe"]
    )
    assert disabled.no_functional_probe is True
    sub_action = next(a for a in parser._actions if a.dest == "command")
    gen_help = sub_action.choices["generate"].format_help()
    assert "--no-functional-probe" in gen_help
    assert "auto-detected" in gen_help


def test_report_shows_auto_detected_probe_and_evidence(tmp_path: Path):
    out = make_run(tmp_path)
    run = out / "runs" / "acme__widget"
    meta_path = out / "run_meta.json"
    result_path = run / "result.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    result = json.loads(result_path.read_text(encoding="utf-8"))
    probe_fields = {
        "functional_probe": "npm test",
        "functional_probe_source": "auto",
        "functional_probe_rule": "node-package-json-scripts-test",
        "functional_probe_evidence": "package.json:scripts.test",
        "functional_probe_reason": "auto-detected from package.json scripts.test",
    }
    meta.update(probe_fields)
    meta["probe"] = {**probe_fields, "runtime_mode": "either"}
    result.update(probe_fields)
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    result_path.write_text(json.dumps(result), encoding="utf-8")
    html = generate_report(out).read_text(encoding="utf-8")
    assert "npm test" in html
    assert "Functional probe source" in html
    assert "auto" in html
    assert "node-package-json-scripts-test" in html
    assert "package.json:scripts.test" in html
    assert "auto-detected from package.json scripts.test" in html
