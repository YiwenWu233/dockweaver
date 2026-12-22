# DockWeaver Tool Demo — Scenario Run Report

> **Phase 5 update (rename + tiered statuses).** The tool was renamed to
> DockWeaver (`dweaver`, package `dockweaver`). The saved raw
> `runs/*/result.json` files were left unchanged and may retain the legacy
> `verified` status; the reports and this document use the honest tiered
> statuses: `success` -> `functional_verified`, `repair` -> `build_only`,
> `leakage` -> `runtime_verified` (L0+L1 pass, no L2 probe). The test suite is
> has 47 tests, all passing (39 at Phase 5, 44 at Phase 6a, 47 after Phase 6b).

> **Phase 6a update (KG small improvements).** The docs-only KG now has
> 58 nodes / 63 edges (sha256
> `30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`) with
> grounded `evidence` quotes on every node and edge and a new `sol:go-mod-tidy`
> solution for missing/uncommitted `go.sum`; broken Docker language-guide URLs
> were replaced and all 29 unique source URLs were verified reachable on
> 2026-12-22. `dweaver audit` now checks the two 24-repo pilot manifests plus
> the 3 demo repositories (`data/manifests/demo_repos.jsonl`; now 5 after Phase 7). The saved demo
> runs and raw metadata below retain the earlier Phase 5 KG snapshot (sha256
> `5ba85...`) and were not re-run; `demos/audit.txt` shows the current audit.
> The test suite is now 47 tests, all passing; `data/manifests/demo_repos.jsonl` now lists 5 demo repositories including the two no-Dockerfile runs under `demos/no_dockerfile/`.

> **Phase 7 update (no-Dockerfile integration).** The public demo set now has
> five pinned runs: the three scenes below plus two genuinely no-Dockerfile
> runs (`pallets/itsdangerous`, `jshttp/mime-types`) saved under
> `demos/no_dockerfile/`, both `functional_verified`. The test suite is now
> 47 tests, all passing; `data/manifests/demo_repos.jsonl` lists all 5 demo
> repositories (24 + 24 pilot + 5 demo, 0 overlap, CLEAN) and `demos/audit.txt`
> shows the current 5-repo audit. The historical phase notes and saved raw
> evidence below were left unchanged.

Date: 2026-12-22. All paths in this report are relative to the repository root.
This report documents the saved demo outputs under `demos/` and the verification
performed on the prototype. No credentials or private files are included.

## Files added / changed

Added:
- `src/dockweaver/cli.py` — `dweaver generate|report|audit|demo` CLI.
- `src/dockweaver/report.py` — self-contained single-file HTML report generator.
- `scripts/run_demo.sh` — one-command reproduction of the three demo scenarios
  plus `dweaver audit` (refuses to overwrite an existing output directory unless
  `FORCE=1`).
- `tests/test_cli.py`, `tests/test_report.py` — 12 new tests.
- `demos/` — saved final-tool demo outputs (`success/`, `repair/`, `leakage/`),
  `demos/audit.txt`, `demos/README.md`, and this report.
  Each scene contains `command.txt`, `run_meta.json`, `report.html`,
  `runs/<owner>__<repo>/result.json`, `runs/.../llm.jsonl`,
  `runs/.../attempt_XX/{Dockerfile,build.log,validation.json,hadolint.json}`,
  `work/repos/<owner>__<repo>/` (cleaned working copy), and
  `work/reference/<owner>__<repo>/` (archived originals +
  `dockerfile_archive.json`).

Changed:
- `pyproject.toml` — added `[project.scripts] dweaver = "dockweaver.cli:main"` and
  updated description; console script installed in `.venv` via
  `.venv/bin/python -m pip install -e . --no-deps`.
- `src/dockweaver/runner.py` — small additions only: per-run `elapsed_s`;
  `original_dockerfile_present` and optional `require_original` flag (CLI sets
  false, manifest runs unchanged); record `repair_knowledge` on failed
  attempts; stop retrying validations after a failed validation repair;
  optional `skip_clone` for local non-git checkouts.
- `scripts/env.sh` — if `DOCKER_CONFIG` is unset, set it to `work/.docker` and
  symlink `~/.docker/cli-plugins` there, so the isolated buildx builder works
  under the workspace file sandbox without touching `~/.docker`.
- `README.md` — added Tool demo quickstart (setup, install, audit, generate,
  report, demo reproduction, output layout, flags) and updated the intro to
  describe the tool demonstration.

## Tests and verification

- `.venv/bin/python -m pytest -q`: **32 passed** at Phase 1 (39 after Phase 5 status/rename tests; 44 after Phase 6a KG tests).
  `bash -n scripts/run_demo.sh` passes.
- Fresh-shell check with `env -i` (clean environment):
  `source .venv/bin/activate && source scripts/env.sh && dweaver --version`
  → `dweaver 0.1.0`;
  `dweaver audit --kg data/kg/docs_kg.json` exit 0; `dweaver report demos/success`
  and `dweaver report demos/repair` exit 0.
- All three `report.html` files verified: expected repo/commit/model/config,
  leakage guard, KG provenance, attempt timeline, L0/L1/L2 badges, logs,
  validation JSON, repair diff/repair knowledge, token/time tables present;
  balanced main tags; no `<link>`, `<script src>`, CDN, or external font
  references. HTML uses only inline CSS/JS and HTML escaping.
- Non-destructive guards verified: `scripts/run_demo.sh demos` and
  `dweaver demo --out demos` refuse an existing non-empty output root (exit 2).

## Demo scenarios (final tool, model deepseek-flash, KG data/kg/docs_kg.json)

KG snapshot used by these saved runs: earlier Phase 5 KG, sha256
`5ba854861fcf7fa4c7e37ce514076311775f3b405d2dd301d8272f44da70235b`. Current KG
(after Phase 6a): 58 nodes / 63 edges, sha256
`30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`; `dweaver
audit` reports 58/58 nodes and 63/63 edges with provenance and evidence, all
`official_docs`, retrieved `2026-12-22`, 29 unique source URLs, 0 overlap with
both pilot manifests (24 + 24 repos) and the 5 demo repositories, CLEAN
(`demos/audit.txt`).

### (a) `demos/success` — success + functional validation
- Repo: `benjaminoakes/moment-strftime` (Node.js), commit
  `9b94680e252158709687c93abfdcfc81d1ebc1a9`.
- Command: `demos/success/command.txt`
  (`dweaver generate https://github.com/benjaminoakes/moment-strftime --commit
  9b946... --out demos/success --kg data/kg/docs_kg.json --functional-probe
  "npm test" --max-rounds 5`).
- Leakage guard: 1 original Dockerfile archived; 0 left in worktree.
- Result: reported status `functional_verified`; build L0 pass (16.2 s); runtime L1 pass (exit 0);
  functional L2 pass: `npm test` -> 42 tests, 54 assertions, 0 failures, exit 0.
  (Raw `result.json` keeps the historical `status=verified` string.)
  L3 static mismatch is diagnostic only (original has workdir `/usr/local/npm`
  and `CMD ["/bin/sh", "-c", "false"]`).
- Repair rounds: 1 (no repair). LLM: 3 calls, 7,697 prompt + 2,339 completion =
  10,036 tokens. Wall time 30.4 s.
- Saved: `demos/success/runs/benjaminoakes__moment-strftime/result.json`,
  `attempt_01/{Dockerfile,build.log,validation.json,hadolint.json}`;
  report `demos/success/report.html`; archive
  `demos/success/work/reference/benjaminoakes__moment-strftime/`.

### (b) `demos/repair` — build failure -> KG repair -> success
- Repo: `busgo/pink` (Go), commit `60c0c32b61b2641c2a2cff25d424c28085d2d548`.
- Command: `demos/repair/command.txt`
  (adds `--no-repair-on-validation` to focus rounds on build repair).
- Leakage guard: 5 original Dockerfiles archived; 0 left in worktree.
- Result: `status=build_only`; build L0 pass on attempt 3 (22.1 s);
  runtime L1 fail (container exits 2: `lookup etcd ... no such host` /
  `context deadline exceeded`; service requires external etcd and MySQL);
  functional L2 not run (no probe supplied).
- Repair rounds: 3 (2 repairs). Attempt 1 fail: `COPY go.mod go.sum ./` ->
  `/go.sum: not found` (repo has no `go.sum`); KG matched `err:go-sum` ->
  `sol:go-mod-download` (the current KG adds `sol:go-mod-tidy` first; the
  saved run predates it). Attempt 2 fail: `COPY go.* ./; RUN go mod download;
  COPY . .; go build ...` -> `missing go.sum entry for module providing package
  ...`; KG matched `err:go-sum` again. Attempt 3 added `go mod tidy` after
  `COPY . .` -> build success (multi-stage `golang:1.23-alpine` ->
  `gcr.io/distroless/static-debian12:nonroot`).
- LLM: 5 calls, 11,313 prompt + 13,016 completion = 24,329 tokens. Wall time
  122.9 s.
- Saved: `demos/repair/runs/busgo__pink/result.json`, `attempt_01..03/...`;
  report `demos/repair/report.html`; archive
  `demos/repair/work/reference/busgo__pink/`.

### (c) `demos/leakage` — leakage guard + provenance audit
- Repo: `nodeSolidServer/node-solid-server` (Node.js), commit
  `e023755cf8793ced757d1693bf871639aacc06d7`.
- Command: `demos/leakage/command.txt`
  (`--max-rounds 2 --no-repair-on-validation --build-timeout 600`).
- Leakage guard: 7 original Dockerfiles archived before any LLM call (root,
  `docker-image/src/`, five `test/surface/docker/*/`); 0 left in worktree;
  combined sha256
  `293e22e37ecb722127dce72414bdda0cf0680a1e46d64d916566568c37f7d908`.
- Result: reported status `runtime_verified`; build L0 pass (148.2 s, 1009 MB image); runtime L1
  pass (server stayed alive 10 s; startup logs show local OIDC RP
  `ECONNREFUSED` warnings, expected without a running server/TLS setup);
  functional L2 not run (no probe supplied, so runtime-only).
  (Raw `result.json` keeps the historical `status=verified` string.)
- Repair rounds: 1 (no repair). LLM: 3 calls, 17,801 prompt + 4,411 completion
  = 22,212 tokens. Wall time 187.1 s.
- KG provenance audit: 0 hits against target repo; pilot manifests 24/24 repos
  checked, 0 overlapping; current default audit also checks the 5-repo demo (including the two no-Dockerfile runs)
  manifest, 3/3 checked, 0 overlapping.
- Saved: `demos/leakage/runs/nodeSolidServer__node-solid-server/result.json`,
  `attempt_01/...`; report `demos/leakage/report.html`; archive
  `demos/leakage/work/reference/nodeSolidServer__node-solid-server/` (7
  originals + `dockerfile_archive.json`); audit `demos/audit.txt`.

## Known failures / limitations / blockers

- `busgo/pink` passes L0 build but not L1 runtime without external etcd/MySQL
  services; reported honestly as `build_only` (no probe, validation repair
  intentionally disabled).
- `node-solid-server` has no L2 functional probe, so it is labelled
  `runtime_verified` rather than `functional_verified`; L1 passed as "container
  stays alive" while startup logs contain expected external-service connection
  warnings.
- Docker buildx state is kept inside the workspace via `DOCKER_CONFIG` (set by
  `scripts/env.sh`), so builds work in restrictive sandboxes without touching
  `~/.docker`.

## Next steps

- Publish the public artifact (repository, project website, license confirmation,
  release tag) with install/reproduce instructions and sample outputs.
- Record a 3–5 minute screencast using the saved outputs in `demos/` as the
  fallback source (see the separate screencast kit).
- Extend L2 oracles/probes to service and CLI repositories, expand the knowledge
  graph, and evaluate additional languages and LLM snapshots.
