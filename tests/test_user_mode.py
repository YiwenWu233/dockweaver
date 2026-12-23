import json
import subprocess
from pathlib import Path

from dockweaver import runner as runner_mod
from dockweaver.build import BuildResult
from dockweaver.checkout import inspect_existing_dockerfile
from dockweaver.llm import LLMConfig
from dockweaver.manifest import RepoRecord
from dockweaver.report import generate_report
from dockweaver.runner import RunnerConfig, run_repo
from dockweaver.validate import ProbeResult, SmokeResult

from test_report import make_run

EXISTING_DOCKERFILE = "FROM node:latest\nWORKDIR /usr/local/npm\nCMD false\n"
REPAIRED_DOCKERFILE = "FROM node:20-alpine\nWORKDIR /app\nCMD npm test\n"
GENERATED_DOCKERFILE = "FROM node:20-alpine\nCOPY . .\nCMD node index.js\n"


def _setup_repo(tmp_path: Path, dockerfile: str | None) -> tuple[Path, Path, Path]:
    out = tmp_path / "out"
    repos = out / "work" / "repos"
    repo = repos / "widget"
    repo.mkdir(parents=True)
    (repo / "package.json").write_text('{"name": "widget"}\n', encoding="utf-8")
    if dockerfile is not None:
        (repo / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    reference = out / "work" / "reference"
    runs = out / "runs"
    return repos, reference, runs


def _patch_build(monkeypatch, build_outcomes, smoke_outcomes, probe_outcomes=None):
    state = {
        "builds": list(build_outcomes),
        "smokes": list(smoke_outcomes),
        "probes": list(probe_outcomes or []),
        "seen_dockerfiles": [],
    }

    class FakeCleanBuild:
        def __init__(self, name=None, builder=None):
            self.name = name
            self.builder = builder

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def build(self, dockerfile, context, image_tag, timeout=1200):
            text = Path(dockerfile).read_text(encoding="utf-8")
            state["seen_dockerfiles"].append(text)
            ok = bool(state["builds"].pop(0))
            return BuildResult(
                success=ok,
                image_tag=image_tag,
                duration_s=0.1,
                exit_code=0 if ok else 1,
                log="build ok\n" if ok else "build failed: missing dependency\n",
                command=["docker", "buildx", "build"],
                error="" if ok else "build failed: missing dependency",
            )

    def fake_smoke(image_tag, duration=10.0, mode="either", **kwargs):
        ok = bool(state["smokes"].pop(0))
        return SmokeResult(
            passed=ok,
            duration_s=0.1,
            still_running=False,
            exit_code=0 if ok else 2,
            logs="smoke ok\n" if ok else "container exited 2: CMD false\n",
            mode=mode,
        )

    def fake_probe(image_tag, command, **kwargs):
        ok = bool(state["probes"].pop(0))
        return ProbeResult(
            passed=ok,
            exit_code=0 if ok else 1,
            log="42 tests, 54 assertions, 0 failures\n" if ok else "cmd false exited 1\n",
            duration_s=0.1,
        )

    monkeypatch.setattr(runner_mod, "CleanBuild", FakeCleanBuild)
    monkeypatch.setattr(runner_mod, "smoke_test", fake_smoke)
    monkeypatch.setattr(runner_mod, "functional_probe", fake_probe)
    monkeypatch.setattr(
        runner_mod,
        "image_inspect",
        lambda image_tag: {
            "image_id": "sha256:fake",
            "size_mb": 10.0,
            "layers": 2,
            "entrypoint": None,
            "cmd": ["sh", "-c", "true"],
            "working_dir": "/app",
            "exposed_ports": [],
            "env": [],
        },
    )
    return state


def _record(repo: Path, *, mode: str, probe: str | None = None, extra=None) -> RepoRecord:
    extra_dict = {
        "skip_clone": True,
        "require_original": False,
        "mode": mode,
        "functional_probe": probe,
    }
    if mode == "use_existing":
        info = inspect_existing_dockerfile(repo, used=True)
        info["left_in_place"] = True
        extra_dict["existing_dockerfile"] = info
    if extra:
        extra_dict.update(extra)
    return RepoRecord(
        id="widget",
        repo_url="https://github.com/acme/widget",
        language="Node.js",
        source="test",
        extra=extra_dict,
    )


def _cfg(mode: str, *, max_rounds: int = 3, repair_on_validation: bool = True) -> RunnerConfig:
    return RunnerConfig(
        run_id="test",
        max_rounds=max_rounds,
        llm_perception=False,
        use_kg_generation=False,
        use_kg_repair=False,
        repair_on_validation=repair_on_validation,
        trivy=False,
        hadolint=False,
        mode=mode,
    )


def _llm_config():
    return LLMConfig(
        base_url="https://example.invalid",
        api_key="test-key",
        model="test-model",
    )


def test_use_existing_passes_without_llm(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING_DOCKERFILE)
    repo = repos / "widget"
    state = _patch_build(monkeypatch, [True], [True], [True])
    record = _record(repo, mode="use_existing", probe="npm test")
    result = run_repo(
        record,
        _cfg("use_existing"),
        None,  # no LLM config at all: a passing existing Dockerfile needs zero LLM calls
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "functional_verified"
    assert result["mode"] == "use_existing"
    assert result["original_dockerfile_present"] is True
    assert result["debug_rounds"] == 1
    assert len(result["attempts"]) == 1
    assert result["attempts"][0]["source"] == "existing"
    assert result["llm"]["calls"] == 0
    assert result["llm"]["prompt_tokens"] == 0
    assert result["llm"]["completion_tokens"] == 0
    assert state["seen_dockerfiles"] == [EXISTING_DOCKERFILE]
    run_dir = runs / "widget"
    assert (run_dir / "attempt_01" / "Dockerfile").read_text(encoding="utf-8") == EXISTING_DOCKERFILE
    assert not (run_dir / "llm.jsonl").exists()
    # Existing Dockerfile is recorded and remains in the working copy (not archived).
    info = result["existing_dockerfile"]
    assert info["present"] is True and info["used"] is True
    assert info["path"] == "Dockerfile"
    assert info["content"] == EXISTING_DOCKERFILE
    assert info["sha256"] and len(info["sha256"]) == 64
    assert info["mode"] and len(info["mode"]) == 4
    assert info["left_in_place"] is True and info["archived"] is False
    assert (repo / "Dockerfile").read_text(encoding="utf-8") == EXISTING_DOCKERFILE
    assert not (reference / "widget" / "dockerfile_archive.json").exists()


def test_use_existing_exit_zero_no_tests_probe_fails_attempt(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING_DOCKERFILE)
    repo = repos / "widget"
    _patch_build(monkeypatch, [True], [True])
    from dockweaver import validate as validate_mod

    monkeypatch.setattr(runner_mod, "functional_probe", validate_mod.functional_probe)
    monkeypatch.setattr(
        validate_mod,
        "run_cmd",
        lambda *a, **k: subprocess.CompletedProcess(
            list(a[0]) if a else [],
            0,
            stdout=(
                "> moment-strftime@0.5.0 test\n> jasmine-node spec\n\n"
                "File: /usr/local/npm/spec is missing.\n\n"
            ),
            stderr="",
        ),
    )
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing", max_rounds=1, repair_on_validation=False),
        None,
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "build_only"
    validation = result["attempts"][0]["validation"]
    assert validation["functional"]["passed"] is False
    assert validation["functional"]["reason"] == "no_tests_detected"
    assert "is missing" in validation["functional"]["evidence"]
    saved = json.loads(
        (runs / "widget" / "attempt_01" / "validation.json").read_text(encoding="utf-8")
    )
    assert saved["functional"]["passed"] is False
    assert saved["functional"]["reason"] == "no_tests_detected"
    assert saved["functional_passed"] is False
    assert saved["verification_passed"] is False


def test_use_existing_passes_without_probe_is_runtime_verified(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING_DOCKERFILE)
    repo = repos / "widget"
    _patch_build(monkeypatch, [True], [True])
    result = run_repo(
        _record(repo, mode="use_existing", probe=None),
        _cfg("use_existing"),
        None,
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "runtime_verified"
    assert result["attempts"][0]["source"] == "existing"
    assert result["llm"]["calls"] == 0


def test_use_existing_validation_failure_triggers_repair(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING_DOCKERFILE)
    repo = repos / "widget"
    _patch_build(monkeypatch, [True, True], [True, True], [False, True])
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append({"prompt": prompt, "tag": tag})
        return REPAIRED_DOCKERFILE

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing"),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "functional_verified"
    assert result["debug_rounds"] == 2
    assert [a["source"] for a in result["attempts"]] == ["existing", "repair"]
    assert result["attempts"][0]["validation"]["functional"]["passed"] is False
    assert result["attempts"][1]["validation"]["functional"]["passed"] is True
    assert len(calls) == 1
    assert calls[0]["tag"] == "repair-validation-1"
    assert EXISTING_DOCKERFILE in calls[0]["prompt"]
    assert "cmd false exited 1" in calls[0]["prompt"]
    assert (runs / "widget" / "attempt_01" / "Dockerfile").read_text(encoding="utf-8") == EXISTING_DOCKERFILE
    assert (runs / "widget" / "attempt_02" / "Dockerfile").read_text(encoding="utf-8") == REPAIRED_DOCKERFILE
    assert (repo / "Dockerfile").is_file()


def test_use_existing_build_failure_triggers_repair(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING_DOCKERFILE)
    repo = repos / "widget"
    _patch_build(monkeypatch, [False, True], [True])
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append({"prompt": prompt, "tag": tag})
        return REPAIRED_DOCKERFILE

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="use_existing", probe=None),
        _cfg("use_existing"),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "runtime_verified"
    assert result["debug_rounds"] == 2
    assert [a["source"] for a in result["attempts"]] == ["existing", "repair"]
    assert result["attempts"][0]["build"]["success"] is False
    assert len(calls) == 1
    assert calls[0]["tag"] == "repair-1"
    assert "build failed: missing dependency" in calls[0]["prompt"]


def test_use_existing_no_repair_on_validation_stops(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING_DOCKERFILE)
    repo = repos / "widget"
    _patch_build(monkeypatch, [True], [False])
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append(tag)
        return REPAIRED_DOCKERFILE

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="use_existing", probe=None),
        _cfg("use_existing", repair_on_validation=False),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "build_only"
    assert result["debug_rounds"] == 1
    assert result["attempts"][0]["source"] == "existing"
    assert calls == []


def test_use_existing_repair_respects_max_rounds_as_total_attempt_cap(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING_DOCKERFILE)
    repo = repos / "widget"
    _patch_build(monkeypatch, [True, True], [True, True], [False, False])
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append(tag)
        return REPAIRED_DOCKERFILE

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing", max_rounds=2),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["debug_rounds"] == 2
    assert [a["source"] for a in result["attempts"]] == ["existing", "repair"]
    assert calls == ["repair-validation-1"]
    assert result["status"] == "build_only"


def test_ignore_existing_archives_originals_and_generates_from_scratch(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING_DOCKERFILE)
    repo = repos / "widget"
    (repo / "sub").mkdir()
    (repo / "sub" / "Dockerfile.dev").write_text("FROM alpine\n", encoding="utf-8")
    state = _patch_build(monkeypatch, [True], [True])
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append(tag)
        return GENERATED_DOCKERFILE

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="ignore_existing"),
        _cfg("ignore_existing"),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "runtime_verified"
    assert result["mode"] == "ignore_existing"
    assert result["original_dockerfile_present"] is True
    assert result["attempts"][0]["source"] == "generated"
    assert state["seen_dockerfiles"] == [GENERATED_DOCKERFILE]
    assert calls == ["generate"]
    # Originals were moved out of the working copy and archived with metadata.
    assert not (repo / "Dockerfile").exists()
    assert not (repo / "sub" / "Dockerfile.dev").exists()
    assert (reference / "widget" / "Dockerfile").is_file()
    assert (reference / "widget" / "sub" / "Dockerfile.dev").is_file()
    assert (reference / "widget" / "dockerfile_archive.json").is_file()
    info = result["existing_dockerfile"]
    assert info["present"] is True
    assert info["used"] is False
    assert info["archived"] is True
    assert info["left_in_place"] is False
    assert info["paths"] == ["Dockerfile", "sub/Dockerfile.dev"]


def test_from_scratch_no_dockerfile_unchanged(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, None)
    repo = repos / "widget"
    _patch_build(monkeypatch, [True], [True], [True])
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append(tag)
        return GENERATED_DOCKERFILE

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="from_scratch", probe="npm test"),
        _cfg("from_scratch"),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "functional_verified"
    assert result["mode"] == "from_scratch"
    assert result["original_dockerfile_present"] is False
    assert result["attempts"][0]["source"] == "generated"
    assert calls == ["generate"]
    info = result["existing_dockerfile"]
    assert info["present"] is False
    assert info["used"] is False
    assert info["paths"] == []
    validation = result["validation"]
    assert validation["static"]["available"] is False
    assert validation["static"]["match"] is None
    assert not (reference / "widget" / "dockerfile_archive.json").exists()


def test_multi_dockerfile_prefers_root_dockerfile(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    (repo / "Containerfile").write_text("FROM busybox\n", encoding="utf-8")
    (repo / "Dockerfile").write_text(EXISTING_DOCKERFILE, encoding="utf-8")
    (repo / "sub" / "Dockerfile.dev").write_text("FROM alpine\n", encoding="utf-8")
    info = inspect_existing_dockerfile(repo, used=True)
    assert info["present"] is True
    assert info["path"] == "Dockerfile"
    assert info["paths"] == ["Containerfile", "Dockerfile", "sub/Dockerfile.dev"]
    assert info["content"] == EXISTING_DOCKERFILE
    assert len(info["files"]) == 3
    # Snapshotting never moves or hides originals.
    assert (repo / "Dockerfile").is_file()
    assert (repo / "Containerfile").is_file()
    # Without a root Dockerfile the first sorted match is used.
    (repo / "Dockerfile").unlink()
    info2 = inspect_existing_dockerfile(repo, used=True)
    assert info2["path"] == "Containerfile"
    assert info2["paths"] == ["Containerfile", "sub/Dockerfile.dev"]


# ---------------------------------------------------------------------------
# CLI and report mode coverage
# ---------------------------------------------------------------------------


def test_cli_parser_ignore_existing_default_and_flag():
    from dockweaver.cli import build_parser

    parser = build_parser()
    default = parser.parse_args(["generate", "src", "--out", "out"])
    assert default.ignore_existing is False
    flagged = parser.parse_args(["generate", "src", "--out", "out", "--ignore-existing"])
    assert flagged.ignore_existing is True
    sub_action = next(a for a in parser._actions if a.dest == "command")
    gen_help = sub_action.choices["generate"].format_help()
    assert "--ignore-existing" in gen_help
    assert "starting candidate" in gen_help
    assert "evaluation" in gen_help.lower()


def test_demo_scenarios_keep_old_runs_reproducible(tmp_path: Path):
    from dockweaver.cli import DEMO_SCENARIOS, _demo_generate_args

    by_name = {s["name"]: s for s in DEMO_SCENARIOS}
    for name in ("success", "repair", "leakage"):
        assert by_name[name].get("ignore_existing") is True
    assert by_name["user_existing"].get("ignore_existing") is False
    args = _demo_generate_args(
        scenario=by_name["success"],
        out_root=tmp_path,
        kg="data/kg/docs_kg.json",
        model=None,
        force=False,
    )
    assert args.ignore_existing is True
    assert "--ignore-existing" in args._command
    args_user = _demo_generate_args(
        scenario=by_name["user_existing"],
        out_root=tmp_path,
        kg="data/kg/docs_kg.json",
        model=None,
        force=False,
    )
    assert args_user.ignore_existing is False
    assert "--ignore-existing" not in args_user._command


def _fake_run_repo(monkeypatch, captured):
    def fake(record, cfg, llm_config, kg, **kwargs):
        captured.update(
            {
                "record": record,
                "cfg": cfg,
                "llm_config": llm_config,
                "kg": kg,
                "kwargs": kwargs,
            }
        )
        return {
            "repo_id": record.id,
            "status": "runtime_verified",
            "mode": record.extra.get("mode"),
            "existing_dockerfile": record.extra.get("existing_dockerfile"),
            "build_success": True,
            "runtime_success": True,
            "functional_success": None,
            "verification_success": True,
            "debug_rounds": 1,
            "llm": {"model": "test", "calls": 0, "prompt_tokens": 0, "completion_tokens": 0},
            "attempts": [{"round": 1, "source": "existing"}],
        }

    monkeypatch.setattr("dockweaver.cli.run_repo", fake)


def test_cli_default_uses_existing_and_records_before_run(tmp_path: Path, monkeypatch):
    from dockweaver.cli import main

    src = tmp_path / "widget"
    src.mkdir()
    (src / "Dockerfile").write_text(EXISTING_DOCKERFILE, encoding="utf-8")
    (src / "package.json").write_text('{"name": "widget"}\n', encoding="utf-8")
    out = tmp_path / "out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    captured: dict = {}
    _fake_run_repo(monkeypatch, captured)
    code = main(
        ["generate", str(src), "--out", str(out), "--no-kg", "--no-report", "--max-rounds", "5"]
    )
    assert code == 0
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["mode"] == "use_existing"
    assert meta["ignore_existing"] is False
    info = meta["existing_dockerfile"]
    assert info["present"] is True and info["used"] is True
    assert info["path"] == "Dockerfile"
    assert info["content"] == EXISTING_DOCKERFILE
    assert info["mode"] and len(info["mode"]) == 4
    assert info["sha256"]
    assert meta["leakage"]["archived_count"] == 0
    assert meta["leakage"]["verified_clean"] is None
    assert meta["leakage"]["originals_left_in_place"] is True
    assert meta["leakage"]["worktree_dockerfiles_before"] == 1
    assert meta["leakage"]["worktree_dockerfiles_after"] == 1
    assert meta["result"]["mode"] == "use_existing"
    assert meta["result"]["initial_source"] == "existing"
    assert meta["llm"]["configured"] is False
    # Original stays in the working copy; nothing is archived.
    repo_dir = out / "work" / "repos" / "widget"
    assert (repo_dir / "Dockerfile").read_text(encoding="utf-8") == EXISTING_DOCKERFILE
    assert not (out / "work" / "reference" / "widget" / "dockerfile_archive.json").exists()
    record = captured["record"]
    assert captured["cfg"].mode == "use_existing"
    assert captured["llm_config"] is None
    assert record.extra["mode"] == "use_existing"
    assert record.extra["existing_dockerfile"]["path"] == "Dockerfile"
    assert record.original_dockerfile_paths == ["Dockerfile"]
    command = (out / "command.txt").read_text(encoding="utf-8")
    assert "--ignore-existing" not in command


def test_cli_ignore_existing_archives_hides_and_records(tmp_path: Path, monkeypatch, capsys):
    from dockweaver.cli import main

    src = tmp_path / "widget"
    src.mkdir()
    (src / "sub").mkdir()
    (src / "Dockerfile").write_text(EXISTING_DOCKERFILE, encoding="utf-8")
    (src / "sub" / "Dockerfile.dev").write_text("FROM alpine\n", encoding="utf-8")
    (src / "package.json").write_text('{"name": "widget"}\n', encoding="utf-8")
    out = tmp_path / "out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    monkeypatch.setenv("DOCKWEAVER_LLM_API_KEY", "test-key")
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
            "--ignore-existing",
        ]
    )
    assert code == 0
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["mode"] == "ignore_existing"
    assert meta["ignore_existing"] is True
    info = meta["existing_dockerfile"]
    assert info["present"] is True
    assert info["used"] is False
    assert info["archived"] is True
    assert info["left_in_place"] is False
    assert info["paths"] == ["Dockerfile", "sub/Dockerfile.dev"]
    leakage = meta["leakage"]
    assert leakage["archived_count"] == 2
    assert leakage["worktree_dockerfiles_before"] == 2
    assert leakage["worktree_dockerfiles_after"] == 0
    assert leakage["verified_clean"] is True
    repo_dir = out / "work" / "repos" / "widget"
    assert not (repo_dir / "Dockerfile").exists()
    assert not (repo_dir / "sub" / "Dockerfile.dev").exists()
    ref_dir = out / "work" / "reference" / "widget"
    assert (ref_dir / "Dockerfile").is_file()
    assert (ref_dir / "sub" / "Dockerfile.dev").is_file()
    assert (ref_dir / "dockerfile_archive.json").is_file()
    assert captured["cfg"].mode == "ignore_existing"
    assert captured["record"].extra["mode"] == "ignore_existing"
    assert "--ignore-existing" in (out / "command.txt").read_text(encoding="utf-8")


def test_cli_no_dockerfile_is_from_scratch(tmp_path: Path, monkeypatch):
    from dockweaver.cli import main

    src = tmp_path / "plain"
    src.mkdir()
    (src / "package.json").write_text('{"name": "plain"}\n', encoding="utf-8")
    out = tmp_path / "out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    monkeypatch.setenv("DOCKWEAVER_LLM_API_KEY", "test-key")
    captured: dict = {}
    _fake_run_repo(monkeypatch, captured)
    code = main(["generate", str(src), "--out", str(out), "--no-kg", "--no-report"])
    assert code == 0
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["mode"] == "from_scratch"
    info = meta["existing_dockerfile"]
    assert info["present"] is False
    assert info["used"] is False
    assert info["paths"] == []
    assert meta["leakage"]["archived_count"] == 0
    assert meta["leakage"]["verified_clean"] is True
    assert meta["leakage"]["originals_left_in_place"] is False
    assert captured["cfg"].mode == "from_scratch"


def test_report_user_mode_shows_existing_dockerfile_section(tmp_path: Path):
    out = make_run(tmp_path)
    run = out / "runs" / "acme__widget"
    result_path = run / "result.json"
    meta_path = out / "run_meta.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    existing = {
        "present": True,
        "used": True,
        "path": "Dockerfile",
        "paths": ["Dockerfile"],
        "sha256": "a" * 64,
        "combined_sha256": "b" * 64,
        "size": 42,
        "mode": "0644",
        "content": "FROM node:latest\nCMD false\n",
        "files": [
            {
                "rel_path": "Dockerfile",
                "sha256": "a" * 64,
                "size": 42,
                "mode": "0644",
                "content": "FROM node:latest\nCMD false\n",
            }
        ],
        "archived": False,
        "left_in_place": True,
    }
    result["mode"] = "use_existing"
    result["existing_dockerfile"] = existing
    result["original_dockerfile_present"] = True
    result["attempts"][0]["source"] = "existing"
    result["attempts"][1]["source"] = "repair"
    meta["mode"] = "use_existing"
    meta["existing_dockerfile"] = existing
    meta["leakage"] = {
        "mode": "use_existing",
        "guard_applied": False,
        "archived_count": 0,
        "archived_files": [],
        "combined_sha256": None,
        "worktree_dockerfiles_before": 1,
        "worktree_dockerfiles_after": 1,
        "verified_clean": None,
        "originals_left_in_place": True,
        "archive_dir": None,
    }
    result_path.write_text(json.dumps(result), encoding="utf-8")
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    html = generate_report(out).read_text(encoding="utf-8")
    assert "use_existing (validate/repair existing Dockerfile)" in html
    assert "Existing Dockerfile used as starting point" in html
    assert "Existing Dockerfile (default user mode)" in html
    assert "Existing Dockerfile (attempt 1, source: existing)" in html
    assert "source: existing" in html
    assert "source: repair" in html
    assert "FROM node:latest" in html
    assert "Leakage guard" not in html
    assert "Archived originals" not in html
    # Status derivation remains driven by validation evidence.
    assert '<span class="badge ok">functional_verified</span>' in html


def test_report_ignore_existing_mode_shows_leakage_guard(tmp_path: Path):
    out = make_run(tmp_path)
    run = out / "runs" / "acme__widget"
    result_path = run / "result.json"
    meta_path = out / "run_meta.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    existing = {
        "present": True,
        "used": False,
        "path": "Dockerfile",
        "paths": ["Dockerfile"],
        "sha256": "a" * 64,
        "combined_sha256": "b" * 64,
        "content": "FROM node:latest\n",
        "files": [],
        "archived": True,
        "left_in_place": False,
    }
    result["mode"] = "ignore_existing"
    result["existing_dockerfile"] = existing
    result["attempts"][0]["source"] = "generated"
    result["attempts"][1]["source"] = "repair"
    meta["mode"] = "ignore_existing"
    meta["ignore_existing"] = True
    meta["existing_dockerfile"] = existing
    result_path.write_text(json.dumps(result), encoding="utf-8")
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    html = generate_report(out).read_text(encoding="utf-8")
    assert "ignore_existing (from scratch, evaluation/leakage-guarded)" in html
    assert "Leakage guard (from-scratch evaluation mode)" in html
    assert "Leakage guard verified" in html
    assert "Archived originals" in html
    assert "source: generated" in html
    assert "source: repair" in html


def test_report_from_scratch_mode_is_explicit(tmp_path: Path):
    out = make_run(tmp_path)
    run = out / "runs" / "acme__widget"
    result_path = run / "result.json"
    meta_path = out / "run_meta.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    no_original = {
        "available": False,
        "reason": "no original Dockerfile/Containerfile in repository",
        "match": None,
        "checks": {},
        "env_diff": {},
        "original": None,
        "generated": None,
    }
    result["mode"] = "from_scratch"
    result["existing_dockerfile"] = {
        "present": False,
        "used": False,
        "path": None,
        "paths": [],
        "sha256": None,
        "content": None,
        "files": [],
        "archived": False,
        "left_in_place": False,
    }
    result["original_dockerfile_present"] = False
    result["validation"]["static"] = no_original
    result["attempts"][-1]["validation"]["static"] = no_original
    result["attempts"][0]["source"] = "generated"
    meta["mode"] = "from_scratch"
    meta["existing_dockerfile"] = result["existing_dockerfile"]
    meta["leakage"] = {
        "mode": "from_scratch",
        "guard_applied": False,
        "archived_count": 0,
        "archived_files": [],
        "combined_sha256": None,
        "worktree_dockerfiles_before": 0,
        "worktree_dockerfiles_after": 0,
        "verified_clean": True,
        "originals_left_in_place": False,
        "archive_dir": None,
    }
    result_path.write_text(json.dumps(result), encoding="utf-8")
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    html = generate_report(out).read_text(encoding="utf-8")
    assert "from_scratch (no existing Dockerfile)" in html
    assert "Leakage guard (from-scratch mode)" in html
    assert "No original Dockerfile or Containerfile was present" in html
    assert "source: generated" in html
