# No-Dockerfile demo summary (fresh rerun 2026-12-23)

Both inputs have **0** `Dockerfile`/`Containerfile*` files at the pinned commit
(verified via GitHub API recursive tree with `truncated=false` and shallow-clone
`find`; see `proof/`). Both runs used `--max-rounds 3` and
`data/kg/docs_kg.json` (58 nodes / 63 edges, sha256
`30448dd71d8a6c8630943d7e59df3f6c265a480f36821f6d1661e788542ac46a`), with the
frozen v0.1.0 code (223 tests).

| Repo | Commit | Lang | Original Dockerfile | Archived | Functional probe | Status | Build L0 | Runtime L1 | Functional L2 | Rounds | LLM calls | Tokens (prompt+completion) | Elapsed | Report |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `pallets/itsdangerous` | `672971d66a2ef9f85151e53283113f33d642dabd` | Python | false | 0 | `python -m pytest -q` | `build_only` | pass (attempts 1–3) | pass (attempts 1–3) | fail 1–3 (exit 1: `No module named pytest`; exit 5: no tests collected/ran) | 3 | 5 | 21,794 (17,172 + 4,622) | 50.2 s | `demos/no_dockerfile/itsdangerous/report.html` |
| `jshttp/mime-types` | `3a1187ee21388efe46b916d4991589d595bcb26c` | Node.js | false | 0 | `npm test` | `functional_verified` | fail 1 (`npm ci`, no lockfile); pass 2–3 | pass (attempts 2–3) | fail 2 (`mocha: not found`); pass attempt 3: 47 passing (14ms), exit 0 (`test_counts` mocha) | 3 | 5 | 28,566 (13,989 + 14,577) | 134.9 s | `demos/no_dockerfile/mime-types/report.html` |

- L3 static is unavailable/skipped for both (`available=false`, `match=null`);
  there is no original Dockerfile to compare against.
- `original_dockerfile_present=false` and `archived_count=0` in both
  `result.json` / `run_meta.json` / report.
- Machine-readable rows: `summary.json`. Full proof and narrative: `README.md`.
- `itsdangerous` is reported honestly as `build_only` because its generated
  image never copied `tests/` into the final image, while `mime-types`
  reaches `functional_verified` after three rounds.
