# DockWeaver demo runs (tool demonstration)

Six pre-recorded runs are saved under `demos/` across five pinned repositories
and three languages (Node.js, Go, Python). They show the tool's default user
mode, the evaluation/from-scratch mode with archived originals, and two
repositories that contain **no Dockerfile** at all.

- `demos/user_existing/` — **default user mode** (`use_existing`): the
  repository's existing Dockerfile is attempt 1, validated and repaired only
  when needed.
- `demos/success/`, `demos/repair/`, `demos/leakage/` — **evaluation /
  from-scratch mode** (`--ignore-existing`): original Dockerfiles are archived
  out of the working tree before any LLM call and a Dockerfile is generated
  from scratch.
- `demos/no_dockerfile/itsdangerous/`, `demos/no_dockerfile/mime-types/` —
  repositories with **zero** original Dockerfile-like paths at the pinned
  commits; generated from scratch with a verified no-op leakage guard.

> **Historical note.** `success`, `repair`, and `leakage` were captured with
> the earlier CLI default, which always archived originals and generated from
> scratch. That behavior is now the explicit `--ignore-existing` mode; the
> saved attempt evidence, statuses, hashes, token counts, and timings are
> unchanged, and the staged reports are rendered from the saved runs with the
> current report renderer (neutral eyebrow, derived tiered status, explicit
> mode). The 2–3 saved `runs/*/result.json` files keep the legacy raw
> `status="verified"` string from capture time, while the reports derive the
> honest tiered status from validation evidence.

These outputs were produced on 2026-12-22 with the `dweaver` CLI,
`deepseek-flash`, and the docs-seeded KG `data/kg/docs_kg.json`. The four runs
from the original-Dockerfile scenes were captured with the earlier Phase 5 KG
snapshot (sha256
`5ba854861fcf7fa4c7e37ce514076311775f3b405d2dd301d8272f44da70235b`); the two
no-Dockerfile runs used the current 58-node / 63-edge KG (sha256
`30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`). The
current audited KG is 58 nodes / 63 edges, adding `sol:go-mod-tidy` and grounded
`evidence` quotes to every node and edge; raw saved run evidence retains the
snapshot recorded at capture time, and `demos/audit.txt` shows the current KG
audit. The default overlap audit checks the two 24-repository pilot manifests
plus the 5-repository demo manifest (`data/manifests/demo_repos.jsonl`); the
older saved run metadata records the smaller demo manifest that existed at
capture time. No prior-paper numbers or user-study data were used.

The reports use four honest tiered statuses (L3 static equivalence is
diagnostic only and never gates a status):

- `functional_verified` — L0 build + L1 runtime + L2 functional probe all pass;
- `runtime_verified` — L0 build + L1 runtime pass, **no L2 probe supplied**;
- `build_only` — L0 build passes, but L1 runtime or L2 functional verification fails;
- `failed` — L0 build fails; `error` — unexpected exception.

Setup from the repository root:

```bash
source .venv/bin/activate
source scripts/env.sh
```

## Summary

| Scene | Repository (language) | Commit | Mode | Status | Build (L0) | Runtime (L1) | Functional (L2) | Attempts / LLM calls | Tokens (prompt + completion) | Wall time | Report |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `user_existing` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `use_existing` (default) | `functional_verified` | pass | pass (exit 0, attempt 3) | pass (`npm test`: 42 tests, 54 assertions, 0 failures, attempt 3) | 3 / 2 | 2,681 (633 + 2,048) | 123.4 s | `demos/user_existing/report.html` |
| `success` | `benjaminoakes/moment-strftime` (Node.js) | `9b94680e2521` | `ignore_existing` (evaluation) | `functional_verified` | pass | pass (exit 0) | pass (`npm test`: 42 tests, 54 assertions, 0 failures) | 1 / 3 | 10,036 (7,697 + 2,339) | 30.4 s | `demos/success/report.html` |
| `repair` | `busgo/pink` (Go) | `60c0c32b61b2` | `ignore_existing` (evaluation) | `build_only` | pass (attempt 3) | fail: container exits 2 (`lookup etcd: no such host`, external etcd/MySQL absent) | not run (no probe) | 3 / 5 | 24,329 (11,313 + 13,016) | 122.9 s | `demos/repair/report.html` |
| `leakage` | `nodeSolidServer/node-solid-server` (Node.js) | `e023755cf879` | `ignore_existing` (evaluation) | `runtime_verified` | pass | pass (server stays alive 10 s) | not run (no probe) | 1 / 3 | 22,212 (17,801 + 4,411) | 187.1 s | `demos/leakage/report.html` |
| `itsdangerous` | `pallets/itsdangerous` (Python) | `672971d66a2e` | `from_scratch` (no Dockerfile) | `functional_verified` | pass (attempt 3) | pass (exit 0) | pass (`python -m pytest -q`: 297 passed, attempt 3) | 3 / 5 | 38,543 (18,424 + 20,119) | 227.6 s | `demos/no_dockerfile/itsdangerous/report.html` |
| `mime-types` | `jshttp/mime-types` (Node.js) | `3a1187ee2138` | `from_scratch` (no Dockerfile) | `functional_verified` | pass (attempt 2) | pass (exit 0) | pass (`npm test`: 47 passing, attempt 2) | 2 / 4 | 17,890 (13,163 + 4,727) | 68.1 s | `demos/no_dockerfile/mime-types/report.html` |

## Scene: default user mode (`user_existing`)

The default user mode is demonstrated in
[`demos/user_existing/`](user_existing/README.md):
`benjaminoakes/moment-strftime` at
`9b94680e252158709687c93abfdcfc81d1ebc1a9`, `--functional-probe 'npm test'
--max-rounds 5`. The existing Dockerfile (`FROM node:latest`, `CMD false`)
stays in place and is attempt 1 (`source=existing`); it builds but fails L1
(`CMD false` exits 1). Two validation-repair rounds follow (`source=repair`),
and attempt 3 reaches `functional_verified` (42 tests, 54 assertions,
0 failures). Mode `use_existing`, 3 attempts, 2 LLM calls, 2,681 tokens
(633 + 2,048), 123.4 s; no original was archived.

## Scene (a): success + functional validation (`success`)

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
- Generated Dockerfile (`runs/benjaminoakes__moment-strftime/attempt_01/Dockerfile`):
  `node:20-alpine`, `npm install`/`npm ci`, copies source, non-root `app` user,
  `CMD ["npm", "test"]`.
- L2 probe `npm test` output inside the image: 42 tests, 54 assertions,
  0 failures, exit 0.
- L3 static equivalence is a mismatch (original Dockerfile uses workdir
  `/usr/local/npm` and `CMD ["/bin/sh", "-c", "false"]`); the report labels L3
  as diagnostic only.
- Reported status: `functional_verified` (L0 + L1 + L2 all pass).

## Scene (b): build failure -> KG repair -> success (`repair`)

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

## Scene (c): leakage guard + provenance audit (`leakage`)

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
  non-root user, `CMD ["node", "./bin/solid", "start"]`, 1009 MB image).
  L1 runtime smoke passed because the server stayed alive for the 10 s window;
  its logs show local OIDC RP `ECONNREFUSED` warnings during startup, which is
  expected without a running server/TLS setup. No functional probe was supplied,
  so the status is `runtime_verified` (no L2 probe; not `functional_verified`).
- `demos/audit.txt` is the output of `dweaver audit --kg data/kg/docs_kg.json`
  for the current KG: schema valid (58 nodes, 63 edges), 58/58 nodes and 63/63
  edges carry provenance and evidence quotes (length 20-164 chars, <=200), all
  `official_docs`, retrieved `2026-12-22`, 29 unique source URLs, overlap 0 with
  both pilot manifests (24 + 24 repos) and the 5 demo repositories
  (`data/manifests/demo_repos.jsonl`), result CLEAN.

## Saved evidence layout

The four original-Dockerfile scenes each contain an exact command in
`command.txt`, run metadata in `run_meta.json`, structured results in
`runs/<owner>__<repo>/result.json`, per-attempt `Dockerfile` / `build.log` /
`validation.json` / `hadolint.json`, LLM logs in `llm.jsonl`, archived original
Dockerfiles in `work/reference/<owner>__<repo>/`, a cleaned working copy in
`work/repos/<owner>__<repo>/` (nested `.git` metadata and upstream test
keys/config files were removed for the public artifact), and a self-contained
HTML report at `report.html`.

The two no-Dockerfile runs are under `demos/no_dockerfile/` with commands,
metadata, attempt artifacts, proof, logs and reports; their working clones are
omitted from the public staging tree to keep the artifact small and free of
nested `.git` directories. See
[`demos/no_dockerfile/README.md`](no_dockerfile/README.md).

You can re-render any report offline (no Docker or API key):

```bash
dweaver report demos/user_existing --out /tmp/user_existing_report.html
dweaver report demos/success --out /tmp/success_report.html
dweaver report demos/no_dockerfile/itsdangerous --out /tmp/itsdangerous_report.html
```

## Reproduce

```bash
# from the repository root, after sourcing .venv + scripts/env.sh
scripts/run_demo.sh /tmp/dockweaver_demo     # or: dweaver demo --out /tmp/dockweaver_demo
```

`scripts/run_demo.sh` and `dweaver demo` invoke the pinned `dweaver generate`
commands for the user-mode scenario and the three evaluation/from-scratch
scenarios (`--ignore-existing`) and then `dweaver audit`. To overwrite the saved
outputs in place, set `FORCE=1` (or pass `--force` to `dweaver demo`). The
no-Dockerfile runs use separate pinned commands documented in
`demos/no_dockerfile/README.md`.
