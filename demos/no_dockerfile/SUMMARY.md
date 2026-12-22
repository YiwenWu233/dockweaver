# Summary — no-Dockerfile repositories

Both inputs have **0** `Dockerfile`/`Containerfile*` files at the pinned commit
(verified via GitHub API recursive tree with `truncated=false` and shallow-clone
`find`; see `proof/`). Both runs used `--max-rounds 3` and
`data/kg/docs_kg.json` (58 nodes / 63 edges).

| Repo | Commit | Lang | Original Dockerfile | Archived | Functional probe | Status | Build L0 | Runtime L1 | Functional L2 | Rounds | LLM calls | Tokens (prompt+completion) | Elapsed | Report |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `pallets/itsdangerous` | `672971d66a2ef9f85151e53283113f33d642dabd` | Python | false | 0 | `python -m pytest -q` | `functional_verified` | pass (attempts 1–3) | pass (attempts 1–3) | fail 1–2; pass attempt 3: 297 passed in 0.85s, exit 0 | 3 | 5 | 38,543 (18,424 + 20,119) | 227.6 s | `demos/no_dockerfile/itsdangerous/report.html` |
| `jshttp/mime-types` | `3a1187ee21388efe46b916d4991589d595bcb26c` | Node.js | false | 0 | `npm test` | `functional_verified` | pass (attempts 1–2) | pass (attempts 1–2) | fail 1; pass attempt 2: 47 passing (13ms), exit 0 | 2 | 4 | 17,890 (13,163 + 4,727) | 68.1 s | `demos/no_dockerfile/mime-types/report.html` |

- L3 static is unavailable/skipped for both (`available=false`, `match=null`);
  there is no original Dockerfile to compare against.
- `original_dockerfile_present=false` and `archived_count=0` in both
  `result.json` / `run_meta.json` / report.
- Machine-readable rows: `summary.json`. Full proof and narrative: `README.md`.
- Minimal no-Dockerfile bug fix applied in `src/dockweaver/validate.py`,
  `runner.py`, `report.py` with 3 new tests (47 passing total).
