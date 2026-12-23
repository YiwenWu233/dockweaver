# DockWeaver Evaluation (200 repositories, 350 runs)

This document is the public evaluation report for DockWeaver v0.1.0. It
summarizes a pre-registered, frozen study of **200 GitHub repositories across
four languages** (Python, Node.js, Go, Java), executed on **2026-12-23** against
a fixed tool snapshot (`deepseek-flash`, clean Docker environment, 600 s build
timeout, 4-way concurrency). The evaluation has three arms:

- **Task A** (`n = 100` repositories with an existing Dockerfile): validate the
  original Dockerfile as attempt 1 without an LLM key, then run up to three
  LLM + knowledge-graph (KG) repair rounds only when validation fails.
- **Task B** (`n = 100` repositories without a Dockerfile, paired): from-scratch
  generation + validation-driven repair (final) versus a pure-LLM one-shot
  baseline (baseline) on the same repository, commit, model, and validator.
- **No-KG ablation** (`n = 50` pre-registered subset of Layer B): same repair
  loop with KG retrieval disabled, compared with the baseline and the full
  (KG-enabled) repair arm.

The frozen sampling manifest, aggregate analysis outputs, per-run failure
attribution, audit manifest, and second-check package are published under
[`evaluation/`](../evaluation/); raw logs and repository clones are not shipped.
The pre-registered design is summarized in §2; the frozen manifest is
[`evaluation/manifest_selected.jsonl`](../evaluation/manifest_selected.jsonl).

**Snapshot:** `2026-12-23T01:27:16Z` (star-band stratified, active repos within
12 months, star bands 10–49 / 50–199 / 200–999 / ≥1000).  
**Analysis date (UTC):** 2026-12-23 14:43 UTC.  
**Fixed analysis seed:** `20261224`.  
**Protocol:** frozen v3.4; 0 main-run amendments; 1 automatic retry for a
classifier false positive (see §7).

---

## 1. Research questions and primary endpoints

- **RQ1a (Task A):** Under a standardized clean environment, how many existing
  Dockerfiles pass build/runtime/functional validation as-is with zero LLM
  calls, and among failures attributed to Dockerfile defects, what proportion
  does KG + LLM repair bring to `functional_verified`?
  - **Primary endpoint:** among probe-available Layer A repositories whose
    original Dockerfile fails and is attributed `dockerfile_defect`, the
    proportion repaired to `functional_verified` by the end of at most three
    repair rounds. All original attempt-1 failures were audited
    (`89/89`); denominator labels are audited.
- **RQ1b (Task B):** Does validation-guided generation + repair achieve a
  higher `functional_verified` rate than a pure-LLM one-shot baseline?
  - **Primary endpoint:** paired risk difference (DockWeaver final − baseline)
    in `functional_verified` among **probe-available** Layer B repositories
    (`n = 63`), with Newcombe paired 95% CI, a fixed-seed paired bootstrap
    check, and exact two-sided McNemar test.
- **Practical relevance (RQ2):** probe auto-detection coverage, keyless
  validation, failure attribution, repair cost (tokens/time/API cost), timeout
  and rate-limit accounting, and KG provenance/overlap audit.

**Validation tiers.** Statuses are derived from validation evidence, never from
build success alone: `functional_verified` = L0 build + L1 runtime smoke + L2
functional probe all pass; `runtime_verified` = L0 + L1 pass and no L2 probe was
available; `build_only` = L0 passes but L1 or L2 fails; `failed` = L0 fails;
`error` = unexpected exception. L3 static comparison is diagnostic only.

---

## 2. Protocol summary

- **Environment:** fixed clean Docker environment, `--no-cache --pull` builds
  with an isolated buildx builder, 600 s build timeout, 4 concurrent runs,
  model `deepseek-flash` (DeepSeek-V4.1-Flash), one run per repository per arm.
- **Task A:** default user mode keeps the selected existing Dockerfile in place
  as attempt 1 and validates L0/L1/L2 keylessly; failures enter up to three
  KG + LLM repair rounds. The tool-selected existing Dockerfile prefers the root
  `Dockerfile` and otherwise takes the first recognized path.
- **Task B:** `--ignore-existing` archives every recognized original Dockerfile
  out of the working tree before any model call (leakage guard, verified clean
  worktree), then generates from scratch with the same validator and up to
  three rounds (`--max-rounds 3`). The baseline omits validation-driven repair, using the
  same prompts, model, repository context, and validator.
- **L2 probes:** deterministic auto-detection from repository evidence (Node
  `package.json` `scripts.test`, pytest configuration + tests, Go `go.mod` +
  `*_test.go`, Maven/Gradle + `src/test`, exact `Makefile` `test` target) or a
  pinned manifest probe. No recognized probe means L2 is `n/a` (coverage, not
  failure) and the run can reach at most `runtime_verified`.
- **No-KG ablation:** the same 50-repository subset for all three arms (baseline
  reused from the full baseline arm; no-KG rerun; KG final).
- **Statistics:** Wilson 95% intervals for single proportions; Newcombe (1998)
  paired Wilson-hybrid 95% CI and exact McNemar test for paired binary
  outcomes; paired bootstrap (seed `20261224`); pre-registered MDE planning
  approximation; no inverse-probability weighting and no frame-unbiased claim.
- **Multiple-comparison stance:** the primary endpoints are fixed in advance;
  secondary, per-language, sensitivity, and post-hoc analyses are descriptive
  only and are labelled as such.
- **Fifteen pre-registered outcome-blind stress-trial runs** (extreme/heavy
  anchors, not representative) were retained in the full dataset (`taskA` 4,
  `taskB_baseline` 4, `taskB_final` 4, `taskB_no_kg` 3).
- **Language-hint mismatches:** 11/200 repositories whose tool-detected
  language hint differed from the GitHub API primary language were kept, not
  excluded or replaced; sensitivity analyses excluding them are reported.

### Data integrity and provenance

- **Runs:** 350/350 unique run keys match the schedule; arm counts
  `{taskA: 100, taskB_baseline: 100, taskB_final: 100, taskB_no_kg: 50}`;
  manifest repositories = 200; probe availability 123/200 with 0 mismatches.
- **Rate limits / amendments:** 0 true HTTP 429 events; 0 main-run amendments;
  stop rule never triggered; 1 automatic retry (`taskA::eschizoid__kpipe`)
  for a false-positive classifier signal (see §7).
- **Token reconciliation:** `llm.jsonl` totals = 1,245 calls, 4,282,564 prompt
  tokens (815,836 cache hit + 3,466,728 cache miss), 5,104,327 completion tokens
  (including 4,697,190 reasoning tokens); `sum = 9,386,891` tokens. The single
  retried run's top-level `run.json` fields equal its last attempt only, while
  `llm.jsonl` includes both attempts; progress totals match `llm.jsonl`.

---

## 3. Sampling and PRISMA-style funnel

Sampling used exact GitHub Search queries per language × star band
(`language:<L> stars:<band> pushed:>=2025-12-23 fork:false archived:false`,
with Node.js split into separate JavaScript and TypeScript queries per band),
then seeded multi-stage sampling (PPS leaf + round-robin shuffled pages; seed
`20261224`), metadata screening, and recursive API tree inspection with the
same Dockerfile detector as the tool.

| Stage | Count | Notes |
|---|---:|---|
| Frame (API `total_count`) | 442,269 | exact base queries; not an exhaustive enumeration |
| Candidate pool sampled (unique repos, core) | 6,678 | seeded multi-stage sample (PPS leaf + round-robin pages) |
| Metadata screened (passed) | 5,367 | excluded 1,311 (mostly `size > 50 MB` = 1,188; `template` = 69; awesome/tutorial/collection heuristics and 2 language mismatches) |
| Trees inspected | 670 | in seeded order until per-band quotas filled |
| — auxiliary-only Dockerfile excluded | 10 | all recognized Dockerfiles only in auxiliary path segments |
| — auxiliary-selected Dockerfile excluded | 0 | tool-selected path auxiliary while another non-aux path exists |
| — content exclusion: `no_manifest` | 79 | no supported dependency manifest |
| — content exclusion: `too_few_source_files` | 5 | |
| — content exclusion: `no_source` | 2 | |
| Content-eligible and detector-classified | 574 | Layer A 103, Layer B 471 |
| Eligible but not selected (quota filled / pool) | 374 | not exclusions; classification recorded |
| Not inspected (quota already filled) | 4,697 | pooled candidates after band quotas filled |
| **Selected core (A + B)** | **200** | 4 languages × 2 layers × 25; Node.js = 12 JS + 13 TS per layer |
| Selected extension (Layer B) | 0 | pre-registered extension rule not triggered (`n_probe = 63 ≥ 40`) |

### Sample composition

| Layer | Repos | Probe-available | Probe rate | Selected Dockerfile root / non-root |
|---|---:|---:|---:|---|
| Layer A (existing Dockerfile) | 100 | 60 | 60.0% | 54 / 46 |
| Layer B (no Dockerfile) | 100 | 63 | 63.0% | — |

| Layer | Language | Repos | Probe-available | Probe rate |
|---|---|---:|---:|---:|
| A | Python | 25 | 18 | 72.0% |
| A | Node.js | 25 | 11 | 44.0% |
| A | Go | 25 | 24 | 96.0% |
| A | Java | 25 | 7 | 28.0% |
| B | Python | 25 | 14 | 56.0% |
| B | Node.js | 25 | 14 | 56.0% |
| B | Go | 25 | 24 | 96.0% |
| B | Java | 25 | 11 | 44.0% |

Star-band distribution of the 200 selected repositories: 10–49 = 56;
50–199 = 48; 200–999 = 48; ≥1000 = 48. Probe coverage is language-skewed (Go
high, Java low); probe-available results should not be extrapolated to all Java
repositories.

---

## 4. Task A — existing Dockerfile validation and repair (`n = 100`)

### 4.1 Original Dockerfile attempt-1 outcomes

| Outcome | n/N (%; Wilson 95% CI) |
|---|---|
| L0 build pass | 57/100 (57.0%; 47.22–66.27%) |
| L1 runtime pass (all 100) | 32/100 (32.0%; 23.67–41.66%) |
| L1 runtime pass given L0 pass | 32/57 (56.14%; 43.28–68.23%) |
| L2 functional pass, probe-available (`n = 60`) | 2/60 (3.33%; 0.92–11.36%) |
| L2 functional pass, all 100 | 2/100 (2.00%; 0.55–7.00%) |
| No L2 probe detected (coverage, not failure) | 40/100 (40.0%; 30.94–49.80%) |
| **Keyless zero-LLM passes** | **11/100** (2 functional + 9 runtime/no-probe) |

All 11 original passers used 0 LLM calls and 0 tokens; the other 89 original
failures entered the repair loop with at least one LLM call.

### 4.2 Final status distribution (`n = 100`)

| Final status | n/N (%; Wilson 95% CI) |
|---|---|
| `functional_verified` | 3/100 (3.0%; 1.03–8.45%) |
| `runtime_verified` | 21/100 (21.0%; 14.17–29.98%) |
| `build_only` | 44/100 (44.0%; 34.67–53.77%) |
| `failed` | 32/100 (32.0%; 23.67–41.66%) |
| Final L0 build success | 68/100 (68.0%) |
| Final L1 runtime success | 55/100 (55.0%) |

Among the 89 original failures entering repair: 1 reached `functional_verified`,
12 `runtime_verified`, 44 `build_only`, and 32 remained `failed`.

### 4.3 RQ1a primary endpoint — repair of audited `dockerfile_defect` failures

| Estimator | n/N | Proportion (Wilson 95% CI) | Ambiguous in denominator | Repaired ID |
|---|---:|---:|---:|---|
| Primary (audited; includes ambiguous `dockerfile_defect`) | 1/38 | 2.63% (0.47–13.49%) | 0 | `huohua325__Memslides` |
| Strict (excludes ambiguous labels) | 1/38 | 2.63% (0.47–13.49%) | 0 | `huohua325__Memslides` |

Probe-available original failure attribution (`n = 58`):
`dockerfile_defect` 38, `external_dependency` 13, `test_failure` 3,
`infra_error_timeout` 1, `no_probe` 3. All Layer A original failures
(`n = 89`): `dockerfile_defect` 66, `external_dependency` 16,
`test_failure` 3, `infra_error_timeout` 1, `no_probe` 3, ambiguous = 11.
The corrected 2 rows are described in §7.2; they changed the probe-available
denominator from 36 to 38 and the all-failure denominator from 64 to 66.

### 4.4 Secondary endpoints and sensitivity analyses

| Task A secondary endpoint | Estimate (Wilson 95% CI) | Ambiguous in denominator |
|---|---|---:|
| All `dockerfile_defect` original failures incl. no-probe — tier improvement | 24/66 = 36.36% (25.81–48.42%) | 1 |
| All `dockerfile_defect` original failures incl. no-probe — functional repair | 1/66 = 1.52% (0.27–8.10%) | 1 |
| All original failures (all categories) — tier improvement | 27/89 = 30.34% (21.76–40.54%) | — |
| All original failures (all categories) — functional repair | 1/89 = 1.12% (0.20–6.09%) | — |
| Full-sample ITT (`n = 100`) — `functional_verified` | 3/100 = 3.00% (1.03–8.45%) | — |
| Full-sample ITT — `functional_verified` or `runtime_verified` | 24/100 = 24.00% (16.69–33.23%) | — |

Tier improvement counts an original L0 failure repaired to build success, an
original L1 failure repaired to runtime success, or (for probe-available runs)
an original L2 failure repaired to `functional_verified`; it is reported
separately and is not combined with the primary endpoint.

**Per-language descriptive results (exploratory; no language ranking claim):**

| Language | n | Probe | Orig L0 pass | Orig L1 pass | Orig L2 pass (probe) | Final functional | Primary n/N | Final functional, all |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Python | 25 | 18 | 16/25 | 11/25 | 1/18 (5.56%) | 2 | 1/12 | 2/25 (8.0%) |
| Node.js | 25 | 11 | 16/25 | 9/25 | 1/11 (9.09%) | 1 | 0/7 | 1/25 (4.0%) |
| Go | 25 | 24 | 18/25 | 7/25 | 0/24 (0.0%) | 0 | 0/15 | 0/25 (0.0%) |
| Java | 25 | 7 | 7/25 | 5/25 | 0/7 (0.0%) | 0 | 0/4 | 0/25 (0.0%) |

**Root vs non-root-selected Dockerfile sensitivity (descriptive):**

| Group | n | Probe | Orig L0 pass | Orig L1 pass | Orig L2 pass (probe) | Primary n/N (95% CI) | Final functional, all |
|---|---:|---:|---:|---:|---:|---:|---:|
| Root-selected Dockerfile | 54 | 35 | 41 | 23 | 2/35 | 0/18 (0.0%; 0.0–17.6%) | 2/54 (3.7%) |
| Non-root-selected Dockerfile | 46 | 25 | 16 | 9 | 0/25 | 1/20 (5.0%; 0.9–23.6%) | 1/46 (2.17%) |

**Excluding 11 language-hint mismatches (Task A excludes 8 IDs):** remaining
`n = 92`; original L0 pass 53/92, L1 pass 28/92, L2 probe pass 2/54 (3.7%,
Wilson 1.0–12.5%); primary 1/33 = 3.03% (0.54–15.32%); final functional
3/92 = 3.26% (1.12–9.15%).

**Timeout / infra and ITT vs complete-case:** 3 timeout attempts on 3 Task A
runs (`05Huang__FullScopeTest`, `chillzhuang__SpringBlade`,
`microsoft__syntheseus`); final infra-attributed runs = 2
(`ashutosh1919__masterPortfolio` `infra_error_other`;
`chillzhuang__SpringBlade` `infra_error_timeout`). ITT functional_verified =
3.00% (3/100); complete-case excluding final infra runs (`n = 98`) = 3.06%
(3/98; 1.05–8.62%).

---

## 5. Task B — generation + repair vs pure-LLM baseline (`n = 100` paired)

### 5.1 RQ1b primary endpoint — paired `functional_verified` among probe-available (`n = 63`)

| Paired component (probe-available Layer B) | Value |
|---|---:|
| Both `functional_verified` (a) | 2 |
| Final functional, baseline not (b) | 10 |
| Final not, baseline functional (c) | 2 |
| Both not functional (d) | 49 |
| Final `functional_verified` | 12/63 = 19.05% (CI 11.2–30.4%) |
| Baseline `functional_verified` | 4/63 = 6.35% (CI 2.5–15.2%) |
| **Paired risk difference (final − baseline)** | **+12.7 pp; Newcombe 95% CI 2.2–23.9 pp; bootstrap 3.2–23.8 pp** |
| **Exact McNemar p (b + c = 12 discordant)** | **0.0386** |

The result is **borderline**: the observed +12.7 pp is below the planning MDE at
`q = 0.2` (15.8 pp; observed discordant `q = 0.1905` gives ≈15.4 pp; `q = 0.1`
→ 11.2 pp, `q = 0.3` → 19.3 pp), with only 12 discordant pairs. Discordant
pairs favoring final: `Bubble252__offer-harvester`, `av__safe-sand`,
`benjaminp__six`, `cth9191__higgsfield-api-skill`, `cylon56__ofac-naughtylist`,
`deltagreen-foundryvtt__delta-green-foundry-vtt-system`,
`miguelgrinberg__greenletio`, `networknt__json-schema-validator`,
`simdjson__simdjson-java`, `strawberry-graphql__strawberry-orm`. Favoring
baseline: `Sharknia__nolog`, `kjkrol__goke`.

### 5.2 Co-secondary endpoints

| Co-secondary (`n = 100`) | Final | Baseline | a/b/c/d | Risk difference | Newcombe 95% CI | Exact McNemar p |
|---|---:|---:|---|---:|---:|---:|
| All-100 `functional_verified` | 12/100 (12.0%) | 4/100 (4.0%) | 2/10/2/86 | +8.0 pp | 1.3–15.6 pp | 0.0386 |
| All-100 L0 build success | 74/100 (74.0%) | 52/100 (52.0%) | 47/27/5/21 | +22.0 pp | 11.6–31.7 pp | 0.0001 |
| All-100 L1 runtime success | 71/100 (71.0%) | 37/100 (37.0%) | 32/39/5/24 | +34.0 pp | 22.3–44.2 pp | <0.0001 |

**Final status distributions (`n = 100` each):**

| Status | Final | Baseline |
|---|---:|---:|
| `functional_verified` | 12/100 (12.0%; 7.00–19.81%) | 4/100 (4.0%; 1.57–9.84%) |
| `runtime_verified` | 26/100 (26.0%; 18.40–35.37%) | 10/100 (10.0%; 5.52–17.44%) |
| `build_only` | 36/100 (36.0%; 27.27–45.76%) | 38/100 (38.0%; 29.10–47.79%) |
| `failed` | 26/100 (26.0%; 18.40–35.37%) | 48/100 (48.0%; 38.46–57.68%) |

Probe coverage in Layer B is 63/100 (63.0%; Wilson 53.2–71.8%); the 37
no-probe repositories are counted not functional in all-100 analyses and
reported separately.

**Per-language exploratory breakdown (probe-available paired; small n, no ranking claim):**

| Language | Repos | Probe-available | Final functional (probe) | Baseline functional (probe) | Paired probe result |
|---|---:|---:|---:|---:|---|
| Python | 25 | 14 | 6/14 (42.86%) | 0/14 (0.0%) | b=6, c=0; +42.9 pp (12.4–67.4); p=0.031 |
| Node.js | 25 | 14 | 2/14 (14.29%) | 1/14 (7.14%) | b=2, c=1; +7.1 pp (−20.3–34.1); p=1.000 |
| Go | 25 | 24 | 2/24 (8.33%) | 3/24 (12.5%) | b=0, c=1; −4.2 pp (−18.3–7.9); p=1.000 |
| Java | 25 | 11 | 2/11 (18.18%) | 0/11 (0.0%) | b=2, c=0; +18.2 pp (−10.8–47.7); p=0.500 |

### 5.3 ITT vs complete-case and timeout sensitivity

| Analysis (probe-available, `n = 63` unless noted) | n | Final vs baseline | Discordant | Risk difference | Newcombe 95% CI | McNemar p |
|---|---:|---|---|---:|---:|---:|
| Primary probe-available (ITT) | 63 | 12/63 vs 4/63 | b=10, c=2 | +12.7 pp | 2.2–23.9 pp | 0.0386 |
| Complete-case (exclude final infra runs; 13 pairs excluded) | 56 | 11/56 vs 4/56 | b=9, c=2 | +12.5 pp | 1.1–24.6 pp | 0.0654 |
| Timeout sensitivity (exclude any-timeout pairs; 16 pairs excluded) | 55 | 11/55 vs 4/55 | b=9, c=2 | +12.7 pp | 1.1–24.9 pp | 0.0654 |
| Excluding Layer B language-hint mismatches (3 IDs) | 62 | 12/62 vs 4/62 | b=10, c=2 | +12.9 pp | 2.2–24.3 pp | 0.0386 |

Complete-case excludes repository pairs where either arm's final primary
attribution is `infra_error_timeout` or `infra_error_other`. Timeout sensitivity
excludes any pair where either arm had any 600 s build-timeout attempt. ITT
retains all runs; neither sensitivity changes the direction of the estimate.

---

## 6. No-KG ablation (pre-registered 50-repository subset, seed `20261224`)

| Arm (`n = 50` subset) | Functional | Runtime | Build-only | Failed | Functional (probe, `n = 35`) | L0 pass | L1 pass |
|---|---:|---:|---:|---:|---:|---:|---:|
| Pure-LLM baseline | 2 | 5 | 19 | 24 | 2/35 (5.71%) | 26/50 | 18/50 |
| Repair without KG | 7 | 10 | 22 | 11 | 7/35 (20.0%) | 39/50 | 37/50 |
| Repair + KG (final) | 7 | 10 | 19 | 14 | 7/35 (20.0%) | 36/50 | 35/50 |

| Paired comparison | n | First vs second | a/b/c/d | Risk difference | Newcombe 95% CI | Exact McNemar p |
|---|---:|---|---|---:|---:|---:|
| KG final vs baseline (probe) | 35 | 7 vs 2 | 1/6/1/27 | +14.3 pp | −0.5–29.9 pp | 0.1250 |
| No-KG vs baseline (probe) | 35 | 7 vs 2 | 2/5/0/28 | +14.3 pp | 2.5–28.6 pp | 0.0625 |
| **KG final vs no-KG (probe)** | 35 | **7 vs 7** | 5/2/2/26 | **0.0 pp** | −12.2–12.2 pp | **1.0000** |
| KG final vs baseline (all 50) | 50 | 7 vs 2 | 1/6/1/42 | +10.0 pp | −0.5–21.9 pp | 0.1250 |
| No-KG vs baseline (all 50) | 50 | 7 vs 2 | 2/5/0/43 | +10.0 pp | 1.5–21.0 pp | 0.0625 |
| KG final vs no-KG (all 50) | 50 | 7 vs 7 | 5/2/2/41 | 0.0 pp | −9.1–9.1 pp | 1.0000 |

**No effectiveness claim for the KG.** The KG is a provenance-first repair
knowledge base; in this underpowered 50-repository ablation (`n_probe = 35`)
KG and no-KG tied at 7/35 functional (0.0 pp, exact McNemar p = 1.0). The
validation/repair loop itself is associated with the improvement over the
one-shot baseline, but this secondary ablation cannot isolate a KG effect.
Language composition of the subset: Python 12 (8 probe), Node.js 12 (8), Go 13
(12), Java 13 (7).

---

## 7. Failure attribution, audit, timeouts, and anomalies

### 7.1 Run-level failure attribution (mutually exclusive, 350 runs)

| Arm | n | `dockerfile_defect` | `external_dependency` | `test_failure` | `infra_error_timeout` | `infra_error_other` | `no_probe` | `none_verified` | Ambiguous | Audited | Auto |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| taskA | 100 | 50 | 10 | 5 | 1 | 1 | 30 | 3 | 9 | 76 | 24 |
| taskB_final | 100 | 32 | 4 | 10 | 7 | 1 | 34 | 12 | 12 | 45 | 55 |
| taskB_baseline | 100 | 67 | 4 | 2 | 8 | 0 | 15 | 4 | 9 | 68 | 32 |
| taskB_no_kg | 50 | 23 | 0 | 3 | 1 | 0 | 16 | 7 | 5 | 22 | 28 |
| **All** | **350** | **172** | **18** | **20** | **17** | **2** | **95** | **26** | **35** | **211** | **139** |

`no_probe` is a coverage category (no L2 probe detected, including genuine
zero-test executions and the 9 probe false-negative anomalies below), not a
failure; `none_verified` marks `functional_verified` non-failure runs.
Attribution combines deterministic evidence rules with audited manual labels;
every row records evidence, rationale, category/subcategory, and
`audited`/`ambiguous` flags in
[`evaluation/failure_attribution.csv`](../evaluation/failure_attribution.csv).
Pre-registered audit coverage: all Layer A non-functional final runs (76), all
L0/build failures (117), and a stratified random 50-run sample of Layer B
L1/L2 failures, totaling 211 audited runs; all 89 Task A original attempt-1
failures were separately audited. The remaining 46 Task B `build_only`
failures and all non-failures are auto-classified with documented rules.

### 7.2 Attribution corrections and second check

- **Corrected rows (2):** during the second check, the original attempt-1 attribution of
  `taskA::RazureSOFT__0KAY` and `taskA::box__mojito` was corrected from
  `no_probe/zero_tests_executed` to `dockerfile_defect/missing_runtime`
  (`ambiguous=false`): their original attempt-1 evidence is `sh: python: not
  found` and a missing runtime package, respectively. Final-round labels remain
  `no_probe`; frozen outcomes/statuses are unchanged. This correction changed
  the probe-available original `dockerfile_defect` denominator from 36 to 38
  (RQ1a primary 1/38 = 2.63%) and the all-original-failure denominator from 64
  to 66 (tier improvement 24/66 = 36.36%).
- **Boundary case:** `taskA::traccar__traccar` final remains
  `dockerfile_defect/entrypoint_or_runtime_tool_defect`, `ambiguous=false`
  (the ENTRYPOINT/runtime-probe incompatibility is classified as a Dockerfile
  defect under the rubric); marking it ambiguous would change only the
  ambiguous count 35 → 36 with no effect on endpoints.
- **Second-check package:** 76 deduplicated rows = 43 random rows (20.38% of
  211; seed `20261224`, one additional deterministic draw with seed `20261225`)
  + all 35 ambiguous final rows + 2 corrected rows (4 overlaps; deduplicated).
  The 76-row evidence/log-excerpt inspection with raw-log spot checks of key rows
  reported no further changes: all 76 rows have `log_excerpt`/`evidence`/
  `log_refs` (519 log references, 0 missing). The earlier manifest-level check
  of the 42-row random sample also found no additional misclassifications.
  Raw logs are not shipped in the public artifact; the package records
  `log_refs` for independent re-checking. See
  [`evaluation/second_check/`](../evaluation/second_check/README.md).

### 7.3 L2 probe false-negative anomalies (9 runs, frozen `build_only`)

The frozen validator's no-tests heuristic has 9 false negatives: real tests ran
and passed, but a "zero tests" substring matched a version string
(`0 test` in `1.0.0 test`) or one package's `[no test files]`. Frozen statuses
remain `build_only` and are **not** counted as functional in primary analyses.

| Run key | Arm | Frozen status | Reason |
|---|---|---|---|
| `taskA::yassineelidrissi__uploadex` | taskA | `build_only` | 88/88 Jest tests passed; heuristic matched `0 test` in version string `1.0.0 test` |
| `taskB_baseline::awnumar__memguard` | taskB_baseline | `build_only` | `go test ./...` packages passed; matched `[no test files]` in one package |
| `taskB_baseline::minio__madmin-go` | taskB_baseline | `build_only` | `go test ./...` packages passed; matched `[no test files]` in one package |
| `taskB_final::GiGurra__boa` | taskB_final | `build_only` | `go test ./...` packages passed; matched `[no test files]` in one package |
| `taskB_final::filecoin-project__go-jsonrpc` | taskB_final | `build_only` | `go test ./...` packages passed; matched `[no test files]` in one package |
| `taskB_final::kjkrol__goke` | taskB_final | `build_only` | `go test ./...` packages passed; matched `[no test files]` in one package |
| `taskB_final::minio__madmin-go` | taskB_final | `build_only` | `go test ./...` packages passed; matched `[no test files]` in one package |
| `taskB_no_kg::GiGurra__boa` | taskB_no_kg | `build_only` | `go test ./...` packages passed; matched `[no test files]` in one package |
| `taskB_no_kg::filecoin-project__go-jsonrpc` | taskB_no_kg | `build_only` | `go test ./...` packages passed; matched `[no test files]` in one package |

**Post-hoc descriptive sensitivity only (frozen primary unchanged):** if these 9
runs were counted as passing, Task A original L2 functional would be 3/60
(5.0%; Wilson 1.71–13.70%) and final `functional_verified` 4/100 (4.0%;
1.57–9.84%) with RQ1a unchanged at 1/38 (2.63%); Task B probe-available paired
result would be final 16/63 vs baseline 6/63 (a=4, b=12, c=2, d=45), risk
difference +15.9 pp (Newcombe 4.8–27.3 pp), exact McNemar p = 0.0129. These
numbers are not the primary results and do not alter any frozen status.

### 7.4 Build timeouts and rate-limit accounting

**600 s build timeouts: 47 attempts on 32 runs** (17 runs with final category
`infra_error_timeout`):

| Arm | Timeout runs | Timeout attempts | Timeout-run final statuses | Final `infra_error_timeout` runs |
|---|---:|---:|---|---:|
| taskA | 3 | 3 | build_only 1, failed 2 | 1 |
| taskB_final | 15 | 25 | build_only 2, failed 11, runtime_verified 2 | 7 |
| taskB_baseline | 8 | 8 | failed 8 | 8 |
| taskB_no_kg | 6 | 11 | build_only 1, failed 4, functional_verified 1 | 1 |
| **All** | **32** | **47** | build_only 4, failed 25, functional_verified 1, runtime_verified 2 | **17** |

All 350 runs remain in ITT; timeout attempts are failures unless the run later
reached a passing outcome. Complete-case and timeout sensitivity are reported in
§4.4 and §5.3. All timeout logs were checked for Dockerfile error markers;
clear Dockerfile errors stay `dockerfile_defect` even if a later round timed
out.

**Rate limits:** 0 true HTTP 429 events across all 350 runs; no stop-rule
trigger. Two regex false positives were documented: `taskA::eschizoid__kpipe`
(registry 5xx matched an apt timestamp; one automatic retry; actual failure was
a Gradle task-path Dockerfile defect; token totals reconcile via `llm.jsonl`)
and `taskB_final::enonforetsam__lukis-community` (Cargo timestamp `0.429`
matched `http_429`; actual failure was missing python for a unittest probe).

---

## 8. Cost accounting

Cost estimates use official V4.1-Flash pricing (off-peak cache-miss input
$0.15/M and output $0.60/M; peak $0.30/$1.20; cache-hit input $0.003–0.006/M)
with the actual prompt/cache-hit/cache-miss/completion token split from
`llm.jsonl` (all attempts, 1,245 calls). Completion tokens include 4,697,190
reasoning tokens.

| Arm | Runs | LLM calls | Prompt | Cache hit | Cache miss | Completion | Total tokens | Wall s | Build s | Functional | Tokens / functional success | API cost estimate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| taskA | 100 | 218 | 331,611 | 6,528 | 325,083 | 1,417,279 | 1,748,890 | 38,716.6 | 24,453.4 | 3 | 582,963 | $0.90 off-peak / $1.80 peak |
| taskB_final | 100 | 475 | 1,685,220 | 357,999 | 1,327,221 | 1,803,204 | 3,488,424 | 59,545.5 | 42,380.6 | 12 | 290,702 | $1.28 off-peak / $2.56 peak |
| taskB_baseline | 100 | 302 | 1,417,424 | 343,412 | 1,074,012 | 885,579 | 2,303,003 | 21,034.2 | 14,432.8 | 4 | 575,751 | $0.69 off-peak / $1.39 peak |
| taskB_no_kg | 50 | 250 | 848,309 | 107,897 | 740,412 | 998,265 | 1,846,574 | 29,566.0 | 19,613.9 | 7 | 263,796 | $0.71 off-peak / $1.42 peak |
| **All** | **350** | **1,245** | **4,282,564** | **815,836** | **3,466,728** | **5,104,327** | **9,386,891** | **148,862.3** | **100,880.6** | **26** | **361,034** | **$3.59 off-peak / $7.17 peak** |

Total API cost is approximately **$3.59 (off-peak) to $7.17 (peak)** for 350
runs; per `functional_verified` run the aggregate is ≈361k tokens, ≈5,726 s
wall time, and $0.14–0.28. Per-success figures are aggregate arm totals divided
by the number of `functional_verified` runs in that arm.

---

## 9. Limitations and threats to validity

- **Single model, single run.** All runs use one model snapshot
  (`deepseek-flash`, one run per repository per condition, fixed clean Docker
  environment). No cross-model or stochastic variance study is reported.
- **Non-uniform, language-skewed sample.** The 200 repositories are a seeded
  multi-stage star-band-stratified sample (no inverse-probability weighting; no
  frame-unbiased claim). Only four languages are covered; probe availability is
  skewed (Go 24/25 vs Java 7/25 in Layer A and 11/25 in Layer B); no inference
  to all GitHub Java repositories or to average repositories is claimed.
- **Shallow L2 probes.** `functional_verified` means repository tests ran and
  passed inside the image — not full application correctness; L1 runtime smoke
  is weak; original Dockerfiles may require external services or credentials.
- **600 s build timeout.** The cap may disadvantage heavy Java/Python
  repositories; it is identical across arms, 47 attempts/32 runs timed out, and
  ITT retains them while sensitivity analyses exclude persistent infra pairs.
  Complete-case (`p = 0.0654`) and timeout-sensitivity (`p = 0.0654`) estimates
  for Task B no longer meet 0.05; the primary result is borderline
  (`p = 0.0386`).
- **KG contribution not established.** The no-KG ablation (`n = 50`, 35 probe)
  is underpowered and tied (7 vs 7; 0 pp, p = 1.0). The KG is
  provenance-first and audited for provenance/evidence and overlap, not
  claimed to be effective.
- **Frozen validator heuristic limitation.** 9 runs had real tests pass but
  were marked `build_only` by the no-tests heuristic; statuses remain frozen
  and post-hoc sensitivities are descriptive only (§7.3). The public v0.1.0
  tool retains the frozen behavior for reproducibility.
- **Attribution subjectivity.** Failure attribution combines deterministic
  evidence rules with audited manual labels; 35 final runs are flagged
  ambiguous; the rubric has no separate upstream-source category, so some
  source-vs-Dockerfile boundary cases (e.g., config/dependency boundaries) are
  flagged ambiguous.
- **No agent baseline or user study.** No comparison against agent-based
  Dockerfile generation, no human user study, and no claim of external
  adoption (research prototype, no external users).
- **Task A repair is low-yield.** Functional repair among audited
  `dockerfile_defect` failures is 1/38 (2.6%); most gains are build/runtime
  tier improvements (24/66 = 36.4%). The estimate is low-powered and
  denominator-sensitive.
- **Trial runs retained.** 15 pre-registered outcome-blind stress-trial runs
  (extreme/heavy anchors, not representative) remain in the full dataset.

---

## 10. Artifacts and reproducibility

| Artifact | Path |
|---|---|
| Frozen 200-repository manifest (200 rows, SHA-256 `8d1941a0…711a`) | [`evaluation/manifest_selected.jsonl`](../evaluation/manifest_selected.jsonl) |
| Aggregate analysis summary and provenance | [`evaluation/summary.json`](../evaluation/summary.json) |
| Task A / Task B / no-KG endpoint files | [`evaluation/taskA.json`](../evaluation/taskA.json), [`evaluation/taskB.json`](../evaluation/taskB.json), [`evaluation/no_kg.json`](../evaluation/no_kg.json) |
| Key result tables | [`evaluation/tables.md`](../evaluation/tables.md) |
| Per-run failure attribution (350 rows) | [`evaluation/failure_attribution.csv`](../evaluation/failure_attribution.csv) |
| Audit coverage and second-check manifest | [`evaluation/audit_manifest.json`](../evaluation/audit_manifest.json) |
| Second-check package (76 rows) | [`evaluation/second_check/README.md`](../evaluation/second_check/README.md), [`evaluation/second_check/second_check_rows.csv`](../evaluation/second_check/second_check_rows.csv) |
| Artifact guide | [`evaluation/README.md`](../evaluation/README.md) |

Analysis script SHA-256: `analyze_eval.py` =
`9bed562dc320112fae110967e25584377b28296b3f18f9d98693eff2c43359f7`;
`attribute_failures.py` =
`18469314d5a4f609a7f0f6533993a6d8351b2d14492543069e70f17c400d4f29`.
The experiment snapshot is `2026-12-23T01:27:16Z`; the frozen manifest was not
modified after the main runs, and the analysis was read-only on run artifacts.
