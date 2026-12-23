# DockWeaver evaluation artifacts (200 repositories, 350 runs)

This directory publishes the sanitized, machine-readable artifacts behind the
200-repository evaluation described in [`docs/EVALUATION.md`](../docs/EVALUATION.md)
and summarized on the project website. The experiment snapshot is
`2026-12-23T01:27:16Z`; the evaluation protocol was frozen before the main runs
and no run artifacts were modified during analysis. Raw container logs,
Docker contexts, and repository clones are intentionally **not** shipped here.

## Files

| File | Contents |
|---|---|
| `manifest_selected.jsonl` | Frozen 200-repository manifest (4 languages x 2 layers x 25 repos; star-band stratified; pinned snapshot commits and probe metadata). |
| `summary.json` | Top-level analysis summary: integrity/provenance checks, sampling summary, costs, timeouts, rate-limit accounting, and output index. |
| `taskA.json` | Task A (existing-Dockerfile validation and repair, n=100) endpoints, confidence intervals, sensitivities. |
| `taskB.json` | Task B (from-scratch generation + repair vs. pure-LLM baseline, n=100 paired) endpoints, CIs, exact McNemar analyses. |
| `no_kg.json` | Pre-registered 50-repository no-KG ablation (3-arm: baseline, repair no-KG, repair + KG). |
| `tables.md` | Human-readable key tables rendered from the same deterministic pipeline. |
| `failure_attribution.csv` | One row per run (350 rows): final status, failure attribution category/subcategory, rationale, evidence snippet, audit/ambiguity flags, timeout flags, and original attempt-1 attribution for Task A. |
| `audit_manifest.json` | Pre-registered audit coverage, audit frames, second-check sample, and corrected-row manifest. |
| `second_check/` | 76-row deduplicated second-check package (`second_check_rows.csv` + `README.md`): 43 random (20.38% of 211), all 35 ambiguous final rows, and the 2 corrected rows. |

## Key provenance

- Frozen manifest SHA-256: `8d1941a0e2351838178c46b40612ca571bc4887695b2c5ae1facde065b40711a`
- Fixed analysis seed: `20261224`
- Analysis date (UTC): `2026-12-23 14:43 UTC`
- Analysis script SHA-256: `analyze_eval.py` = `9bed562dc320112fae110967e25584377b28296b3f18f9d98693eff2c43359f7`; `attribute_failures.py` = `18469314d5a4f609a7f0f6533993a6d8351b2d14492543069e70f17c400d4f29`
- Protocol: frozen evaluation design v3.4 (no protocol changes during the main runs; 0 main-run amendments; 1 automatic retry for a classifier false positive).

## What is not included

- Raw `runs/eval200/` logs and per-run clone trees (huge and contain third-party
  source); the public artifact keeps aggregate tables, per-run attribution rows,
  the frozen manifest, and sanitized evidence snippets.
- API credentials, Docker configurations, and internal review notes.

## Reproducing the aggregate tables

The deterministic analysis scripts are part of the private analysis workspace
and are identified above by SHA-256. The public `summary.json`, `tables.md`,
per-run attribution CSV, and second-check rows are sufficient to inspect every
reported count, interval, p-value, cost estimate, and attribution decision.
