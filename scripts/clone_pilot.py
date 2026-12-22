#!/usr/bin/env python3
"""Clone pilot repositories, freeze commits, and archive original Dockerfiles.

Output manifest is a *new* file; the input manifest is never modified.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dockweaver.checkout import archive_dockerfiles, clone_at, combined_sha256  # noqa: E402
from dockweaver.manifest import RepoRecord, load_manifest, save_manifest  # noqa: E402


def process(record: RepoRecord, repos_dir: Path, ref_root: Path) -> RepoRecord:
    dest = repos_dir / record.id
    ref = ref_root / record.id
    try:
        t0 = time.time()
        commit = clone_at(record.repo_url, dest)
        record.commit = commit
        artifacts = archive_dockerfiles(dest, ref)
        record.original_dockerfile_paths = [a.rel_path for a in artifacts]
        record.original_dockerfile_sha256 = combined_sha256(
            [{"rel_path": a.rel_path, "sha256": a.sha256} for a in artifacts]
        ) if artifacts else None
        record.extra["clone_ok"] = True
        record.extra["clone_seconds"] = round(time.time() - t0, 1)
        record.extra["dockerfile_count"] = len(artifacts)
        print(f"OK   {record.id}: {commit[:10]} dockerfiles={len(artifacts)}")
    except Exception as exc:  # noqa: BLE001 - record and continue
        record.extra["clone_ok"] = False
        record.extra["clone_error"] = str(exc)[-500:]
        record.notes = (record.notes + " clone_failed").strip()
        print(f"FAIL {record.id}: {exc}", file=sys.stderr)
    return record


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--repos-dir", default="work/repos")
    ap.add_argument("--reference-dir", default="work/reference")
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()

    records = load_manifest(args.manifest)
    repos_dir = Path(args.repos_dir)
    ref_root = Path(args.reference_dir)
    repos_dir.mkdir(parents=True, exist_ok=True)
    ref_root.mkdir(parents=True, exist_ok=True)

    with cf.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futs = [pool.submit(process, r, repos_dir, ref_root) for r in records]
        out = [f.result() for f in futs]

    digest = save_manifest(out, args.out)
    ok = sum(1 for r in out if r.extra.get("clone_ok"))
    print(f"saved {len(out)} records ({ok} cloned) to {args.out}; sha256={digest}")


if __name__ == "__main__":
    main()
