"""Tests for the local DockWeaver Web UI (``dweaver web``).

No real network / Docker / LLM calls: background jobs use a tiny Python
script that plays the role of ``dweaver generate``, and the HTTP server is
bound to an ephemeral loopback port.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from dockweaver import web as web_module
from dockweaver.cli import _reset_output, build_parser, main
from dockweaver.report import generate_report, resolve_run
from dockweaver.web import (
    DEFAULT_KG,
    JobManager,
    WebApp,
    WebError,
    build_generate_command,
    create_server,
    default_preflight,
    discover_demos,
    is_safe_job_id,
    make_job_id,
    read_log_tail,
    resolve_within,
    sanitize_job_id,
    validate_run_request,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


FAKE_JOB_SCRIPT = r'''
import json
import pathlib
import sys
import time

out = pathlib.Path(sys.argv[1])
print("[fake] job started", flush=True)
meta = {
    "mode": "use_existing",
    "repo_id": "acme__widget",
    "repo_url": "https://github.com/acme/widget",
    "commit": "1234567890abcdef",
    "language": "Node.js",
    "functional_probe": "npm test",
    "functional_probe_source": "auto",
    "functional_probe_rule": "node-package-json-scripts-test",
    "functional_probe_evidence": "package.json:scripts.test",
    "functional_probe_reason": "auto-detected from package.json scripts.test",
    "llm": {"model": "fake-model"},
}
(out / "run_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
gate = out / "gate"
deadline = time.time() + 20
while not gate.exists():
    if time.time() > deadline:
        print("[fake] gate timeout", file=sys.stderr, flush=True)
        sys.exit(9)
    time.sleep(0.02)

run_dir = out / "runs" / "acme__widget"
attempt_dir = run_dir / "attempt_01"
attempt_dir.mkdir(parents=True, exist_ok=True)
dockerfile = (
    "FROM node:20-alpine\n"
    "COPY . .\n"
    "RUN npm ci\n"
    'CMD ["npm", "test"]\n'
)
(attempt_dir / "Dockerfile").write_text(dockerfile, encoding="utf-8")
(attempt_dir / "build.log").write_text("#1 build ok\n", encoding="utf-8")
(attempt_dir / "validation.json").write_text(
    json.dumps({"smoke": {"passed": True}, "functional": {"passed": True}}),
    encoding="utf-8",
)

result = {
    "repo_id": "acme__widget",
    "repo_url": "https://github.com/acme/widget",
    "language": "Node.js",
    "method": "dweaver",
    "model": "fake-model",
    "run_id": "fake-job",
    "commit": "1234567890abcdef",
    "status": "functional_verified",
    "mode": "use_existing",
    "original_dockerfile_present": True,
    "build_success": True,
    "runtime_success": True,
    "functional_success": True,
    "verification_success": True,
    "errors": [],
    "elapsed_s": 1.5,
    "functional_probe": "npm test",
    "functional_probe_source": "auto",
    "functional_probe_rule": "node-package-json-scripts-test",
    "functional_probe_evidence": "package.json:scripts.test",
    "functional_probe_reason": "auto-detected from package.json scripts.test",
    "llm": {"model": "fake-model", "calls": 0, "prompt_tokens": 0, "completion_tokens": 0},
    "attempts": [
        {
            "round": 1,
            "source": "existing",
            "dockerfile": dockerfile,
            "dockerfile_sha256": "0" * 64,
            "build": {
                "success": True,
                "duration_s": 0.5,
                "error": "",
                "log_tail": "#1 build ok\n",
            },
            "validation": {
                "smoke": {"passed": True, "exit_code": 0, "duration_s": 0.1, "logs_tail": "ok\n"},
                "runtime_success": True,
                "functional": {
                    "passed": True,
                    "exit_code": 0,
                    "duration_s": 1.0,
                    "log_tail": "42 tests, 0 failures\n",
                },
                "functional_passed": True,
                "verification_passed": True,
            },
        }
    ],
    "validation": {
        "smoke": {"passed": True, "exit_code": 0, "duration_s": 0.1, "logs_tail": "ok\n"},
        "runtime_success": True,
        "functional": {
            "passed": True,
            "exit_code": 0,
            "duration_s": 1.0,
            "log_tail": "42 tests, 0 failures\n",
        },
        "functional_passed": True,
        "verification_passed": True,
    },
}
(run_dir / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
meta.update({"elapsed_s": 1.5, "status": "functional_verified"})
(out / "run_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
(out / "report.html").write_text(
    "<!DOCTYPE html><html><body><h1>DockWeaver test report</h1></body></html>",
    encoding="utf-8",
)
print("[dweaver] status=functional_verified build=True runtime=True functional=True rounds=1", flush=True)
print("[dweaver] report:  " + str(out / "report.html"), flush=True)
print("[fake] job done", flush=True)
'''


FAKE_FAIL_SCRIPT = r'''
import sys
print("[fake] starting failing job", flush=True)
print("dweaver generate: error: boom failure from fake job", file=sys.stderr, flush=True)
sys.exit(3)
'''


def fake_builder(**kwargs) -> list[str]:
    """Fake command builder running the gate-controlled success script."""
    return [sys.executable, "-c", FAKE_JOB_SCRIPT, str(kwargs["out_dir"])]


def fail_builder(**kwargs) -> list[str]:
    return [sys.executable, "-c", FAKE_FAIL_SCRIPT]


def quick_builder(**kwargs) -> list[str]:
    """Fake builder that creates a gate so tests never touch Docker/LLM."""
    return [sys.executable, "-c", FAKE_JOB_SCRIPT, str(kwargs["out_dir"])]


@pytest.fixture
def web_server(tmp_path: Path):
    app = WebApp(
        repo_root=REPO_ROOT,
        out_root=tmp_path / "web_runs",
        command_builder=fake_builder,
        preflight=None,
    )
    server = create_server(app, host="127.0.0.1", port=0)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    host, port = server.server_address[0], server.server_address[1]
    try:
        yield app, host, port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def http_request(
    host: str,
    port: int,
    method: str,
    path: str,
    payload: object | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        hdrs = dict(headers or {})
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=body, headers=hdrs)
        res = conn.getresponse()
        data = res.read()
        return res.status, {k.lower(): v for k, v in res.getheaders()}, data
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# CLI parser / command building
# ---------------------------------------------------------------------------


def test_parser_has_web_with_defaults_and_options():
    parser = build_parser()
    args = parser.parse_args(["web"])
    assert args.command == "web"
    assert args.host == "127.0.0.1"
    assert args.port == 8000
    assert args.out_root == "web_runs"
    assert args.kg == DEFAULT_KG
    assert args.no_browser is False
    assert callable(args.func)

    args = parser.parse_args(
        [
            "web",
            "--host",
            "0.0.0.0",
            "--port",
            "8080",
            "--out-root",
            "tmp/web_runs",
            "--no-browser",
        ]
    )
    assert args.host == "0.0.0.0"
    assert args.port == 8080
    assert args.out_root == "tmp/web_runs"
    assert args.no_browser is True


def test_web_cli_rejects_invalid_port_without_binding(capsys):
    code = main(["web", "--port", "70000", "--no-browser"])
    assert code == 2
    assert "between 0 and 65535" in capsys.readouterr().err


def test_build_generate_command_use_existing_defaults():
    argv = build_generate_command(
        "https://github.com/acme/widget",
        "/tmp/out",
        mode="use_existing",
        kg="/kg.json",
        python_executable="pythonX",
    )
    assert argv == [
        "pythonX",
        "-m",
        "dockweaver.cli",
        "generate",
        "https://github.com/acme/widget",
        "--out",
        "/tmp/out",
        "--kg",
        "/kg.json",
        "--max-rounds",
        "5",
        "--force",
    ]
    assert "--ignore-existing" not in argv
    assert "--commit" not in argv
    assert "--functional-probe" not in argv
    assert "--model" not in argv
    assert all(isinstance(part, str) for part in argv)


def test_build_generate_command_from_scratch_and_optional_flags():
    argv = build_generate_command(
        "https://github.com/acme/widget",
        Path("/tmp/out"),
        mode="from_scratch",
        kg="kg.json",
        commit="9b94680e2521",
        functional_probe="python -m pytest -q",
        max_rounds=3,
        model="deepseek-flash",
        python_executable="pythonX",
    )
    assert argv[:5] == ["pythonX", "-m", "dockweaver.cli", "generate", "https://github.com/acme/widget"]
    assert argv[argv.index("--out") + 1] == "/tmp/out"
    assert argv[argv.index("--kg") + 1] == "kg.json"
    assert argv[argv.index("--max-rounds") + 1] == "3"
    assert "--ignore-existing" in argv
    assert "--force" in argv
    assert argv[argv.index("--commit") + 1] == "9b94680e2521"
    # The probe is a single argv element, not shell-split.
    assert argv[argv.index("--functional-probe") + 1] == "python -m pytest -q"
    assert argv[argv.index("--model") + 1] == "deepseek-flash"


def test_build_generate_command_default_kg_resolves_repo_root():
    argv = build_generate_command(
        "https://github.com/acme/widget", "/tmp/out", repo_root=REPO_ROOT
    )
    kg = Path(argv[argv.index("--kg") + 1])
    assert kg.is_absolute()
    assert kg.name == "docs_kg.json"
    assert kg.is_file()


def test_build_generate_command_rejects_bad_values():
    with pytest.raises(ValueError):
        build_generate_command("https://github.com/acme/widget", "/tmp/out", mode="bogus")
    with pytest.raises(ValueError):
        build_generate_command("", "/tmp/out")
    with pytest.raises(ValueError):
        build_generate_command("https://github.com/acme/widget", "/tmp/out", max_rounds=0)
    with pytest.raises(ValueError):
        build_generate_command("https://github.com/acme/widget", "/tmp/out", max_rounds=True)


def test_build_generate_command_always_adds_force_for_web_jobs():
    # The Web UI JobManager pre-creates web_runs/<job_id>/ and writes
    # job.json/job.log before spawning the CLI, so --force is mandatory.
    for kwargs in (
        {},
        {"mode": "from_scratch", "ignore_existing": True},
        {"commit": "abc1234", "functional_probe": "pytest -q", "model": "fake"},
        {"optimize": True},
    ):
        argv = build_generate_command(
            "https://github.com/acme/widget",
            "/tmp/web_runs/job",
            kg="/kg.json",
            python_executable="pythonX",
            **kwargs,
        )
        assert argv.count("--force") == 1
        assert argv[-1] == "--force"


def test_reset_output_preserves_web_job_metadata(tmp_path: Path):
    out_dir = tmp_path / "web_runs" / "20261224-000000-acme-widget-ab12"
    out_dir.mkdir(parents=True)
    job_json = out_dir / "job.json"
    job_log = out_dir / "job.log"
    job_json_text = json.dumps({"id": out_dir.name, "state": "running"}) + "\n"
    job_json.write_text(job_json_text, encoding="utf-8")
    job_log.write_text("[web] job started\n", encoding="utf-8")
    for dirname in ("work", "runs"):
        stale_dir = out_dir / dirname
        (stale_dir / "nested").mkdir(parents=True)
        (stale_dir / "nested" / "old.txt").write_text("old\n", encoding="utf-8")
    for filename in ("run_meta.json", "command.txt", "report.html", "audit.txt"):
        (out_dir / filename).write_text("old\n", encoding="utf-8")

    _reset_output(out_dir)

    assert job_json.read_text(encoding="utf-8") == job_json_text
    assert job_log.read_text(encoding="utf-8") == "[web] job started\n"
    for dirname in ("work", "runs"):
        assert not (out_dir / dirname).exists()
    for filename in ("run_meta.json", "command.txt", "report.html", "audit.txt"):
        assert not (out_dir / filename).exists()


def test_cli_generate_default_still_rejects_nonempty_output_without_force(
    tmp_path: Path, capsys
):
    out_dir = tmp_path / "web_runs" / "job"
    out_dir.mkdir(parents=True)
    (out_dir / "job.json").write_text('{"id": "job"}\n', encoding="utf-8")
    (out_dir / "job.log").write_text("[web] started\n", encoding="utf-8")

    code = main(["generate", str(tmp_path / "missing-source"), "--out", str(out_dir)])

    assert code == 2
    err = capsys.readouterr().err
    assert "not empty" in err
    assert (out_dir / "job.json").is_file()
    assert (out_dir / "job.log").is_file()


def test_real_cli_generate_accepts_precreated_web_job_dir_with_force(tmp_path: Path):
    out_dir = tmp_path / "web_runs" / "20261224-000000-local-missing-ab12"
    out_dir.mkdir(parents=True)
    job_json = out_dir / "job.json"
    job_log = out_dir / "job.log"
    payload = {
        "id": out_dir.name,
        "source": "local-missing",
        "state": "running",
        "command": [],
        "config": {"max_rounds": 1},
    }
    job_json_text = json.dumps(payload, indent=2) + "\n"
    job_json.write_text(job_json_text, encoding="utf-8")
    job_log.write_text("[web] job started\n", encoding="utf-8")
    stale_work = out_dir / "work"
    stale_work.mkdir()
    (stale_work / "old.txt").write_text("old\n", encoding="utf-8")
    stale_runs = out_dir / "runs"
    stale_runs.mkdir()
    (stale_runs / "old.txt").write_text("old\n", encoding="utf-8")
    (out_dir / "report.html").write_text("old\n", encoding="utf-8")

    missing_source = tmp_path / "does-not-exist"
    argv = build_generate_command(
        str(missing_source),
        out_dir,
        kg=str(REPO_ROOT / "data" / "kg" / "docs_kg.json"),
        max_rounds=1,
        python_executable=sys.executable,
        repo_root=REPO_ROOT,
    )
    assert "--force" in argv
    env = os.environ.copy()
    src_dir = REPO_ROOT / "src"
    if src_dir.is_dir():
        env["PYTHONPATH"] = str(src_dir) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        argv,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    combined = proc.stdout + proc.stderr
    # The command must pass the non-empty output-directory check (reset happens
    # before source resolution) and only then reject the missing source.
    assert proc.returncode == 2
    assert "not empty" not in combined
    assert "neither a URL nor an existing path" in combined
    assert job_json.read_text(encoding="utf-8") == job_json_text
    assert job_log.read_text(encoding="utf-8") == "[web] job started\n"
    for dirname in ("work", "runs"):
        assert not (out_dir / dirname).exists()
    assert not (out_dir / "report.html").exists()


# ---------------------------------------------------------------------------
# Job IDs, safe paths, request validation
# ---------------------------------------------------------------------------


def test_job_id_sanitization_and_validation():
    for raw in [
        "../../etc/passwd",
        "My Repo!!",
        "....",
        "",
        "a" * 200,
        "foo/bar\\baz",
        "..",
        "a b c",
        "non-ascii-repo",
        ".hidden",
        "-dash",
    ]:
        cleaned = sanitize_job_id(raw)
        assert is_safe_job_id(cleaned), raw
        assert "/" not in cleaned and "\\" not in cleaned and ".." not in cleaned
    assert sanitize_job_id("../../etc/passwd") == "etc-passwd"
    assert sanitize_job_id("My Repo!!") == "My-Repo"
    assert sanitize_job_id(".hidden") == "hidden"
    assert sanitize_job_id("..", fallback="fallback") == "fallback"
    assert sanitize_job_id("", fallback="fallback") == "fallback"
    assert len(sanitize_job_id("a" * 200)) <= 64

    assert is_safe_job_id("20261222-081942-moment-strftime-e30c")
    for bad in ["", "..", "../x", "a/b", "a b", ".hidden", "-dash", "a" * 200, "a..b"]:
        assert not is_safe_job_id(bad), bad

    job_id = make_job_id("https://github.com/acme/widget")
    assert is_safe_job_id(job_id)
    assert "widget" in job_id
    fixed = make_job_id(
        "https://github.com/acme/widget",
        now=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        token="ab12",
    )
    assert fixed == "20260102-030405-widget-ab12"


def test_resolve_within_blocks_traversal_and_symlink_escape(tmp_path: Path):
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    inside = root / "sub" / "ok.txt"
    inside.write_text("ok", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")

    assert resolve_within(root, "sub/ok.txt") == inside.resolve()
    assert resolve_within(root, root) == root.resolve()
    assert resolve_within(root, "../secret.txt") is None
    assert resolve_within(root, outside) is None
    assert resolve_within(root, "/etc/passwd") is None
    link = root / "link.txt"
    link.symlink_to(outside)
    assert resolve_within(root, link) is None


def test_validate_run_request_defaults_and_errors(tmp_path: Path):
    request = validate_run_request({"source": "https://github.com/acme/widget"})
    assert request["mode"] == "use_existing"
    assert request["source_kind"] == "url"
    assert request["max_rounds"] == 5
    assert request["commit"] is None
    assert request["functional_probe"] is None
    assert request["model"] is None

    local = tmp_path / "repo"
    local.mkdir()
    request = validate_run_request(
        {
            "source": str(local),
            "mode": "from_scratch",
            "commit": "9b94680e2521",
            "functional_probe": "npm test",
            "max_rounds": "3",
            "model": "deepseek-flash",
        }
    )
    assert request["source_kind"] == "local_path"
    assert request["source"] == str(local.resolve())
    assert request["mode"] == "from_scratch"
    assert request["max_rounds"] == 3
    assert request["commit"] == "9b94680e2521"
    assert request["functional_probe"] == "npm test"
    assert request["model"] == "deepseek-flash"

    bad_payloads = [
        None,
        [],
        {},
        {"source": ""},
        {"source": "   "},
        {"source": "--help"},
        {"source": str(tmp_path / "does-not-exist")},
        {"source": "https://github.com/acme/widget", "mode": "bogus"},
        {"source": "https://github.com/acme/widget", "max_rounds": 0},
        {"source": "https://github.com/acme/widget", "max_rounds": 21},
        {"source": "https://github.com/acme/widget", "max_rounds": "abc"},
        {"source": "https://github.com/acme/widget", "max_rounds": True},
        {"source": "https://github.com/acme/widget", "commit": "--x"},
        {"source": "https://github.com/acme/widget", "commit": "bad commit"},
        {"source": "https://github.com/acme/widget", "model": "--bad"},
        {"source": "https://github.com/acme/widget", "functional_probe": "a\nb"},
        {"source": "https://github.com/acme/widget", "source2": "x", "mode": 7},
    ]
    for payload in bad_payloads:
        with pytest.raises(WebError) as exc:
            validate_run_request(payload)
        assert exc.value.status == 400, payload

    with pytest.raises(WebError):
        validate_run_request({"source": "/"})
    with pytest.raises(WebError):
        validate_run_request({"source": str(REPO_ROOT / ".secrets")})


# ---------------------------------------------------------------------------
# Offline demo discovery
# ---------------------------------------------------------------------------


def test_discover_demos_actual_repo_runs():
    from dockweaver.runner import derive_status

    demos = discover_demos(REPO_ROOT)
    assert len(demos) == 6
    by_id = {d["id"]: d for d in demos}
    assert set(by_id) == {
        "user_existing",
        "success",
        "repair",
        "leakage",
        "itsdangerous",
        "mime-types",
    }
    # Current frozen demo evidence (D2B rerun on post-G5a code).
    expected_status = {
        "user_existing": "functional_verified",
        "success": "functional_verified",
        "repair": "failed",
        "leakage": "build_only",
        "itsdangerous": "build_only",
        "mime-types": "functional_verified",
    }
    assert {d["id"]: d["status"] for d in demos} == expected_status

    # Verify every discovered field against the saved run evidence instead of
    # brittle historical literals (attempts/tokens/raw status/mode).
    internal = {d["id"]: d for d in discover_demos(REPO_ROOT, include_internal=True)}
    assert set(internal) == set(expected_status)
    status_counts: dict[str, int] = {}
    for demo_id, status in expected_status.items():
        demo = by_id[demo_id]
        scene_dir = Path(internal[demo_id]["_scene_dir"])
        result_path = Path(internal[demo_id]["_result_path"])
        assert result_path.is_file()
        assert (scene_dir / "run_meta.json").is_file()
        result = json.loads(result_path.read_text(encoding="utf-8"))
        meta = json.loads((scene_dir / "run_meta.json").read_text(encoding="utf-8"))
        attempts = result.get("attempts") or []
        llm = result.get("llm") if isinstance(result.get("llm"), dict) else {}
        expected_tokens = int(llm.get("prompt_tokens") or 0) + int(
            llm.get("completion_tokens") or 0
        )
        raw_mode = result.get("mode") or meta.get("mode") or "legacy"
        expected_mode = (
            raw_mode
            if raw_mode in ("use_existing", "from_scratch", "ignore_existing")
            else "legacy"
        )

        assert demo["status"] == status == derive_status(result)
        assert demo["raw_status"] == result.get("status")
        assert demo["attempts"] == len(attempts) and demo["attempts"] >= 1
        assert demo["tokens"] == expected_tokens
        assert demo["llm_calls"] == int(llm.get("calls") or 0)
        assert demo["mode"] == expected_mode
        assert demo["report_url"] == f"/demos/{demo_id}/report.html"
        assert demo["has_dockerfile"] is True
        assert demo["repo"]
        assert demo["repo_url"].startswith("https://github.com/")
        assert all(not key.startswith("_") for key in demo)
        status_counts[status] = status_counts.get(status, 0) + 1

    assert status_counts == {"functional_verified": 3, "build_only": 2, "failed": 1}
    assert by_id["user_existing"]["mode"] == "use_existing"
    for demo_id in ("success", "repair", "leakage"):
        assert by_id[demo_id]["mode"] == "ignore_existing"
    assert by_id["itsdangerous"]["mode"] == "from_scratch"
    assert by_id["mime-types"]["mode"] == "from_scratch"
    for blurb in (d["blurb"] for d in demos):
        assert blurb and not re.search(r"[\u4e00-\u9fff]", blurb)
    assert "failed" in by_id["repair"]["blurb"]
    assert "missing go.sum" in by_id["repair"]["blurb"]
    assert "succeeded" not in by_id["repair"]["blurb"].lower()
    assert by_id["user_existing"]["attempts"] == len(
        json.loads(Path(internal["user_existing"]["_result_path"]).read_text(encoding="utf-8"))[
            "attempts"
        ]
    )
    assert by_id["leakage"]["raw_status"] == by_id["leakage"]["status"] == "build_only"

    assert discover_demos(REPO_ROOT / "no-such-directory") == []


# ---------------------------------------------------------------------------
# Job manager state transitions with a fake subprocess
# ---------------------------------------------------------------------------


def test_job_manager_success_state_transitions_with_fake_job(tmp_path: Path):
    out_root = tmp_path / "web_runs"
    app = WebApp(
        repo_root=REPO_ROOT,
        out_root=out_root,
        command_builder=fake_builder,
        preflight=None,
    )
    assert not out_root.exists()  # created on demand

    detail = app.start_run(
        {
            "source": "https://github.com/acme/widget",
            "mode": "use_existing",
            "functional_probe": "npm test",
            "max_rounds": 3,
        }
    )
    job_id = detail["id"]
    assert is_safe_job_id(job_id)
    assert detail["state"] == "running"
    assert out_root.is_dir()
    job = app.manager.get_job(job_id)
    assert job is not None and job.state == "running"
    assert job.out_dir == out_root / job_id
    assert job.config["functional_probe"] == "npm test"
    assert job.config["max_rounds"] == 3
    # Command built by the default builder would carry the mode/probe flags;
    # here the fake builder is used, so just check it was a list and recorded.
    assert job.command and all(isinstance(part, str) for part in job.command)

    # The fake process blocks on a gate file: state must stay "running" and
    # the log tail must be live while the gate is held.
    deadline = time.time() + 5
    while time.time() < deadline:
        text, _, _ = read_log_tail(job.log_path)
        if "[fake] job started" in text:
            break
        time.sleep(0.02)
    else:
        pytest.fail("fake job did not start")
    running = app.job_detail(job_id)
    assert running["state"] == "running"
    assert running["finished_at"] is None
    assert "[fake] job started" in running["log_tail"]
    assert running["report_url"] is None
    assert running["summary"] is not None
    assert running["summary"]["status"] is None
    assert app.manager.active_count() == 1

    (job.out_dir / "gate").write_text("go", encoding="utf-8")
    finished = app.manager.wait_for(job_id, timeout=5)
    assert finished is not None
    assert finished.state == "done"
    assert finished.returncode == 0
    assert finished.finished_at is not None
    assert finished.error is None
    assert app.manager.active_count() == 0

    done = app.job_detail(job_id)
    assert done["state"] == "done"
    assert done["summary"]["status"] == "functional_verified"
    assert done["summary"]["mode"] == "use_existing"
    assert done["summary"]["repo_id"] == "acme__widget"
    assert done["summary"]["attempts"] == 1
    assert done["summary"]["functional_probe"] == "npm test"
    assert done["summary"]["functional_probe_source"] == "auto"
    assert done["summary"]["functional_probe_evidence"] == "package.json:scripts.test"
    assert done["functional_probe"] == "npm test"
    assert done["probe"]["command"] == "npm test"
    assert done["report_url"] == f"/runs/{job_id}/report.html"
    assert len(done["attempts"]) == 1
    attempt = done["attempts"][0]
    assert attempt["round"] == 1
    assert attempt["source"] == "existing"
    assert attempt["l0"] is True
    assert attempt["l1"] is True
    assert attempt["l2"] is True
    assert attempt["stage_status"] == "functional_verified"
    assert attempt["dockerfile"].startswith("FROM node:20-alpine")
    assert attempt["dockerfile_url"] == f"/api/runs/{job_id}/dockerfile?attempt=1"
    assert "42 tests" in attempt["functional_log_tail"]
    assert "[fake] job done" in done["log_tail"]
    assert done["error"] is None
    assert done["command_display"]

    assert app.job_dockerfile(job_id, 1) == attempt["dockerfile"]
    assert app.job_dockerfile(job_id, 2) is None
    assert app.job_report_file(job_id).is_file()
    assert app.job_log_text(job_id).find("[fake] job done") >= 0

    listing = app.list_runs()
    assert listing["count"] == 1
    assert listing["active"] == 0
    assert listing["runs"][0]["id"] == job_id
    assert listing["runs"][0]["status"] == "functional_verified"

    saved = json.loads((job.out_dir / "job.json").read_text(encoding="utf-8"))
    assert saved["id"] == job_id
    assert saved["state"] == "done"
    assert saved["mode"] == "use_existing"
    assert (job.out_dir / "job.log").is_file()

    # The web job directory uses the normal `dweaver generate --out` layout.
    run_dir, out_root = resolve_run(job.out_dir)
    assert run_dir == job.out_dir / "runs" / "acme__widget"
    assert out_root == job.out_dir
    rerendered = generate_report(run_dir, out_path=tmp_path / "rerender.html", out_root=out_root)
    assert rerendered.is_file()
    assert "DockWeaver" in rerendered.read_text(encoding="utf-8")


def test_job_manager_failed_job_exposes_friendly_error(tmp_path: Path):
    app = WebApp(
        repo_root=REPO_ROOT,
        out_root=tmp_path / "web_runs",
        command_builder=fail_builder,
        preflight=None,
    )
    detail = app.start_run({"source": "https://github.com/acme/widget"})
    job_id = detail["id"]
    job = app.manager.wait_for(job_id, timeout=5)
    assert job is not None
    assert job.state == "failed"
    assert job.returncode == 3
    failed = app.job_detail(job_id)
    assert failed["state"] == "failed"
    assert failed["report_url"] is None
    assert failed["error"]
    assert "exit code 3" in failed["error"]
    assert "boom failure" in failed["error"]
    assert "boom failure" in failed["log_tail"]
    assert failed["errors"] == []
    assert app.job_report_file(job_id) is None


def test_job_manager_enforces_max_concurrent(tmp_path: Path):
    manager = JobManager(
        tmp_path / "web_runs",
        repo_root=REPO_ROOT,
        command_builder=fake_builder,
        preflight=None,
        max_concurrent=1,
    )
    first = manager.start_job(source="https://github.com/acme/one", mode="use_existing")
    assert first.state == "running"
    with pytest.raises(WebError) as exc:
        manager.start_job(source="https://github.com/acme/two", mode="use_existing")
    assert exc.value.status == 429
    assert "already running" in exc.value.message
    assert manager.active_count() == 1

    (first.out_dir / "gate").write_text("go", encoding="utf-8")
    assert manager.wait_for(first.id, timeout=5).state == "done"

    second = manager.start_job(source="https://github.com/acme/two", mode="use_existing")
    assert second.state == "running"
    assert second.id != first.id
    (second.out_dir / "gate").write_text("go", encoding="utf-8")
    assert manager.wait_for(second.id, timeout=5).state == "done"
    assert len(manager.list_jobs()) == 2
    assert len({first.out_dir.name, second.out_dir.name}) == 2


def test_job_manager_loads_persisted_jobs_and_marks_interrupted(tmp_path: Path):
    out_root = tmp_path / "web_runs"
    job_dir = out_root / "20260101-000000-ghost-ab12"
    job_dir.mkdir(parents=True)
    (job_dir / "job.json").write_text(
        json.dumps(
            {
                "id": job_dir.name,
                "source": "https://github.com/acme/ghost",
                "source_kind": "url",
                "mode": "use_existing",
                "state": "running",
                "created_at": "2026-01-01T00:00:00+00:00",
                "started_at": "2026-01-01T00:00:00+00:00",
                "finished_at": None,
                "returncode": None,
                "error": None,
                "command": ["python", "-m", "dockweaver.cli", "generate"],
                "config": {"max_rounds": 5},
            }
        ),
        encoding="utf-8",
    )
    # A bogus directory name must be ignored.
    (out_root / "not a safe id").mkdir()
    (out_root / "not a safe id" / "job.json").write_text(
        json.dumps({"id": "../escape", "state": "done"}), encoding="utf-8"
    )

    manager = JobManager(
        out_root,
        repo_root=REPO_ROOT,
        command_builder=fake_builder,
        preflight=None,
    )
    job = manager.get_job(job_dir.name)
    assert job is not None
    assert job.state == "failed"
    assert job.finished_at
    assert "interrupted" in (job.error or "")
    assert manager.active_count() == 0
    assert manager.get_job("../escape") is None
    assert manager.get_job("not a safe id") is None
    saved = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    assert saved["state"] == "failed"
    assert "interrupted" in saved["error"]
    assert [j.id for j in manager.list_jobs()] == [job_dir.name]


# ---------------------------------------------------------------------------
# Preflight friendly errors
# ---------------------------------------------------------------------------


def test_default_preflight_friendly_errors(monkeypatch):
    monkeypatch.setattr(web_module, "docker_available", lambda: False)
    with pytest.raises(WebError) as exc:
        default_preflight({"mode": "use_existing"})
    assert exc.value.status == 503
    assert "Docker" in exc.value.message

    monkeypatch.setattr(web_module, "docker_available", lambda: True)
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # Validation-only user mode may succeed without a key.
    default_preflight({"mode": "use_existing"})
    with pytest.raises(WebError) as exc:
        default_preflight({"mode": "from_scratch"})
    assert exc.value.status == 400
    assert "API key" in exc.value.message

    monkeypatch.setenv("DOCKWEAVER_LLM_API_KEY", "test-key")
    default_preflight({"mode": "from_scratch"})


def test_web_app_preflight_rejects_without_creating_job(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(web_module, "docker_available", lambda: False)
    app = WebApp(
        repo_root=REPO_ROOT,
        out_root=tmp_path / "web_runs",
        command_builder=fake_builder,
        kg=None,
    )
    with pytest.raises(WebError) as exc:
        app.start_run({"source": "https://github.com/acme/widget"})
    assert exc.value.status == 503
    assert not (tmp_path / "web_runs").exists()
    assert app.list_runs()["count"] == 0


# ---------------------------------------------------------------------------
# HTTP server endpoints
# ---------------------------------------------------------------------------


def test_http_server_endpoints_and_path_safety(web_server):
    app, host, port = web_server

    status, headers, body = http_request(host, port, "GET", "/")
    assert status == 200
    assert "text/html" in headers["content-type"]
    index = body.decode("utf-8")
    assert "DockWeaver" in index
    assert "/api/runs" in index
    assert "Offline demos" in index
    assert "Existing Dockerfile" in index
    assert "From scratch" in index
    assert "<script src" not in index  # self-contained: no external scripts
    assert "<link" not in index

    status, headers, body = http_request(host, port, "GET", "/api/demos")
    assert status == 200
    payload = json.loads(body)
    assert payload["count"] == 6
    assert len(payload["demos"]) == 6
    payload_by_id = {d["id"]: d for d in payload["demos"]}
    expected_demos = {d["id"]: d for d in discover_demos(REPO_ROOT)}
    assert set(payload_by_id) == set(expected_demos)
    expected_status = {
        "user_existing": "functional_verified",
        "success": "functional_verified",
        "mime-types": "functional_verified",
        "leakage": "build_only",
        "itsdangerous": "build_only",
        "repair": "failed",
    }
    assert {demo_id: d["status"] for demo_id, d in payload_by_id.items()} == expected_status
    for demo_id, expected in expected_demos.items():
        actual = payload_by_id[demo_id]
        for key in (
            "status",
            "raw_status",
            "attempts",
            "mode",
            "tokens",
            "llm_calls",
            "repo_id",
            "commit",
            "report_url",
            "has_dockerfile",
        ):
            assert actual[key] == expected[key]
    status_counts: dict[str, int] = {}
    for demo in payload_by_id.values():
        status_counts[demo["status"]] = status_counts.get(demo["status"], 0) + 1
    assert status_counts == {"functional_verified": 3, "build_only": 2, "failed": 1}

    # Saved demo reports are served safely.
    status, headers, body = http_request(host, port, "GET", "/demos/user_existing/report.html")
    assert status == 200
    assert "text/html" in headers["content-type"]
    assert "DockWeaver" in body.decode("utf-8", errors="replace")
    assert http_request(host, port, "GET", "/demos/nope/report.html")[0] == 404
    assert http_request(host, port, "GET", "/demos/..%2F..%2F.secrets/report.html")[0] == 404
    assert http_request(host, port, "GET", "/runs/..%2F..%2Fetc/report.html")[0] == 404
    assert http_request(host, port, "GET", "/runs/not-a-job/report.html")[0] == 404
    assert http_request(host, port, "GET", "/api/runs/..%2F..%2Fetc")[0] == 404
    assert http_request(host, port, "GET", "/reference/anything")[0] == 404
    assert http_request(host, port, "GET", "/.secrets/deepseek.key")[0] == 404

    status, _, body = http_request(host, port, "GET", "/api/demos/success/dockerfile?attempt=1")
    assert status == 200
    assert "FROM " in body.decode("utf-8")
    assert http_request(host, port, "GET", "/api/demos/nope/dockerfile?attempt=1")[0] == 404
    assert http_request(host, port, "GET", "/api/demos/success/dockerfile")[0] == 400

    status, _, body = http_request(host, port, "GET", "/api/runs")
    empty = json.loads(body)
    assert status == 200
    assert empty["count"] == 0
    assert empty["runs"] == []

    status, _, body = http_request(host, port, "GET", "/api/health")
    health = json.loads(body)
    assert status == 200
    assert health["name"] == "DockWeaver"
    assert health["demo_count"] == 6
    assert "llm_key_configured" in health

    # Invalid POSTs return friendly JSON errors.
    status, _, body = http_request(host, port, "POST", "/api/runs", {"source": ""})
    assert status == 400
    assert "error" in json.loads(body)
    status, _, body = http_request(
        host, port, "POST", "/api/runs", {"source": "https://github.com/acme/widget", "mode": "bogus"}
    )
    assert status == 400
    status, _, body = http_request(
        host, port, "POST", "/api/runs", {"source": "https://github.com/acme/widget", "max_rounds": 99}
    )
    assert status == 400
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("POST", "/api/runs", body=b"not-json", headers={"Content-Type": "application/json"})
        res = conn.getresponse()
        res.read()
        assert res.status == 400
    finally:
        conn.close()
    assert http_request(host, port, "POST", "/api/unknown", {})[0] == 405
    assert http_request(host, port, "GET", "/api/unknown")[0] == 404

    # Start a fake job through the API and poll until it completes.
    status, headers, body = http_request(
        host,
        port,
        "POST",
        "/api/runs",
        {
            "source": "https://github.com/acme/widget",
            "mode": "use_existing",
            "functional_probe": "npm test",
            "max_rounds": 3,
        },
    )
    assert status == 202
    started = json.loads(body)
    job_id = started["id"]
    assert started["state"] == "running"
    assert started["config"]["functional_probe"] == "npm test"
    assert started["config"]["max_rounds"] == 3

    job = app.manager.get_job(job_id)
    deadline = time.time() + 5
    while time.time() < deadline:
        text, _, _ = read_log_tail(job.log_path)
        if "[fake] job started" in text:
            break
        time.sleep(0.02)
    status, _, body = http_request(host, port, "GET", f"/api/runs/{job_id}")
    running_detail = json.loads(body)
    assert status == 200
    assert running_detail["state"] == "running"
    assert "[fake] job started" in running_detail["log_tail"]
    assert http_request(host, port, "GET", f"/runs/{job_id}/report.html")[0] == 404

    (job.out_dir / "gate").write_text("go", encoding="utf-8")
    detail = None
    deadline = time.time() + 5
    while time.time() < deadline:
        status, _, body = http_request(host, port, "GET", f"/api/runs/{job_id}")
        assert status == 200
        detail = json.loads(body)
        if detail["state"] != "running":
            break
        time.sleep(0.05)
    assert detail is not None
    assert detail["state"] == "done"
    assert detail["summary"]["status"] == "functional_verified"
    assert detail["report_url"] == f"/runs/{job_id}/report.html"
    assert detail["attempts"][0]["l0"] is True
    assert detail["attempts"][0]["l1"] is True
    assert detail["attempts"][0]["l2"] is True
    assert detail["attempts"][0]["dockerfile_url"] == f"/api/runs/{job_id}/dockerfile?attempt=1"

    status, headers, body = http_request(host, port, "GET", detail["report_url"])
    assert status == 200
    assert "text/html" in headers["content-type"]
    assert "DockWeaver test report" in body.decode("utf-8")

    status, headers, body = http_request(host, port, "GET", f"/api/runs/{job_id}/dockerfile?attempt=1")
    assert status == 200
    assert "attachment" in headers["content-disposition"]
    assert "FROM node:20-alpine" in body.decode("utf-8")
    assert http_request(host, port, "GET", f"/api/runs/{job_id}/dockerfile?attempt=2")[0] == 404
    assert http_request(host, port, "GET", f"/api/runs/{job_id}/dockerfile")[0] == 400
    assert http_request(host, port, "GET", f"/api/runs/{job_id}/dockerfile?attempt=1%2F..")[0] == 400
    assert http_request(host, port, "GET", f"/api/runs/{job_id}/dockerfile?attempt=0")[0] == 400

    status, _, body = http_request(host, port, "GET", f"/api/runs/{job_id}/log")
    assert status == 200
    assert "[fake] job done" in body.decode("utf-8")
    assert http_request(host, port, "GET", "/api/runs/not-a-job/log")[0] == 404

    status, _, body = http_request(host, port, "GET", "/api/runs")
    listing = json.loads(body)
    assert listing["count"] == 1
    assert listing["runs"][0]["id"] == job_id
    assert listing["runs"][0]["state"] == "done"
    assert listing["runs"][0]["status"] == "functional_verified"
    assert listing["runs"][0]["report_url"] == f"/runs/{job_id}/report.html"


def test_web_app_rejects_persisted_running_job_after_restart(tmp_path: Path):
    # Ensure a fresh server (new WebApp on the same out root) lists old jobs
    # and never leaves a "running" ghost occupying the concurrency slot.
    out_root = tmp_path / "web_runs"
    app = WebApp(
        repo_root=REPO_ROOT,
        out_root=out_root,
        command_builder=fake_builder,
        preflight=None,
    )
    detail = app.start_run({"source": "https://github.com/acme/widget"})
    job_id = detail["id"]
    job = app.manager.get_job(job_id)
    assert job.state == "running"

    restarted = WebApp(
        repo_root=REPO_ROOT,
        out_root=out_root,
        command_builder=fake_builder,
        preflight=None,
    )
    ghost = restarted.job_detail(job_id)
    assert ghost is not None
    assert ghost["state"] == "failed"
    assert "interrupted" in (ghost["error"] or "")
    assert restarted.manager.active_count() == 0
    # Let the original fake process finish cleanly so the test leaves no child.
    (job.out_dir / "gate").write_text("go", encoding="utf-8")
    assert app.manager.wait_for(job_id, timeout=5).state == "done"


# ---------------------------------------------------------------------------
# Phase 12e: zero-config simple form / advanced overrides / probe display
# ---------------------------------------------------------------------------


def test_validate_run_request_zero_config_and_ignore_existing(tmp_path: Path):
    simple = validate_run_request({"source": "https://github.com/acme/widget"})
    assert simple["source_kind"] == "url"
    assert simple["mode"] == "use_existing"
    assert simple["ignore_existing"] is False
    assert simple["commit"] is None
    assert simple["functional_probe"] is None
    assert simple["max_rounds"] == 5
    assert simple["model"] is None

    forced = validate_run_request(
        {"source": "https://github.com/acme/widget", "ignore_existing": True}
    )
    assert forced["mode"] == "from_scratch"
    assert forced["ignore_existing"] is True
    assert forced["commit"] is None
    assert forced["functional_probe"] is None

    legacy_mode = validate_run_request(
        {"source": "https://github.com/acme/widget", "mode": "from_scratch"}
    )
    assert legacy_mode["mode"] == "from_scratch"
    assert legacy_mode["ignore_existing"] is True

    with pytest.raises(WebError) as exc:
        validate_run_request(
            {"source": "https://github.com/acme/widget", "ignore_existing": "yes"}
        )
    assert exc.value.status == 400


def test_build_generate_command_simple_path_has_no_overrides():
    argv = build_generate_command(
        "https://github.com/acme/widget",
        "/tmp/out",
        kg="/kg.json",
        python_executable="pythonX",
    )
    for flag in (
        "--ignore-existing",
        "--commit",
        "--functional-probe",
        "--model",
        "--no-functional-probe",
    ):
        assert flag not in argv
    assert argv[argv.index("--max-rounds") + 1] == "5"
    assert "--force" in argv

    forced = build_generate_command(
        "https://github.com/acme/widget",
        "/tmp/out",
        ignore_existing=True,
        kg="/kg.json",
        python_executable="pythonX",
    )
    assert "--ignore-existing" in forced
    assert "--force" in forced
    assert "--commit" not in forced
    assert "--functional-probe" not in forced

    with pytest.raises(ValueError):
        build_generate_command(
            "https://github.com/acme/widget", "/tmp/out", ignore_existing="yes"
        )


def test_web_app_simple_payload_builds_zero_config_command(tmp_path: Path):
    captured: list[dict] = []

    def capture_builder(**kwargs):
        captured.append(dict(kwargs))
        return [sys.executable, "-c", "pass"]

    app = WebApp(
        repo_root=REPO_ROOT,
        out_root=tmp_path / "web_runs",
        command_builder=capture_builder,
        preflight=None,
    )
    detail = app.start_run({"source": "https://github.com/acme/widget"})
    assert app.manager.wait_for(detail["id"], timeout=5).state == "done"
    call = captured[0]
    assert call["mode"] == "use_existing"
    assert call["ignore_existing"] is False
    assert call["commit"] is None
    assert call["functional_probe"] is None
    assert call["max_rounds"] == 5
    assert call["model"] is None
    job = app.manager.get_job(detail["id"])
    assert job is not None
    assert job.config["ignore_existing"] is False
    assert job.config["functional_probe"] is None
    assert job.config["max_rounds"] == 5
    assert "--ignore-existing" not in job.command
    assert "--commit" not in job.command
    assert "--functional-probe" not in job.command
    assert "--model" not in job.command

    advanced = app.start_run(
        {
            "source": "https://github.com/acme/widget",
            "commit": "abc1234",
            "ignore_existing": True,
            "functional_probe": "python -m pytest -q",
            "max_rounds": 3,
            "model": "deepseek-flash",
        }
    )
    assert app.manager.wait_for(advanced["id"], timeout=5).state == "done"
    adv_call = captured[1]
    assert adv_call["mode"] == "from_scratch"
    assert adv_call["ignore_existing"] is True
    assert adv_call["commit"] == "abc1234"
    assert adv_call["functional_probe"] == "python -m pytest -q"
    assert adv_call["max_rounds"] == 3
    assert adv_call["model"] == "deepseek-flash"
    adv_job = app.manager.get_job(advanced["id"])
    assert adv_job is not None
    assert adv_job.mode == "from_scratch"
    assert adv_job.config["ignore_existing"] is True
    default_adv_cmd = build_generate_command(
        "https://github.com/acme/widget",
        "/tmp/out",
        mode="from_scratch",
        ignore_existing=True,
        kg="/kg.json",
        commit="abc1234",
        functional_probe="python -m pytest -q",
        max_rounds=3,
        model="deepseek-flash",
        python_executable="pythonX",
    )
    for flag in ("--ignore-existing", "--commit", "--functional-probe", "--model"):
        assert flag in default_adv_cmd


def test_ui_zero_config_main_form_and_collapsed_advanced_panel():
    html = web_module.render_index_html()
    assert (
        "DockWeaver automatically reads the latest commit, detects whether the "
        "repository already has a Dockerfile (validate/repair it if present, "
        "generate from scratch if not), auto-detects a functional test command "
        "(when available), validates L0/L1/L2, and generates a report."
    ) in html
    assert "Advanced options (usually not needed)" in html
    details_start = html.index('<details class="advanced" id="advanced-options">')
    details_open_tag = html[details_start : html.index(">", details_start) + 1]
    assert " open" not in details_open_tag

    form_start = html.index('<form id="run-form"')
    main_form = html[form_start:details_start]
    assert 'id="source"' in main_form
    assert 'id="run-submit"' in main_form
    for advanced_id in (
        'id="commit"',
        'id="functional_probe"',
        'id="max_rounds"',
        'id="model"',
        'id="ignore_existing"',
    ):
        assert advanced_id not in main_form
    advanced_panel = html[details_start:]
    for advanced_id in (
        'id="commit"',
        'id="functional_probe"',
        'id="max_rounds"',
        'id="model"',
        'id="ignore_existing"',
    ):
        assert advanced_id in advanced_panel
    assert 'type="radio"' not in html
    assert 'name="mode"' not in html
    assert "Force generation from scratch" in html
    assert "--ignore-existing" in html
    assert 'placeholder="5"' in html
    # Simple path payload starts with only the source.
    assert "var payload = { source: source };" in html
    # English demo/mode labels are present (including ignore_existing).
    assert "Existing Dockerfile" in html
    assert "From scratch" in html
    assert "From scratch (--ignore-existing)" in html


# ---------------------------------------------------------------------------
# Phase 13a: optional --optimize and keyless preflight wording
# ---------------------------------------------------------------------------


def test_validate_run_request_optimize_default_and_validation(tmp_path: Path):
    simple = validate_run_request({"source": "https://github.com/acme/widget"})
    assert simple["optimize"] is False
    opted = validate_run_request(
        {"source": "https://github.com/acme/widget", "optimize": True}
    )
    assert opted["optimize"] is True
    assert opted["mode"] == "use_existing"
    assert opted["ignore_existing"] is False
    with pytest.raises(WebError) as exc:
        validate_run_request(
            {"source": "https://github.com/acme/widget", "optimize": "yes"}
        )
    assert exc.value.status == 400


def test_build_generate_command_optimize_flag_only_when_enabled():
    default = build_generate_command(
        "https://github.com/acme/widget",
        "/tmp/out",
        kg="/kg.json",
        python_executable="pythonX",
    )
    assert "--optimize" not in default
    assert "--force" in default
    optimized = build_generate_command(
        "https://github.com/acme/widget",
        "/tmp/out",
        optimize=True,
        kg="/kg.json",
        python_executable="pythonX",
    )
    assert "--optimize" in optimized
    assert "--force" in optimized
    with pytest.raises(ValueError):
        build_generate_command(
            "https://github.com/acme/widget", "/tmp/out", optimize="yes"
        )


def test_web_app_optimize_option_is_wired_to_command(tmp_path: Path):
    captured: list[dict] = []

    def capture_builder(**kwargs):
        captured.append(dict(kwargs))
        return [sys.executable, "-c", "pass"]

    app = WebApp(
        repo_root=REPO_ROOT,
        out_root=tmp_path / "web_runs",
        command_builder=capture_builder,
        preflight=None,
    )
    detail = app.start_run(
        {"source": "https://github.com/acme/widget", "optimize": True}
    )
    assert app.manager.wait_for(detail["id"], timeout=5).state == "done"
    assert captured[0]["optimize"] is True
    job = app.manager.get_job(detail["id"])
    assert job is not None
    assert job.config["optimize"] is True


def test_default_preflight_allows_keyless_existing_plus_optimize(monkeypatch):
    monkeypatch.setattr(web_module, "docker_available", lambda: True)
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # Default (source-only) and optimize runs are accepted without a key; the
    # worker validates the existing Dockerfile and records optimization skipped.
    default_preflight({"mode": "use_existing"})
    default_preflight({"mode": "use_existing", "optimize": True})
    with pytest.raises(WebError) as exc:
        default_preflight({"mode": "from_scratch"})
    assert exc.value.status == 400
    assert "Validating an existing Dockerfile needs no LLM key" in exc.value.message
    assert "generation/repair/optimization need a key" in exc.value.message
    assert "validating an existing Dockerfile needs no LLM" in (exc.value.hint or "")
    assert "skipped" in (exc.value.hint or "")


def test_ui_advanced_optimize_checkbox_and_keyless_wording():
    html = web_module.render_index_html()
    assert "Validating an existing Dockerfile needs no LLM API key" in html
    assert "generation/repair/optimization need a key" in html
    details_start = html.index('<details class="advanced" id="advanced-options">')
    form_start = html.index('<form id="run-form"')
    main_form = html[form_start:details_start]
    assert 'id="optimize"' not in main_form
    advanced_panel = html[details_start:]
    assert 'id="optimize"' in advanced_panel
    assert "Generate an optimized version and compare with the original Dockerfile" in advanced_panel
    assert "--optimize" in advanced_panel
    assert '$("optimize").checked' in html
    assert "payload.optimize = true" in html


# ---------------------------------------------------------------------------
# Phase 14: English-only UI labels and no Chinese user-facing strings
# ---------------------------------------------------------------------------


def test_ui_and_server_strings_are_english_only():
    html = web_module.render_index_html()
    server_src = Path(web_module.__file__).read_text(encoding="utf-8")
    for text in (html, server_src):
        assert not re.search(r"[\u4e00-\u9fff]", text)
    for label in (
        "Offline demos",
        "Run a new repository",
        "Start run",
        "Existing Dockerfile",
        "From scratch",
        "From scratch (--ignore-existing)",
        "Functional verified",
        "Runtime verified",
        "Build only",
        "Failed",
        "Error",
        "Copy Dockerfile",
        "Download Dockerfile",
    ):
        assert label in html
    for blurb in web_module.DEMO_BLURBS.values():
        assert blurb
        assert not re.search(r"[\u4e00-\u9fff]", blurb)
