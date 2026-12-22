"""Dataset manifest model and deterministic stratified sampling.

The manifest is the frozen contract between dataset construction, the
knowledge-graph build, and every experiment run.  Keep it small, explicit, and
JSON-serializable.
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator
from urllib.parse import urlparse


def repo_id_from_url(url: str) -> str:
    """Stable, filesystem-safe identifier: owner__repo."""
    url = url.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    parsed = urlparse(url)
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        raise ValueError(f"Not a GitHub repository URL: {url!r}")
    owner, repo = parts[0], parts[1]
    for bad in ("/", "\\", " ", ":", ".."):
        owner = owner.replace(bad, "_")
        repo = repo.replace(bad, "_")
    return f"{owner}__{repo}"


@dataclass
class RepoRecord:
    id: str
    repo_url: str
    language: str
    split: str = "pilot_legacy"
    source: str = "legacy_pilot"
    commit: str | None = None
    original_dockerfile_sha256: str | None = None
    original_dockerfile_paths: list[str] = field(default_factory=list)
    created_at: str | None = None
    pushed_at: str | None = None
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, line: str) -> "RepoRecord":
        data = json.loads(line)
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        extra = {k: v for k, v in data.items() if k not in allowed}
        if extra:
            data.setdefault("extra", {}).update(extra)
        return cls(**{k: v for k, v in data.items() if k in allowed})


def validate_manifest(records: Iterable[RepoRecord]) -> list[RepoRecord]:
    records = list(records)
    seen: set[str] = set()
    for rec in records:
        if rec.id in seen:
            raise ValueError(f"Duplicate repository id in manifest: {rec.id}")
        seen.add(rec.id)
        if not rec.repo_url.startswith(("https://github.com/", "http://github.com/")):
            raise ValueError(f"Unsupported repo URL: {rec.repo_url}")
        if not rec.language:
            raise ValueError(f"Missing language for {rec.id}")
    return records


def load_manifest(path: str | Path) -> list[RepoRecord]:
    p = Path(path)
    records: list[RepoRecord] = []
    with p.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(RepoRecord.from_json(line))
            except Exception as exc:  # noqa: BLE001 - add context
                raise ValueError(f"{p}:{lineno}: {exc}") from exc
    return validate_manifest(records)


def save_manifest(records: Iterable[RepoRecord], path: str | Path) -> str:
    records = validate_manifest(records)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(rec.to_json() + "\n")
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    p.with_suffix(p.suffix + ".sha256").write_text(digest + "  " + p.name + "\n", encoding="utf-8")
    return digest


def read_legacy_csv(csv_path: str | Path) -> list[dict[str, str]]:
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def sample_stratified(
    rows: Iterable[dict[str, str]],
    language_key: str = "language",
    per_language: int = 6,
    seed: int = 42,
) -> list[dict[str, str]]:
    """Deterministically sample ``per_language`` rows per language."""
    by_lang: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        lang = (row.get(language_key) or "").strip()
        if lang:
            by_lang.setdefault(lang, []).append(row)
    rng = random.Random(seed)
    sampled: list[dict[str, str]] = []
    for lang in sorted(by_lang):
        pool = sorted(by_lang[lang], key=lambda r: r.get("repo_url", ""))
        if len(pool) < per_language:
            raise ValueError(f"Language {lang!r} has only {len(pool)} rows; need {per_language}")
        sampled.extend(rng.sample(pool, per_language))
    return sampled


def records_from_legacy_rows(
    rows: Iterable[dict[str, str]],
    split: str = "pilot_legacy",
    source: str = "legacy_pilot",
) -> Iterator[RepoRecord]:
    for row in rows:
        url = row["repo_url"].strip()
        yield RepoRecord(
            id=repo_id_from_url(url),
            repo_url=url,
            language=row["language"].strip(),
            split=split,
            source=source,
        )
