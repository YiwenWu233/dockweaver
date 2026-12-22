"""Checkout, existing-Dockerfile inspection, and leakage-control helpers.

Default user mode treats an existing Dockerfile as the starting candidate and
leaves it in place.  The leakage-control invariant only applies to from-scratch
(evaluation) runs: after ``archive_dockerfiles`` runs, no original Dockerfile or
Containerfile remains inside the repository working tree, and restoring is only
allowed during evaluation.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

DOCKERFILE_NAMES = {"Dockerfile", "Containerfile"}
ARCHIVE_META = "dockerfile_archive.json"


def _is_dockerfile(name: str) -> bool:
    return name in DOCKERFILE_NAMES or name.startswith("Dockerfile.") or name.startswith(
        "Containerfile."
    )


@dataclass
class DockerfileArtifact:
    rel_path: str
    sha256: str
    size: int


def git(args: list[str], cwd: str | Path | None = None, timeout: int = 600) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed ({proc.returncode}):\n{proc.stderr[-2000:]}"
        )
    return proc.stdout.strip()


def clone_at(url: str, dest: str | Path, commit: str | None = None) -> str:
    """Clone ``url`` into ``dest`` and return the checked-out commit SHA."""
    dest = Path(dest)
    if (dest / ".git").exists():
        current = git(["rev-parse", "HEAD"], cwd=dest)
        if commit and current != commit:
            git(["fetch", "--depth", "1", "origin", commit], cwd=dest)
            git(["checkout", "--detach", commit], cwd=dest)
        return git(["rev-parse", "HEAD"], cwd=dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    git(["clone", "--depth", "1", "--no-tags", "--single-branch", url, str(dest)])
    if commit:
        current = git(["rev-parse", "HEAD"], cwd=dest)
        if current != commit:
            git(["fetch", "--depth", "1", "origin", commit], cwd=dest)
            git(["checkout", "--detach", commit], cwd=dest)
    return git(["rev-parse", "HEAD"], cwd=dest)


def find_dockerfiles(repo_dir: str | Path) -> list[Path]:
    repo_dir = Path(repo_dir)
    found: list[Path] = []
    for root, dirs, files in os.walk(repo_dir):
        # Never descend into .git or virtualenvs.
        dirs[:] = [d for d in dirs if d not in {".git", ".venv", "venv", "node_modules"}]
        for name in files:
            if _is_dockerfile(name):
                found.append(Path(root) / name)
    return sorted(found, key=lambda p: p.relative_to(repo_dir).as_posix())


def archive_dockerfiles(
    repo_dir: str | Path, reference_dir: str | Path
) -> list[DockerfileArtifact]:
    """Move all original Dockerfiles out of ``repo_dir`` into ``reference_dir``.

    The operation is idempotent for already-archived files.  A JSON record is
    written to ``reference_dir/dockerfile_archive.json``.
    """
    repo_dir = Path(repo_dir)
    reference_dir = Path(reference_dir)
    reference_dir.mkdir(parents=True, exist_ok=True)

    artifacts: list[DockerfileArtifact] = []
    for path in find_dockerfiles(repo_dir):
        rel = path.relative_to(repo_dir).as_posix()
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        target = reference_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(target))
        artifacts.append(DockerfileArtifact(rel_path=rel, sha256=digest, size=len(data)))

    if artifacts:
        meta_path = reference_dir / ARCHIVE_META
        existing: list[dict] = []
        if meta_path.exists():
            existing = json.loads(meta_path.read_text(encoding="utf-8")).get("files", [])
        existing.extend(asdict(a) for a in artifacts)
        meta_path.write_text(
            json.dumps(
                {
                    "files": existing,
                    "combined_sha256": combined_sha256(existing),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
    return artifacts


def restore_dockerfiles(repo_dir: str | Path, reference_dir: str | Path) -> None:
    """Move archived Dockerfiles back into the repository (evaluation only)."""
    repo_dir = Path(repo_dir)
    reference_dir = Path(reference_dir)
    meta_path = reference_dir / ARCHIVE_META
    if not meta_path.exists():
        return
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    for entry in meta.get("files", []):
        src = reference_dir / entry["rel_path"]
        if src.exists():
            dst = repo_dir / entry["rel_path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))


def combined_sha256(entries: Iterable[dict]) -> str:
    h = hashlib.sha256()
    for entry in sorted(entries, key=lambda e: e["rel_path"]):
        h.update(entry["rel_path"].encode("utf-8"))
        h.update(b"\0")
        h.update(entry["sha256"].encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def frozen_commit_of(repo_dir: str | Path) -> str:
    return git(["rev-parse", "HEAD"], cwd=repo_dir)


def dockerfile_snapshot(repo_dir: str | Path) -> list[dict]:
    """Describe Dockerfile-like files currently in ``repo_dir`` without moving them.

    Each entry records path, sha256, size, file mode, and decoded content so the
    originals can be audited before any LLM call.  The list is sorted by
    repository-relative path, matching ``find_dockerfiles``.
    """
    repo_dir = Path(repo_dir)
    entries: list[dict] = []
    for path in find_dockerfiles(repo_dir):
        data = path.read_bytes()
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError:
            mode = 0
        entries.append(
            {
                "rel_path": path.relative_to(repo_dir).as_posix(),
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
                "mode": f"{mode:04o}",
                "content": data.decode("utf-8", "replace"),
            }
        )
    return entries


def select_existing_entry(entries: list[dict]) -> dict | None:
    """Prefer a root ``Dockerfile``; otherwise the first sorted match."""
    if not entries:
        return None
    for entry in entries:
        if entry.get("rel_path") == "Dockerfile":
            return entry
    return entries[0]


def inspect_existing_dockerfile(
    repo_dir: str | Path, *, used: bool = True
) -> dict:
    """Return a JSON-serializable snapshot of existing Dockerfiles in ``repo_dir``.

    ``path``/``sha256``/``content``/``mode`` describe the selected candidate
    (root ``Dockerfile`` preferred, else first sorted match); ``paths``/``files``
    retain every original that was present.
    """
    entries = dockerfile_snapshot(repo_dir)
    selected = select_existing_entry(entries)
    return {
        "present": bool(entries),
        "used": bool(used and selected is not None),
        "path": selected["rel_path"] if selected else None,
        "paths": [entry["rel_path"] for entry in entries],
        "sha256": selected["sha256"] if selected else None,
        "combined_sha256": combined_sha256(entries) if entries else None,
        "size": selected["size"] if selected else None,
        "mode": selected["mode"] if selected else None,
        "content": selected["content"] if selected else None,
        "files": entries,
        "archived": False,
        "left_in_place": False,
    }
