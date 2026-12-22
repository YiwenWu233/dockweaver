# DockWeaver demo runs (tool demonstration)

These outputs were produced on 2026-12-22 with the `dweaver` CLI (renamed in
Phase 5), `deepseek-flash`, and the docs-seeded KG
`data/kg/docs_kg.json`. The saved runs were captured with the earlier Phase 5
KG snapshot (sha256
`5ba854861fcf7fa4c7e37ce514076311775f3b405d2dd301d8272f44da70235b`); the
current audited KG is 58 nodes / 63 edges (sha256
`30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`),
adding `sol:go-mod-tidy` and grounded `evidence` quotes to every node and edge.
Raw saved run evidence (`runs/*`, `run_meta.json`, `report.html`) still records
the Phase 5 KG snapshot and was not altered; `demos/audit.txt` shows the current
KG audit. The default overlap audit now checks the two 24-repository pilot
manifests plus the 5-repository demo manifest (the three scenes below and the
two no-Dockerfile runs saved under `demos/no_dockerfile/`); the three saved
runs' metadata still records the 3-repo demo manifest that existed at capture
time.
No prior-paper numbers, user-study data, or `reference/` code/data were used.
The saved `runs/*/result.json` raw evidence was not altered; it still carries
the legacy `status` value from the original run, while the reports derive the
honest tiered status from `validation` evidence:

- `functional_verified` — L0 build + L1 runtime + L2 functional probe all pass;
- `runtime_verified` — L0 build + L1 runtime pass, **no L2 probe supplied**;
- `build_only` — L0 build passes, but L1 runtime or L2 functional verification fails;
- `failed` — L0 build fails; `error` — unexpected exception.

Setup used for every run:

```bash
source .venv/bin/activate
source scripts/env.sh
```

## Summary

| Scene | Repository | Commit | Status | Build (L0) | Runtime (L1) | Functional (L2) | Repair rounds | LLM calls | Tokens (prompt + completion) | Wall time | Report |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `success` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `functional_verified` | pass | pass (exit 0) | pass (`npm test`: 42 tests, 54 assertions, 0 failures) | 1 (no repair) | 3 | 10,036 (7,697 + 2,339) | 30.4 s | `demos/success/report.html` |
| `repair` | `busgo/pink` (Go) | `60c0c32b61b2` | `build_only` | pass (attempt 3) | fail: container exits 2 (`lookup etcd: no such host`, external etcd/MySQL absent) | not run (no probe) | 3 (2 repairs) | 5 | 24,329 (11,313 + 13,016) | 122.9 s | `demos/repair/report.html` |
| `leakage` | `nodeSolidServer/node-solid-server` (Node.js) | `e023755cf879` | `runtime_verified` | pass | pass (server stays alive 10 s) | not run (no probe) | 1 (no repair) | 3 | 22,212 (17,801 + 4,411) | 187.1 s | `demos/leakage/report.html` |

All three runs have an exact command in `demos/<scene>/command.txt`, run
metadata in `demos/<scene>/run_meta.json`, structured results in
`demos/<scene>/runs/<owner>__<repo>/result.json`, per-attempt
`Dockerfile` / `build.log` / `validation.json` / `hadolint.json`, LLM logs in
`llm.jsonl`, archived original Dockerfiles in
`demos/<scene>/work/reference/<owner>__<repo>/`, and a self-contained HTML
report at `demos/<scene>/report.html`.

## Scene (a): success + functional validation

```bash
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --commit 9b94680e252158709687c93abfdcfc81d1ebc1a9 \
  --out demos/success \
  --kg data/kg/docs_kg.json \
  --functional-probe "npm test" \
  --max-rounds 5
```

- One archived original Dockerfile; working tree verified clean before
  generation.
- Generated Dockerfile (`runs/benjaminoakes__moment-strftime/attempt_01/Dockerfile`):
  `node:20-alpine`, `npm install`/`npm ci`, copies source, non-root `app` user,
  `CMD ["npm", "test"]`.
- L2 probe `npm test` output inside the image: 42 tests, 54 assertions,
  0 failures, exit 0.
- L3 static equivalence is a mismatch (original Dockerfile uses workdir
  `/usr/local/npm` and `CMD ["/bin/sh", "-c", "false"]`); the report labels L3
  as diagnostic only, matching the project's verification protocol.
- Reported status: `functional_verified` (L0 + L1 + L2 all pass).

## Scene (b): build failure -> KG repair -> success

```bash
dweaver generate https://github.com/busgo/pink \
  --commit 60c0c32b61b2641c2a2cff25d424c28085d2d548 \
  --out demos/repair \
  --kg data/kg/docs_kg.json \
  --max-rounds 5 \
  --no-repair-on-validation
```

- 5 original Dockerfiles archived before generation; working tree verified
  clean.
- Attempt 1 (`COPY go.mod go.sum ./ ...`) failed immediately:
  `failed to calculate checksum ... "/go.sum": not found` (the repository has
  no `go.sum`). KG repair retrieval matched `err:go-sum` and selected
  `sol:go-mod-download` (provenance:
  `https://go.dev/ref/mod#go-mod-download`).
- Attempt 2 (`COPY go.* ./; RUN go mod download; COPY . .; go build ...`) still
  failed at `go build` with `missing go.sum entry for module providing package
  ...`; KG matched `err:go-sum` again. The current KG now returns
  `sol:go-mod-tidy` first for missing/uncommitted `go.sum` and keeps
  `sol:go-mod-download` conditional on `go.sum` existing; the saved attempt
  records predate that node and show only `sol:go-mod-download`.
- Attempt 3 added `go mod tidy` after `COPY . .`; build succeeded
  (22.1 s, multi-stage `golang:1.23-alpine` -> `gcr.io/distroless/static-debian12:nonroot`).
- L1 runtime smoke failed honestly: the service requires external etcd and
  MySQL (config points at `etcd:2379` / `mysql:3306`), so the container panics
  with `context deadline exceeded` / `lookup etcd ... no such host`. No
  functional probe was supplied, and validation repair was disabled to avoid
  spending rounds on missing external services; the saved result is therefore
  `status=build_only`, build success, runtime failure. This is reported as-is.

## Scene (c): leakage guard + provenance audit

```bash
dweaver generate https://github.com/nodeSolidServer/node-solid-server \
  --commit e023755cf8793ced757d1693bf871639aacc06d7 \
  --out demos/leakage \
  --kg data/kg/docs_kg.json \
  --max-rounds 2 \
  --no-repair-on-validation \
  --build-timeout 600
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
  non-root user, `CMD ["node", "./bin/solid", "start"]`, 1009 MB image).
  L1 runtime smoke passed because the server stayed alive for the 10 s window;
  its logs show local OIDC RP `ECONNREFUSED` warnings during startup, which is
  expected without a running server/TLS setup. No functional probe was supplied,
  so the status is `runtime_verified` (no L2 probe; not `functional_verified`).
- `demos/audit.txt` is the full output of `dweaver audit --kg data/kg/docs_kg.json`
  for the current KG: schema valid (58 nodes, 63 edges), 58/58 nodes and 63/63
  edges carry provenance and evidence quotes (length 20-164 chars, <=200), all
  `official_docs`, retrieved `2026-12-22`, 29 unique source URLs, overlap 0 with
  both pilot manifests (24 + 24 repos) and the 5 demo repositories
  (`data/manifests/demo_repos.jsonl`: the three scenes below plus the two
  no-Dockerfile runs in `demos/no_dockerfile/`), result CLEAN.

## Reproduce

```bash
# from , after sourcing venv + scripts/env.sh
scripts/run_demo.sh /tmp/dockweaver_demo     # or: dweaver demo --out /tmp/dockweaver_demo
```

Both invoke the same three pinned `dweaver generate` commands for the
original-Dockerfile scenarios above and `dweaver audit`. To overwrite these
saved outputs in place, set `FORCE=1` (or pass `--force` to `dweaver demo`).

## No-Dockerfile runs (Phase 6b)

Two additional real runs start from repositories with **zero** original
Dockerfile-like paths at the pinned commits and both reach `functional_verified`
through validation repair (leakage guard is a no-op, L3 static is unavailable):

| Run | Repository (language) | Commit | Status | L2 functional probe | Rounds | Tokens | Wall time | Report |
|---|---|---|---|---|---|---|---|---|
| `itsdangerous` | `pallets/itsdangerous` (Python) | `672971d66a2e` | `functional_verified` | `python -m pytest -q`: 297 passed, attempt 3 | 3 | 38,543 | 227.6 s | `demos/no_dockerfile/itsdangerous/report.html` |
| `mime-types` | `jshttp/mime-types` (Node.js) | `3a1187ee2138` | `functional_verified` | `npm test`: 47 passing, attempt 2 | 2 | 17,890 | 68.1 s | `demos/no_dockerfile/mime-types/report.html` |

Commands, proof, attempt logs, and limitations are in
`demos/no_dockerfile/README.md` and `demos/no_dockerfile/SUMMARY.md`; the
machine-readable summary is `demos/no_dockerfile/summary.json`.
