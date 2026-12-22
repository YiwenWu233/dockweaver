#!/usr/bin/env python3
"""Build a deterministic pilot manifest from the legacy benchmark list.

Usage:
    python scripts/make_pilot_manifest.py \
        --csv data/raw/rq1_data.csv \
        --out data/manifests/pilot_24.jsonl \
        --per-language 6 --seed 42
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dockweaver.manifest import (  # noqa: E402
    read_legacy_csv,
    records_from_legacy_rows,
    sample_stratified,
    save_manifest,
)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-language", type=int, default=6)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--split", default="pilot_legacy")
    args = ap.parse_args()

    rows = read_legacy_csv(args.csv)
    sampled = sample_stratified(rows, per_language=args.per_language, seed=args.seed)
    records = list(records_from_legacy_rows(sampled, split=args.split))
    digest = save_manifest(records, args.out)
    by_lang: dict[str, int] = {}
    for rec in records:
        by_lang[rec.language] = by_lang.get(rec.language, 0) + 1
    print(f"wrote {len(records)} records to {args.out}")
    print(f"by language: {by_lang}")
    print(f"sha256: {digest}")


if __name__ == "__main__":
    main()
