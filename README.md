# DockWeaver: Knowledge-Grounded Dockerfile Generation, Validation, and Repair

DockWeaver is a validation-driven Dockerfile workbench for real software
repositories: by default it **reads an existing Dockerfile, validates it, and
repairs or optimizes it only when needed** (a Dockerfile that already passes
costs zero LLM calls); repositories with no Dockerfile are **generated from
scratch** using a provenance-carrying documentation knowledge graph.
`--ignore-existing` switches to the evaluation/from-scratch mode that archives
originals behind a leakage guard, `dweaver check` is a keyless validation-only
CI gate, and a local Web UI (`dweaver web`) provides an offline demo browser
plus a zero-config run form. Every run writes a self-contained HTML report.

This repository is the public research-prototype artifact: the `dweaver` CLI
(Python package `dockweaver`), the docs-seeded knowledge graph, the test suite,
pre-recorded demo evidence for six scenarios, and a static project website with
an interactive pre-recorded demo browser.

**Repository:** <https://github.com/YiwenWu233/dockweaver>  
**Website:** <https://yiwenwu233.github.io/dockweaver/>

## What DockWeaver does

- **Default user mode (`use_existing`)** — if the repository contains a
  Dockerfile, it is recorded before any LLM call (paths, sha256, content, file
  mode), kept in place, and used as attempt 1. It is built (L0) and validated
  (L1 runtime, L2 functional probe). If it already passes, the run finishes
  with **0 LLM calls and 0 tokens**; otherwise bounded LLM repairs are guided
  by the knowledge graph.
- **Generation when absent (`from_scratch`)** — repositories without a
  Dockerfile are generated from scratch. The leakage guard records a verified
  zero-archive no-op, `original_dockerfile_present=false`, and L3 static
  comparison is marked unavailable.
- **Evaluation/from-scratch mode (`--ignore-existing`)** — all original
  `Dockerfile*` / `Containerfile*` files are archived out of the working tree
  before any LLM call, the worktree is verified clean, and a Dockerfile is
  generated from scratch with the leakage metadata/audit kept in the report.
- **Auto functional-probe detection** — after checkout, if
  `--functional-probe` is not supplied, the L2 command is auto-detected
  deterministically from the repository (Node `package.json` `scripts.test`,
  Python pytest configuration + tests, Go `go.mod` + `*_test.go`,
  Maven/Gradle + `src/test`, Makefile exact `test` target as a last resort) and
  recorded with its rule and evidence. No recognized tests → probe `null` and
  L2 `n/a`.
- **Knowledge-grounded** — generation and repair use provenance-carrying
  knowledge from `data/kg/docs_kg.json`; `dweaver audit` validates the schema
  and provenance and checks zero overlap with the 24 + 24 pilot evaluation
  repositories and the 5 demo repositories.
- **Tiered validation** — L0 Docker build, L1 runtime smoke, L2 functional
  probe; L3 static equivalence is **diagnostic only** and never gates a status.
- **Optional `--optimize`** — when an existing Dockerfile already validates,
  optionally ask the LLM for one improved candidate, validate it with the same
  L0/L1/L2 probe/mode, and compare quality metrics with a transparent decision
  rule.
- **Keyless validation CI gate (`dweaver check`)** — validate an existing
  Dockerfile with no LLM and no repair, with exit codes for CI/pre-commit use.
- **Auditable outputs** — every LLM request/response, token count, build and
  validation result, timing, and archived original is written to disk and
  rendered in `report.html` (inline CSS/JS, no external CDN).
- **Local Web UI + offline demo browser** — `dweaver web` serves a zero-config
  run form and browses the six saved demo reports without Docker/network/keys.

## Verification statuses

Every run is labelled with one of four honest tiered statuses; L3 static
equivalence is diagnostic only and never gates a status:

| Status | Definition |
|---|---|
| `functional_verified` | L0 build + L1 runtime smoke + L2 functional probe all pass |
| `runtime_verified` | L0 build + L1 runtime pass; **no L2 probe was supplied** |
| `build_only` | L0 build passes, but L1 runtime or L2 functional verification fails |
| `failed` | L0 build fails; `error` means the run aborted with an unexpected exception |

Legacy saved raw `result.json` files from the archived-original evaluation
scenes may still carry the old `verified` string; `dweaver report` derives the
tiered label from `validation` evidence instead of displaying `verified`
blindly, and every report prints the tier definitions.

## Requirements

- **Python 3.11+** with the project dependencies (`pip install .` or
  `pip install -e .`).
- **Docker daemon + buildx** for `dweaver generate` and `dweaver check` (builds
  use an isolated builder with `--no-cache --pull`, so network access is needed
  to pull base images and clone GitHub URLs).
- **Network access** to clone GitHub URLs and pull base images/dependencies.
- **LLM API key** (`DOCKWEAVER_LLM_API_KEY` or `OPENAI_API_KEY`, plus optional
  `DOCKWEAVER_LLM_BASE_URL`/`DOCKWEAVER_LLM_MODEL`) **only** for from-scratch
  generation, repair, and `--optimize`. Validating an existing Dockerfile (and
  all of `dweaver check`) works **without a key**.
- **Git** for checking out remote repositories; local directories also work.
  Hadolint and Trivy are optional external tools looked up on `PATH`
  (`--no-hadolint` disables Hadolint; Trivy is opt-in via `--trivy`).
- The **offline demo browser** (saved demos in `dweaver web` and on the
  website) needs none of the above: no Docker, no network, no API key.

## Install and quickstart

From this repository:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
dweaver --version        # dweaver 0.1.0
```

From a release wheel (see the GitHub release page for `v0.1.0`):

```bash
pip install dockweaver-0.1.0-py3-none-any.whl
```

For live generation, configure the LLM endpoint. `scripts/env.sh` puts a
repository-local `bin/` (if present) on `PATH`, sets `DOCKWEAVER_LLM_API_KEY`
from `.secrets/deepseek.key` if that file exists, and otherwise keeps any
key/endpoint you export yourself:

```bash
source scripts/env.sh
export DOCKWEAVER_LLM_API_KEY='<your key>'   # or create .secrets/deepseek.key
```

The default configuration is
`DOCKWEAVER_LLM_BASE_URL=https://api.deepseek.com`,
`DOCKWEAVER_LLM_MODEL=deepseek-flash`, and reasoning effort `low`. `.secrets/`
is git-ignored; no API key is included in this repository. The saved demo runs
used model `deepseek-flash` on one machine; see [Limitations](#authorship-availability-and-limitations).

## Web UI (`dweaver web`)

The easiest way to try the tool locally is the Web UI (Python standard library
only, no extra installs, self-contained page with no external CDN):

```bash
source .venv/bin/activate
source scripts/env.sh     # optional; only needed for LLM-backed runs
dweaver web               # opens http://127.0.0.1:8000
```

`scripts/run_web.sh` is a thin wrapper that does the same from the repository
root (`scripts/run_web.sh --port 8080`). The page has two parts:

- **Offline demo browser** — works immediately, with no Docker, no network, and
  no API key. It discovers the six saved demo scenarios under `demos/`
  (`user_existing`, `success`, `repair`, `leakage`, and the nested
  `no_dockerfile/itsdangerous`, `no_dockerfile/mime-types`), shows their honest
  tiered status and mode, and opens each self-contained `report.html` in a
  preview or a new tab.
- **Run a new repository (zero-config)** — the main form asks only for a GitHub
  URL or local directory and a **Run** button. No commit, mode, probe, round, or
  model choice is required: DockWeaver automatically uses the latest commit of
  the repository, inspects the checked-out tree to decide the mode (if a
  Dockerfile exists it validates/repairs it as `use_existing`; otherwise it
  generates from scratch as `from_scratch`), auto-detects the L2 functional
  test command when there is clear evidence, and validates L0/L1/L2 before
  generating the report.

  A collapsed **高级选项（一般不用填）** panel holds optional overrides:
  commit/branch/tag (`--commit`), force from-scratch (`--ignore-existing`,
  which hides/archives existing Dockerfiles for evaluation/reproduction),
  optimize (`--optimize`, "生成优化版本并与原 Dockerfile 对比": validate the
  original first, then have the LLM propose and validate an improved candidate
  and compare quality metrics; requires an LLM key, otherwise recorded as
  skipped), functional probe override (empty = auto-detect), max rounds
  (placeholder 5), and model override (empty = default). The simple form sends
  only `{source: ...}`; advanced fields are included only when the user fills
  them in and stay hidden by default.

  During and after a run the status/summary surfaces the automatically detected
  mode (`use_existing`/`from_scratch`) plus the L2 probe command, its source
  (`auto`/`user`/`disabled`), rule, and evidence (e.g.
  `package.json:scripts.test`). Progress is shown live (log tail polled every
  second), followed by a status badge, attempt timeline with L0/L1/L2 badges,
  Dockerfile text with copy/download, and links/iframe to the generated report.

Running a new repo needs Docker + network. **Validating an existing Dockerfile
works without an LLM key**: a default source-only run is not rejected when the
key is missing — if the checked-out repository has a Dockerfile that passes
validation it completes keylessly; if repair, generation, or optimization is
needed the job reports clearly that an LLM key is required (and `--optimize`
without a key validates the original and records `optimization skipped: no LLM
API key configured`). Run `source scripts/env.sh` before starting `dweaver web`
to enable generation/repair/optimization; explicit from-scratch
(`--ignore-existing`) submissions are rejected with a friendly key message when
no key is configured. Each job runs `python -m dockweaver.cli generate ...` as
an argv list (no shell) in the background with at most 2 concurrent jobs and
writes the normal `dweaver generate` layout to `web_runs/<job_id>/`
(`command.txt`, `run_meta.json`, `report.html`, `runs/<repo>/...`) plus
`job.json` and `job.log`. `dweaver report web_runs/<job_id>` works as usual.

Options: `dweaver web --port 8080`, `--host 127.0.0.1` (default; the server
prints a warning if you bind `0.0.0.0`), `--out-root <dir>` (default
`web_runs` under the current directory), `--kg <path>`, and `--no-browser`.
From a remote server, keep the default localhost bind and forward the port over
SSH:

```bash
ssh -L 8000:127.0.0.1:8000 <user>@<host>
# then open http://127.0.0.1:8000 in your local browser
```

The Web UI is a localhost development interface with **no authentication**; do
not expose it on untrusted networks.

HTTP endpoints: `GET /`, `GET /api/health`, `GET /api/demos`,
`GET /demos/<id>/report.html`, `GET /api/demos/<id>/dockerfile?attempt=N`,
`POST /api/runs`, `GET /api/runs`, `GET /api/runs/<id>`,
`GET /api/runs/<id>/log`, `GET /api/runs/<id>/dockerfile?attempt=N`, and
`GET /runs/<id>/report.html`. Only files inside `web_runs/` and the demo roots
are served (path traversal is rejected); `reference/`, `runs/`, and `.secrets/`
are never exposed. The CLI below remains the equivalent scriptable interface.

## CLI quickstart

### Validate/repair an existing Dockerfile (default mode)

```bash
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --out /tmp/dockweaver_run
```

With no flags, the existing Dockerfile is attempt 1 (built and validated); the
run finishes with 0 LLM calls if it passes, otherwise bounded KG-guided
repairs follow up to `--max-rounds`. `dweaver generate` accepts a GitHub URL or
a local checkout directory, pins the commit (`--commit` optional), detects the
language, retrieves provenance-carrying knowledge from the KG, builds with an
isolated buildx builder (`--no-cache --pull`), validates L0/L1/L2 (L3 static is
diagnostic only), and writes a self-contained `report.html`. `dweaver generate`
exits 0 for a completed run even if validation fails; use `dweaver check` when
you need a pass/fail gate.

```bash
# default user mode with explicit probe and round budget
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --commit 9b94680e252158709687c93abfdcfc81d1ebc1a9 \
  --out demos/user_existing \
  --functional-probe "npm test" \
  --max-rounds 5

# evaluation/from-scratch mode: archive originals, generate from scratch
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --commit 9b94680e252158709687c93abfdcfc81d1ebc1a9 \
  --out /tmp/dockweaver_success \
  --kg data/kg/docs_kg.json \
  --functional-probe "npm test" \
  --max-rounds 5 \
  --ignore-existing
```

Output layout for `--out <dir>`:

```
<dir>/
  command.txt                    exact dweaver command
  run_meta.json                  config, mode, existing-Dockerfile metadata, KG audit, timing
  report.html                    self-contained HTML report
  runs/<owner>__<repo>/
    result.json                  structured result (mode, attempts, validation, tokens)
    llm.jsonl                    every request/response with tokens and latency
    attempt_01/Dockerfile, build.log, validation.json, hadolint.json ...
  work/repos/<owner>__<repo>/    working copy (originals kept in default user mode)
  work/reference/<owner>__<repo> archived originals + dockerfile_archive.json (--ignore-existing)
```

Useful flags: `--optimize` (optional improved candidate + comparison, see
below), `--ignore-existing` (force from-scratch/evaluation mode with the
leakage guard), `--no-kg` (pure-LLM ablation), `--no-repair-on-validation`
(repair only build failures; build failures still repair), `--functional-probe`
/ `--no-functional-probe` (override/disable auto-detection), `--trivy`
(vulnerability scan), `--no-hadolint`, `--model`,
`--runtime-mode {either,alive,exit0}`, `--build-timeout`, `--smoke-duration`,
`--force` (recreate an existing output directory).

### Key-free validation of an existing Dockerfile

The LLM client/config is lazy and optional. In default user mode, if the
existing Dockerfile passes validation (`functional_verified` or
`runtime_verified`), the run finishes with **zero LLM calls** and writes the
normal layout (`result.json`, `report.html`, `command.txt`, `run_meta.json`)
even when no key is configured. If validation fails and repair is needed,
generation from scratch is needed, or `--optimize` is requested, an LLM key is
required: without one the CLI/runner does not crash — it records
`llm_required`, `llm_skipped`, and a clear error such as
`LLM key required to repair/generate: no LLM API key configured` in
`result.json`/`run_meta.json`/the report, keeps the attempt-1 evidence/report,
and prints the message. For `--optimize` without a key the original is still
validated and the report records `optimization skipped: no LLM API key
configured`; the exit code is 0 when validation itself succeeded.

### Optional `--optimize` comparison (default off)

`--optimize` only applies when the repository has an existing Dockerfile and
that original passes validation on attempt 1. If the original fails, the normal
repair loop runs and no separate optimize step is attempted (`--optimize` does
not hurt). If the original passes (`functional_verified` or
`runtime_verified`), the LLM is asked — with KG generation knowledge, the
original Dockerfile, selected repository files, validation context, and the
original quality metrics — for one improved candidate. The candidate is
validated as a new attempt (`source=optimize`) through the same L0/L1/L2
probe/mode as the original; both attempts stay in the report. At most one
optimize candidate is produced per run.

Transparent quality metrics are computed for original and candidate and
recorded with their method:

| Metric | Meaning |
|---|---|
| `base_image_pinned` / `uses_latest_base` | every external `FROM` image (stage aliases excluded) has a digest or explicit non-`latest` tag; `scratch` counts as pinned |
| `non_root_user` | the final `USER` instruction is present and its user (before `:`) is not `root`/`0` |
| `stages` / `multi_stage` | number of `FROM` instructions / `stages > 1` |
| `hadolint_issues` | Hadolint `total` when Hadolint ran (otherwise `null`) |
| `image_size_mb` (and `layers`) | `docker image inspect` size from the attempt when the build succeeded |

**Decision rule:** the improved candidate is recommended only if **(a)** its
validation tier is at least as strong as the original's (`functional_verified >
runtime_verified > build_only > failed/error`; a `functional_verified` original
is never replaced by `runtime_verified`) **and (b)** at least one compared
quality metric improves while no compared metric regresses (lower Hadolint
count/image size, pinned base, no `latest`, non-root user, multi-stage). Missing
Hadolint/image-size values are skipped rather than treated as regressions, and
`stages` is informational. Otherwise the original is kept. If the candidate
build/validation fails it stays in the attempts timeline as a failed candidate,
the original is kept, and the overall status does not regress. The overall
`status` reflects the selected (recommended) Dockerfile. `result.json` /
`run_meta.json` carry an `optimization` object (original/candidate metrics,
decision with reasons/improvements/regressions, attempt indices, selected
candidate); the HTML report adds a compact **Optimization comparison** section
(original vs improved table: validation tier, Hadolint count, image size,
pinned base, non-root, stages, recommendation + reason). Old runs without the
field render unchanged. `--optimize` on a from-scratch/`--ignore-existing` run
is harmless and recorded as not applicable (no existing Dockerfile).

### CI/pre-commit gate: `dweaver check`

`dweaver check <source>` is a minimal, keyless validation-only gate for
repositories that already contain a Dockerfile/Containerfile. It checks out the
GitHub URL or local path, uses the existing Dockerfile in place, auto-detects
the L2 functional probe (same rules as `generate`, or pass
`--functional-probe`/`--no-functional-probe`), validates L0/L1/L2 with no LLM
and no repair, writes the same run layout (`runs/<repo>/result.json`,
`report.html`, `command.txt`, `run_meta.json` plus attempt evidence), and prints
a concise summary. If no Dockerfile exists it fails with exit code 2 and a clear
message (use `dweaver generate` to create one).

```bash
dweaver check .                          # local repo (writes ./check_runs/)
dweaver check https://github.com/owner/repo --out /tmp/check --json
dweaver check . --require-functional || exit 1   # fail if L2 is not verified
```

Flags: `--out <dir>` (default `check_runs`; a non-empty directory gets a
timestamped sibling unless `--force`), `--commit <sha>`,
`--functional-probe <cmd>`, `--no-functional-probe`, `--require-functional`,
`--kg <path>` (optional provenance metadata only; no LLM is used),
`--language`, `--runtime-mode {either,alive,exit0}`, `--no-hadolint`,
`--build-timeout`, `--smoke-duration`, `--run-id`, `--force`, and `--json`
(machine-readable summary on stdout; progress goes to stderr).

Exit codes:

| Code | Meaning |
|---|---|
| `0` | validation passed: `functional_verified`, or `runtime_verified` when no functional probe was available and `--require-functional` is not set |
| `1` | validation failed: `build_only` or `failed` (L0 build failed) |
| `2` | usage/invalid repo/no Dockerfile/missing prerequisite — including Docker unavailable, or `--require-functional` with no functional probe available or with a failed L2 functional check |

`dweaver check <repo> || exit 1` is the intended CI/pre-commit pattern.

### Audit the knowledge graph

```bash
dweaver audit --kg data/kg/docs_kg.json
dweaver audit --kg data/kg/docs_kg.json --json > /tmp/audit.json
```

Prints schema validation, node/edge counts, provenance and evidence coverage,
and overlap with the default manifests: the two 24-repository pilot manifests
plus `data/manifests/demo_repos.jsonl` (5 demo repositories: the three
original-Dockerfile evaluation scenarios plus the two no-Dockerfile runs), all
of which must be 0. Exits non-zero if the KG is invalid (including missing,
empty, or overlong evidence) or overlaps an evaluation repository. The saved
result is **58 nodes / 63 edges**, 58/58 nodes and 63/63 edges carrying
`source_type`, `retrieved_at`, and a grounded `evidence` quote (<=200 chars;
all `official_docs`, retrieved 2026-12-22, 29 unique node source URLs), **0
overlap** with all 24 + 24 pilot and 5 demo repositories, **CLEAN** (sha256
`30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`). The saved
audit output is `demos/audit.txt`.

### Re-render a report

```bash
dweaver report demos/success/runs/benjaminoakes__moment-strftime --out /tmp/report.html
dweaver report demos/success          # reads runs/*/result.json, writes demos/success/report.html
```

## Demo evidence (six pre-recorded scenarios)

Six pre-recorded runs across five pinned repositories and three languages
(Node.js, Go, Python) are included under `demos/`: the default user-mode scene,
three evaluation/from-scratch scenes with archived originals, and two genuinely
no-Dockerfile runs under `demos/no_dockerfile/`. Each contains its exact
command, metadata, per-attempt Dockerfiles/build logs/validation results, LLM
logs, and HTML report, plus archived originals where the run used the leakage
guard.

| Scene | Repository (language) | Commit | Mode | Status | Build (L0) | Runtime (L1) | Functional (L2) | Attempts / LLM calls | Tokens | Wall time | Saved report |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `user_existing` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `use_existing` (default) | `functional_verified` | pass | pass (exit 0, attempt 3) | pass (`npm test`: 42 tests, 54 assertions, 0 failures, attempt 3) | 3 / 2 | 2,681 | 123.4 s | `demos/user_existing/report.html` |
| `success` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `--ignore-existing` | `functional_verified` | pass | pass (exit 0) | pass (`npm test`: 42 tests, 54 assertions, 0 failures) | 1 / 3 | 10,036 | 30.4 s | `demos/success/report.html` |
| `repair` | `busgo/pink` (Go) | `60c0c32b61b2` | `--ignore-existing` | `build_only` | pass (attempt 3) | fail (external etcd/MySQL absent) | not run (no probe) | 3 / 5 | 24,329 | 122.9 s | `demos/repair/report.html` |
| `leakage` | `nodeSolidServer/node-solid-server` (Node.js) | `e023755cf879` | `--ignore-existing` | `runtime_verified` | pass | pass (container stays alive 10 s) | not run (no probe) | 1 / 3 | 22,212 | 187.1 s | `demos/leakage/report.html` |
| `itsdangerous` | `pallets/itsdangerous` (Python) | `672971d66a2e` | no Dockerfile | `functional_verified` | pass (attempt 3) | pass (exit 0) | pass (`python -m pytest -q`: 297 passed, attempt 3) | 3 / 5 | 38,543 | 227.6 s | `demos/no_dockerfile/itsdangerous/report.html` |
| `mime-types` | `jshttp/mime-types` (Node.js) | `3a1187ee2138` | no Dockerfile | `functional_verified` | pass (attempt 2) | pass (exit 0) | pass (`npm test`: 47 passing, attempt 2) | 2 / 4 | 17,890 | 68.1 s | `demos/no_dockerfile/mime-types/report.html` |

The user-mode scene starts from the repository's **original Dockerfile**
(`FROM node:latest`, `CMD false`, old `/usr/local/npm` layout): attempt 1
builds but fails L1 (exit 1); attempts 2 and 3 repair it via the LLM until
L0+L1+L2 pass with `npm test` (42 tests, 54 assertions, 0 failures). The
original stayed in place and was not archived.

In the `repair` evaluation scene the knowledge graph matched the build error
`err:go-sum` and retrieved a `go.sum` repair (`sol:go-mod-download` in the
saved run; the current KG returns `sol:go-mod-tidy` first for a missing or
uncommitted `go.sum` and keeps `sol:go-mod-download` conditional on `go.sum`
existing). Build passes on attempt 3, but runtime validation fails honestly
because external etcd/MySQL services are absent, so the status is `build_only`.

The `leakage` evaluation scene archived seven original Dockerfiles before
generation (`work/reference/.../dockerfile_archive.json`), passed L0+L1, and
has no L2 probe, so its status is `runtime_verified` (not
`functional_verified`).

The two `demos/no_dockerfile/` runs start from repositories with **zero**
original Dockerfile-like paths at the pinned commits (verified via the GitHub
API tree and shallow-clone scans). Both are `functional_verified` only after
validation repair; L3 static comparison is unavailable and the leakage guard
is a verified no-op (0 archived).

The saved runs were produced with model `deepseek-flash` on one machine.
`user_existing` and the two no-Dockerfile scenes used the current 58-node /
63-edge KG; the `success`, `repair`, and `leakage` runs retain the earlier
57 / 62 KG snapshot in their raw evidence. The current audited KG is 58 nodes /
63 edges, and reports derive the honest tiered status from validation
evidence. Open any `report.html`
directly in a browser; it is a single self-contained file with inline CSS/JS
and no external CDN. See `demos/README.md` for the narrative and
`demos/no_dockerfile/README.md` for the no-Dockerfile proof and limitations.

### Reproduce the demo scenarios

A fresh reproduction needs Docker (with buildx), network access, and an LLM API
key as configured above. `scripts/run_demo.sh` expects the repository-local
`.venv` from the quickstart (it installs the package into it if the `dweaver`
console script is missing) and refuses to overwrite a non-empty output directory
unless `FORCE=1` is set:

```bash
source scripts/env.sh
scripts/run_demo.sh /tmp/dockweaver_demo       # user-mode + evaluation scenes + audit
scripts/run_demo.sh /tmp/dockweaver_demo2      # another output root
# or equivalently:
dweaver demo --out /tmp/dockweaver_demo
FORCE=1 scripts/run_demo.sh demos              # overwrite the saved demos in place
```

`scripts/run_demo.sh` and `dweaver demo` cover the user-mode scenario and the
three archived-original evaluation scenarios (all three pass
`--ignore-existing`) and the KG audit. The two no-Dockerfile runs are separate
pinned commands; their exact commands, proof, logs, and reports are in
`demos/no_dockerfile/README.md` (`--max-rounds 3`, with L2 probes
`python -m pytest -q` and `npm test`). The staged `demos/success`,
`demos/repair`, and `demos/leakage` evidence was captured before
`--ignore-existing` existed; the reports are rendered from the saved runs.

## Repository layout

```
src/dockweaver/       dweaver package (CLI, generation, build, validation, oracles, quality, report, local Web UI)
scripts/              demo runner, web launcher, environment helper, KG/pilot utilities
tests/                128 pytest tests (no Docker, network, or API key needed)
data/kg/              docs_kg.json (58 nodes / 63 edges, provenance + evidence)
data/manifests/       24 + 24 pilot + 5 demo manifests used by the overlap audit
demos/                saved user-mode, evaluation, and no-Dockerfile demo outputs + reports
docs/                 static GitHub Pages site with interactive pre-recorded demo browser
```

The pilot helper scripts under `scripts/` document the experimental workflow;
the raw pilot CSV is not redistributed here. `data/manifests/` contains the
manifest files needed by `dweaver audit` and the tests.

## Tests

```bash
.venv/bin/python -m pytest -q
```

Expected: **128 passed** (including `tests/test_web.py` for the zero-config Web
UI command builder, advanced overrides, job manager, demo discovery, path
safety, and HTTP endpoints; `tests/test_probes.py` for functional-probe
detection rules and CLI auto/override/disable wiring; `tests/test_optimize.py`
for quality-metric parsing, the optimization decision rule, mocked optimize
recommended/kept/skipped paths, and report rendering; `tests/test_check.py` for
the `dweaver check` parser, layout, `--json`, keyless behavior, and exit codes;
and `tests/test_user_mode.py` for the default user mode). No Docker, network,
or API key is needed for the test suite.

## Authorship, availability, and limitations

- **Author:** Yiwen Wu, College of Systems Engineering, National University of
  Defense Technology (NUDT) — `wuyiwen14@nudt.edu.cn`.
- **License:** MIT (see `LICENSE`).
- **Repository:** <https://github.com/YiwenWu233/dockweaver>
- **Website:** <https://yiwenwu233.github.io/dockweaver/> (interactive
  pre-recorded demo browser for all six scenarios).
- **Screencast:** coming soon (a link will be added to the website/repository
  when available).

DockWeaver is a **research prototype**, not a production-hardened product:

- it is validated on **six pinned demo repositories** across three languages
  (Node.js, Go, Python) and on the two 24-repository pilot manifests for
  knowledge-graph overlap auditing;
- the saved runs use **one LLM snapshot** (`deepseek-flash` on one machine) and
  there are **no external users, agent baseline, or user study** reported here;
- the knowledge graph is a small **docs-seeded** graph (58 nodes / 63 edges
  with provenance and evidence quotes), not a comprehensive Docker knowledge
  base;
- **L2 functional probes** rely on deterministic auto-detection heuristics when
  not supplied explicitly; a repository with no recognized tests has no L2
  probe and can only reach `runtime_verified`;
- the optional **`--optimize`** feature is covered by unit tests with mocked
  LLM paths but is **not live-demoed** in the six saved scenarios;
- the local Web UI has **no authentication** and binds to `127.0.0.1` by
  default; it is intended for local use (use an SSH tunnel for remote hosts)
  and should not be exposed on untrusted networks;
- live generation/repair/optimization needs an **LLM API key, Docker with
  buildx, and network access**; validating an existing Dockerfile and the
  offline demo browser need none of these.
