import json
from pathlib import Path

from dockweaver.report import generate_report, resolve_run
from dockweaver.runner import derive_status


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def make_run(tmp_path: Path) -> Path:
    out = tmp_path / "demo_out"
    run = out / "runs" / "acme__widget"
    att1 = run / "attempt_01"
    att2 = run / "attempt_02"
    att1.mkdir(parents=True)
    att2.mkdir(parents=True)
    (out / "work" / "reference" / "acme__widget").mkdir(parents=True)
    (out / "work" / "reference" / "acme__widget" / "dockerfile_archive.json").write_text(
        json.dumps(
            {
                "files": [
                    {
                        "rel_path": "Dockerfile",
                        "sha256": "a" * 64,
                        "size": 42,
                    }
                ],
                "combined_sha256": "b" * 64,
            }
        ),
        encoding="utf-8",
    )
    (att1 / "Dockerfile").write_text("FROM node:20-alpine\nRUN npm ci\n", encoding="utf-8")
    (att2 / "Dockerfile").write_text(
        "FROM node:20-alpine\nCOPY . .\nRUN npm ci\n", encoding="utf-8"
    )
    (att1 / "build.log").write_text("#1 build failed: missing go.sum entry\n", encoding="utf-8")
    (att2 / "build.log").write_text("#1 build succeeded\n", encoding="utf-8")
    validation = {
        "smoke": {
            "passed": True,
            "still_running": False,
            "exit_code": 0,
            "duration_s": 1.2,
            "mode": "either",
            "logs_tail": "ok\n",
        },
        "runtime_success": True,
        "static": {
            "match": False,
            "checks": {"entrypoint": True, "cmd": False},
            "original": {"cmd": ["/bin/sh", "-c", "false"]},
            "generated": {"cmd": ["node", "index.js"]},
        },
        "static_match": False,
        "functional": {
            "passed": True,
            "exit_code": 0,
            "duration_s": 3.4,
            "timed_out": False,
            "log_tail": "42 tests, 54 assertions, 0 failures\n",
        },
        "functional_passed": True,
        "verification_passed": True,
    }
    result = {
        "repo_id": "acme__widget",
        "repo_url": "https://github.com/acme/widget",
        "language": "Node.js",
        "method": "dweaver",
        "model": "deepseek-flash",
        "run_id": "report-test",
        "commit": "1234567890abcdef",
        "status": "verified",
        "attempts": [
            {
                "round": 1,
                "dockerfile": "FROM node:20-alpine\nRUN npm ci\n",
                "dockerfile_sha256": "c" * 64,
                "build": {
                    "success": False,
                    "exit_code": 1,
                    "duration_s": 4.5,
                    "error": "missing go.sum entry",
                    "log_tail": "missing go.sum entry",
                    "image_tag": "img-r1",
                    "command": ["docker", "buildx", "build"],
                },
                "build_failed": True,
                "repair_knowledge": {
                    "matched": True,
                    "error": {
                        "id": "err:go-sum",
                        "symptom": "missing go.sum entry",
                        "root_cause": "dependencies not downloaded",
                        "provenance": "https://docs.docker.com/reference/dockerfile/",
                    },
                    "solutions": [
                        {
                            "id": "sol:go-mod-download",
                            "text": "Copy go.mod and go.sum, then download modules",
                            "code": "RUN go mod download",
                            "provenance": "https://go.dev/ref/mod#go-mod-download",
                        }
                    ],
                },
            },
            {
                "round": 2,
                "dockerfile": "FROM node:20-alpine\nCOPY . .\nRUN npm ci\n",
                "dockerfile_sha256": "d" * 64,
                "build": {
                    "success": True,
                    "exit_code": 0,
                    "duration_s": 6.7,
                    "error": "",
                    "log_tail": "#1 build succeeded",
                    "image_tag": "img-r2",
                    "command": ["docker", "buildx", "build"],
                },
                "validation": validation,
                "hadolint": {"total": 1, "by_severity": {"info": 1}},
                "image": {
                    "size_mb": 120.5,
                    "layers": 7,
                    "entrypoint": None,
                    "cmd": ["node", "index.js"],
                    "working_dir": "/app",
                    "exposed_ports": [],
                },
            },
        ],
        "generation": {
            "profile": {"language": "nodejs", "test_command": "npm test"},
            "selected_files": ["package.json", "README.md"],
            "knowledge": {
                "language": "Node.js",
                "base_image": {"name": "node:20-alpine", "provenance": "https://hub.docker.com/_/node"},
                "exemplar": {"name": "Node.js-Express-Best-Practice", "provenance": "https://docs.docker.com/build/building/best-practices/"},
                "good_instructions": [{"code": "FROM node:20-alpine"}],
                "bad_instructions": [{"code": "ADD . /app"}],
            },
        },
        "validation": validation,
        "llm": {
            "model": "deepseek-flash",
            "calls": 3,
            "prompt_tokens": 1000,
            "completion_tokens": 500,
        },
        "errors": [],
        "build_success": True,
        "runtime_success": True,
        "static_match": False,
        "validated": False,
        "functional_success": True,
        "verification_success": True,
        "debug_rounds": 2,
        "elapsed_s": 18.5,
    }
    _write_json(run / "result.json", result)
    (run / "llm.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"tag": "perception:select_files", "model": "deepseek-flash", "latency_s": 1.0, "usage": {"prompt_tokens": 100, "completion_tokens": 50}, "error": ""}),
                json.dumps({"tag": "repair-1", "model": "deepseek-flash", "latency_s": 2.0, "usage": {"prompt_tokens": 400, "completion_tokens": 200}, "error": ""}),
                json.dumps({"tag": "generate", "model": "deepseek-flash", "latency_s": 1.5, "usage": {"prompt_tokens": 500, "completion_tokens": 250}, "error": ""}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    meta = {
        "created_at": "2026-12-22T10:00:00+00:00",
        "command": "dweaver generate https://github.com/acme/widget --out demos/test --functional-probe 'npm test'",
        "repo_id": "acme__widget",
        "repo_url": "https://github.com/acme/widget",
        "commit": "1234567890abcdef",
        "language": "Node.js",
        "probe": {"functional_probe": "npm test", "runtime_mode": "either"},
        "runner_config": {"max_rounds": 5, "repair_on_validation": True},
        "llm": {"base_url": "https://api.deepseek.com", "model": "deepseek-flash", "temperature": 0.2, "max_tokens": 16384, "reasoning_effort": "low"},
        "environment": {"python": "3.12.3", "docker": "Docker version 28.2.2"},
        "kg": {
            "path": "/tmp/docs_kg.json",
            "sha256": "e" * 64,
            "valid": True,
            "errors": [],
            "nodes": 58,
            "edges": 63,
            "node_types": {"Rule": 12, "Error": 5},
            "source_type_counts": {"official_docs": 58},
            "retrieved_at_counts": {"2026-12-22": 58},
            "overlap_with_repo": {"overlapping_repos": [], "hits": []},
            "manifest_overlap": {
                "data/manifests/pilot_24_checkedout.jsonl": {
                    "repos_checked": 24,
                    "overlapping_repos": [],
                    "hits": [],
                }
            },
        },
        "leakage": {
            "archived_count": 1,
            "archived_files": [{"rel_path": "Dockerfile", "sha256": "a" * 64, "size": 42}],
            "combined_sha256": "b" * 64,
            "worktree_dockerfiles_before": 1,
            "worktree_dockerfiles_after": 0,
            "verified_clean": True,
            "archive_dir": "work/reference/acme__widget",
        },
        "elapsed_s": 18.5,
    }
    _write_json(out / "run_meta.json", meta)
    (out / "command.txt").write_text(meta["command"] + "\n", encoding="utf-8")
    return out


def test_report_contains_core_sections(tmp_path: Path):
    out = make_run(tmp_path)
    report = generate_report(out)
    assert report == out / "report.html"
    html = report.read_text(encoding="utf-8")

    assert "acme__widget" in html
    assert "1234567890ab" in html
    assert "deepseek-flash" in html
    assert "Leakage guard verified" in html
    assert "Archived originals" in html
    assert "a" * 64 in html
    assert "KG provenance" in html
    assert "overlap check passed" in html
    assert "Attempt 1" in html and "Attempt 2" in html
    assert "Repair step: attempt 1 → 2" in html
    assert "err:go-sum" in html
    assert "sol:go-mod-download" in html
    assert "diff-add" in html and "diff-del" in html


def test_report_marks_no_dockerfile_inputs(tmp_path: Path):
    out = make_run(tmp_path)
    run = out / "runs" / "acme__widget"
    result = json.loads((run / "result.json").read_text(encoding="utf-8"))
    meta = json.loads((out / "run_meta.json").read_text(encoding="utf-8"))
    no_original_static = {
        "available": False,
        "reason": "no original Dockerfile/Containerfile in repository",
        "match": None,
        "checks": {},
        "env_diff": {},
        "original": None,
        "generated": None,
    }
    for validation in (result["validation"], result["attempts"][-1]["validation"]):
        validation["static"] = no_original_static
        validation["static_match"] = None
    result["original_dockerfile_present"] = False
    result["static_match"] = None
    result["validated"] = False
    _write_json(run / "result.json", result)
    meta["leakage"] = {
        "archived_count": 0,
        "archived_files": [],
        "combined_sha256": None,
        "worktree_dockerfiles_before": 0,
        "worktree_dockerfiles_after": 0,
        "verified_clean": True,
        "archive_dir": "work/reference/acme__widget",
    }
    _write_json(out / "run_meta.json", meta)

    html = generate_report(out).read_text(encoding="utf-8")
    assert "Original Dockerfile present" in html
    assert "No original Dockerfile or Containerfile was present" in html
    assert "Archived originals" not in html
    assert "no original Dockerfile to compare against" in html
    assert "L3 static equivalence skipped" in html
    assert "Static L3: n/a (no original Dockerfile)" in html
    assert "Static L3: mismatch" not in html
    assert "L3 static comparison (diagnostic only)" in html
    # The L2 probe still drives the honest tier: functional_verified.
    assert "functional_verified" in html
    assert "42 tests, 54 assertions, 0 failures" in html
    assert "npm test" in html
    assert "Validation JSON" in html
    assert "1,500" in html  # total tokens
    assert "repair-1" in html
    # Self-contained: no external scripts/styles/links.
    lowered = html.lower()
    assert "<link" not in lowered
    assert "<script src" not in lowered
    assert "cdn." not in lowered
    assert "https://fonts" not in lowered


def test_report_escapes_html_in_run_data(tmp_path: Path):
    out = make_run(tmp_path)
    result_path = out / "runs" / "acme__widget" / "result.json"
    result = json.loads(result_path.read_text())
    result["errors"] = ["boom <script>alert(1)</script>"]
    result_path.write_text(json.dumps(result))
    report = generate_report(out)
    html = report.read_text(encoding="utf-8")
    assert "boom <script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_resolve_run_and_report_from_run_dir(tmp_path: Path):
    out = make_run(tmp_path)
    run = out / "runs" / "acme__widget"
    assert resolve_run(out) == (run, out)
    assert resolve_run(run) == (run, out)
    target = generate_report(run)
    assert target == run / "report.html"
    assert target.is_file()


def test_derive_status_covers_all_tiers(tmp_path: Path):
    out = make_run(tmp_path)
    result_path = out / "runs" / "acme__widget" / "result.json"
    base = json.loads(result_path.read_text())

    def with_changes(**updates):
        data = json.loads(json.dumps(base))
        for key, value in updates.items():
            target = data
            parts = key.split(".")
            for part in parts[:-1]:
                target = target[part]
            target[parts[-1]] = value
        return data

    # L0 + L1 + L2 pass.
    assert derive_status(base) == "functional_verified"
    # Legacy "verified" with a passing functional probe maps to functional_verified.
    assert derive_status(with_changes(status="verified")) == "functional_verified"
    # L0 + L1 pass, no L2 probe -> runtime_verified.
    no_probe = with_changes(status="verified", **{"validation.functional": None})
    no_probe["functional_success"] = None
    assert derive_status(no_probe) == "runtime_verified"
    # L1 fails -> build_only even if a probe passed.
    l1_fail = with_changes(status="verified", **{"validation.smoke.passed": False})
    l1_fail["runtime_success"] = False
    assert derive_status(l1_fail) == "build_only"
    # L2 fails -> build_only even when L1 passed.
    l2_fail = with_changes(
        status="verified",
        **{"validation.functional.passed": False},
    )
    l2_fail["functional_success"] = False
    assert derive_status(l2_fail) == "build_only"
    # L0 fails -> failed; explicit error stays error.
    assert derive_status(with_changes(build_success=False)) == "failed"
    assert derive_status(with_changes(status="error")) == "error"
    # New tiered statuses are preserved when the evidence matches.
    for tier in ("functional_verified", "runtime_verified", "build_only", "failed"):
        data = json.loads(json.dumps(base))
        data["status"] = tier
        if tier == "runtime_verified":
            data["validation"]["functional"] = None
        if tier == "build_only":
            data["validation"]["smoke"]["passed"] = False
            data["runtime_success"] = False
        if tier == "failed":
            data["build_success"] = False
        assert derive_status(data) == tier


def _render_with_result(tmp_path: Path, mutate) -> str:
    out = make_run(tmp_path)
    result_path = out / "runs" / "acme__widget" / "result.json"
    result = json.loads(result_path.read_text())
    mutate(result)
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return generate_report(out).read_text(encoding="utf-8")


def test_report_legacy_verified_without_l2_is_runtime_verified(tmp_path: Path):
    def mutate(result):
        result["status"] = "verified"
        result["validation"]["functional"] = None
        result["validation"].pop("functional_passed", None)
        result["functional_success"] = None

    html = _render_with_result(tmp_path, mutate)
    assert '<span class="badge info">runtime_verified</span>' in html
    assert '<span class="badge ok">verified</span>' not in html
    assert "no L2 functional probe was supplied" in html
    assert "runtime_verified" in html


def test_report_legacy_verified_with_failed_l2_is_build_only(tmp_path: Path):
    def mutate(result):
        result["status"] = "verified"
        result["validation"]["functional"]["passed"] = False
        result["validation"]["functional_passed"] = False
        result["functional_success"] = False

    html = _render_with_result(tmp_path, mutate)
    assert '<span class="badge warn">build_only</span>' in html
    assert '<span class="badge ok">verified</span>' not in html
    assert "L0 build passed, but L1 runtime or L2 functional verification did not pass" in html


def test_report_legacy_verified_with_l1_failure_is_build_only(tmp_path: Path):
    def mutate(result):
        result["status"] = "verified"
        result["validation"]["smoke"]["passed"] = False
        result["validation"]["functional"] = None
        result["functional_success"] = None
        result["runtime_success"] = False

    html = _render_with_result(tmp_path, mutate)
    assert '<span class="badge warn">build_only</span>' in html
    assert '<span class="badge ok">verified</span>' not in html


def test_report_failed_and_error_status_badges(tmp_path: Path):
    html = _render_with_result(tmp_path, lambda r: r.update({"build_success": False}))
    assert '<span class="badge bad">failed</span>' in html
    assert "L0 build failed" in html

    other = tmp_path / "other"
    html = _render_with_result(other, lambda r: r.update({"status": "error"}))
    assert '<span class="badge bad">error</span>' in html
    assert "unexpected exception" in html


def test_report_branding_and_status_tiers(tmp_path: Path):
    out = make_run(tmp_path)
    html = generate_report(out).read_text(encoding="utf-8")
    assert "DockWeaver report" in html
    assert "Generated by DockWeaver <code>dweaver report</code>" in html
    assert "Verification status tiers" in html
    assert '<span class="badge ok">functional_verified</span>' in html
    assert "Dock" + "Path" not in html
    assert "dp" + "ath" not in html


def test_report_shows_l2_failure_reason_and_evidence(tmp_path: Path):
    out = make_run(tmp_path)
    run = out / "runs" / "acme__widget"
    result_path = run / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    functional = result["attempts"][-1]["validation"]["functional"]
    functional["passed"] = False
    functional["exit_code"] = 0
    functional["reason"] = "no_tests_detected"
    functional["evidence"] = "> jasmine-node spec File: /usr/local/npm/spec is missing."
    functional["log_tail"] = "> jasmine-node spec\nFile: /usr/local/npm/spec is missing.\n"
    result["attempts"][-1]["validation"]["functional_passed"] = False
    result["attempts"][-1]["validation"]["verification_passed"] = False
    result["validation"]["functional"] = functional
    result["validation"]["functional_passed"] = False
    result["functional_success"] = False
    result["status"] = "build_only"
    result_path.write_text(json.dumps(result), encoding="utf-8")
    html = generate_report(out).read_text(encoding="utf-8")
    assert "reason: no_tests_detected" in html
    assert "evidence:" in html
    assert "File: /usr/local/npm/spec is missing." in html
    assert "L2 functional probe output (reason: no_tests_detected)" in html


def test_report_renders_legacy_l2_without_reason_fields(tmp_path: Path):
    out = make_run(tmp_path)
    html = generate_report(out).read_text(encoding="utf-8")
    assert "reason: no_tests_detected" not in html
    assert "L2 functional probe output" in html


def test_report_displays_and_persists_parsed_test_counts(tmp_path: Path):
    out = make_run(tmp_path)
    run = out / "runs" / "acme__widget"
    result_path = run / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    counts = {
        "tests": 42,
        "assertions": 54,
        "passed": None,
        "failed": 0,
        "skipped": 0,
        "source": "generic",
        "raw": "42 tests, 54 assertions, 0 failures, 0 skipped",
    }
    for validation in (result["validation"], result["attempts"][-1]["validation"]):
        validation["functional"]["test_counts"] = counts
    result_path.write_text(json.dumps(result), encoding="utf-8")
    html = generate_report(out).read_text(encoding="utf-8")
    assert "test_counts: source=generic" in html
    assert "tests=42" in html
    assert "assertions=54" in html
    assert "42 tests, 54 assertions, 0 failures, 0 skipped" in html
    # The embedded Validation JSON also carries the structured field.
    assert "&quot;test_counts&quot;" in html


def test_report_omits_test_counts_when_field_missing(tmp_path: Path):
    out = make_run(tmp_path)
    html = generate_report(out).read_text(encoding="utf-8")
    assert "test_counts:" not in html
    assert "&quot;test_counts&quot;" not in html
