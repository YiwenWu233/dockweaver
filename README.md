# DockWeaver

DockWeaver generates, validates, and repairs Dockerfiles for existing software
repositories, with a self-contained HTML report for every run. This repository
is the public tool demonstration artifact. It contains the `dweaver`
research-prototype CLI (Python package `dockweaver`), a docs-seeded knowledge
graph, the test suite, and pre-recorded outputs for five
reproducible demo scenarios: three repositories with original Dockerfiles
archived before generation and two repositories with **no original Dockerfile**
at all.

**Repository:** <https://github.com/YiwenWu233/dockweaver>  
**Website:** <https://yiwenwu233.github.io/dockweaver/>

DockWeaver's core rules:

- every original `Dockerfile*` / `Containerfile*` is archived out of the
  working tree before any LLM call (leakage guard), and generated Dockerfiles
  are stored outside the repository context; when a repository has no original
  Dockerfile, the guard records a verified zero-archive no-op and generation
  proceeds;
- every generation/repair uses provenance-carrying knowledge from
  `data/kg/docs_kg.json`, and the knowledge graph is audited for overlap with
  the 24 + 24 pilot evaluation repositories and the 5 demo repositories;
- a generated Dockerfile is accepted only through tiered validation: L0
  Docker build, L1 runtime smoke, L2 functional probe (for example `npm test`),
  with L3 static equivalence reported as diagnostic only and marked unavailable
  when there is no original Dockerfile to compare against;
- every LLM request/response, token count, build/validation result, and timing
  is written to disk and rendered in `report.html`.

## Verification statuses

Every run is reported with one of four honest tiered labels; L3 static
equivalence is diagnostic only and never gates a status:

| Status | Definition |
|---|---|
| `functional_verified` | L0 build + L1 runtime + L2 functional probe all pass |
| `runtime_verified` | L0 build + L1 runtime pass; **no L2 probe was supplied** |
| `build_only` | L0 build passes, but L1 runtime or L2 functional verification fails |
| `failed` | L0 build fails; `error` means an unexpected exception |

Legacy saved raw `result.json` files from the three original-Dockerfile scenes
may still carry the old `verified` string; `dweaver report` derives the tiered
label from `validation` evidence instead of displaying `verified` blindly, and
every report prints the tier definitions. The two no-Dockerfile runs already
record their tiered `functional_verified` status and
`original_dockerfile_present=false`.

## Quickstart

Requirements: Python 3.11+, a POSIX shell, and (for new runs) Docker with
buildx, network access, and an API key for the configured LLM endpoint. The
saved outputs in `demos/` can be inspected and re-rendered offline.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
dweaver --version        # dweaver 0.1.0
```

For live generation, configure the LLM endpoint. `scripts/env.sh` puts a
repository-local `bin/` (if you create one) on `PATH`, sets
`DOCKWEAVER_LLM_API_KEY` from `.secrets/deepseek.key` if that file exists, and
otherwise keeps any key/endpoint you export yourself:

```bash
source scripts/env.sh
export DOCKWEAVER_LLM_API_KEY='<your key>'   # or create .secrets/deepseek.key
```

The default configuration is `DOCKWEAVER_LLM_BASE_URL=https://api.deepseek.com`,
`DOCKWEAVER_LLM_MODEL=deepseek-flash`, and reasoning effort `low`. `.secrets/` is
git-ignored and must never be committed. No API key is included in this
repository. Hadolint and Trivy are optional external tools: the code looks for
them on `PATH`; use `--no-hadolint` to skip Hadolint, and Trivy is opt-in via
`--trivy`.

## Inspect the saved demo outputs (offline)

Five pre-recorded scenarios are included under `demos/`: three with original
Dockerfiles archived before generation, and two genuinely no-Dockerfile runs
under `demos/no_dockerfile/`. Each contains its exact command, metadata,
per-attempt Dockerfiles/build logs/validation results, LLM logs, HTML report,
and (where originals existed) archived original Dockerfiles:

| Scene | Repository (language) | Commit | Status | Original Dockerfiles | Build (L0) | Runtime (L1) | Functional (L2) | Rounds / LLM calls | Tokens | Wall time | Saved report |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `success` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `functional_verified` | 1 archived | pass | pass (exit 0) | pass (`npm test`: 42 tests, 54 assertions, 0 failures) | 1 / 3 | 10,036 | 30.4 s | `demos/success/report.html` |
| `repair` | `busgo/pink` (Go) | `60c0c32b61b2` | `build_only` | 5 archived | pass (attempt 3) | fail (external etcd/MySQL absent) | not run (no probe) | 3 / 5 | 24,329 | 122.9 s | `demos/repair/report.html` |
| `leakage` | `nodeSolidServer/node-solid-server` (Node.js) | `e023755cf879` | `runtime_verified` | 7 archived | pass | pass (container stays alive 10 s) | not run (no probe) | 1 / 3 | 22,212 | 187.1 s | `demos/leakage/report.html` |
| `no-Dockerfile` | `pallets/itsdangerous` (Python) | `672971d66a2e` | `functional_verified` | 0 (none present) | pass (attempt 3) | pass (exit 0) | pass (`python -m pytest -q`: 297 passed, attempt 3) | 3 / 5 | 38,543 | 227.6 s | `demos/no_dockerfile/itsdangerous/report.html` |
| `no-Dockerfile` | `jshttp/mime-types` (Node.js) | `3a1187ee2138` | `functional_verified` | 0 (none present) | pass (attempt 2) | pass (exit 0) | pass (`npm test`: 47 passing, attempt 2) | 2 / 4 | 17,890 | 68.1 s | `demos/no_dockerfile/mime-types/report.html` |

Open any `report.html` directly in a browser; it is a single self-contained
file with inline CSS/JS and no external CDN. `demos/README.md` summarizes the
three original-Dockerfile scenarios and points to the two no-Dockerfile runs;
`demos/no_dockerfile/README.md` gives the no-Dockerfile narrative, proof, and
limitations; `demos/audit.txt` is the saved knowledge-graph audit output.

You can also re-render a report from a saved run directory without Docker or an
API key:

```bash
dweaver report demos/success --out /tmp/dockweaver_success_report.html
dweaver report demos/no_dockerfile/itsdangerous --out /tmp/dockweaver_itsdangerous_report.html
```

## Audit the knowledge graph

```bash
dweaver audit --kg data/kg/docs_kg.json
dweaver audit --kg data/kg/docs_kg.json --json > /tmp/audit.json
```

The audit validates the knowledge graph schema and prints node/edge counts,
provenance and evidence coverage, and overlap against the default manifests in
`data/manifests/`: the two 24-repository pilot manifests plus
`demo_repos.jsonl` (5 demo repositories: the three original-Dockerfile scenes
and the two no-Dockerfile runs; default manifests are read when present, or
pass `--manifest FILE` explicitly). It exits non-zero if the graph is invalid
(including missing, empty, or overlong evidence) or overlaps an evaluation
repository. The saved result is 58 nodes and 63 edges, 58/58 nodes and 63/63
edges with `source_type` + `retrieved_at` + grounded `evidence` quotes (<=200
chars; all `official_docs`, retrieved 2026-12-22, 29 unique node source URLs),
0 overlap with all 24 + 24 pilot and 5 demo repositories, `CLEAN` (sha256
`30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`). The saved
audit output is `demos/audit.txt`.

## Generate a Dockerfile, validate it, and write a report

```bash
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --commit 9b94680e252158709687c93abfdcfc81d1ebc1a9 \
  --out /tmp/dockweaver_success \
  --kg data/kg/docs_kg.json \
  --functional-probe "npm test" \
  --max-rounds 5
```

`dweaver generate` accepts a GitHub URL or a local checkout directory, pins the
commit (`--commit` optional), archives every original `Dockerfile*` /
`Containerfile*` out of the working tree before any LLM call (leakage guard),
detects the language, retrieves a provenance-carrying generation path from the
knowledge graph, builds with an isolated buildx builder (`--no-cache --pull`),
validates L0 build / L1 runtime / L2 functional probe, repairs on build failure
(and optionally on validation failure, including L2 probe failures) up to
`--max-rounds`, and writes a self-contained `report.html`.

The same command also handles repositories with **no original Dockerfile**:
the leakage guard records a verified zero-archive no-op
(`original_dockerfile_present=false`), no Dockerfile enters the prompt, L3
static comparison is reported as unavailable (`available=false`, `match=null`)
rather than as a spurious mismatch, and L0/L1/L2 still determine the tiered
status. See `demos/no_dockerfile/README.md` for the two real examples; both
needed validation repair to reach `functional_verified`.

Output layout for `--out <dir>`:

```
<dir>/
  command.txt                    exact dweaver command
  run_meta.json                  config, environment, KG audit, leakage guard, timing
  report.html                    self-contained HTML report
  runs/<owner>__<repo>/
    result.json                  structured result (attempts, validation, tokens)
    llm.jsonl                    every request/response with tokens and latency
    attempt_01/Dockerfile, build.log, validation.json, hadolint.json ...
  work/repos/<owner>__<repo>/    working copy (original Dockerfiles removed)
  work/reference/<owner>__<repo> archived originals + dockerfile_archive.json (empty if none existed)
```

Useful flags: `--no-kg` (pure-LLM ablation), `--no-repair-on-validation`
(repair only build failures), `--trivy` (vulnerability scan), `--no-hadolint`,
`--model`, `--runtime-mode {either,alive,exit0}`, `--build-timeout`,
`--smoke-duration`, `--force` (recreate an existing output directory).
`--out` must not already be non-empty unless `--force` is passed.

Note: `work/reference/` inside a run directory is the per-run archive of the
repository's original Dockerfiles, created by the leakage guard.

## Reproduce the demo scenarios

A fresh reproduction needs Docker (with buildx), network access, and an LLM API
key as configured above. `scripts/run_demo.sh` expects the repository-local
`.venv` from the quickstart (it installs the package into it if the `dweaver`
console script is missing) and refuses to overwrite a non-empty output directory
unless `FORCE=1` is set:

```bash
source scripts/env.sh
scripts/run_demo.sh /tmp/dockweaver_demo       # runs the three original-Dockerfile scenarios + audit
scripts/run_demo.sh /tmp/dockweaver_demo2      # another output root
# or equivalently:
dweaver demo --out /tmp/dockweaver_demo
FORCE=1 scripts/run_demo.sh demos            # overwrite the saved demos in place
```

`scripts/run_demo.sh` and `dweaver demo` cover the three original-Dockerfile
scenarios. The two no-Dockerfile runs are separate pinned commands; their
exact commands, proof, logs, and reports are in
`demos/no_dockerfile/README.md` (`--max-rounds 3`, with L2 probes
`python -m pytest -q` and `npm test`).

The pinned scenarios are:

1. `success` — `benjaminoakes/moment-strftime`, build + L2 `npm test`
   functional validation (42 tests, 54 assertions, 0 failures), status
   `functional_verified`;
2. `repair` — `busgo/pink`, missing `go.sum` build failure -> KG repair
   (`err:go-sum`: the current KG returns `sol:go-mod-tidy` first for missing or
   uncommitted `go.sum` and keeps `sol:go-mod-download` conditional on `go.sum`
   existing) -> build success on attempt 3; the saved run predates
   `sol:go-mod-tidy` and its raw evidence is unchanged (L1 fails honestly
   because external etcd/MySQL services are absent; no L2 probe), status
   `build_only`;
3. `leakage` — `nodeSolidServer/node-solid-server`, seven original Dockerfiles
   archived before generation + KG provenance/overlap audit (L0+L1 pass, no L2
   probe), status `runtime_verified`;
4. `itsdangerous` (no original Dockerfile) — `pallets/itsdangerous` (Python) @
   `672971d66a2ef9f85151e53283113f33d642dabd`; 0 original Dockerfiles, L3
   unavailable, L2 `python -m pytest -q` 297 passed in 0.85 s on attempt 3,
   status `functional_verified` (3 rounds / 5 LLM calls / 38,543 tokens /
   227.6 s);
5. `mime-types` (no original Dockerfile) — `jshttp/mime-types` (Node.js) @
   `3a1187ee21388efe46b916d4991589d595bcb26c`; 0 original Dockerfiles, L3
   unavailable, L2 `npm test` 47 passing (13 ms) on attempt 2, status
   `functional_verified` (2 rounds / 4 LLM calls / 17,890 tokens / 68.1 s).

The saved outputs in `demos/` were produced with model `deepseek-flash` on one
machine; they were not regenerated for this quickstart check, and the three
older raw `runs/*/result.json` files keep the historical status field while the
reports show the tiered labels above. The two no-Dockerfile runs already use
the tiered labels and `original_dockerfile_present=false`.

## Repository layout

```
src/dockweaver/    dweaver package (CLI, generation, build, validation, report)
scripts/           demo runner, environment helper, KG/pilot utilities
tests/             47 pytest tests
data/kg/           docs_kg.json (58 nodes / 63 edges, provenance + evidence)
data/manifests/    24 + 24 pilot + 5 demo manifests used by the overlap audit
demos/             pre-recorded outputs and reports for 3 scenarios + no_dockerfile/ (2 no-Dockerfile runs)
```

The pilot helper scripts under `scripts/` document the experimental workflow;
the raw pilot CSV is not redistributed here. `data/manifests/` contains the
manifest files needed by `dweaver audit` and the tests.

## Tests

```bash
.venv/bin/python -m pytest -q
```

Expected: 47 passed. No Docker or API key is needed for the test suite.

## Availability, maturity, and limitations

DockWeaver is a research prototype from an ongoing project. It has no external
users or deployment yet, and it was validated on a single machine with a single
LLM snapshot (`deepseek-flash`, one saved run per scenario, five runs total),
so repeated-run variance is not characterized. Results are reported honestly:

- `moment-strftime` is `functional_verified`: L0, L1, and the L2 `npm test`
  probe all pass (42 tests, 54 assertions, 0 failures).
- `busgo/pink` is `build_only` (L0 only): attempt 3 builds, but L1 runtime
  fails because the service requires external etcd and MySQL; no L2 probe was
  supplied.
- `node-solid-server` is `runtime_verified` (not `functional_verified`): L0 and
  L1 pass ("container stays alive" for the 10 s smoke window), but there is no
  L2 functional probe; its startup logs show expected local OIDC connection
  warnings.
- `pallets/itsdangerous` and `jshttp/mime-types` have no original Dockerfile at
  the pinned commits (verified via the GitHub API tree and a shallow-clone scan).
  Both are `functional_verified` only after validation repair: their first
  attempts pass L0/L1 but fail L2 (`No module named pytest`; `mocha: not
  found`). L3 static comparison is unavailable for these runs, and the leakage
  guard is a verified no-op (0 archived).
- L3 static equivalence is reported as diagnostic only, is never used as the
  acceptance criterion, and is unavailable when no original Dockerfile exists.
- The knowledge graph has 58 nodes / 63 edges extracted from official
  documentation, with grounded evidence quotes on every node and edge, and has
  0 overlap with the 24 + 24 pilot repositories and the 5 demo repositories; it
  has not been mined from arbitrary repositories beyond that. The demo covers
  only five pinned repositories and three languages; no multi-model or
  repeated-run variance study is included.

## License

MIT. See [`LICENSE`](LICENSE). Copyright (c) 2027 Yiwen Wu.
