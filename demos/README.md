# DockWeaver demo runs (tool demonstration)

> **Fresh rerun (2026-12-23, frozen v0.1.0 code).** These outputs were
> regenerated with the frozen tool code (223 tests, including the
> `test_counts` parser) and the current audited KG (58 nodes / 63 edges,
> sha256 `30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`).
> All six runs record honest tiered statuses directly in `result.json` and
> `run_meta.json`, and passing L2 validation records parsed `test_counts`. The
> three evaluation scenes explicitly pass `--ignore-existing`, matching
> `scripts/run_demo.sh` and the saved `command.txt` files.

The outputs were produced with the `dweaver` CLI (v0.1.0), model
`deepseek-flash`, and the docs-seeded KG `data/kg/docs_kg.json`. Reports and
statuses derive from the recorded validation evidence, and raw validation
outcomes were not edited by hand:

- `functional_verified` — L0 build + L1 runtime + L2 functional probe all pass;
- `runtime_verified` — L0 build + L1 runtime pass, **no L2 probe**;
- `build_only` — L0 build passes, but L1 runtime or L2 functional verification fails;
- `failed` — L0 build fails; `error` — unexpected exception.

Setup used for every run:

```bash
cd dockweaver            # repository root after cloning
source .venv/bin/activate
source scripts/env.sh
```

## Summary

| Scene | Repository | Commit | Status | Build (L0) | Runtime (L1) | Functional (L2) | Rounds | LLM calls | Tokens (prompt + completion) | Wall time | Report |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `user_existing` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `functional_verified` | pass (attempt 4) | pass attempt 4; fail attempts 1–3 (`CMD false`) | attempt 1–2 fail `no_tests_detected`; attempts 3–4 pass (`npm test`: 42 tests, 54 assertions, 0 failures) | 4 (1 existing + 3 repairs) | 3 | 6,860 (923 + 5,937) | 169.6 s | `demos/user_existing/report.html` |
| `success` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `functional_verified` | fail attempt 1 (`npm ci`, no lockfile); pass attempts 2–3 | pass attempts 2–3 (exit 0) | fail attempt 2 (`jasmine-node: not found`); pass attempt 3 (`npm test`: 42 tests, 54 assertions, 0 failures) | 3 (2 repairs) | 5 | 12,282 (9,936 + 2,346) | 36.2 s | `demos/success/report.html` |
| `repair` | `busgo/pink` (Go) | `60c0c32b61b2` | `failed` | fail all 5 attempts (`COPY go.mod go.sum ./` → missing `go.sum`; `COPY go.mod ./` → missing `go.sum` entries) | not run (no image built) | not run (auto probe `go test ./...`; no image built) | 5 (4 repairs) | 7 | 24,775 (14,407 + 10,368) | 104.3 s | `demos/repair/report.html` |
| `leakage` | `nodeSolidServer/node-solid-server` (Node.js) | `e023755cf879` | `build_only` | pass (150.3 s, 1009 MB) | pass (server stays alive 10 s) | auto-detected `npm test` fails exit 2 (ESLint missing dev dependency `globals`) | 1 (no repair) | 3 | 23,941 (19,095 + 4,846) | 191.2 s | `demos/leakage/report.html` |

### User-mode demo

The default user mode is also documented in
[`demos/user_existing/README.md`](user_existing/README.md):
`benjaminoakes/moment-strftime` at
`9b94680e252158709687c93abfdcfc81d1ebc1a9`, `--functional-probe 'npm test'
--max-rounds 5`. The existing Dockerfile stays in place and is attempt 1
(`source=existing`); it fails L1 (`CMD false`) and L2 (`npm test` exits 0 but
its log shows `File: /usr/local/npm/spec is missing.`, so the probe is recorded
as `reason=no_tests_detected`). Attempt 2 is a no-op repair; attempt 3 fixes
the copy so 42 tests pass but keeps `CMD false`; attempt 4 fixes the command
and reaches `functional_verified` (42 tests, 54 assertions, 0 failures, parsed
`test_counts`). Mode `use_existing`, 4 attempts, 3 LLM calls, 6,860 tokens
(923 + 5,937), 169.6 s; report `demos/user_existing/report.html`. No original
was archived for this run.

The three archived-original evaluation runs each have an exact command in
`demos/<scene>/command.txt`, run metadata in `demos/<scene>/run_meta.json`,
structured results in `demos/<scene>/runs/<owner>__<repo>/result.json`,
per-attempt `Dockerfile` / `build.log` / `validation.json` / `hadolint.json`
(failed L0 attempts have no `validation.json`), LLM logs in `llm.jsonl`,
archived original Dockerfiles in
`demos/<scene>/work/reference/<owner>__<repo>/`, and a self-contained HTML
report at `demos/<scene>/report.html`.

## Scene (a): success + functional validation (evaluation mode)

```bash
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --commit 9b94680e252158709687c93abfdcfc81d1ebc1a9 \
  --out demos/success \
  --kg data/kg/docs_kg.json \
  --functional-probe "npm test" \
  --max-rounds 5 \
  --ignore-existing
```

- One archived original Dockerfile; working tree verified clean before
  generation.
- Attempt 1 (`npm ci --omit=dev`) failed L0 because the repository has no
  `package-lock.json`; attempt 2 switched to `npm install --omit=dev` but failed
  L2 with `sh: jasmine-node: not found` (devDependencies omitted); attempt 3
  used `npm install` (including devDependencies).
- L2 probe `npm test` output inside the final image: 42 tests, 54 assertions,
  0 failures, exit 0 (`test_counts` recorded).
- L3 static equivalence is a mismatch (original Dockerfile uses workdir
  `/usr/local/npm` and `CMD ["/bin/sh", "-c", "false"]`); the report labels L3
  as diagnostic only, matching the project's verification protocol.
- Reported status: `functional_verified` (L0 + L1 + L2 pass on attempt 3);
  3 rounds, 5 LLM calls, 12,282 tokens (9,936 + 2,346), 36.2 s.

## Scene (b): build failure -> KG repair attempt -> honest failure

```bash
dweaver generate https://github.com/busgo/pink \
  --commit 60c0c32b61b2641c2a2cff25d424c28085d2d548 \
  --out demos/repair \
  --kg data/kg/docs_kg.json \
  --max-rounds 5 \
  --no-repair-on-validation \
  --ignore-existing
```

- 5 original Dockerfiles archived before generation; working tree verified
  clean. No explicit probe was passed; the conservative detector auto-selected
  `go test ./...` (evidence `go.mod; pkg/etcd/etcd_test.go`).
- Attempts 1, 3, and 5 (`COPY go.mod go.sum ./`) failed immediately:
  `failed to calculate checksum ... "/go.sum": not found` (the repository has no
  `go.sum`). Attempts 2 and 4 (`COPY go.mod ./`, `RUN go mod download`,
  `COPY . .`) failed at `go build` with
  `missing go.sum entry for module providing package ...`.
- Every failed build matched `err:go-sum` in the KG, returning
  `sol:go-mod-tidy` (provenance `https://go.dev/ref/mod#go-mod-tidy`) and
  `sol:go-mod-download` (`https://go.dev/ref/mod#go-mod-download`); the LLM
  never added `go mod tidy`, so all 5 attempts failed at L0.
- Reported status: `failed` (L0 failed on all attempts; L1/L2 not run); 7 LLM
  calls, 24,775 tokens (14,407 + 10,368), 104.3 s. This run is reported as-is.

## Scene (c): leakage guard + provenance audit (evaluation mode)

```bash
dweaver generate https://github.com/nodeSolidServer/node-solid-server \
  --commit e023755cf8793ced757d1693bf871639aacc06d7 \
  --out demos/leakage \
  --kg data/kg/docs_kg.json \
  --max-rounds 2 \
  --no-repair-on-validation \
  --build-timeout 600 \
  --ignore-existing
```

- Seven original Dockerfiles were moved out of the working tree before any LLM
  call (root `Dockerfile`, `docker-image/src/Dockerfile`, and five
  `test/surface/docker/*/Dockerfile`), with per-file sha256 and combined sha256
  `293e22e37ecb722127dce72414bdda0cf0680a1e46d64d916566568c37f7d908`
  recorded in `work/reference/nodeSolidServer__node-solid-server/dockerfile_archive.json`.
  A post-archive scan of the working tree found 0 Dockerfiles.
- KG overlap audit against the target repository: 0 provenance hits. Pilot
  manifest overlap: 24/24 repos checked, 0 overlapping; the current default
  audit also checks the 5-repo demo manifest, 5/5 checked, 0 overlapping.
- Build succeeded in one round (`node:22.14-alpine`, `npm ci --omit=dev`,
  non-root `solid` user, `CMD ["node", "./bin/solid", "start"]`, 150.3 s,
  1009 MB image). L1 runtime smoke passed because the server stayed alive for
  the 10 s window; its logs show local OIDC RP `ECONNREFUSED` warnings during
  startup, expected without a running server/TLS setup.
- The probe detector auto-selected `npm test` from `package.json`
  `scripts.test`; L2 failed with exit 2 because `npm run lint` (ESLint) cannot
  find the `globals` package imported by `eslint.config.mjs` (a devDependency
  omitted by `npm ci --omit=dev`). Reported status: `build_only`; 1 round,
  3 LLM calls, 23,941 tokens (19,095 + 4,846), 191.2 s.
- `demos/audit.txt` is the full output of `dweaver audit --kg data/kg/docs_kg.json`
  for the current KG: schema valid (58 nodes, 63 edges), 58/58 nodes and 63/63
  edges carry provenance and evidence quotes (length 20-164 chars, <=200), all
  `official_docs`, retrieved `2026-12-22`, 29 unique source URLs, overlap 0 with
  both pilot manifests (24 + 24 repos) and the 5 demo repositories
  (`data/manifests/demo_repos.jsonl`: the three scenes above plus the two
  no-Dockerfile runs in `demos/no_dockerfile/`), result CLEAN.

## Reproduce

```bash
# from the repository root, after sourcing venv + scripts/env.sh
scripts/run_demo.sh /tmp/dockweaver_demo     # or: dweaver demo --out /tmp/dockweaver_demo
```

Both invoke the same pinned `dweaver generate` commands for the user-mode
scenario and the three archived-original evaluation scenarios above (the three
evaluation scenes pass `--ignore-existing` for from-scratch mode) and
`dweaver audit`. To overwrite these saved outputs in place, set `FORCE=1` (or
pass `--force` to `dweaver demo`).

## No-Dockerfile runs

Two additional real runs start from repositories with **zero** original
Dockerfile-like paths at the pinned commits (leakage guard is a no-op, L3
static is unavailable):

| Run | Repository (language) | Commit | Status | L2 functional probe | Rounds | Tokens | Wall time | Report |
|---|---|---|---|---|---|---|---|---|
| `itsdangerous` | `pallets/itsdangerous` (Python) | `672971d66a2e` | `build_only` | `python -m pytest -q`: fail attempt 1 (no pytest), attempts 2–3 (exit 5, no tests collected) | 3 | 21,794 (17,172 + 4,622) | 50.2 s | `demos/no_dockerfile/itsdangerous/report.html` |
| `mime-types` | `jshttp/mime-types` (Node.js) | `3a1187ee2138` | `functional_verified` | `npm test`: 47 passing, attempt 3 (`test_counts` mocha) | 3 | 28,566 (13,989 + 14,577) | 134.9 s | `demos/no_dockerfile/mime-types/report.html` |

Commands, proof, attempt logs, and limitations are in
`demos/no_dockerfile/README.md` and `demos/no_dockerfile/SUMMARY.md`; the
machine-readable summary is `demos/no_dockerfile/summary.json`.

For the frozen v0.1.0 `dweaver web` discovery layout (which scans top-level
`demos/` and `demos_no_dockerfile/`), the two no-Dockerfile scenarios are also
mirrored under top-level `demos_no_dockerfile/`; the canonical scenario docs
and evidence live under `demos/no_dockerfile/`.
