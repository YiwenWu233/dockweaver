import hashlib
import json
from pathlib import Path

from dockweaver.checkout import (
    archive_dockerfiles,
    find_dockerfiles,
    restore_dockerfiles,
)


def test_archive_and_restore(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    (repo / "Dockerfile").write_text("FROM scratch\n")
    (repo / "sub" / "Dockerfile.dev").write_text("FROM alpine\n")
    (repo / "Containerfile").write_text("FROM busybox\n")
    (repo / "README.md").write_text("keep me\n")

    found = find_dockerfiles(repo)
    assert [p.relative_to(repo).as_posix() for p in found] == [
        "Containerfile",
        "Dockerfile",
        "sub/Dockerfile.dev",
    ]

    ref = tmp_path / "reference"
    artifacts = archive_dockerfiles(repo, ref)
    assert len(artifacts) == 3
    assert find_dockerfiles(repo) == []
    assert (repo / "README.md").exists()
    meta = json.loads((ref / "dockerfile_archive.json").read_text())
    assert len(meta["files"]) == 3
    assert len(meta["combined_sha256"]) == 64
    # Hash must match the original content.
    assert hashlib.sha256(b"FROM scratch\n").hexdigest() == next(
        f["sha256"] for f in meta["files"] if f["rel_path"] == "Dockerfile"
    )

    restore_dockerfiles(repo, ref)
    assert [p.relative_to(repo).as_posix() for p in find_dockerfiles(repo)] == [
        "Containerfile",
        "Dockerfile",
        "sub/Dockerfile.dev",
    ]
