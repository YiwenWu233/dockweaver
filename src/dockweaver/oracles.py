"""Mining and certifying repository-provided behavioral oracles.

The oracle mining is deliberately conservative: it only proposes commands that
are explicit in a manifest, test layout, or CI configuration.  Certification
then runs the command inside the image built from the *original* Dockerfile;
only stable, passing commands can become L2 oracles.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

SOURCE_TO_LANG = {
    ".go": "Go",
    ".py": "Python",
    ".js": "Node.js",
    ".jsx": "Node.js",
    ".mjs": "Node.js",
    ".cjs": "Node.js",
    ".ts": "Node.js",
    ".tsx": "Node.js",
    ".java": "Java",
    ".kt": "Java",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".php": "PHP",
    ".cs": "C#",
}
SKIP_DIRS = {
    ".git",
    "node_modules",
    "vendor",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    "target",
    ".idea",
    ".vscode",
}
TEST_RE = re.compile(
    r"(pytest|py\.test|npm\s+(run\s+)?test|yarn\s+test|pnpm\s+test|go\s+test|"
    r"mvn\b.*\btest|gradle\w*\b.*\btest|make\s+test|tox\b|unittest|jest\b|mocha\b)",
    re.IGNORECASE,
)


@dataclass
class CandidateOracle:
    repo_id: str
    command: str
    kind: str  # test | cli_help
    source: str
    language: str
    confidence: str = "medium"
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_language(repo_dir: str | Path, fallback: str = "") -> tuple[str, dict[str, Any]]:
    """Infer the primary language from source extensions plus manifests.

    The legacy benchmark's language column is demonstrably noisy (e.g., Go
    repositories labelled Java), so experiments must not trust it.
    """
    root = Path(repo_dir)
    counts: Counter[str] = Counter()
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            ext = Path(name).suffix.lower()
            if ext in SOURCE_TO_LANG:
                counts[SOURCE_TO_LANG[ext]] += 1
    manifest_bonus: Counter[str] = Counter()
    if (root / "go.mod").exists():
        manifest_bonus["Go"] += 1000
    if (root / "package.json").exists():
        manifest_bonus["Node.js"] += 1000
    if (root / "pom.xml").exists() or (root / "build.gradle").exists() or (
        root / "build.gradle.kts"
    ).exists():
        manifest_bonus["Java"] += 1000
    if (root / "pyproject.toml").exists() or (root / "requirements.txt").exists() or (
        root / "setup.py"
    ).exists():
        manifest_bonus["Python"] += 1000
    if (root / "Cargo.toml").exists():
        manifest_bonus["Rust"] += 1000
    scores = counts + manifest_bonus
    if not scores:
        return fallback or "unknown", {"counts": dict(counts), "manifests": dict(manifest_bonus)}
    lang = max(scores, key=scores.get)
    return lang, {"counts": dict(counts), "manifests": dict(manifest_bonus)}


def _package_manager(root: Path) -> str:
    if (root / "pnpm-lock.yaml").exists():
        return "pnpm"
    if (root / "yarn.lock").exists():
        return "yarn"
    return "npm"


def _test_files(root: Path) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {"python": [], "go": [], "java": [], "node": []}
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            rel = str(Path(current).relative_to(root) / name)
            if name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")):
                found["python"].append(rel)
            elif name.endswith("_test.go"):
                found["go"].append(rel)
            elif name.endswith(".java") and (
                "src/test" in rel.replace("\\", "/") or "Test" in name
            ):
                found["java"].append(rel)
            elif name.endswith((".test.js", ".test.ts", ".spec.js", ".spec.ts")):
                found["node"].append(rel)
    return found


def _ci_commands(root: Path) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    workflows = root / ".github" / "workflows"
    if not workflows.exists():
        return out
    for path in sorted(list(workflows.glob("*.yml")) + list(workflows.glob("*.yaml"))):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace")) or {}
        except Exception:  # noqa: BLE001
            continue
        jobs = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(jobs, dict):
            continue
        for job in jobs.values():
            if not isinstance(job, dict):
                continue
            steps = job.get("steps") or []
            for step in steps:
                if not isinstance(step, dict):
                    continue
                run = step.get("run")
                if not isinstance(run, str):
                    continue
                for line in run.splitlines():
                    line = line.strip()
                    # CI often prefixes commands with sudo or a YAML list dash.
                    line = re.sub(r"^-\s+", "", line)
                    line = re.sub(r"^sudo\s+", "", line)
                    if line and TEST_RE.search(line):
                        out.append((line, f".github/workflows/{path.name}"))
    # Deduplicate while preserving order.
    seen: set[str] = set()
    uniq = []
    for cmd, src in out:
        if cmd not in seen:
            seen.add(cmd)
            uniq.append((cmd, src))
    return uniq


def mine_candidates(repo_dir: str | Path, repo_id: str, fallback_language: str = "") -> tuple[str, list[CandidateOracle]]:
    root = Path(repo_dir)
    language, evidence = detect_language(root, fallback=fallback_language)
    candidates: list[CandidateOracle] = []
    tests = _test_files(root)

    if language == "Node.js":
        pkg_path = root / "package.json"
        if pkg_path.exists():
            try:
                pkg = json.loads(pkg_path.read_text(encoding="utf-8", errors="replace"))
            except Exception:  # noqa: BLE001
                pkg = {}
            script = (pkg.get("scripts") or {}).get("test") if isinstance(pkg, dict) else None
            if isinstance(script, str) and script.strip():
                if "no test specified" not in script.lower():
                    mgr = _package_manager(root)
                    candidates.append(
                        CandidateOracle(
                            repo_id,
                            f"{mgr} test",
                            "test",
                            "package.json:scripts.test",
                            language,
                            "high",
                            note=script[:300],
                        )
                    )
        for cmd, src in _ci_commands(root):
            candidates.append(CandidateOracle(repo_id, cmd, "test", f"ci:{src}", language, "medium"))
        if tests["node"]:
            # No explicit script is not enough to assume a runner; keep CI only.
            pass

    elif language == "Python":
        if tests["python"] or any(
            (root / f).exists()
            for f in ("pytest.ini", "tox.ini", "setup.cfg")
        ) or (
            (root / "pyproject.toml").exists()
            and "pytest" in (root / "pyproject.toml").read_text(errors="replace").lower()
        ) or (
            (root / "requirements.txt").exists()
            and "pytest" in (root / "requirements.txt").read_text(errors="replace").lower()
        ):
            candidates.append(
                CandidateOracle(repo_id, "python -m pytest -q", "test", "pytest layout", language, "high")
            )
        if (root / "manage.py").exists():
            candidates.append(
                CandidateOracle(repo_id, "python manage.py test", "test", "manage.py", language, "medium")
            )
        if tests["python"] and not candidates:
            candidates.append(
                CandidateOracle(repo_id, "python -m unittest discover -v", "test", "unittest layout", language, "low")
            )
        for cmd, src in _ci_commands(root):
            candidates.append(CandidateOracle(repo_id, cmd, "test", f"ci:{src}", language, "medium"))

    elif language == "Go":
        if tests["go"]:
            candidates.append(
                CandidateOracle(repo_id, "go test ./...", "test", "_test.go files", language, "high")
            )
        for cmd, src in _ci_commands(root):
            candidates.append(CandidateOracle(repo_id, cmd, "test", f"ci:{src}", language, "medium"))

    elif language == "Java":
        if (root / "pom.xml").exists() and tests["java"]:
            candidates.append(CandidateOracle(repo_id, "mvn -q test", "test", "pom.xml + src/test", language, "high"))
        if ((root / "build.gradle").exists() or (root / "build.gradle.kts").exists()) and tests["java"]:
            cmd = "./gradlew test" if (root / "gradlew").exists() else "gradle test"
            candidates.append(CandidateOracle(repo_id, cmd, "test", "gradle + test sources", language, "high"))
        for cmd, src in _ci_commands(root):
            candidates.append(CandidateOracle(repo_id, cmd, "test", f"ci:{src}", language, "medium"))

    # Add CI commands for any language (some repos use make test).
    for cmd, src in _ci_commands(root):
        candidates.append(CandidateOracle(repo_id, cmd, "test", f"ci:{src}", language, "medium"))

    # Deduplicate commands.
    seen: set[str] = set()
    uniq: list[CandidateOracle] = []
    for c in candidates:
        key = c.command.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(c)
    # Sort high confidence first.
    order = {"high": 0, "medium": 1, "low": 2}
    uniq.sort(key=lambda c: order.get(c.confidence, 3))
    return language, uniq


def cli_help_candidates(repo_dir: str | Path, repo_id: str, original_dockerfile: str) -> list[CandidateOracle]:
    """Propose a weak CLI probe when the original image has an explicit entrypoint."""
    from .validate import static_attrs

    attrs = static_attrs(original_dockerfile)
    entry = attrs.entrypoint
    if not entry:
        return []
    # Skip wrappers that need their own arguments (tini, docker-entrypoint.sh).
    exe = entry[0]
    if any(x in exe for x in ("tini", "entrypoint", "sh", "bash")):
        return []
    return [
        CandidateOracle(
            repo_id,
            f"{exe} --help",
            "cli_help",
            "original Dockerfile entrypoint",
            "",
            "low",
            note="L1/L2 CLI probe; only useful if exit 0 is expected",
        )
    ]
