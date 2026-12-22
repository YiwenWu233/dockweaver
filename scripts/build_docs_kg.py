#!/usr/bin/env python3
"""Build the docs-seeded knowledge graph and run provenance/overlap audits."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dockweaver.kg import KnowledgeGraph  # noqa: E402
from dockweaver.kg_docs import build_docs_kg, graph_stats  # noqa: E402
from dockweaver.manifest import load_manifest  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/kg/docs_kg.json")
    ap.add_argument("--manifest", action="append", default=[])
    args = ap.parse_args()

    kg = build_docs_kg()
    errors = kg.validate()
    if errors:
        print("KG validation failed:", *errors, sep="\n  ")
        raise SystemExit(1)

    audit = {}
    for manifest_path in args.manifest:
        records = load_manifest(manifest_path)
        report = kg.overlap_with_repos([r.repo_url for r in records])
        audit[manifest_path] = report
        if report["overlapping_repos"]:
            print("overlap audit FAILED:", manifest_path, report, file=sys.stderr)
            raise SystemExit(2)

    kg.save(args.out)
    print(json.dumps(graph_stats(kg), indent=2))
    print(f"saved {len(kg.nodes)} nodes / {len(kg.edges)} edges to {args.out}")
    if audit:
        print("overlap audit: clean")
        for manifest_path, report in audit.items():
            print(f"  {manifest_path}: {len(report['hits'])} hits")


if __name__ == "__main__":
    main()
