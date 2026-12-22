# DockWeaver user-mode demo — existing Dockerfile validated and repaired

Default user mode (`dweaver generate` without `--ignore-existing`) on
`benjaminoakes/moment-strftime` at commit
`9b94680e252158709687c93abfdcfc81d1ebc1a9`. The repository's existing
`Dockerfile` (`FROM node:latest`, `CMD false`, old `/usr/local/npm` layout) is
recorded before any LLM call, left in place, and used as attempt 1; the LLM is
only invoked when build/validation fails.

Setup from the repository root:

```bash
source .venv/bin/activate
source scripts/env.sh
```

Exact command (`command.txt`):

```bash
dweaver generate https://github.com/benjaminoakes/moment-strftime \
  --commit 9b94680e252158709687c93abfdcfc81d1ebc1a9 \
  --out demos/user_existing \
  --functional-probe 'npm test' \
  --max-rounds 5
```

## Result

| Field | Value |
|---|---|
| Mode | `use_existing` |
| Status | `functional_verified` (L0 build + L1 runtime + L2 functional probe all pass on attempt 3) |
| Existing Dockerfile | present=true, used=true, path=`Dockerfile`, sha256=`24f5ff281f6a0efa70e45ca21384353fd28a12af4804a1b5a826a2a6b6fb6726`, mode=`0664` |
| Originals | left in place (`archived_count=0`, no `work/reference/` archive); working copy still contains the original `Dockerfile` |
| Attempts / repairs | 3 total attempts: attempt 1 = existing (`source=existing`), attempts 2-3 = LLM repairs (`source=repair`) |
| L2 probe | `npm test` — 42 tests, 54 assertions, 0 failures (attempt 3, exit 0) |
| L3 static | diagnostic only; attempt 1 matches itself, final attempt differs only in `cmd` (`false` → `["npm","test"]`) |
| LLM calls / tokens | 2 calls, 633 prompt + 2,048 completion = **2,681 tokens** (0 LLM calls for attempt 1) |
| Wall time | 123.4 s (`run_meta.json`; `result.json` 122.3 s) |
| Report | `demos/user_existing/report.html` |

## Attempt story (honest)

1. **Attempt 1 (`source=existing`)** — the original Dockerfile built (L0 pass,
   61.1 s), but L1 runtime smoke failed honestly: `CMD false` exits 1.
   `npm test` exited 0, but its log shows `File: /usr/local/npm/spec is
   missing.` because only `package.json` was copied; `jasmine-node` returns 0
   in that case. With L1 failed the derived status is `build_only` (not
   `functional_verified`), so validation repair runs.
2. **Attempt 2 (`source=repair`, `repair-validation-1`)** — the LLM changed
   `COPY package.json` to `COPY . /usr/local/npm/` so the specs are present;
   `npm test` now really runs **42 tests, 54 assertions, 0 failures**, but
   `CMD false` still fails L1 (exit 1), so the run remains `build_only`.
3. **Attempt 3 (`source=repair`, `repair-validation-2`)** — the LLM changed
   `CMD false` to `CMD ["npm", "test"]`. L0 build, L1 runtime smoke (exit 0)
   and L2 `npm test` (42 tests, 54 assertions, 0 failures) all pass →
   `functional_verified`. Hadolint warnings dropped from 2 to 1.

Limitations: the repair loop kept the existing base image `node:latest`
(a floating tag) because the failures were about runtime/functional behavior,
not base-image pinning; the demo establishes the validate/repair story, not a
forced modernization. The L3 static mismatch on the final attempt is
diagnostic only and is not a failure.

## Evidence layout

- `command.txt` — exact command line
- `run_meta.json` — mode, existing-Dockerfile metadata (paths, sha256, content,
  file mode), no-archive leakage no-op record, KG audit, timing
- `report.html` — self-contained report showing `use_existing` and
  "Existing Dockerfile used as starting point"
- `runs/benjaminoakes__moment-strftime/result.json`, `llm.jsonl`,
  `attempt_01..03/{Dockerfile,build.log,validation.json,hadolint.json}`
- `work/repos/benjaminoakes__moment-strftime/Dockerfile` — original preserved
