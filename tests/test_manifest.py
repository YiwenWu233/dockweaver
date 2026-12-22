import json
from pathlib import Path

import pytest

from dockweaver.manifest import (
    RepoRecord,
    load_manifest,
    read_legacy_csv,
    records_from_legacy_rows,
    repo_id_from_url,
    sample_stratified,
    save_manifest,
    validate_manifest,
)


def test_repo_id_from_url():
    assert repo_id_from_url("https://github.com/astaxie/bat") == "astaxie__bat"
    assert repo_id_from_url("https://github.com/astaxie/bat.git/") == "astaxie__bat"
    with pytest.raises(ValueError):
        repo_id_from_url("https://github.com/only-owner")


def test_manifest_roundtrip(tmp_path: Path):
    recs = [
        RepoRecord(id="a__b", repo_url="https://github.com/a/b", language="Go"),
        RepoRecord(id="c__d", repo_url="https://github.com/c/d", language="Python"),
    ]
    out = tmp_path / "m.jsonl"
    digest = save_manifest(recs, out)
    assert len(digest) == 64
    loaded = load_manifest(out)
    assert [r.id for r in loaded] == ["a__b", "c__d"]
    assert loaded[0].split == "pilot_legacy"


def test_manifest_rejects_duplicates():
    recs = [
        RepoRecord(id="a__b", repo_url="https://github.com/a/b", language="Go"),
        RepoRecord(id="a__b", repo_url="https://github.com/a/b", language="Go"),
    ]
    with pytest.raises(ValueError):
        validate_manifest(recs)


def test_deterministic_stratified_sampling():
    rows = [
        {"repo_url": f"https://github.com/o/{lang}{i}", "language": lang}
        for lang in ("Go", "Python")
        for i in range(10)
    ]
    a = sample_stratified(rows, per_language=3, seed=7)
    b = sample_stratified(rows, per_language=3, seed=7)
    assert [r["repo_url"] for r in a] == [r["repo_url"] for r in b]
    assert len(a) == 6
    assert sum(1 for r in a if r["language"] == "Go") == 3
