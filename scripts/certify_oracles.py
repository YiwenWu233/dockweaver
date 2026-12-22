#!/usr/bin/env python3
"""Mine candidate behavioral oracles and certify them on the original image."""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dockweaver.build import CleanBuild, remove_image  # noqa: E402
from dockweaver.checkout import archive_dockerfiles, find_dockerfiles  # noqa: E402
from dockweaver.manifest import RepoRecord, load_manifest  # noqa: E402
from dockweaver.oracles import cli_help_candidates, mine_candidates  # noqa: E402
from dockweaver.validate import run_in_image, static_attrs  # noqa: E402


def sanitize(value: str) -> str:
    return re.sub(r"[^a-z0-9_.-]+", "-", value.lower())[:100]


def choose_original(ref_dir: Path) -> tuple[str, Path]:
    root = ref_dir / "Dockerfile"
    if root.exists():
        return root.read_text(encoding="utf-8", errors="replace"), root
    for pattern in ("Dockerfile*", "Containerfile*"):
        found = sorted(ref_dir.glob(pattern))
        if found:
            return found[0].read_text(encoding="utf-8", errors="replace"), found[0]
    raise RuntimeError("no archived original Dockerfile")


def process(
    record: RepoRecord,
    repos_dir: Path,
    reference_dir: Path,
    out_root: Path,
    build_timeout: int,
    oracle_timeout: int,
    keep_images: bool,
) -> dict[str, Any]:
    repo_dir = repos_dir / record.id
    ref_dir = reference_dir / record.id
    out_dir = out_root / record.id
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "repo_id": record.id,
        "repo_url": record.repo_url,
        "manifest_language": record.language,
        "detected_language": None,
        "language_evidence": {},
        "original_dockerfile": None,
        "reference_dockerfile": None,
        "source_injected": True,
        "reference_build": None,
        "candidates": [],
        "runs": [],
        "certified": [],
        "status": "running",
    }
    suffix = uuid.uuid4().hex[:8]
    tag = f"dp-orig-{sanitize(record.id)}-{suffix}"
    try:
        if find_dockerfiles(repo_dir):
            archive_dockerfiles(repo_dir, ref_dir)
        original_text, original_path = choose_original(ref_dir)
        result["original_dockerfile"] = str(original_path)
        language, candidates = mine_candidates(repo_dir, record.id, record.language)
        result["detected_language"] = language
        result["language_evidence"] = {}
        # A CLI probe is only a fallback when no repository test command exists.
        if not candidates:
            for c in cli_help_candidates(repo_dir, record.id, original_text):
                c.language = language
                candidates.append(c)
        result["candidates"] = [c.to_dict() for c in candidates]
        if not candidates:
            result["status"] = "no_candidates"
            return result

        # Reference environment = original Dockerfile + the repository source.
        # Many original Dockerfiles are dev images that only install dependencies
        # and expect the source to be mounted; injecting the source makes the
        # reference environment runnable without changing its toolchain/packages.
        reference_path = out_dir / "reference.Dockerfile"
        reference_path.write_text(
            original_text.rstrip()
            + "\n\n# benchmark augmentation: make repository source available\nCOPY . .\n",
            encoding="utf-8",
        )
        result["reference_dockerfile"] = str(reference_path)
        with CleanBuild(name=f"ref-{sanitize(record.id)}-{suffix}") as builder:
            build = builder.build(reference_path, repo_dir, tag, timeout=build_timeout)
        (out_dir / "reference_build.log").write_text(build.log, encoding="utf-8")
        result["reference_build"] = build.to_dict()
        if not build.success:
            result["status"] = "reference_build_failed"
            return result

        attrs = static_attrs(original_text)
        workdir = attrs.working_dir if attrs.working_dir != "/" else None
        for idx, cand in enumerate(candidates):
            run1 = run_in_image(tag, cand.command, timeout=oracle_timeout, workdir=workdir)
            (out_dir / f"candidate_{idx}_run1.log").write_text(run1.log, encoding="utf-8")
            entry: dict[str, Any] = {
                "candidate": cand.to_dict(),
                "run1": run1.to_dict(),
                "run1_log": str(out_dir / f"candidate_{idx}_run1.log"),
                "stability": None,
                "certified": False,
            }
            if run1.passed and not run1.timed_out:
                run2 = run_in_image(tag, cand.command, timeout=oracle_timeout, workdir=workdir)
                (out_dir / f"candidate_{idx}_run2.log").write_text(run2.log, encoding="utf-8")
                entry["run2"] = run2.to_dict()
                entry["run2_log"] = str(out_dir / f"candidate_{idx}_run2.log")
                if run2.passed and not run2.timed_out:
                    entry["stability"] = "stable_pass"
                    entry["certified"] = True
                    result["certified"].append(cand.to_dict())
                else:
                    entry["stability"] = "flaky"
            else:
                entry["stability"] = "fail"
            result["runs"].append(entry)
        result["status"] = "certified" if result["certified"] else "no_certified_oracle"
        if not keep_images:
            remove_image(tag)
    except Exception as exc:  # noqa: BLE001
        result["status"] = "error"
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        (out_dir / "oracle_result.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--repos-dir", default="work/repos")
    ap.add_argument("--reference-dir", default="work/reference")
    ap.add_argument("--run-id", default="oracle_pilot")
    ap.add_argument("--out-root", default="runs")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--repos", default="")
    ap.add_argument("--build-timeout", type=int, default=1200)
    ap.add_argument("--oracle-timeout", type=int, default=300)
    ap.add_argument("--keep-images", action="store_true")
    args = ap.parse_args()

    records = load_manifest(args.manifest)
    records = [r for r in records if r.extra.get("clone_ok", True)]
    if args.repos:
        wanted = {x.strip() for x in args.repos.split(",") if x.strip()}
        records = [r for r in records if r.id in wanted]
    if args.limit:
        records = records[: args.limit]
    out_root = Path(args.out_root) / args.run_id
    out_root.mkdir(parents=True, exist_ok=True)

    def work(record: RepoRecord) -> dict[str, Any]:
        res = process(
            record,
            Path(args.repos_dir),
            Path(args.reference_dir),
            out_root / "repos",
            args.build_timeout,
            args.oracle_timeout,
            args.keep_images,
        )
        print(
            f"{res['repo_id']}: {res['status']} lang={res['detected_language']} "
            f"candidates={len(res['candidates'])} certified={len(res['certified'])}",
            flush=True,
        )
        return res

    t0 = time.time()
    if args.jobs <= 1:
        results = [work(r) for r in records]
    else:
        with cf.ThreadPoolExecutor(max_workers=args.jobs) as pool:
            results = list(pool.map(work, records))

    summary = {
        "run_id": args.run_id,
        "manifest": str(Path(args.manifest).resolve()),
        "n_repos": len(results),
        "elapsed_s": round(time.time() - t0, 1),
        "status_counts": {},
        "language_counts": {},
        "reference_build_success": sum(
            1 for r in results if (r.get("reference_build") or {}).get("success")
        ),
        "repos_with_candidates": sum(1 for r in results if r.get("candidates")),
        "repos_with_certified": sum(1 for r in results if r.get("certified")),
        "certified_commands": sum(len(r.get("certified", [])) for r in results),
    }
    for r in results:
        summary["status_counts"][r["status"]] = summary["status_counts"].get(r["status"], 0) + 1
        lang = r.get("detected_language") or "unknown"
        summary["language_counts"][lang] = summary["language_counts"].get(lang, 0) + 1
    (out_root / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
