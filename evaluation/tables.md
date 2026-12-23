# DockWeaver evaluation — key tables

Generated from the same deterministic analysis pipeline; see [`docs/EVALUATION.md`](../docs/EVALUATION.md) for the full narrative and definitions.

# DockWeaver — Failure Attribution and Pre-registered Statistical Analysis

## 1. Scope, integrity and provenance

## 2. Sampling summary

| Layer | Repos | Probe-available | Probe rate | Manifest count |
|---|---|---|---|---|
| Layer A | 100 | 60 | 60.0% | 100 |
| Layer B | 100 | 63 | 63.0% | 100 |

| Layer | Language stratum | Repos | Probe-available | Probe rate |
|---|---|---|---|---|
| A | Go | 25 | 24 | 96.0% |
| A | Java | 25 | 7 | 28.0% |
| A | Node.js | 25 | 11 | 44.0% |
| A | Python | 25 | 18 | 72.0% |
| B | Go | 25 | 24 | 96.0% |
| B | Java | 25 | 11 | 44.0% |
| B | Node.js | 25 | 14 | 56.0% |
| B | Python | 25 | 14 | 56.0% |

## 3. Task A — Existing Dockerfile validation and repair (Layer A, n=100)

### 3.1 Original Dockerfile attempt-1 validation outcomes

| Original attempt-1 outcome | n/N (%; Wilson 95% CI) |
|---|---|
| L0 build pass | 57.00% (57/100; 95% CI 47.22–66.27%) |
| L1 runtime pass (all 100) | 32.00% (32/100; 95% CI 23.67–41.66%) |
| L1 runtime pass given L0 pass | 56.14% (32/57; 95% CI 43.28–68.23%) |
| L2 functional pass, probe-available (n=60) | 3.33% (2/60; 95% CI 0.92–11.36%) |
| L2 functional pass, all 100 | 2.00% (2/100; 95% CI 0.55–7.00%) |
| Probe available | 60.00% (60/100; 95% CI 50.20–69.06%) |
| No L2 probe detected (coverage, not failure) | 40.00% (40/100; 95% CI 30.94–49.80%) |

### 3.2 Final status distribution and repair outcomes

| Final status (n=100) | n/N (%; Wilson 95% CI) |
|---|---|
| functional_verified | 3.00% (3/100; 95% CI 1.03–8.45%) |
| runtime_verified | 21.00% (21/100; 95% CI 14.17–29.98%) |
| build_only | 44.00% (44/100; 95% CI 34.67–53.77%) |
| failed | 32.00% (32/100; 95% CI 23.67–41.66%) |

### 3.3 RQ1a primary endpoint — repair success among audited `dockerfile_defect` failures

| Estimator | n/N | Proportion (Wilson 95% CI) | Ambiguous in denominator | Repaired IDs |
|---|---|---|---|---|
| Primary (audited, loose = includes ambiguous `dockerfile_defect`) | 1/38 | 2.63% (1/38; 95% CI 0.47–13.49%) | 0 | huohua325__Memslides |
| Strict (excludes ambiguous labels) | 1/38 | 2.63% (1/38; 95% CI 0.47–13.49%) | 0 | huohua325__Memslides |

### 3.4 Task A secondary endpoints and sensitivity analyses

| Task A secondary endpoint | Estimate (Wilson 95% CI) | Ambiguous in denominator |
|---|---|---|
| All `dockerfile_defect` original failures incl. no-probe — tier improvement | 36.36% (24/66; 95% CI 25.81–48.42%) | 1 |
| All `dockerfile_defect` original failures incl. no-probe — repaired to functional_verified | 1.52% (1/66; 95% CI 0.27–8.10%) | 1 |
| All original failures (all categories) — tier improvement | 30.34% (27/89; 95% CI 21.76–40.54%) | — |
| All original failures (all categories) — functional_verified | 1.12% (1/89; 95% CI 0.20–6.09%) | — |
| Full-sample ITT (n=100) — functional_verified | 3.00% (3/100; 95% CI 1.03–8.45%) | — |
| Full-sample ITT — runtime_verified or functional_verified | 24.00% (24/100; 95% CI 16.69–33.23%) | — |
| Final L0 build success | 68.00% (68/100; 95% CI 58.34–76.33%) | — |
| Final L1 runtime success | 55.00% (55/100; 95% CI 45.24–64.39%) | — |

| Language | n | Probe | No-probe | Orig L0 pass | Orig L1 pass | Orig L2 pass (probe) | Final func. | Primary n/N | Final func. all |
|---|---|---|---|---|---|---|---|---|---|
| Python | 25 | 18 | 7 | 16/25 | 11/25 | 1/18 (5.56%) | 2 | 1/12 | 2/25 (8.0%) |
| Node.js | 25 | 11 | 14 | 16/25 | 9/25 | 1/11 (9.09%) | 1 | 0/7 | 1/25 (4.0%) |
| Go | 25 | 24 | 1 | 18/25 | 7/25 | 0/24 (0.0%) | 0 | 0/15 | 0/25 (0.0%) |
| Java | 25 | 7 | 18 | 7/25 | 5/25 | 0/7 (0.0%) | 0 | 0/4 | 0/25 (0.0%) |

| Group | n | Probe | Orig L0 pass | Orig L1 pass | Orig L2 pass (probe) | Primary n/N (CI) | Final functional all |
|---|---|---|---|---|---|---|---|
| root_selected | 54 | 35 | 41 | 23 | 2/35 | 0/18 (0.0%; CI [0.0%, 17.6%]) | 2/54 (3.7%) |
| non_root_selected | 46 | 25 | 16 | 9 | 0/25 | 1/20 (5.0%; CI [0.9%, 23.6%]) | 1/46 (2.17%) |

### 3.5 Task A post-hoc L2 false-negative sensitivity (revision 3; descriptive only; frozen primary unchanged)

| Scenario | Frozen (primary) | If `yassineelidrissi__uploadex` counted as pass (post-hoc) |
|---|---|---|
| Original L2 functional pass (probe-available n=60) | 3.33% (2/60; 95% CI 0.92–11.36%) | 5.00% (3/60; 95% CI 1.71–13.70%) |
| Final functional_verified (all 100) | 3.00% (3/100; 95% CI 1.03–8.45%) | 4.00% (4/100; 95% CI 1.57–9.84%) |
| RQ1a primary (audited `dockerfile_defect` denominator) | 1/38 = 2.63% (Wilson 0.47–13.49%) | unchanged 1/38 = 2.63% (uploadex original is no_probe/probe_false_negative_tests_passed, not dockerfile_defect) |

| Run key | Arm | Frozen status | Frozen attribution | Reason |
|---|---|---|---|---|
| taskA::yassineelidrissi__uploadex | taskA | build_only | no_probe/probe_false_negative_tests_passed | L2 probe executed 88 Jest tests and all 88 passed, but frozen no-tests heuristic matched '0 test' inside version string '1.0.0 test'; coverage/classification anomaly, not a failure. |
| taskB_baseline::awnumar__memguard | taskB_baseline | build_only | no_probe/probe_false_negative_tests_passed | go test ./... ran real tests with ok packages, but frozen no-test heuristic matched '[no test files]' in one package; tests passed, coverage anomaly. |
| taskB_baseline::minio__madmin-go | taskB_baseline | build_only | no_probe/probe_false_negative_tests_passed | go test ./... ran real tests with ok packages, but frozen no-test heuristic matched '[no test files]' in one package; tests passed, coverage anomaly. |
| taskB_final::GiGurra__boa | taskB_final | build_only | no_probe/probe_false_negative_tests_passed | go test ./... ran real tests with ok packages, but frozen no-test heuristic matched '[no test files]' in one package; tests passed, coverage anomaly. |
| taskB_final::filecoin-project__go-jsonrpc | taskB_final | build_only | no_probe/probe_false_negative_tests_passed | go test ./... ran real tests with ok packages, but frozen no-test heuristic matched '[no test files]' in one package; tests passed, coverage anomaly. |
| taskB_final::kjkrol__goke | taskB_final | build_only | no_probe/probe_false_negative_tests_passed | go test ./... ran real tests with ok packages, but frozen no-test heuristic matched '[no test files]' in one package; tests passed, coverage anomaly. |
| taskB_final::minio__madmin-go | taskB_final | build_only | no_probe/probe_false_negative_tests_passed | go test ./... ran real tests with ok packages, but frozen no-test heuristic matched '[no test files]' in one package; tests passed, coverage anomaly. |
| taskB_no_kg::GiGurra__boa | taskB_no_kg | build_only | no_probe/probe_false_negative_tests_passed | go test ./... ran real tests with ok packages, but frozen no-test heuristic matched '[no test files]' in one package; tests passed, coverage anomaly. |
| taskB_no_kg::filecoin-project__go-jsonrpc | taskB_no_kg | build_only | no_probe/probe_false_negative_tests_passed | go test ./... ran real tests with ok packages, but frozen no-test heuristic matched '[no test files]' in one package; tests passed, coverage anomaly. |

## 4. Task B — Generation + repair vs pure-LLM baseline (Layer B, n=100 paired)

### 4.1 RQ1b primary endpoint — paired `functional_verified` among probe-available (n=63)

| Paired component (probe-available Layer B, n=63) | Value |
|---|---|
| Both functional_verified (a) | 2 |
| Final functional, baseline not (b) | 10 |
| Final not, baseline functional (c) | 2 |
| Both not functional (d) | 49 |
| n probe-available | 63 |
| Final functional_verified | 12/63 = 19.05% (CI [11.2%, 30.4%]) |
| Baseline functional_verified | 4/63 = 6.35% (CI [2.5%, 15.2%]) |
| Paired risk difference (final − baseline) | +12.7pp; Newcombe 95% CI [2.2pp, 23.9pp]; bootstrap 95% CI [3.2pp, 23.8pp] |
| Exact McNemar two-sided p (b,c discordant = 12) | 0.0386 |

### 4.2 Co-secondary endpoints

| Co-secondary (n=100) | Final | Baseline | a,b,c,d | Risk diff | Newcombe 95% CI | McNemar exact p |
|---|---|---|---|---|---|---|
| All-100 functional_verified | 12/100 (12.0%) | 4/100 (4.0%) | a=2, b=10, c=2, d=86 | +8.0pp | [1.3, 15.6]pp | 0.0386 |
| All-100 L0 build success | 74/100 (74.0%) | 52/100 (52.0%) | a=47, b=27, c=5, d=21 | +22.0pp | [11.6, 31.7]pp | 0.0001 |
| All-100 L1 runtime success | 71/100 (71.0%) | 37/100 (37.0%) | a=32, b=39, c=5, d=24 | +34.0pp | [22.3, 44.2]pp | 0.0000 |

| Status | Final | Baseline |
|---|---|---|
| functional_verified | 12.00% (12/100; 95% CI 7.00–19.81%) | 4.00% (4/100; 95% CI 1.57–9.84%) |
| runtime_verified | 26.00% (26/100; 95% CI 18.40–35.37%) | 10.00% (10/100; 95% CI 5.52–17.44%) |
| build_only | 36.00% (36/100; 95% CI 27.27–45.76%) | 38.00% (38/100; 95% CI 29.10–47.79%) |
| failed | 26.00% (26/100; 95% CI 18.40–35.37%) | 48.00% (48/100; 95% CI 38.46–57.68%) |

| Language | Repos | Probe-available | Final functional (probe) | Baseline functional (probe) | Paired probe |
|---|---|---|---|---|---|
| Python | 25 | 14 (56.0%) | 6/14 (42.86%; CI [21.4%, 67.4%]) | 0/14 (0.0%; CI [0.0%, 21.5%]) | b=6, c=0; diff +42.9pp [12.4, 67.4]pp; p=0.031 |
| Node.js | 25 | 14 (56.0%) | 2/14 (14.29%; CI [4.0%, 39.9%]) | 1/14 (7.14%; CI [1.3%, 31.5%]) | b=2, c=1; diff +7.1pp [-20.3, 34.1]pp; p=1.000 |
| Go | 25 | 24 (96.0%) | 2/24 (8.33%; CI [2.3%, 25.9%]) | 3/24 (12.5%; CI [4.3%, 31.0%]) | b=0, c=1; diff -4.2pp [-18.3, 7.9]pp; p=1.000 |
| Java | 25 | 11 (44.0%) | 2/11 (18.18%; CI [5.1%, 47.7%]) | 0/11 (0.0%; CI [0.0%, 25.9%]) | b=2, c=0; diff +18.2pp [-10.8, 47.7]pp; p=0.500 |

### 4.3 ITT vs complete-case and timeout sensitivity

| Analysis (probe-available Layer B) | n | Final vs baseline | Discordant | Risk diff | Newcombe 95% CI | McNemar p |
|---|---|---|---|---|---|---|
| Primary probe-available (ITT) | 63 | 12/63 vs 4/63 | b=10, c=2 | +12.7pp | [2.2, 23.9]pp | 0.0386 |
| Complete-case (exclude final infra runs; pairs excluded=13) | 56 | 11/56 vs 4/56 | b=9, c=2 | +12.5pp | [1.1, 24.6]pp | 0.0654 |
| Timeout sensitivity (exclude any-timeout pairs; pairs excluded=16) | 55 | 11/55 vs 4/55 | b=9, c=2 | +12.7pp | [1.1, 24.9]pp | 0.0654 |

## 5. No-KG 3-arm ablation (pre-registered 50-repo subset, seed 20261224)

| Arm (n=50 subset) | Functional | Runtime | Build-only | Failed | Functional probe (n=35) | L0 pass | L1 pass |
|---|---|---|---|---|---|---|---|
| Pure-LLM baseline | 2 | 5 | 19 | 24 | 2/35 (5.71%; CI [1.6%, 18.6%]) | 26/50 | 18/50 |
| Repair no-KG | 7 | 10 | 22 | 11 | 7/35 (20.0%; CI [10.0%, 35.9%]) | 39/50 | 37/50 |
| Repair + KG (final) | 7 | 10 | 19 | 14 | 7/35 (20.0%; CI [10.0%, 35.9%]) | 36/50 | 35/50 |

| Paired comparison | n | First vs second | a,b,c,d | Risk diff | Newcombe 95% CI | McNemar p |
|---|---|---|---|---|---|---|
| KG final vs baseline (probe) | 35 | 7 vs 2 | a=1, b=6, c=1, d=27 | +14.3pp | [-0.5, 29.9]pp | 0.1250 |
| No-KG vs baseline (probe) | 35 | 7 vs 2 | a=2, b=5, c=0, d=28 | +14.3pp | [2.5, 28.6]pp | 0.0625 |
| KG final vs no-KG (probe) | 35 | 7 vs 7 | a=5, b=2, c=2, d=26 | +0.0pp | [-12.2, 12.2]pp | 1.0000 |
| KG final vs baseline (all 50) | 50 | 7 vs 2 | a=1, b=6, c=1, d=42 | +10.0pp | [-0.5, 21.9]pp | 0.1250 |
| No-KG vs baseline (all 50) | 50 | 7 vs 2 | a=2, b=5, c=0, d=43 | +10.0pp | [1.5, 21.0]pp | 0.0625 |
| KG final vs no-KG (all 50) | 50 | 7 vs 7 | a=5, b=2, c=2, d=41 | +0.0pp | [-9.1, 9.1]pp | 1.0000 |

## 6. Failure attribution, manual audit and timeout/rate-limit accounting

| Arm | n | dockerfile_defect | external_dependency | test_failure | infra_error_timeout | infra_error_other | no_probe | none_verified | Ambiguous | Audited | Auto |
|---|---|---|---|---|---|---|---|---|---|---|---|
| taskA | 100 | 50 | 10 | 5 | 1 | 1 | 30 | 3 | 9 | 76 | 24 |
| taskB_final | 100 | 32 | 4 | 10 | 7 | 1 | 34 | 12 | 12 | 45 | 55 |
| taskB_baseline | 100 | 67 | 4 | 2 | 8 | 0 | 15 | 4 | 9 | 68 | 32 |
| taskB_no_kg | 50 | 23 | 0 | 3 | 1 | 0 | 16 | 7 | 5 | 22 | 28 |
| all | 350 | 172 | 18 | 20 | 17 | 2 | 95 | 26 | 35 | 211 | 139 |

| Arm | Timeout runs | Timeout attempts | Run final status | Runs with final category infra_error_timeout |
|---|---|---|---|---|
| taskA | 3 | 3 | {'build_only': 1, 'failed': 2} | 1 |
| taskB_final | 15 | 25 | {'build_only': 2, 'failed': 11, 'runtime_verified': 2} | 7 |
| taskB_baseline | 8 | 8 | {'failed': 8} | 8 |
| taskB_no_kg | 6 | 11 | {'build_only': 1, 'failed': 4, 'functional_verified': 1} | 1 |
| all | 32 | 47 | {'build_only': 4, 'failed': 25, 'functional_verified': 1, 'runtime_verified': 2} | 17 |

## 7. Cost accounting and API estimate

| Arm | Runs | LLM calls | Prompt | Cache-hit | Cache-miss | Completion | Total tokens | Wall s | Build s | Functional | Tokens / functional success | Wall s / functional success | API cost estimate |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| taskA | 100 | 218 | 331611 | 6528 | 325083 | 1417279 | 1748890 | 38716.6 | 24453.4 | 3 | 582963.3 | 12905.5 | $0.90–0.90 off-peak; $1.80 peak |
| taskB_final | 100 | 475 | 1685220 | 357999 | 1327221 | 1803204 | 3488424 | 59545.5 | 42380.6 | 12 | 290702.0 | 4962.1 | $1.28–1.28 off-peak; $2.56 peak |
| taskB_baseline | 100 | 302 | 1417424 | 343412 | 1074012 | 885579 | 2303003 | 21034.2 | 14432.8 | 4 | 575750.8 | 5258.5 | $0.69–0.69 off-peak; $1.39 peak |
| taskB_no_kg | 50 | 250 | 848309 | 107897 | 740412 | 998265 | 1846574 | 29566.0 | 19613.9 | 7 | 263796.3 | 4223.7 | $0.71–0.71 off-peak; $1.42 peak |
| ALL | 350 | 1245 | 4282564 | 815836 | 3466728 | 5104327 | 9386891 | 148862.3 | 100880.6 | 26 | 361034.3 | 5725.5 | $3.59–3.59 off-peak; $7.17 peak |

## 8. Sensitivity analyses and caveats

## 9. Anomalies and historical notes

## 10. Output files

