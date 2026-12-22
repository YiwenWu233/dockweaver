#!/usr/bin/env python3
"""Run a manifest through the clean pipeline and write a summary."""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dockweaver.kg import KnowledgeGraph  # noqa: E402
from dockweaver.llm import LLMConfig  # noqa: E402
from dockweaver.manifest import load_manifest  # noqa: E402
from dockweaver.metrics import summarize_results  # noqa: E402
from dockweaver.runner import RunnerConfig, environment_info, run_repo  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--out-root", default="runs")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--languages", default="")
    ap.add_argument("--repos", default="")
    ap.add_argument("--method", default="full")
    ap.add_argument("--max-rounds", type=int, default=5)
    ap.add_argument("--build-timeout", type=int, default=1200)
    ap.add_argument("--smoke-duration", type=float, default=10.0)
    ap.add_argument("--runtime-mode", default="either")
    ap.add_argument("--kg", default="")
    ap.add_argument("--no-llm-perception", action="store_true")
    ap.add_argument("--no-trivy", action="store_true")
    ap.add_argument("--no-hadolint", action="store_true")
    ap.add_argument("--repair-on-validation", action="store_true")
    ap.add_argument("--keep-images", action="store_true")
    args = ap.parse_args()

    llm_config = LLMConfig.from_env()
    records = load_manifest(args.manifest)
    if args.languages:
        wanted = {x.strip() for x in args.languages.split(",") if x.strip()}
        records = [r for r in records if r.language in wanted]
    records = [r for r in records if r.extra.get("clone_ok", True)]
    if args.repos:
        wanted_repos = {x.strip() for x in args.repos.split(",") if x.strip()}
        records = [r for r in records if r.id in wanted_repos]
    if args.limit:
        records = records[: args.limit]

    kg = KnowledgeGraph.load(args.kg) if args.kg else None
    cfg = RunnerConfig(
        run_id=args.run_id,
        method=args.method,
        max_rounds=args.max_rounds,
        build_timeout=args.build_timeout,
        smoke_duration=args.smoke_duration,
        runtime_mode=args.runtime_mode,
        llm_perception=not args.no_llm_perception,
        use_kg_generation=kg is not None,
        use_kg_repair=kg is not None,
        repair_on_validation=args.repair_on_validation,
        trivy=not args.no_trivy,
        hadolint=not args.no_hadolint,
        keep_images=args.keep_images,
    )
    out_root = Path(args.out_root) / args.run_id
    out_root.mkdir(parents=True, exist_ok=True)
    meta = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "manifest": str(Path(args.manifest).resolve()),
        "run_id": args.run_id,
        "runner_config": cfg.to_dict(),
        "llm": {
            "base_url": llm_config.base_url,
            "model": llm_config.model,
            "temperature": llm_config.temperature,
            "max_tokens": llm_config.max_tokens,
            "reasoning_effort": llm_config.reasoning_effort,
            "seed": llm_config.seed,
        },
        "environment": environment_info(),
        "kg": str(Path(args.kg).resolve()) if args.kg else None,
        "n_repos": len(records),
    }
    (out_root / "run_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    def work(record):  # noqa: ANN001
        res = run_repo(
            record,
            cfg,
            llm_config,
            kg,
            repos_dir="work/repos",
            reference_dir="work/reference",
            out_root=out_root / "repos",
        )
        print(
            f"{res['repo_id']}: {res['status']} "
            f"build={res.get('build_success')} runtime={res.get('runtime_success')} "
            f"validated={res.get('validated')}",
            flush=True,
        )
        return res

    t0 = time.time()
    if args.jobs <= 1:
        results = [work(r) for r in records]
    else:
        with cf.ThreadPoolExecutor(max_workers=args.jobs) as pool:
            results = list(pool.map(work, records))

    summary = summarize_results(results)
    summary["elapsed_s"] = round(time.time() - t0, 1)
    (out_root / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
