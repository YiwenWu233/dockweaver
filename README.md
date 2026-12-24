# DockWeaver

**A validation-driven workbench for Dockerfile generation, repair, and CI gating.**

DockWeaver (`dweaver`) is an MIT-licensed research prototype (v0.1.0) that
checks what a repository actually needs from a container: it validates an
existing Dockerfile first, repairs it only when validation fails, generates one
from scratch only when none exists, and gates acceptance on **build (L0),
runtime (L1), and functional (L2) evidence** rather than on build success or on
model confidence.

- Repository: <https://github.com/YiwenWu233/dockweaver>
- Website / interactive demo browser: <https://yiwenwu233.github.io/dockweaver/>
- Release v0.1.0: <https://github.com/YiwenWu233/dockweaver/releases/tag/v0.1.0>
- Evaluation report: [`docs/EVALUATION.md`](docs/EVALUATION.md) and the
  sanitized artifacts under [`evaluation/`](evaluation/)
- Screencast: *coming soon*

---

## Why DockWeaver

Three observations motivate the workbench:

1. **A build does not imply working behavior.** A Dockerfile can build cleanly
   while failing at runtime or silently skipping the repository's test suite.
   In our frozen 200-repository evaluation, only 57/100 existing Dockerfiles
   built, 32/100 passed runtime smoke, and 2/60 probe-available passed a
   functional probe.
2. **Existing Dockerfiles are often broken or stale.** Many repositories
   already ship a Dockerfile, but it frequently fails in a clean environment.
   Rebuilding from scratch by default discards useful context and may copy the
   repository's own Dockerfile back into the prompt.
3. **LLM output needs validation-driven control.** Generated Dockerfiles need a
   closed feedback loop: build, run, probe real tests, detect empty-success
   output, and repair only what failed — with an inspectable provenance trail.

DockWeaver is built around these failure modes. By default it records and
leaves an existing Dockerfile in place as attempt 1, validates it **without an
LLM key** (zero LLM calls if it passes), and invokes an LLM plus a
provenance-first repair knowledge base (KG) only when validation fails.
Repositories without a Dockerfile are generated from scratch. A separate
evaluation mode (`--ignore-existing`) archives originals before generation so
from-scratch behavior can be measured without leakage.

---

## Features

- **Keyless existing-Dockerfile validation.** Default user mode records the
  existing Dockerfile (paths, sha256, content, mode) before any model call,
  keeps it in place, and uses it as attempt 1. If it passes, the run completes
  with **0 LLM calls and 0 tokens** and no API key configured.
- **Tiered validation with honest statuses.** `functional_verified` = L0 build
  + L1 runtime smoke + L2 functional probe all pass; `runtime_verified` = L0 +
  L1 pass and no L2 probe was available; `build_only` = L0 passes but L1 or L2
  fails; `failed` = L0 build fails; `error` = unexpected exception. L3 static
  comparison is diagnostic only and never gates a status.
- **No empty-success passes.** L2 treats exit code 0 as necessary but not
  sufficient: empty output, `no test specified`, `File: ... is missing`,
  `no tests ran`, `0 passing`, `0 assertions`, and similar signatures are
  rejected as `no_tests_detected` / `empty_output`. Passing probes record parsed
  `test_counts` (pytest, unittest, mocha, jasmine, jest, and generic summaries).
- **Automatic mode and probe detection.** Enter a repository URL or local path;
  DockWeaver checks out the latest commit, inspects the tree to choose
  `use_existing` (validate/repair an existing Dockerfile) or `from_scratch`,
  and deterministically auto-detects a conservative L2 command from explicit
  evidence (Node `scripts.test`, pytest config + tests, Go `go.mod` +
  `*_test.go`, Maven/Gradle + `src/test`, exact `Makefile` `test`). The detected
  command, rule, and evidence are recorded in the report.
- **KG + LLM repair up to 3 rounds.** Build or validation failures trigger a
  KG-grounded repair loop for up to `--max-rounds` attempts (default 5; the
  200-repository evaluation used `--max-rounds 3`). Retrieval uses
  matching repair knowledge from a docs-seeded KG whose every node and edge
  carries source type, retrieval date, source URL, and an evidence quote.
  Repair prompts include the matched error signature, candidate solutions,
  provenance, validation logs, and previous attempts.
- **Optional `--optimize` comparison.** When an existing Dockerfile passes,
  the LLM can propose one improved candidate; both are validated with the same
  probe/mode and compared on base-image pinning, non-root user, Hadolint count,
  image size, and stages. The candidate replaces the original only if its
  validation tier is at least as strong and at least one metric improves with no
  regression.
- **`dweaver check` CI gate.** A keyless, validation-only gate for repositories
  with an existing Dockerfile, with CI-friendly exit codes (`0` pass, `1`
  validation failed, `2` usage/no Dockerfile/missing prerequisite). Use
  `dweaver check <repo> || exit 1` as a pre-commit or CI step.
- **Self-contained reports and provenance audit.** Every run writes a single
  `report.html` (inline CSS/JS, no external CDN) with the exact command, mode,
  attempt timeline and Dockerfile diffs, validation matrices/logs, archived
  originals and hashes, KG provenance and overlap checks, tokens, and timing.
  `dweaver audit` validates KG schema, provenance/evidence completeness, and
  zero overlap with evaluation/demo manifests.
- **Zero-config local Web UI and offline demo browser.** `dweaver web` serves a
  repository-URL + Start run form (advanced options collapsed), live progress, status
  and Dockerfile previews, and an offline browser for the six saved demo
  scenarios — no Docker, network, or API key needed for the demos.
- **`--ignore-existing` evaluation mode.** Archives every original
  `Dockerfile*`/`Containerfile*` out of the working tree before any model call,
  verifies the cleaned worktree, and records archive hashes — the leakage-guard
  protocol used for from-scratch evaluation.

---

## Evaluation summary (200 repositories, 350 runs)

Full protocol, PRISMA-style sampling funnel, corrected tables, failure
attribution, timeouts, costs, and limitations are in
[`docs/EVALUATION.md`](docs/EVALUATION.md); machine-readable outputs are in
[`evaluation/`](evaluation/).

**Design.** 200 GitHub repositories across four languages (Python, Node.js, Go,
Java), snapshot `2026-12-23T01:27:16Z`, star-band stratified (10–49 / 50–199 /
200–999 / ≥1000 stars): 100 with an existing Dockerfile (Layer A) and 100
without (Layer B), with a pre-registered 50-repository no-KG ablation. Model
`deepseek-flash`, one run per repository per arm, 600 s build timeout, fixed
clean Docker environment, 4-way concurrency. Snapshot manifest:
[`evaluation/manifest_selected.jsonl`](evaluation/manifest_selected.jsonl).

### Task A — existing Dockerfile validation and repair (n = 100)

| Metric | Result |
|---|---|
| Original Dockerfile L0 build pass | **57/100** (57.0%) |
| Original Dockerfile L1 runtime pass | **32/100** (32.0%) |
| Original Dockerfile L2 functional pass (probe-available, n=60) | **2/60** (3.33%); no probe detected: 40/100 |
| Keyless zero-LLM passes | **11/100** (2 functional + 9 runtime/no-probe) |
| Final status | **3 functional_verified / 21 runtime_verified / 44 build_only / 32 failed** |
| Final L0 build / L1 runtime success | **68/100** / **55/100** |
| RQ1a: functional repair among audited probe-available `dockerfile_defect` failures | **1/38 = 2.6%** (Wilson 95% CI 0.5–13.5%) |
| Tier improvement among all `dockerfile_defect` original failures (incl. no-probe) | **24/66 = 36.4%** (Wilson 25.8–48.4%) |

Repair improved build/runtime tiers much more than functional verification:
validation catches broken existing Dockerfiles cheaply and keylessly, while
bringing an existing image all the way to `functional_verified` remains hard.

### Task B — generation + repair vs pure-LLM baseline (n = 100 paired)

| Endpoint | Baseline | Final | Difference (95% CI); exact McNemar p |
|---|---:|---:|---|
| Functional, probe-available (n=63) | 4/63 | **12/63** | **+12.7 pp (Newcombe 2.2–23.9); p = 0.0386** |
| Functional, all 100 | 4/100 | 12/100 | +8.0 pp (1.3–15.6); p = 0.0386 |
| L0 build success (n=100) | 52/100 | **74/100** | +22.0 pp (11.6–31.7); p < 0.001 |
| L1 runtime success (n=100) | 37/100 | **71/100** | +34.0 pp (22.3–44.2); p < 0.001 |

The primary Task B result is **borderline and reported honestly**: +12.7 pp at
n_probe=63 with 12 discordant pairs is below the planning MDE at q=0.2
(15.8 pp; observed q=0.1905 gives ≈15.4 pp), and complete-case
(11/56 vs 4/56, p=0.0654) and timeout-sensitivity (11/55 vs 4/55, p=0.0654)
estimates no longer meet 0.05. Non-significance is not interpreted as
equivalence.

### No-KG ablation (pre-registered 50-repository subset)

| Arm (n=50, probe n=35) | Functional (probe) | All-50 functional |
|---|---:|---:|
| Pure-LLM baseline | 2/35 | 2/50 |
| Repair without KG | 7/35 | 7/50 |
| Repair + KG (final) | 7/35 | 7/50 |

**KG vs no-KG: 0.0 pp (7 vs 7), exact McNemar p = 1.0** — the ablation is
underpowered (n=35 probe) and shows **no detectable KG gain**. The KG is a
provenance-first repair knowledge base, not an effectiveness claim; the
validation/repair loop drives the improvement over the one-shot baseline in
this study.

### Failure attribution, anomalies, timeouts, and cost

- **Attribution (350 runs):** 172 `dockerfile_defect`, 18
  `external_dependency`, 20 `test_failure`, 17 `infra_error_timeout`, 2
  `infra_error_other`, 95 `no_probe`, 26 `none_verified`; 35 final rows
  ambiguous; 211 runs audited (all 89 Task A original failures audited
  separately); second-check package 76 deduplicated rows (43 random = 20.38% of
  211, all 35 ambiguous, 2 corrected rows), with no further changes reported in
  the evidence/log-excerpt inspection.
- **Attribution correction:** 2 Task A original attempt-1 rows
  (`RazureSOFT__0KAY`, `box__mojito`) were corrected from
  `no_probe/zero_tests_executed` to `dockerfile_defect/missing_runtime`; frozen
  outcomes/statuses are unchanged and RQ1a becomes 1/38 = 2.6%.
- **9 L2 heuristic false negatives kept frozen `build_only`.** Nine runs had
  real tests pass but triggered the frozen no-tests heuristic (`0 test` in a
  version string or `[no test files]` in one Go package). Frozen outcomes are
  unchanged. Post-hoc descriptive sensitivity only: Task A original L2 3/60,
  final functional 4/100 (RQ1a unchanged 1/38); Task B 16/63 vs 6/63 (+15.9 pp,
  Newcombe 4.8–27.3, exact McNemar p=0.0129).
- **Timeouts / rate limits:** 47 build-timeout attempts on 32 runs (17 runs
  finally attributed `infra_error_timeout`); 0 true HTTP 429 events; 1
  automatic retry for a classifier false positive.
- **Cost:** 1,245 LLM calls, **9.39M tokens** (4.28M prompt + 5.10M completion,
  including reasoning tokens), 148,862 s wall time, **$3.59 (off-peak) –
  $7.17 (peak)** API estimate at V4.1-Flash pricing (≈361k tokens, ≈5,726 s,
  $0.14–0.28 per `functional_verified` run).
- **Honest limitations:** single model snapshot and one run per repository;
  non-uniform star-band-stratified sample with language-skewed probe coverage;
  shallow auto-probes (tests ran, not full correctness); 600 s cap may
  disadvantage heavy Java/Python repos; 9 frozen L2 false negatives;
  attribution mixes deterministic rules with audited labels (35 ambiguous);
  no agent baseline and no user study; research prototype with no external
  users. See [`docs/EVALUATION.md`](docs/EVALUATION.md) §9.

---

## Demo runs (six saved scenarios)

Six pre-recorded runs captured on **2026-12-23** with model `deepseek-flash`,
frozen v0.1.0-eval code (223 tests), and the audited KG `data/kg/docs_kg.json`
(58 nodes / 63 edges, sha256
`30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`). Statuses
are derived from validation evidence and are reported honestly.

| Scene | Repository (language) | Commit | Mode | Status | L0 / L1 / L2 | Attempts / LLM calls | Tokens (prompt + completion) | Wall time | Report |
|---|---|---|---|---|---|---|---|---|---|
| `user_existing` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `use_existing` | `functional_verified` | pass a4 / pass a4 (fail a1–3 `CMD false`) / fail a1–2 `no_tests_detected`, pass a3–4 (`npm test`: 42 tests, 54 assertions, 0 failures) | 4 / 3 | 6,860 (923 + 5,937) | 169.6 s | [`demos/user_existing/report.html`](demos/user_existing/report.html) |
| `success` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `--ignore-existing` | `functional_verified` | fail a1 (`npm ci`, no lockfile); pass a2–3 / pass a2–3 / fail a2 (`jasmine-node: not found`), pass a3 (`npm test`: 42 tests, 54 assertions, 0 failures) | 3 / 5 | 12,282 (9,936 + 2,346) | 36.2 s | [`demos/success/report.html`](demos/success/report.html) |
| `repair` | `busgo/pink` (Go) | `60c0c32b61b2` | `--ignore-existing` | `failed` | fail a1–5 (`go.sum` missing / missing `go.sum` entry; KG matched `err:go-sum`, LLM did not add `go mod tidy`) / not run / not run | 5 / 7 | 24,775 (14,407 + 10,368) | 104.3 s | [`demos/repair/report.html`](demos/repair/report.html) |
| `leakage` | `nodeSolidServer/node-solid-server` (Node.js) | `e023755cf879` | `--ignore-existing` | `build_only` | pass (150.3 s, 1009 MB) / pass (alive 10 s) / auto `npm test` fails exit 2 (ESLint missing dev dependency `globals`) | 1 / 3 | 23,941 (19,095 + 4,846) | 191.2 s | [`demos/leakage/report.html`](demos/leakage/report.html) |
| `itsdangerous` | `pallets/itsdangerous` (Python) | `672971d66a2e` | `from_scratch` (no Dockerfile) | `build_only` | pass a1–3 / pass a1–3 / fail a1–3 (`python -m pytest -q`: no pytest, then exit 5 no tests collected/ran) | 3 / 5 | 21,794 (17,172 + 4,622) | 50.2 s | [`demos/no_dockerfile/itsdangerous/report.html`](demos/no_dockerfile/itsdangerous/report.html) |
| `mime-types` | `jshttp/mime-types` (Node.js) | `3a1187ee2138` | `from_scratch` (no Dockerfile) | `functional_verified` | fail a1 (`npm ci`, no lockfile), pass a2–3 / pass a2–3 / fail a2 (`mocha: not found`), pass a3 (`npm test`: 47 passing, `test_counts` mocha) | 3 / 5 | 28,566 (13,989 + 14,577) | 134.9 s | [`demos/no_dockerfile/mime-types/report.html`](demos/no_dockerfile/mime-types/report.html) |

Summary across the six saved scenarios: **3 `functional_verified`, 2
`build_only`, 1 `failed`**, on five pinned repositories across Node.js, Go, and
Python. The `repair` run is a real KG-matched repair attempt that still failed
and is reported as-is; `leakage` demonstrates the leakage guard archiving seven
original Dockerfiles before generation and failing L2 honestly; `itsdangerous`
builds and runs but never gets tests into the final image, so it stays
`build_only`. Commands, raw run evidence, logs, proofs, and narrative details
are under [`demos/README.md`](demos/README.md) and
[`demos/no_dockerfile/README.md`](demos/no_dockerfile/README.md).

---

## Quickstart

### Requirements

- **Python 3.11+** (package `dockweaver`, console script `dweaver`).
- **Docker daemon + buildx plugin** and network access for live builds
  (`--no-cache --pull`; cloning GitHub URLs/pulling base images).
- **LLM API key only for from-scratch generation, repair, and `--optimize`.**
  Validating an existing Dockerfile and all of `dweaver check` work without a
  key and make zero LLM calls when the existing Dockerfile passes.
- Tools `git` (for remote repositories; local directories also work). Hadolint
  and Trivy are optional; Hadolint runs through the `hadolint` command or
  `--no-hadolint` disables it, Trivy is off by default (`--trivy` enables it).
- The offline demo browser (`dweaver web`) and pre-recorded reports need no
  Docker, network, or API key.

### Install

Install from the v0.1.0 release wheel/sdist or from this source checkout:

```bash
# From the GitHub Release v0.1.0 assets
pip install dockweaver-0.1.0-py3-none-any.whl

# Or from source
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
dweaver --version    # dweaver 0.1.0
```

LLM configuration (only needed for generation/repair/optimization):

```bash
export DOCKWEAVER_LLM_API_KEY="<your key>"
export DOCKWEAVER_LLM_BASE_URL="https://api.deepseek.com"   # default provider
export DOCKWEAVER_LLM_MODEL="deepseek-flash"                # default model
```

`scripts/env.sh` is an example helper that sets the same variables (it reads an
optional git-ignored `.secrets/deepseek.key` when present).

### CLI quickstart

```bash
# Default user mode: validate an existing Dockerfile keylessly as attempt 1;
# repair it only if validation fails (needs an LLM key); generate if absent.
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --out /tmp/dockweaver_run

# Local directory, auto-detected mode and L2 probe; optional explicit probe.
dweaver generate ./my-repo --out /tmp/dockweaver_run

# From-scratch evaluation mode: archive originals, then generate (needs a key).
dweaver generate https://github.com/jshttp/mime-types \
  --ignore-existing --out /tmp/dockweaver_eval

# Optional optimization: validate the existing Dockerfile, propose one improved
# candidate, validate it, and compare quality metrics (needs an LLM key).
dweaver generate ./my-repo --optimize --out /tmp/dockweaver_opt

# Keyless CI/pre-commit gate for an existing Dockerfile (no LLM, no repair).
dweaver check ./my-repo || exit 1
dweaver check ./my-repo --require-functional --json

# Knowledge-graph provenance/overlap audit and report re-render.
dweaver audit --kg data/kg/docs_kg.json
dweaver report demos/user_existing --out /tmp/user_existing_report.html
```

Useful `dweaver generate` flags: `--commit <sha>`,
`--functional-probe "<cmd>"` / `--no-functional-probe`,
`--max-rounds <n>` (default 5 total attempts; evaluation used 3),
`--ignore-existing`,
`--no-kg` (pure-LLM ablation), `--no-repair-on-validation`, `--optimize`,
`--trivy`, `--no-hadolint`, `--model`, `--build-timeout`,
`--runtime-mode {either,alive,exit0}`, `--force`.

### `dweaver check` exit codes

| Code | Meaning |
|---|---|
| `0` | validation passed: `functional_verified`, or `runtime_verified` when no functional probe was available and `--require-functional` is not set |
| `1` | validation failed: `build_only` or `failed` (including an L2 probe that exited 0 without running tests) |
| `2` | usage/invalid repo/no Dockerfile/missing prerequisite, or `--require-functional` with no passing L2 functional check |

### Local Web UI

```bash
dweaver web            # open http://127.0.0.1:8000
dweaver web --port 8080 --no-browser
```

`scripts/run_web.sh` is a thin wrapper around the same command. The page has
two parts:

1. **Offline demo browser** — works immediately with no Docker, network, or API
   key; discovers the six saved scenarios under `demos/` (including
   `demos/no_dockerfile/`), shows their tiered status, attempts, and tokens, and
   opens each self-contained `report.html` in a preview or new tab.
2. **Run a new repository (zero-config)** — enter a GitHub URL or local path
   and click Start run. DockWeaver picks the latest commit, auto-selects `use_existing`
   vs `from_scratch`, auto-detects an L2 probe when there is clear evidence, and
   streams progress, status, attempt timeline, Dockerfile text, and the report.
   A collapsed **Advanced options** panel holds optional overrides (commit,
   force from-scratch/`--ignore-existing`, `--optimize`, probe override, max
   rounds, model).

The server binds `127.0.0.1` by default and has no authentication; from a remote
host use SSH port forwarding:

```bash
ssh -L 8000:127.0.0.1:8000 <user>@<host>
```

HTTP endpoints: `GET /`, `GET /api/health`, `GET /api/demos`,
`GET /demos/<id>/report.html`, `GET /api/demos/<id>/dockerfile?attempt=N`,
`POST /api/runs`, `GET /api/runs`, `GET /api/runs/<id>`,
`GET /api/runs/<id>/log`, `GET /api/runs/<id>/dockerfile?attempt=N`, and
`GET /runs/<id>/report.html`. Only files under `web_runs/` and the demo roots
are served; path traversal is rejected, and `.secrets/` is never exposed.

### Output layout

```
<out>/
  command.txt                    exact dweaver command
  run_meta.json                  config, mode, KG audit, timing, existing-Dockerfile metadata
  report.html                    self-contained HTML report
  runs/<owner>__<repo>/
    result.json                  structured result (mode, attempts, validation, tokens)
    llm.jsonl                    every request/response with tokens and latency
    attempt_01/Dockerfile, build.log, validation.json, hadolint.json ...
  work/repos/<owner>__<repo>/    working copy (originals kept in default user mode)
  work/reference/<owner>__<repo>/ archived originals + dockerfile_archive.json (--ignore-existing)
```

The saved demo runs keep their evidence under `demos/<scene>/` (including
`demos/no_dockerfile/<scene>/`); the public artifact ships the run evidence,
reports, logs, proofs, and summaries while omitting temporary clone trees and
upstream key material.

---

## Knowledge graph and provenance audit

`data/kg/docs_kg.json` contains **58 nodes and 63 edges**. Every node and edge
carries `source_type`, `retrieved_at`, `source_url`, and a grounded `evidence`
quote (all `official_docs`, 29 unique node source URLs, retrieved 2026-12-22).
`dweaver audit --kg data/kg/docs_kg.json` validates the schema and reports:

```
Schema validation: PASS (58 nodes, 63 edges)
nodes with source_type+retrieved_at: 58/58   nodes with evidence: 58/58
edges with source_type+retrieved_at: 63/63   edges with evidence: 63/63
data/manifests/pilot_24_checkedout.jsonl: 24 repos checked, 0 overlapping — CLEAN
data/manifests/pilot_24.jsonl: 24 repos checked, 0 overlapping — CLEAN
data/manifests/demo_repos.jsonl: 5 repos checked, 0 overlapping — CLEAN
Result: CLEAN
```

KG SHA-256: `30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`.
All six refreshed demo runs and the evaluation use this KG snapshot. The
evaluation's no-KG ablation shows no detectable KG effectiveness gain; the KG
is offered as a provenance-first, auditable repair knowledge base.

---

## Evaluation artifacts and reproducibility

- [`docs/EVALUATION.md`](docs/EVALUATION.md) — public evaluation report:
  protocol, PRISMA-style sampling funnel, corrected Task A/B/no-KG tables,
  failure attribution, attribution corrections, second-check summary, 9 L2
  heuristic false negatives, timeout/rate-limit accounting, costs, limitations.
- [`evaluation/README.md`](evaluation/README.md) — artifact guide and hashes.
- [`evaluation/manifest_selected.jsonl`](evaluation/manifest_selected.jsonl) —
  frozen 200-repository manifest (SHA-256
  `8d1941a0e2351838178c46b40612ca571bc4887695b2c5ae1facde065b40711a`).
- [`evaluation/summary.json`](evaluation/summary.json),
  [`evaluation/taskA.json`](evaluation/taskA.json),
  [`evaluation/taskB.json`](evaluation/taskB.json),
  [`evaluation/no_kg.json`](evaluation/no_kg.json) — aggregate endpoints and
  provenance checks.
- [`evaluation/failure_attribution.csv`](evaluation/failure_attribution.csv)
  (350 rows), [`evaluation/audit_manifest.json`](evaluation/audit_manifest.json),
  [`evaluation/tables.md`](evaluation/tables.md), and
  [`evaluation/second_check/`](evaluation/second_check/README.md) (76-row
  second-check package).

Raw run logs and repository clones are not published in the artifact.


### Frozen tool and v0.1.0 artifact refresh

The evaluated frozen 36-file tool surface (`src/dockweaver/`, `tests/`,
`pyproject.toml`, `data/kg/docs_kg.json`) hashes to
`c279f70a99b03bca8c1f8ae432b858e61aaf842cea0c2c24a1f8400907ed4636`
(version `0.1.0`). That exact evaluated code is preserved at tag
`v0.1.0-eval` (commit `f23d92ec5997dba4843d666dd4ddfa75cd1bf3e4`).

**v0.1.0 artifact refreshed 2026-12-24 with English Web UI localization, a
corrected repair-demo blurb, and a Web UI Start run fix.** The Web UI
user-facing strings in `src/dockweaver/web_ui.html` and `src/dockweaver/web.py`,
plus their assertions in `tests/test_web.py`, were translated to English; the
`repair` demo card blurb now honestly states `From scratch (--ignore-existing):
five build attempts failed (missing go.sum); reported as failed` instead of
claiming a successful build. The Web UI background job command builder now
passes `--force` to `dweaver generate` so the CLI accepts the pre-created
`web_runs/<job_id>/` directory containing `job.json`/`job.log` (the CLI reset
preserves those files and only clears run artifacts); CLI default behavior is
unchanged. No evaluation result, prompt, KG, manifest, or paper/screencast
content changed. The new 36-file tool hash is
`1d414b82a1a39ee0d1c779392cd0dde8b23420477ddc192202491798829fa70d`
(version `0.1.0`; changed files vs frozen c279 remain
`src/dockweaver/web_ui.html`, `src/dockweaver/web.py`, `tests/test_web.py`
only). Tag `v0.1.0` now points to the corrected release commit; the evaluated
frozen code remains available at tag `v0.1.0-eval` / hash
`c279f70a99b03bca8c1f8ae432b858e61aaf842cea0c2c24a1f8400907ed4636`.
Initial Dec-22 pre-evaluation assets were replaced in the earlier refresh; no
external users existed. No version bump was made.

**v0.1.0 artifact refreshed 2026-12-23 to match the evaluated frozen code
`c279f70a99b03bca8c1f8ae432b858e61aaf842cea0c2c24a1f8400907ed4636`;
initial Dec-22 pre-evaluation assets replaced; no external users existed.**

---

## Tests

```bash
python -m pytest -q
```

The suite has **228 tests** and requires no Docker, network, or API key (the
frozen evaluated code at tag `v0.1.0-eval` had 223; this release adds
English-only Web UI checks and Web UI Start run output-directory regression
tests). It
covers the validation tiers and no-tests detector, parsed test counts, probe
auto-detection, user/evaluation modes, KG schema/audit, report rendering, the
`dweaver report`/`check` flows, optimization decision logic, and the zero-config
Web UI command builder, job manager, recursive demo discovery, path safety, and
HTTP endpoints (using fake background commands).

---

## Maturity and limitations

DockWeaver is a **research prototype** released as a public artifact
(v0.1.0, MIT License), not a production-hardened tool. Scope and limitations:

- **No external users yet**; no user study, no agent-based baseline, no
  claim of production readiness.
- **One LLM snapshot and one run per repository per condition**
  (`deepseek-flash`, fixed clean environment); no cross-model or variance study.
- **Sampling is a seeded multi-stage star-band-stratified sample** over four
  languages, not a frame-unbiased census; Python/Go/Node.js/Java only, with
  probe coverage skewed toward Go.
- **Validation depth is bounded:** L1 runtime smoke is weak; L2 auto-probes
  are repository test commands (tests ran, not full correctness); some
  repositories lack probes or need external services/credentials.
- **Frozen heuristic limitations:** 9 evaluation runs had real tests pass but
  were flagged `build_only` by the frozen no-tests heuristic; statuses remain
  frozen and post-hoc sensitivities are descriptive only.
- **KG effectiveness is not established:** the underpowered 50-repo ablation
  tied (KG 7 vs no-KG 7; p=1.0). The KG is provenance-first, with no
  effectiveness claim.
- **Timeout cap:** the 600 s build timeout may disadvantage heavy Java/Python
  repositories; ITT retains timeouts and sensitivity analyses are reported.
- **Repair is low-yield for functional verification:** 1/38 (2.6%) of audited
  `dockerfile_defect` failures reached `functional_verified`, while build/runtime
  tiers improved (24/66 = 36.4%).
- **`--optimize` is unit-tested** but none of the six saved demo scenarios runs
  it live.
- **Local Web UI only:** binds `127.0.0.1`, no authentication; use an SSH tunnel
  for remote hosts and do not expose it on untrusted networks.
- **Leakage guard is evaluation tooling:** `--ignore-existing` archives original
  Dockerfiles before model calls and records hashes; it is not a security
  boundary against untrusted inputs.

---

## Author, license, and links

**Author:** Yiwen Wu, College of Systems Engineering, National University of
Defense Technology (NUDT), Changsha, China — <wuyiwen14@nudt.edu.cn>

**License:** MIT License, Copyright (c) 2027 Yiwen Wu (see [`LICENSE`](LICENSE)).

- GitHub repository: <https://github.com/YiwenWu233/dockweaver>
- Website / pre-recorded demo browser:
  <https://yiwenwu233.github.io/dockweaver/>
- GitHub Release v0.1.0:
  <https://github.com/YiwenWu233/dockweaver/releases/tag/v0.1.0>
- Evaluation report: [`docs/EVALUATION.md`](docs/EVALUATION.md)
- Screencast: *coming soon* (a link will be added here and on the website when
  available).
