# DockWeaver — real runs on repositories with NO Dockerfile

> Compatibility mirror of [`demos/no_dockerfile/`](../demos/no_dockerfile/README.md)
> for the frozen v0.1.0 `dweaver web` discovery layout (top-level
> `demos_no_dockerfile/<scene>/`). The canonical scenario docs and evidence
> remain under `demos/no_dockerfile/`.

These two runs test the core claim directly: the input repositories contain
**zero** `Dockerfile`, `Dockerfile.*`, `Containerfile*` files at the pinned
commits. `dweaver generate` creates the Dockerfile from scratch (KG-grounded),
builds it (L0), runs it (L1), and executes the repository's real test suite as
an L2 functional probe. In the fresh frozen-code rerun (2026-12-23),
`mime-types` reaches `functional_verified` while `itsdangerous` is reported
honestly as `build_only` because no tests ran inside its final image.

- Tool: `dweaver 0.1.0` (`dweaver generate`), model `deepseek-flash`,
  KG `data/kg/docs_kg.json` (58 nodes / 63 edges, sha256
  `30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`),
  frozen v0.1.0 code (223 tests), `--max-rounds 3`.
- Raw machine-readable summary: [`summary.json`](summary.json),
  human table: [`SUMMARY.md`](SUMMARY.md).
- Proof artifacts: [`proof/no_dockerfile_proof.txt`](proof/no_dockerfile_proof.txt),
  [`proof/itsdangerous_tree.json`](proof/itsdangerous_tree.json),
  [`proof/mime-types_tree.json`](proof/mime-types_tree.json).
- Full CLI logs: [`logs/itsdangerous.log`](logs/itsdangerous.log),
  [`logs/mime-types.log`](logs/mime-types.log).

Setup used for both runs:

```bash
cd dockweaver            # repository root after cloning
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
gave **297 passed in 0.82s** (exit 0) when the tests directory was present.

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
| Status | `build_only` |
| L0 build | pass (attempts 1, 2, 3: 12.9s / 6.4s / 6.3s) |
| L1 runtime smoke | pass (attempts 1, 2, 3; exit 0, mode `either`) |
| L2 functional (`python -m pytest -q`) | fail attempts 1–3: attempt 1 exit 1 `/usr/local/bin/python: No module named pytest`; attempt 2 exit 5 with pytest cache-write warning and no tests collected (no `tests/` copied); attempt 3 exit 5 `no tests ran in 0.00s` |
| Rounds / LLM calls | 3 / 5 |
| Tokens | 21,794 (17,172 prompt + 4,622 completion) |
| Elapsed | 50.2 s (`run_meta.json`; `result.json` 49.2 s) |
| Report | `demos/no_dockerfile/itsdangerous/report.html` |
| `original_dockerfile_present` | `false` |
| Archived originals | 0 (no archive created) |
| L3 static | unavailable / skipped: `{"available": false, "match": null, "reason": "no original Dockerfile/Containerfile in repository"}` |

Attempt story (honest tiering in action):

1. Attempt 1 generated a multi-stage `python:3.12-slim` image with
   `flit_core` that builds and installs the wheel; L0 and L1 passed, but the L2
   probe `python -m pytest -q` failed with exit 1:
   `/usr/local/bin/python: No module named pytest`.
2. Attempt 2 (validation repair) added `pytest` to the `pip install`, but the
   image still did not copy the `tests/` directory; L0/L1 passed, L2 exited 5
   with a pytest cache-write warning in 0.00s indicating no tests were
   collected.
3. Attempt 3 (validation repair) added `chown -R app:app /app` for the
   non-root user, but again copied no `tests/` directory; L2 exited 5 with
   `no tests ran in 0.00s`.

Final generated Dockerfile:
`demos/no_dockerfile/itsdangerous/runs/pallets__itsdangerous/attempt_03/Dockerfile`.
Status `build_only`: the image builds and starts, but the test suite never runs
inside it; the run is reported as-is.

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
| L0 build | fail attempt 1 (`npm ci` without a lockfile); pass attempts 2–3 (11.6s / 40.1s) |
| L1 runtime smoke | pass (attempts 2–3; exit 0, mode `either`) |
| L2 functional (`npm test`) | fail attempt 2 (`sh: mocha: not found`); **pass attempt 3: 47 passing (14ms), exit 0**, `test_counts` source=mocha tests=47 passed=47 |
| Rounds / LLM calls | 3 / 5 |
| Tokens | 28,566 (13,989 prompt + 14,577 completion) |
| Elapsed | 134.9 s (`run_meta.json`; `result.json` 133.9 s) |
| Report | `demos/no_dockerfile/mime-types/report.html` |
| `original_dockerfile_present` | `false` |
| Archived originals | 0 (no archive created) |
| L3 static | unavailable / skipped: `{"available": false, "match": null, "reason": "no original Dockerfile/Containerfile in repository"}` |

Attempt story:

1. Attempt 1 generated a production-leaning `node:20-alpine` image with
   `npm ci --omit=dev`, but L0 failed because the repository has no
   `package-lock.json` (`npm ci` requires one).
2. Attempt 2 switched to `npm install --omit=dev`; L0 and L1 passed, but the L2
   probe `npm test` failed with exit 127: `sh: mocha: not found` (devDependencies
   and `test/` were omitted).
3. Attempt 3 switched to `npm install` (including devDependencies) and added
   `COPY test ./test`; L2 then passed: **47 passing (14ms), exit 0**.

Final generated Dockerfile:
`demos/no_dockerfile/mime-types/runs/jshttp__mime-types/attempt_03/Dockerfile`.

Limitations: the first production-only image is a legitimate L0/L1 artifact;
it only becomes `functional_verified` after the repair loop adds
devDependencies and tests to satisfy L2. This is an honest trade-off between
minimal production images and in-image test probes, and the tiered status keeps
the two apart.

## Historical note on the no-Dockerfile path

The no-Dockerfile path otherwise worked (checkout, leakage guard, generation,
L0/L1/L2), but L3 static comparison treated an absent original Dockerfile as an
empty document and reported a misleading `mismatch` (all attributes differing
from defaults), and the report could not distinguish a 0-archived run from a
normal archived run. The minimal fix (now covered by the 223-test suite) was:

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

## Reproduce

```bash
cd dockweaver            # repository root after cloning
source .venv/bin/activate
source scripts/env.sh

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
`runs/<owner>__<repo>/{result.json,llm.jsonl,attempt_XX/{Dockerfile,build.log,validation.json,hadolint.json}}`
(failed-L0 attempts have no `validation.json`). The public artifact keeps the
run evidence, logs, proof, summaries, and reports; the temporary working
clones used during the runs are not shipped.
