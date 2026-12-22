# Ankara candidate validation

Base 71865f902e921f60e40fdc6f420031db6b065bfc. The objective was to measure how synthetic survey assumptions change simulated placements and separately test whether prior program counts predict later counts. Follow the [handover](ankara_candidate_validation_handover.md) for exact dependencies, inputs, commands and artifact locations.

## Computational experiment

The offline runner regenerates seed 42 V2 demographics, academic scores and ranks, economic circumstances and intelligence profiles from the preparation package and local evidence. It pairs by candidate ID and checks home province 06, demographics, academics and circumstances across arms. Pinned input checks include donor answer and economic manifest hashes, registry bytes and normalized guide contents. Aggregate constraints provide partial demographic support. They cannot establish the joint distribution of Ankara residents' scores, finances, mobility and choices.

The original priorities form the control. Survey seed 20261222 assigns rounded broad-field totals and samples non-self answer blocks from 100 synthetic ChatGPT donors. The probability of restricting the donor pool to the same budget band is 0, 0.5 or 1. Q1 points become weights, Q2 supplies ranked interests, Q3 and Q4 encode location and language, and Q5 through Q8 supply ordinal behavior proxies. Broad social and humanities interests are split randomly. Unspecified interest can remain unresolved. The [survey report](ankara_survey_step2.md) documents assumptions. Persona IDs provide linkage. Offline runs use archived donors without invoking live MatrAIx or a paid provider. The existing external runtime remains a separate integration.

Method A ranks catalog choices using candidate preferences and program features. The stabilized July 2026 experimental registry excludes specialist options and unknown tuition under the selected policy. The service serializer and V2 adapter pass ordered lists to run_placement with preference generation disabled. The bridge assumes diploma eligibility and no need grant. The checker verifies submitted and consumed list hashes, eligibility, capacity and persisted engine invariants. This tests hypothetical rules only. See [placement analysis](ankara_placement_step3.md) for detailed denominators.

| Arm | Placed / 1,000 | Changed assignments vs control | Seat use / 860 |
|---|---:|---:|---:|
| Original | 343 | 0 | 39.88% |
| Independent | 366 | 465 | 42.56% |
| Mixed | 372 | 473 | 43.26% |
| Conditional | 369 | 478 | 42.91% |

Each arm produced 987 nonempty lists and 285,704 compatible pairs. The mixed arm gained 135 placements and lost 106 among previously placed candidates. Net gains conceal extensive reassignment. No arm was selected for real-world use.

The Step 5 replay matched all 24 persisted cohort, answer, preference, bridge, configuration and placement files byte for byte. The four-arm replay used 35.01 seconds elapsed, 28.05 CPU seconds and 283.0 MiB peak working set on Windows. The earlier run took 85.55 seconds and peaked at 282.7 MiB. These are single-process measurements excluding subsequent analyses. A 10,000-person run was outside the supported fixed 1,000-person input and checker contract. Scaling needs a new evidence-linked cohort and quota design.

## Retrospective aggregate prediction

The **2024 holdout was previously examined**. The [historical report](ankara_historical_step4.md) documents OSYM guides, administrative extracts, matching and exclusions. The target is general-track placements at Ankara campuses from all origins. The simulation instead follows Ankara residents under scaled 2026 capacities. No valid conversion between these populations was available.

The training set contains 4,969 matched program-years from 2019, 2020, 2021 and 2023. The 2022 outcomes supply lags only. Positive guide quotas, prior rank and prior-year counts supply numeric features alongside university, level and score type. The model uses log transforms for rank and prior counts, lag fill and an availability flag. Training-only median imputation, missingness indicators, standardization and one-hot encoding precede ridge regression on fill ratio (alpha 10, LSQR). The pooled baseline divides total training placements by total training quota. Lag uses the previous fill ratio with pooled fallback. Quota assumes full occupancy. Rates are multiplied by current quota and rounded, with negative ridge rates floored at zero. There was no holdout recalibration.

| Model | Total predicted | MAE | RMSE | Mean signed error | WAPE |
|---|---:|---:|---:|---:|---:|
| Quota | 58,293 | 0.9334 | 4.4649 | +0.3547 | 2.47% |
| Pooled | 57,280 | 1.5389 | 5.3076 | -0.3070 | 4.08% |
| Lag | 58,671 | 0.7858 | 3.8386 | +0.6016 | 2.08% |
| Ridge | 57,971 | 1.5526 | 4.7523 | +0.1444 | 4.12% |

Observed total was 57,750 over 1,531 programs. MAE averages absolute count errors, RMSE emphasizes large errors, signed error uses prediction minus observation and WAPE divides summed absolute errors by total observations. Lag minimized MAE despite overpredicting by 921. Expanded-campus lag MAE rose to 1.0731.

Freeze restricts outcome queries to pre-2024 years, enforces year-minus-one references and unique keys, and binds inputs, fitted parameters and predictions to a receipt before scoring joins labels. Step 5 reproduced receipt 3863c2d61f4a73572b8e2bc2d8034cd0aa1f82f4e2db25c4eb29af64c524c226. No direct test-label use was identified in fitting. Registry membership reflects 2026 survival and guide vintages are uncertain. Prospective leakage freedom cannot be certified.

## Scientific boundary and next steps

Computational replay passed. Demographic realism has partial aggregate evidence. Aggregate predictive accuracy is descriptive for one known year. Integrated prediction and individual behavioral accuracy remain unvalidated. The independent survey template has zero respondents. Acquire consented choices, dated all-origin applicant and finance data, contemporaneous catalogs and immutable guide versions. Preregister multiple seeds, baselines and metrics before an independently held future cycle.

## Regression evidence

Step 1 Python had 1,073 passes, five failures, 76 skips and one setup error. Step 5 had 1,096 passes, seven failures, 76 skips, 11 passing subtests and no setup errors in 563.24 s. The population rename error cleared. The SQLite and Git ignore failures passed under the checkout owner. Git Bash then reproduced the baseline societytwin import failure. The other four baseline failures concern optional QLoRA training, torch, transformers and tokenizers. Retries are separate from suite totals.

Focused candidate, API, survey, Method A, placement, leakage and forecasting tests had 114 passes and eight skips in 176.70 s. Seven skips require optional fixtures and one requires the upstream MatrAIx runtime. The 100 and 1,000 profile archive checks passed.

Vitest initially had 160 passes and three failures including two timeouts. With one worker and a 30 s timeout, 162 passed and one failed. The expected Candidates v2 label still reads Candidates. Step 1 had 158 passes and five failures, with the same label failure after targeted retry. Production Next build and TypeScript passed both times.

Playwright on Windows Chrome had 19 passes, four failures and nine blocked by serial ordering. All nine passed separately with fresh fixtures. The same four failures as Step 1 involve the historical card, sidebar label, Catalog source selector and keyboard skip link. No new persistent regression was identified. The suite remains red. No tests were weakened.
