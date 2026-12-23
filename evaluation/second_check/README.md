# DockWeaver evaluation second-check package

Generated (UTC): 2026-12-23 14:43 UTC (status note updated 2026-12-23)  
Fixed seed: 20261224  
Analysis scripts (SHA256): `analyze_eval.py` = `9bed562dc320112fae110967e25584377b28296b3f18f9d98693eff2c43359f7`; `attribute_failures.py` = `18469314d5a4f609a7f0f6533993a6d8351b2d14492543069e70f17c400d4f29`

## Coverage (deduplicated)

| Group | n | IDs / selection |
|---|---|---|
| Final audited frame | 211 | 211 = 76 Layer A non-functional + 85 additional L0/build failures + 50 stratified Layer B L1/L2 sample (overlap accounted) |
| Random second-check sample | 43 | 20.38% of 211 (>=20%); prior 42 = `random.Random(20261224).sample(sorted(audited_final), round(0.20*211))`; expanded to 43 = `ceil(20%*211)` with 1 additional deterministic draw from the remaining rows using `random.Random(20261225)` |
| Prior random sample | 42 | manifest-level second check completed: no additional misclassification found in the 42 rows; the 2 corrections (`taskA::RazureSOFT__0KAY`, `taskA::box__mojito`) were discovered during second check |
| All ambiguous final rows | 35 | all rows with `ambiguous=true` in `failure_attribution.csv` |
| Corrected rows | 2 | `taskA::RazureSOFT__0KAY`, `taskA::box__mojito` |
| Deduplicated union (this package) | 76 | random 43 + ambiguous 35 + corrected 2 with deduplication; overlaps: `random_and_ambiguous`: `taskA::05Huang__FullScopeTest`, `taskB_baseline::AUTOMATIC1111__stable-diffusion-webui`, `taskB_final::WujiangXu__A-mem`, `taskB_final::napari-storm__napari-storm`; `random_and_corrected`: none; `ambiguous_and_corrected`: none |

## Status

- **Second-check result:** the 76-row package was inspected at evidence/log-excerpt level with raw-log spot checks of key rows; all 76 rows have `log_excerpt`/`evidence`/`log_refs` present (519 log references, 0 missing), no further misclassification was found, and per-row status is recorded in `log_level_spot_check_status` as `second check completed (76-row evidence/log-excerpt inspection + raw-log spot check of key rows; no further changes)`.
- **Prior 42-row manifest-level check:** completed with no additional misclassification found in the 42 rows; the 2 corrections were discovered during second check; its scope was row manifest/category, followed by the 76-row evidence/log-excerpt inspection above.
- **Corrected rows:** `taskA::RazureSOFT__0KAY` and `taskA::box__mojito` original attempt-1 attribution changed from `no_probe/zero_tests_executed` to `dockerfile_defect/missing_runtime` (`ambiguous=false`); final-round labels remain `no_probe` and frozen outcomes/statuses are unchanged.
- **Boundary case:** `taskA::traccar__traccar` final remains `dockerfile_defect/entrypoint_or_runtime_tool_defect`, `ambiguous=false`. Rationale: the ENTRYPOINT/runtime-probe incompatibility is classified as `dockerfile_defect` under the v3.4 rubric (probe x Dockerfile interaction), keeping it non-ambiguous. Sensitivity note: marking it ambiguous would change only the ambiguous count 35 -> 36, with no change to primary or secondary endpoints.
- **Frozen validator limitation:** L2 no-tests heuristic false negatives are retained as frozen `build_only` (9 runs); see `docs/EVALUATION.md` for the post-hoc descriptive sensitivity only.

## Files

- `second_check_rows.csv` — one row per union member with repo/arm/status/category/subcategory/rationale/evidence/log excerpt and `log_refs` to original run logs for log-level spot checking. Raw run logs and clone trees are not shipped in the public artifact.
- `README.md` — this selection/coverage/status note.

## Re-check contract

The recorded `log_level_spot_check_status` reflects the completed 76-row evidence/log-excerpt inspection and raw-log spot checks. Expected checks are: category matches log evidence, rationale consistent with the rubric, original-attempt-1 evidence for corrected rows, traccar boundary note acknowledged, and ambiguous flags reviewed. Contract: do not edit run artifacts; any further attribution change would be recorded as a new revision.
