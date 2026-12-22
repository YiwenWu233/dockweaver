"""Leakage-safe repository perception for from-scratch generation.

In from-scratch/evaluation mode everything here walks the repository *after*
original Dockerfiles have been archived; Dockerfile names are filtered again as
defense in depth.  Default user mode validates/repairs the existing Dockerfile
without LLM perception and passes that Dockerfile explicitly to the repair
prompt.  The deterministic packer is also a baseline for the ablation.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

from .checkout import _is_dockerfile

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".idea",
    ".vscode",
    "target",
    "build",
    "dist",
    ".mvn",
    "vendor",
}

# Ordered by usefulness for Dockerfile generation.
PRIORITY_FILES = [
    "requirements.txt",
    "requirements-dev.txt",
    "requirements-prod.txt",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "Pipfile",
    "poetry.lock",
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "go.mod",
    "go.sum",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "Cargo.toml",
    "Gemfile",
    "composer.json",
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "Makefile",
    "Procfile",
    "README.md",
    "README.rst",
    "README",
    "readme.md",
]


def _safe_join(root: Path, rel: str) -> Path | None:
    try:
        candidate = (root / rel).resolve()
    except OSError:
        return None
    if root.resolve() not in candidate.parents and candidate != root.resolve():
        return None
    return candidate


def list_repo_files(repo_dir: str | Path, max_depth: int = 2) -> list[str]:
    root = Path(repo_dir).resolve()
    found: list[str] = []
    for current, dirs, files in os.walk(root):
        rel_dir = Path(current).relative_to(root)
        depth = 0 if str(rel_dir) == "." else len(rel_dir.parts)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and depth < max_depth)
        for name in sorted(files):
            if _is_dockerfile(name):
                continue
            found.append((rel_dir / name).as_posix() if str(rel_dir) != "." else name)
        if depth >= max_depth:
            dirs[:] = []
    return found


def build_tree_text(repo_dir: str | Path, max_entries: int = 300) -> str:
    root = Path(repo_dir)
    lines: list[str] = []
    for current, dirs, files in os.walk(root):
        rel = Path(current).relative_to(root)
        depth = 0 if str(rel) == "." else len(rel.parts)
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and d != ".git" and depth < 3
        )
        indent = "  " * depth
        if str(rel) != ".":
            lines.append(f"{indent}{rel.name}/")
        for name in sorted(files):
            if _is_dockerfile(name):
                continue
            lines.append(f"{indent}{name}")
        if len(lines) >= max_entries:
            lines.append("... (truncated)")
            break
    return "\n".join(lines[:max_entries])


def select_files_deterministic(repo_dir: str | Path, max_files: int = 10) -> list[str]:
    root = Path(repo_dir)
    existing = set(list_repo_files(root, max_depth=3))
    selected: list[str] = []
    for name in PRIORITY_FILES:
        if name in existing and name not in selected:
            selected.append(name)
        if len(selected) >= max_files:
            return selected
    # Add shallow files (entry points, configs) to fill the budget.
    candidates = sorted(
        (f for f in existing if f not in selected),
        key=lambda f: (f.count("/"), f),
    )
    for rel in candidates:
        selected.append(rel)
        if len(selected) >= max_files:
            break
    return selected


def read_files(
    repo_dir: str | Path,
    rel_paths: Iterable[str],
    *,
    max_bytes_per_file: int = 8000,
    max_total_chars: int = 30000,
) -> dict[str, str]:
    root = Path(repo_dir).resolve()
    out: dict[str, str] = {}
    total = 0
    for rel in rel_paths:
        if _is_dockerfile(Path(rel).name):
            continue
        path = _safe_join(root, rel)
        if path is None or not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:2000]:
            continue
        text = raw.decode("utf-8", "replace")[:max_bytes_per_file]
        if total + len(text) > max_total_chars:
            text = text[: max(0, max_total_chars - total)]
        out[rel] = text
        total += len(text)
        if total >= max_total_chars:
            break
    return out


def pack_context(
    repo_dir: str | Path, *, max_files: int = 10
) -> tuple[str, list[str], dict[str, str]]:
    structure = build_tree_text(repo_dir)
    selected = select_files_deterministic(repo_dir, max_files=max_files)
    contents = read_files(repo_dir, selected)
    return structure, selected, contents
