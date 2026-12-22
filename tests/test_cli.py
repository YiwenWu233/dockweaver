import json
from pathlib import Path

from dockweaver.cli import (
    _archive_leakage_guard,
    _checkout_repo,
    _resolve_source,
    build_audit,
    build_parser,
    format_audit,
    main,
)
from test_report import make_run

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_dweaver_audit_cli_text(capsys):
    kg = REPO_ROOT / "data" / "kg" / "docs_kg.json"
    manifest = REPO_ROOT / "data" / "manifests" / "pilot_24_checkedout.jsonl"
    code = main(["audit", "--kg", str(kg), "--manifest", str(manifest)])
    out = capsys.readouterr().out
    assert code == 0
    assert "Schema validation: PASS" in out
    assert "nodes with source_type+retrieved_at: 58/58" in out
    assert "nodes with evidence: 58/58" in out
    assert "edges with evidence: 63/63" in out
    assert "0 overlapping" in out
    assert "Result: CLEAN" in out
    assert out.startswith("DockWeaver KG provenance & overlap audit")


def test_dweaver_audit_cli_json(capsys):
    kg = REPO_ROOT / "data" / "kg" / "docs_kg.json"
    manifest = REPO_ROOT / "data" / "manifests" / "pilot_24_checkedout.jsonl"
    code = main(["audit", "--kg", str(kg), "--manifest", str(manifest), "--json"])
    out = capsys.readouterr().out
    assert code == 0
    report = json.loads(out)
    assert report["clean"] is True
    assert report["kg"]["nodes"] == 58
    assert report["kg"]["edges"] == 63
    assert report["validation"]["valid"] is True
    assert report["provenance"]["nodes_with_required_provenance"] == 58
    assert report["provenance"]["edges_with_required_provenance"] == 63
    assert report["provenance"]["nodes_with_evidence"] == 58
    assert report["provenance"]["edges_with_evidence"] == 63
    assert report["provenance"]["nodes_evidence_within_limit"] == 58
    assert report["provenance"]["edges_evidence_within_limit"] == 63
    assert report["provenance"]["evidence_max_allowed_chars"] == 200
    assert report["overlap"][str(manifest)]["repos_checked"] == 24
    assert report["overlap"][str(manifest)]["overlapping_repos"] == []


def test_dweaver_audit_default_manifests_include_demo_repos(capsys):
    kg = REPO_ROOT / "data" / "kg" / "docs_kg.json"
    code = main(["audit", "--kg", str(kg)])
    out = capsys.readouterr().out
    assert code == 0
    assert "Schema validation: PASS (58 nodes, 63 edges)" in out
    assert "data/manifests/pilot_24_checkedout.jsonl: 24 repos checked, 0 overlapping" in out
    assert "data/manifests/pilot_24.jsonl: 24 repos checked, 0 overlapping" in out
    assert "data/manifests/demo_repos.jsonl: 5 repos checked, 0 overlapping" in out
    assert "Result: CLEAN" in out
    report = build_audit(type("Args", (), {"kg": str(kg), "manifest": []})())
    assert report["clean"] is True
    assert set(report["overlap"]) == {
        "data/manifests/pilot_24_checkedout.jsonl",
        "data/manifests/pilot_24.jsonl",
        "data/manifests/demo_repos.jsonl",
    }
    assert report["overlap"]["data/manifests/demo_repos.jsonl"]["repos_checked"] == 5


def test_audit_detects_overlap(tmp_path: Path):
    kg = REPO_ROOT / "data" / "kg" / "docs_kg.json"
    manifest = tmp_path / "m.jsonl"
    manifest.write_text(
        json.dumps(
            {
                "id": "acme__app",
                "repo_url": "https://github.com/acme/app",
                "language": "Go",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    # No overlap expected for an unrelated repo.
    report = build_audit(
        type("Args", (), {"kg": str(kg), "manifest": [str(manifest)]})()
    )
    assert report["clean"] is True
    text = format_audit(report)
    assert "1 repos checked, 0 overlapping" in text
    assert "Result: CLEAN" in text


def test_report_cli_from_out_root(tmp_path: Path, capsys):
    out = make_run(tmp_path)
    code = main(["report", str(out)])
    assert code == 0
    report = out / "report.html"
    assert report.is_file()
    assert str(report) in capsys.readouterr().out
    assert "Leakage guard verified" in report.read_text(encoding="utf-8")


def test_report_cli_custom_out(tmp_path: Path):
    out = make_run(tmp_path)
    target = tmp_path / "custom.html"
    code = main(["report", str(out / "runs" / "acme__widget"), "--out", str(target)])
    assert code == 0
    assert target.is_file()


def test_generate_rejects_missing_source(tmp_path: Path, capsys):
    out = tmp_path / "out"
    code = main(["generate", str(tmp_path / "does-not-exist"), "--out", str(out)])
    assert code == 2
    err = capsys.readouterr().err
    assert "neither a URL nor an existing path" in err


def test_local_path_checkout_and_archive(tmp_path: Path):
    # A non-git local directory is copied, then original Dockerfiles are archived.
    src = tmp_path / "widget"
    (src / "sub").mkdir(parents=True)
    (src / "Dockerfile").write_text("FROM node:20-alpine\n", encoding="utf-8")
    (src / "sub" / "Dockerfile.dev").write_text("FROM alpine\n", encoding="utf-8")
    (src / "package.json").write_text('{"name": "widget"}\n', encoding="utf-8")

    resolved = _resolve_source(str(src), None)
    assert resolved["source_kind"] == "local_path"
    assert resolved["repo_id"] == "widget"
    assert resolved["repo_url"].startswith("file://")

    out = tmp_path / "out"
    repo_dir = out / "work" / "repos" / "widget"
    ref_dir = out / "work" / "reference" / "widget"
    commit = _checkout_repo(
        clone_url=resolved["clone_url"],
        repo_dir=repo_dir,
        commit=None,
        local_path=resolved["local_path"],
    )
    assert commit is None
    assert (repo_dir / "package.json").is_file()

    leakage = _archive_leakage_guard(repo_dir, ref_dir, out)
    assert leakage["archived_count"] == 2
    assert leakage["worktree_dockerfiles_before"] == 2
    assert leakage["worktree_dockerfiles_after"] == 0
    assert leakage["verified_clean"] is True
    assert not (repo_dir / "Dockerfile").exists()
    assert (ref_dir / "Dockerfile").is_file()
    assert (ref_dir / "sub" / "Dockerfile.dev").is_file()
    assert (ref_dir / "dockerfile_archive.json").is_file()


def test_no_dockerfile_repo_archive_is_noop(tmp_path: Path):
    src = tmp_path / "plain"
    src.mkdir()
    (src / "README.md").write_text("no containers here\n", encoding="utf-8")
    resolved = _resolve_source(str(src), None)
    out = tmp_path / "out"
    repo_dir = out / "work" / "repos" / "plain"
    ref_dir = out / "work" / "reference" / "plain"
    _checkout_repo(
        clone_url=resolved["clone_url"],
        repo_dir=repo_dir,
        commit=None,
        local_path=resolved["local_path"],
    )
    leakage = _archive_leakage_guard(repo_dir, ref_dir, out)
    assert leakage["archived_count"] == 0
    assert leakage["archived_files"] == []
    assert leakage["worktree_dockerfiles_before"] == 0
    assert leakage["worktree_dockerfiles_after"] == 0
    assert leakage["verified_clean"] is True
    assert not (ref_dir / "dockerfile_archive.json").exists()


def test_dweaver_demo_refuses_nonempty_output(tmp_path: Path, capsys):
    (tmp_path / "existing.txt").write_text("keep\n", encoding="utf-8")
    code = main(["demo", "--out", str(tmp_path)])
    assert code == 2
    assert "not empty" in capsys.readouterr().err
    assert (tmp_path / "existing.txt").is_file()


def test_unknown_subcommand_exits():
    try:
        main(["not-a-command"])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("expected SystemExit")


def test_cli_program_name_and_version(capsys):
    assert build_parser().prog == "dweaver"
    try:
        main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    else:
        raise AssertionError("expected SystemExit")
    out = capsys.readouterr().out
    assert out.strip() == "dweaver 0.1.0"
