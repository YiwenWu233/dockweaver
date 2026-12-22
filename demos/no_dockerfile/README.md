# DockWeaver demo runs — repositories with NO original Dockerfile

These two runs test the core claim directly: the input repositories contain
**zero** `Dockerfile`, `Dockerfile.*`, `Containerfile*` files at the pinned
commits. `dweaver generate` creates the Dockerfile from scratch (KG-grounded),
builds it (L0), runs it (L1), and executes the repository's real test suite as
an L2 functional probe. Both runs reached `functional_verified`.

- Tool: `dweaver 0.1.0` (`dweaver generate`), model `deepseek-flash`,
  KG `data/kg/docs_kg.json` (58 nodes / 63 edges, sha256
  `30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`),
  `--max-rounds 3`, 2 generate runs total (budget cap respected).
- Raw machine-readable summary: [`summary.json`](summary.json),
  human table: [`SUMMARY.md`](SUMMARY.md).
- Proof artifacts: [`proof/no_dockerfile_proof.txt`](proof/no_dockerfile_proof.txt),
  [`proof/itsdangerous_tree.json`](proof/itsdangerous_tree.json),
  [`proof/mime-types_tree.json`](proof/mime-types_tree.json).
- Full CLI logs: [`logs/itsdangerous.log`](logs/itsdangerous.log),
  [`logs/mime-types.log`](logs/mime-types.log).

Setup from the repository root:

```bash
source .venv/bin/activate
source scripts/env.sh
```

## Candidate selection and no-Dockerfile proof

Both candidates were verified **before** any LLM call, using the GitHub API
recursive tree at the pinned commit and a shallow clone + `find`:

| Repo | Commit | Language | API tree (`truncated=false`) | Dockerfile-like paths | Shallow-clone `find` | Saved proof |
|---|---|---|---|---|---|---|
| `pallets/itsdangerous` | `672971d66a2ef9f85151e53283113f33d642dabd` | Python | 60 entries / 50 blobs | `[]` | 0 | `proof/itsdangerous_tree.json` |
| `jshttp/mime-types` | `3a1187ee21388efe46b916d4991589d595bcb26c` | Node.js | 18 entries / 15 blobs | `[]` | 0 | `proof/mime-types_tree.json` |

The exact API request was
`GET https://api.github.com/repos/<owner>/<repo>/git/trees/<commit>?recursive=1`
and "Dockerfile-like" means basename `Dockerfile` / `Containerfile` or a
basename starting with `Dockerfile.` / `Containerfile.`

### Why these candidates

**Primary — `pallets/itsdangerous` (Python).** Small (50 blobs), popular Pallets
cryptographic-signing library, pure Python with no external databases/services
or credentials. `pyproject.toml` defines `[dependency-groups] tests =
["freezegun", "pytest"]` and `[tool.pytest.ini_options] testpaths = ["tests"]`;
tests live in `tests/test_itsdangerous/test_*.py`. A pre-run container dry-run
(`python:3.12-slim`, `pip install -q pytest freezegun . && python -m pytest -q`)
gave **297 passed in 0.82s** (exit 0).

**Second — `jshttp/mime-types` (Node.js).** Tiny (15 blobs), popular jshttp
library with no services. `package.json` defines `scripts.test = "mocha
--reporter spec test/test.js"` (`mocha` in devDependencies, only runtime dep
`mime-db`). A pre-run container dry-run (`node:20-alpine`, `npm install && npm
test`) gave **47 passing (13ms)** (exit 0).

Candidates considered and rejected before spending tokens:
`pallets/click` (0 Dockerfiles but its tests need the source tree/import layout
and fail with a naive installed-package container), `spf13/cobra` (0 Dockerfiles
but some tests require non-root/writable source and a Go toolchain in the final
image, making L2 fragile), and `expressjs/body-parser` (0 Dockerfiles, 298 tests
pass; kept as a fallback but mime-types is smaller/faster).

## Run 1 — `pallets/itsdangerous` (Python)

Exact command (`itsdangerous/command.txt`):

```bash
dweaver generate https://github.com/pallets/itsdangerous \
  --commit 672971d66a2ef9f85151e53283113f33d642dabd \
  --out demos/no_dockerfile/itsdangerous \
  --kg data/kg/docs_kg.json \
  --functional-probe 'python -m pytest -q' \
  --max-rounds 3
```

| Field | Result |
|---|---|
| Status | `functional_verified` |
| L0 build | pass (attempts 1, 2, 3: 54.1s / 39.6s / 41.1s) |
| L1 runtime smoke | pass (attempts 1, 2, 3; exit 0, mode `either`) |
| L2 functional (`python -m pytest -q`) | fail attempt 1 & 2; **pass attempt 3: 297 passed in 0.85s, exit 0** |
| Rounds / LLM calls | 3 / 5 |
| Tokens | 38,543 (18,424 prompt + 20,119 completion) |
| Elapsed | 227.6 s (`run_meta.json`; `result.json` 226.6 s) |
| Report | `demos/no_dockerfile/itsdangerous/report.html` |
| `original_dockerfile_present` | `false` |
| Archived originals | 0 (no original Dockerfile; archive no-op) |
| L3 static | unavailable / skipped: `{"available": false, "match": null, "reason": "no original Dockerfile/Containerfile in repository"}` |

Attempt story (honest tiering in action):

1. Attempt 1 generated a `python:3.12-slim` + `uv` image that installed the
   `tests` dependency group and ran the suite via `CMD ["uv", "run", "--locked",
   "pytest", ...]`. L0 and L1 passed (the smoke run itself reported 297 passed),
   but the L2 probe `python -m pytest -q` failed with exit 1:
   `/usr/local/bin/python: No module named pytest` (the venv was not on
   `PATH`).
2. Attempt 2 (validation repair) changed the CMD to
   `uv run --locked --group tests pytest ...` but still did not expose the venv
   to `python`; L2 failed the same way.
3. Attempt 3 added `ENV VIRTUAL_ENV=/app/.venv PATH="/app/.venv/bin:$PATH"` and
   set `CMD ["python", "-m", "pytest", "-v", "--tb=short"]`. L2 then passed:
   **297 passed in 0.85s, exit 0**.

Final generated Dockerfile:
`demos/no_dockerfile/itsdangerous/runs/pallets__itsdangerous/attempt_03/Dockerfile`.

Limitations: the generated Dockerfile installs `uv==0.7.0` and syncs
dependency groups from `uv.lock` (network-heavy, ~40–54 s per build), and for a
library it uses the test suite as the default CMD. The initial production-style
image would honestly be `build_only` without the L2 repair loop; only the final
attempt earns `functional_verified`.

## Run 2 — `jshttp/mime-types` (Node.js)

Exact command (`mime-types/command.txt`):

```bash
dweaver generate https://github.com/jshttp/mime-types \
  --commit 3a1187ee21388efe46b916d4991589d595bcb26c \
  --out demos/no_dockerfile/mime-types \
  --kg data/kg/docs_kg.json \
  --functional-probe 'npm test' \
  --max-rounds 3
```

| Field | Result |
|---|---|
| Status | `functional_verified` |
| L0 build | pass (attempts 1, 2: 15.4s / 29.3s) |
| L1 runtime smoke | pass (attempts 1, 2; exit 0, mode `either`) |
| L2 functional (`npm test`) | fail attempt 1; **pass attempt 2: 47 passing (13ms), exit 0** |
| Rounds / LLM calls | 2 / 4 |
| Tokens | 17,890 (13,163 prompt + 4,727 completion) |
| Elapsed | 68.1 s (`run_meta.json`; `result.json` 67.1 s) |
| Report | `demos/no_dockerfile/mime-types/report.html` |
| `original_dockerfile_present` | `false` |
| Archived originals | 0 (no original Dockerfile; archive no-op) |
| L3 static | unavailable / skipped: `{"available": false, "match": null, "reason": "no original Dockerfile/Containerfile in repository"}` |

Attempt story:

1. Attempt 1 generated a production-leaning `node:20-alpine` image with
   `ENV NODE_ENV=production`, `npm ci --omit=dev`, only `index.js`/`mimeScore.js`
   copied, and `CMD ["node"]`. L0 and L1 passed (container exited 0), but the L2
   probe `npm test` failed with exit 127: `sh: mocha: not found` (devDependencies
   and `test/` were omitted).
2. Attempt 2 (validation repair) switched to `npm ci --include=dev`, copied
   `COPY test ./test`, and kept the non-root `app` user and runtime smoke check.
   L2 then passed: **47 passing (13ms), exit 0**.

Final generated Dockerfile:
`demos/no_dockerfile/mime-types/runs/jshttp__mime-types/attempt_02/Dockerfile`.

Limitations: the first production-only image is a legitimate L0+L1 artifact;
it only becomes `functional_verified` after the repair loop adds devDependencies
and tests to satisfy L2. This is an honest trade-off between minimal production
images and in-image test probes, and the tiered status keeps the two apart.

## No-Dockerfile validation path

The no-Dockerfile path otherwise worked (checkout, leakage guard, generation,
L0/L1/L2), but L3 static comparison treated an absent original Dockerfile as an
empty document and reported a misleading `mismatch` (all attributes differing
from defaults), and the report could not distinguish a 0-archived run from a
normal archived run. A small fix (covered by the test suite) handles this:

- `src/dockweaver/validate.py`: added `static_comparison()`, which returns
  `{"available": false, "match": null, "reason": "no original
  Dockerfile/Containerfile in repository", ...}` when no original Dockerfile
  text exists, otherwise `compare_static(...)` with `available: true`.
- `src/dockweaver/runner.py`: L3 now uses `static_comparison()`. Status
  derivation is unchanged (L3 is diagnostic only); L0/L1/L2 still gate the
  tiered status.
- `src/dockweaver/report.py`: renders L3 as `n/a` with "no original Dockerfile
  to compare against" / "L3 static equivalence skipped"; timeline badge
  `Static L3: n/a (no original Dockerfile)`; adds an `Original Dockerfile
  present` overview row; and the leakage callout now says no original
  Dockerfile/Containerfile was present when `archived_count == 0`.
- Tests: `tests/test_validate.py` (unavailable static comparison),
  `tests/test_report.py` (no-Dockerfile report rendering), and
  `tests/test_cli.py` (archive no-op for a repo without Dockerfiles). The full
  test suite is **128 tests**, all passing (see the repository README).

## Reproduce

```bash
# from the repository root, after sourcing .venv + scripts/env.sh
source .venv/bin/activate
source scripts/env.sh
.venv/bin/python -m pytest -q   # 128 passed

dweaver generate https://github.com/pallets/itsdangerous \
  --commit 672971d66a2ef9f85151e53283113f33d642dabd \
  --out /tmp/repro_itsdangerous --kg data/kg/docs_kg.json \
  --functional-probe 'python -m pytest -q' --max-rounds 3

dweaver generate https://github.com/jshttp/mime-types \
  --commit 3a1187ee21388efe46b916d4991589d595bcb26c \
  --out /tmp/repro_mime-types --kg data/kg/docs_kg.json \
  --functional-probe 'npm test' --max-rounds 3
```

Each output directory follows the standard `dweaver generate` layout:
`command.txt`, `run_meta.json`, `report.html`,
`runs/<owner>__<repo>/{result.json,llm.jsonl,attempt_XX/{Dockerfile,build.log,validation.json,hadolint.json}}`,
and `work/repos` + `work/reference` (empty archive for these no-Dockerfile
inputs). The public staging tree ships the saved reports, logs, attempt
artifacts, proof, and summary; the repository working clones are omitted to
keep the artifact small and free of nested `.git` directories.
