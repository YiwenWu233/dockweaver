"""Tests for optional ``--optimize`` comparison and quality metrics (mocked, no LLM/Docker)."""
from __future__ import annotations

import json
from pathlib import Path

from dockweaver import runner as runner_mod
from dockweaver.build import BuildResult
from dockweaver.checkout import inspect_existing_dockerfile
from dockweaver.llm import LLMConfig
from dockweaver.manifest import RepoRecord
from dockweaver.quality import decide_optimization, dockerfile_quality_metrics
from dockweaver.report import generate_report
from dockweaver.runner import RunnerConfig, run_repo
from dockweaver.validate import ProbeResult, SmokeResult

EXISTING = "FROM node:latest\nWORKDIR /app\nCMD false\n"
IMPROVED = (
    "FROM node:20-alpine\n"
    "WORKDIR /app\n"
    "COPY . .\n"
    "USER node\n"
    "CMD npm test\n"
)
GENERATED = "FROM node:20-alpine\nCOPY . .\nCMD node index.js\n"
REPAIRED = "FROM node:20-alpine\nWORKDIR /app\nCMD npm test\n"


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


def _patch_pipeline(
    monkeypatch,
    *,
    builds,
    smokes,
    probes=None,
    hadolint_totals=None,
    image_sizes=None,
):
    state = {
        "builds": list(builds),
        "smokes": list(smokes),
        "probes": list(probes or []),
        "hadolint": list(hadolint_totals) if hadolint_totals is not None else None,
        "sizes": list(image_sizes) if image_sizes is not None else None,
        "seen": [],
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
            state["seen"].append(Path(dockerfile).read_text(encoding="utf-8"))
            ok = bool(state["builds"].pop(0))
            return BuildResult(
                success=ok,
                image_tag=image_tag,
                duration_s=0.1,
                exit_code=0 if ok else 1,
                log="build ok\n" if ok else "build failed\n",
                command=["docker", "buildx", "build"],
                error="" if ok else "build failed",
            )

    def fake_smoke(image_tag, duration=10.0, mode="either", **kwargs):
        ok = bool(state["smokes"].pop(0))
        return SmokeResult(
            passed=ok,
            duration_s=0.1,
            still_running=False,
            exit_code=0 if ok else 2,
            logs="smoke ok\n" if ok else "smoke failed\n",
            mode=mode,
        )

    def fake_probe(image_tag, command, **kwargs):
        ok = bool(state["probes"].pop(0))
        return ProbeResult(
            passed=ok,
            exit_code=0 if ok else 1,
            log="ok\n" if ok else "probe failed\n",
            duration_s=0.1,
        )

    def fake_hadolint(dockerfile, binary="hadolint"):
        total = state["hadolint"].pop(0) if state["hadolint"] else 0
        return {"returncode": 0, "total": total, "by_severity": {"warning": total}, "issues": [], "stderr": ""}

    def fake_inspect(image_tag):
        size = state["sizes"].pop(0) if state["sizes"] else 10.0
        return {
            "image_id": "sha256:fake",
            "size_mb": size,
            "layers": 3,
            "entrypoint": None,
            "cmd": ["sh", "-c", "true"],
            "working_dir": "/app",
            "exposed_ports": [],
            "env": [],
        }

    monkeypatch.setattr(runner_mod, "CleanBuild", FakeCleanBuild)
    monkeypatch.setattr(runner_mod, "smoke_test", fake_smoke)
    monkeypatch.setattr(runner_mod, "functional_probe", fake_probe)
    monkeypatch.setattr(runner_mod, "hadolint", fake_hadolint)
    monkeypatch.setattr(runner_mod, "image_inspect", fake_inspect)
    monkeypatch.setattr(runner_mod, "remove_image", lambda tag: None)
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


def _cfg(
    mode: str,
    *,
    optimize: bool = False,
    max_rounds: int = 3,
    hadolint: bool = True,
    repair_on_validation: bool = True,
) -> RunnerConfig:
    return RunnerConfig(
        run_id="test",
        max_rounds=max_rounds,
        llm_perception=False,
        use_kg_generation=False,
        use_kg_repair=False,
        repair_on_validation=repair_on_validation,
        trivy=False,
        hadolint=hadolint,
        mode=mode,
        optimize=optimize,
    )


def _llm_config() -> LLMConfig:
    return LLMConfig(base_url="https://example.invalid", api_key="test-key", model="test-model")


# ---------------------------------------------------------------------------
# Quality metric parsing
# ---------------------------------------------------------------------------


def test_quality_metrics_parse_pinning_user_and_stages():
    m = dockerfile_quality_metrics("FROM node\nRUN echo hi\n")
    assert m["base_images"] == ["node"]
    assert m["base_image_pinned"] is False
    assert m["uses_latest_base"] is True
    assert m["non_root_user"] is False
    assert m["stages"] == 1
    assert m["multi_stage"] is False
    assert m["hadolint_issues"] is None
    assert m["image_size_mb"] is None

    multi = dockerfile_quality_metrics(
        "FROM node:20-alpine AS build\nFROM build\nUSER 1000:1000\n"
    )
    assert multi["base_images"] == ["node:20-alpine"]  # stage reference ignored
    assert multi["base_image_pinned"] is True
    assert multi["uses_latest_base"] is False
    assert multi["final_user"] == "1000:1000"
    assert multi["non_root_user"] is True
    assert multi["stages"] == 2
    assert multi["multi_stage"] is True

    for ref, pinned in [
        ("nginx@sha256:abc", True),
        ("nginx:1.25", True),
        ("nginx:latest", False),
        ("localhost:5000/repo:1.0", True),
        ("localhost:5000/repo", False),
        ("scratch", True),
    ]:
        m = dockerfile_quality_metrics(f"FROM {ref}\n")
        assert m["base_image_pinned"] is pinned, ref

    base_root = dockerfile_quality_metrics("FROM alpine:3.20\nUSER root\n")
    assert base_root["non_root_user"] is False
    assert dockerfile_quality_metrics("FROM alpine:3.20\nUSER root\nUSER app\n")["non_root_user"] is True
    assert dockerfile_quality_metrics("FROM alpine:3.20\nUSER 0:0\n")["non_root_user"] is False


def test_quality_metrics_read_attempt_data():
    attempt = {
        "hadolint": {"total": 3, "by_severity": {"warning": 3}},
        "image": {"size_mb": 42.5, "layers": 4},
    }
    m = dockerfile_quality_metrics("FROM alpine:3.20\n", attempt=attempt)
    assert m["hadolint_issues"] == 3
    assert m["image_size_mb"] == 42.5
    assert m["layers"] == 4
    assert "method" in m and m["method"]["parser"]


def test_decision_rule():
    original = {
        "base_image_pinned": False,
        "uses_latest_base": True,
        "non_root_user": False,
        "multi_stage": False,
        "hadolint_issues": 5,
        "image_size_mb": 120.0,
    }
    better = {
        "base_image_pinned": True,
        "uses_latest_base": False,
        "non_root_user": True,
        "multi_stage": False,
        "hadolint_issues": 0,
        "image_size_mb": 80.0,
    }
    d = decide_optimization(original, better, original_status="functional_verified", candidate_status="functional_verified")
    assert d["recommended"] is True
    assert "hadolint_issues" in d["improvements"]
    assert d["regressions"] == []

    # Weaker validation is never recommended even if metrics are better.
    d = decide_optimization(original, better, original_status="functional_verified", candidate_status="runtime_verified")
    assert d["recommended"] is False
    assert d["validation_ok"] is False

    # A regression blocks recommendation.
    regressed = dict(better)
    regressed["image_size_mb"] = 150.0
    d = decide_optimization(original, regressed, original_status="functional_verified", candidate_status="functional_verified")
    assert d["recommended"] is False
    assert "image_size_mb" in d["regressions"]

    # No improvement keeps the original.
    same = dict(original)
    d = decide_optimization(original, same, original_status="runtime_verified", candidate_status="runtime_verified")
    assert d["recommended"] is False
    assert "did not improve" in " ".join(d["reasons"])

    # Missing Hadolint/image size values are skipped, not treated as regressions.
    partial_orig = dict(original, hadolint_issues=None, image_size_mb=None)
    partial_cand = dict(original, non_root_user=True, hadolint_issues=0, image_size_mb=None)
    d = decide_optimization(partial_orig, partial_cand, original_status="runtime_verified", candidate_status="runtime_verified")
    assert d["recommended"] is True
    assert set(d["skipped_metrics"]) >= {"hadolint_issues", "image_size_mb"}

    # Failed candidate.
    d = decide_optimization(original, None, original_status="functional_verified", candidate_status=None)
    assert d["recommended"] is False


# ---------------------------------------------------------------------------
# Runner integration (mocked Docker / LLM)
# ---------------------------------------------------------------------------


def test_optimize_better_candidate_recommended_and_rendered(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING)
    repo = repos / "widget"
    _patch_pipeline(
        monkeypatch,
        builds=[True, True],
        smokes=[True, True],
        probes=[True, True],
        hadolint_totals=[5, 0],
        image_sizes=[120.0, 80.0],
    )
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append({"tag": tag, "prompt": prompt})
        return IMPROVED

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing", optimize=True),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert [a["source"] for a in result["attempts"]] == ["existing", "optimize"]
    assert result["debug_rounds"] == 2
    assert result["status"] == "functional_verified"
    assert result["llm_required"] is True
    assert result["optimization"]["requested"] is True
    assert result["optimization"]["skipped"] is False
    optimization = result["optimization"]
    assert optimization["selected"] == "improved"
    assert optimization["selected_attempt"] == 2
    assert optimization["decision"]["recommended"] is True
    assert optimization["original_metrics"]["hadolint_issues"] == 5
    assert optimization["candidate_metrics"]["hadolint_issues"] == 0
    assert optimization["original_metrics"]["base_image_pinned"] is False
    assert optimization["candidate_metrics"]["base_image_pinned"] is True
    assert optimization["candidate_metrics"]["non_root_user"] is True
    assert len(calls) == 1
    assert calls[0]["tag"] == "optimize"
    assert "Original (validated) Dockerfile" in calls[0]["prompt"]
    assert "FROM node:latest" in calls[0]["prompt"]
    assert "Quality metrics of the original" in calls[0]["prompt"]
    # The recommended attempt drives the top-level fields.
    assert result["image"]["size_mb"] == 80.0
    assert result["validation"]["functional"]["passed"] is True
    assert (runs / "widget" / "attempt_01" / "Dockerfile").read_text(encoding="utf-8") == EXISTING
    assert (runs / "widget" / "attempt_02" / "Dockerfile").read_text(encoding="utf-8") == IMPROVED

    html = generate_report(tmp_path / "out").read_text(encoding="utf-8")
    assert "Optimization comparison" in html
    assert "Recommended: improved candidate" in html
    assert "improved candidate" in html
    assert "hadolint_issues" in html
    assert "Source: optimize".lower() in html.lower() or "source: optimize" in html


def test_optimize_candidate_fails_validation_keeps_original(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING)
    repo = repos / "widget"
    _patch_pipeline(
        monkeypatch,
        builds=[True, True],
        smokes=[True, True],
        probes=[True, False],
        hadolint_totals=[5, 0],
        image_sizes=[120.0, 80.0],
    )
    monkeypatch.setattr(
        runner_mod,
        "_dockerfile_from_llm",
        lambda llm, prompt, *, tag, temperature=0.2: IMPROVED,
    )
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing", optimize=True),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert [a["source"] for a in result["attempts"]] == ["existing", "optimize"]
    assert result["attempts"][1]["validation"]["functional"]["passed"] is False
    assert result["status"] == "functional_verified"
    assert result["functional_success"] is True
    assert result["validation"]["functional"]["passed"] is True
    assert result["optimization"]["candidate_failed"] is True
    assert result["optimization"]["selected"] == "original"
    assert result["optimization"]["selected_attempt"] == 1
    assert result["optimization"]["decision"]["recommended"] is False
    assert result["optimization"]["candidate_status"] == "build_only"
    html = generate_report(tmp_path / "out").read_text(encoding="utf-8")
    assert "Recommendation: keep the original Dockerfile" in html
    assert "Optimization candidate failed validation" in html


def test_optimize_candidate_build_failure_keeps_original(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING)
    repo = repos / "widget"
    _patch_pipeline(monkeypatch, builds=[True, False], smokes=[True], probes=[True])
    monkeypatch.setattr(
        runner_mod,
        "_dockerfile_from_llm",
        lambda llm, prompt, *, tag, temperature=0.2: IMPROVED,
    )
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing", optimize=True),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert [a["source"] for a in result["attempts"]] == ["existing", "optimize"]
    assert result["attempts"][1]["build"]["success"] is False
    assert result["status"] == "functional_verified"
    assert result["optimization"]["selected"] == "original"
    assert result["optimization"]["candidate_status"] == "failed"
    assert result["optimization"]["decision"]["recommended"] is False


def test_optimize_without_key_skips_with_clear_note(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING)
    repo = repos / "widget"
    _patch_pipeline(monkeypatch, builds=[True], smokes=[True], probes=[True])
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append(tag)
        return IMPROVED

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing", optimize=True),
        None,  # no key / no LLM config
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert calls == []
    assert len(result["attempts"]) == 1
    assert result["attempts"][0]["source"] == "existing"
    assert result["status"] == "functional_verified"
    assert result["llm"]["calls"] == 0
    assert result["llm_required"] is True
    assert result["optimization"]["skipped"] is True
    assert "no LLM API key" in result["optimization"]["skip_reason"]
    assert result["optimization"]["decision"]["recommended"] is False
    assert any("optimization skipped" in s for s in result["llm_skipped"])
    assert not (runs / "widget" / "attempt_02").exists()
    html = generate_report(tmp_path / "out").read_text(encoding="utf-8")
    assert "Optimization skipped" in html
    assert "no LLM API key" in html


def test_from_scratch_with_optimize_is_harmless_and_documented(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, None)
    repo = repos / "widget"
    _patch_pipeline(monkeypatch, builds=[True], smokes=[True], probes=[True])
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append(tag)
        return GENERATED

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="from_scratch", probe="npm test"),
        _cfg("from_scratch", optimize=True),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert calls == ["generate"]
    assert [a["source"] for a in result["attempts"]] == ["generated"]
    assert result["status"] == "functional_verified"
    assert result["optimization"]["applicable"] is False
    assert result["optimization"]["skipped"] is True
    assert "no existing Dockerfile" in result["optimization"]["skip_reason"]
    html = generate_report(tmp_path / "out").read_text(encoding="utf-8")
    assert "Optimization skipped" in html


def test_existing_failure_repairs_without_separate_optimize_step(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING)
    repo = repos / "widget"
    _patch_pipeline(
        monkeypatch,
        builds=[True, True],
        smokes=[True, True],
        probes=[False, True],
        hadolint_totals=[5, 1],
        image_sizes=[120.0, 100.0],
    )
    calls = []

    def fake_from_llm(llm, prompt, *, tag, temperature=0.2):
        calls.append(tag)
        return REPAIRED

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", fake_from_llm)
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing", optimize=True),
        _llm_config(),
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert calls == ["repair-validation-1"]
    assert [a["source"] for a in result["attempts"]] == ["existing", "repair"]
    assert result["status"] == "functional_verified"
    assert result["optimization"]["skipped"] is True
    assert "did not pass validation" in result["optimization"]["skip_reason"]


def test_existing_failure_without_key_records_clear_repair_error(tmp_path: Path, monkeypatch):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING)
    repo = repos / "widget"
    _patch_pipeline(monkeypatch, builds=[True], smokes=[True], probes=[False])
    result = run_repo(
        _record(repo, mode="use_existing", probe="npm test"),
        _cfg("use_existing", optimize=False),
        None,
        None,
        repos_dir=repos,
        reference_dir=reference,
        out_root=runs,
    )
    assert result["status"] == "build_only"
    assert len(result["attempts"]) == 1
    assert result["attempts"][0]["source"] == "existing"
    assert bool(result["attempts"][0]["build"]["success"]) is True
    assert "LLM key required to repair/generate" in result["attempts"][0]["repair_error"]
    assert result["llm_required"] is True
    assert any("LLM key required" in s for s in result["llm_skipped"])
    assert any("LLM key required" in e for e in result["errors"])
    assert (runs / "widget" / "attempt_01" / "Dockerfile").is_file()
    html = generate_report(tmp_path / "out").read_text(encoding="utf-8")
    assert "LLM key required to repair/generate" in html


def test_report_without_optimization_has_no_optimization_section(tmp_path: Path):
    repos, reference, runs = _setup_repo(tmp_path, EXISTING)
    # Build a minimal result without optimization and render it.
    repo = repos / "widget"
    result = {
        "repo_id": "widget",
        "repo_url": "https://github.com/acme/widget",
        "language": "Node.js",
        "method": "dweaver",
        "model": None,
        "run_id": "test",
        "commit": None,
        "status": "functional_verified",
        "mode": "use_existing",
        "existing_dockerfile": inspect_existing_dockerfile(repo, used=True),
        "attempts": [
            {
                "round": 1,
                "source": "existing",
                "dockerfile": EXISTING,
                "dockerfile_sha256": "a" * 64,
                "build": {"success": True, "exit_code": 0, "duration_s": 0.1},
                "validation": {
                    "smoke": {"passed": True, "exit_code": 0, "duration_s": 0.1},
                    "functional": {"passed": True, "exit_code": 0, "duration_s": 0.1},
                    "static": {"available": True, "match": True, "checks": {}},
                    "functional_passed": True,
                    "verification_passed": True,
                },
            }
        ],
        "validation": {
            "smoke": {"passed": True},
            "functional": {"passed": True},
            "functional_passed": True,
            "verification_passed": True,
        },
        "build_success": True,
        "runtime_success": True,
        "functional_success": True,
        "verification_success": True,
        "debug_rounds": 1,
        "llm": {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0},
        "errors": [],
    }
    run_dir = runs / "widget"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
    html = generate_report(tmp_path / "out").read_text(encoding="utf-8")
    assert "Optimization comparison" not in html


def _cli_repo(tmp_path: Path) -> Path:
    src = tmp_path / "acme_widget"
    src.mkdir()
    (src / "Dockerfile").write_text(EXISTING, encoding="utf-8")
    (src / "package.json").write_text(
        '{"name": "widget", "scripts": {"test": "mocha"}}\n', encoding="utf-8"
    )
    return src


def _clear_keys(monkeypatch):
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def test_cli_keyfree_existing_validation_full_layout(tmp_path: Path, monkeypatch):
    from dockweaver.cli import main

    src = _cli_repo(tmp_path)
    out = tmp_path / "out"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    _patch_pipeline(monkeypatch, builds=[True], smokes=[True], probes=[True], hadolint_totals=[2], image_sizes=[50.0])

    def forbidden_llm(*args, **kwargs):
        raise AssertionError("LLM must not be called for a passing existing Dockerfile")

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", forbidden_llm)
    code = main(["generate", str(src), "--out", str(out), "--no-kg"])
    assert code == 0
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["mode"] == "use_existing"
    assert meta["llm"]["configured"] is False
    assert meta["llm_required"] is False
    assert meta["llm_skipped"] == []
    assert meta["functional_probe"] == "npm test"
    assert meta["functional_probe_source"] == "auto"
    assert meta["status"] == "functional_verified"
    assert meta["result"]["llm"]["calls"] == 0
    assert "optimization" not in meta["result"] or meta["result"]["optimization"] is None
    run_dir = out / "runs" / "acme_widget"
    result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "functional_verified"
    assert result["llm"]["calls"] == 0
    assert not (run_dir / "llm.jsonl").exists()
    report = (out / "report.html").read_text(encoding="utf-8")
    assert "DockWeaver report" in report
    assert "Optimization comparison" not in report
    assert "--ignore-existing" not in (out / "command.txt").read_text(encoding="utf-8")


def test_cli_optimize_without_key_validates_and_records_skipped(tmp_path: Path, monkeypatch):
    from dockweaver.cli import main

    src = _cli_repo(tmp_path)
    out = tmp_path / "out_opt"
    monkeypatch.setattr("dockweaver.cli.docker_available", lambda: True)
    _clear_keys(monkeypatch)
    _patch_pipeline(monkeypatch, builds=[True], smokes=[True], probes=[True], hadolint_totals=[2], image_sizes=[50.0])

    def forbidden_llm(*args, **kwargs):
        raise AssertionError("LLM must not be called when no key is configured")

    monkeypatch.setattr(runner_mod, "_dockerfile_from_llm", forbidden_llm)
    code = main(["generate", str(src), "--out", str(out), "--no-kg", "--optimize"])
    assert code == 0
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["optimize"] is True
    assert meta["llm"]["configured"] is False
    assert meta["llm_required"] is True
    assert any("optimization skipped" in s for s in meta["llm_skipped"])
    assert meta["optimization"]["skipped"] is True
    assert "no LLM API key" in meta["optimization"]["skip_reason"]
    assert meta["optimization"]["decision"]["recommended"] is False
    result = json.loads((out / "runs" / "acme_widget" / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "functional_verified"
    assert len(result["attempts"]) == 1
    assert result["llm"]["calls"] == 0
    assert "--optimize" in (out / "command.txt").read_text(encoding="utf-8")
    report = (out / "report.html").read_text(encoding="utf-8")
    assert "Optimization comparison" in report
    assert "Optimization skipped" in report
    assert "no LLM API key" in report
