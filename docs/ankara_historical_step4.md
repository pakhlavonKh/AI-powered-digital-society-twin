# Step 4 • Ankara historical evaluation and validation scorecard

## Decision

The previous-year fill ratio applied to current quota had the lowest program MAE on the previously examined 2024 holdout. All four specifications reproduced the supplied predictions exactly. Expanding coverage beyond the registry's 2026-active subset increased lag MAE from 0.7858 to 1.0731. This limits generalization even within Ankara. The available evidence cannot identify the predictive accuracy of the integrated simulation. No simulated arm was fitted, selected, scaled or scored against 2024.

## Validation architecture

| Claim | Status | Supporting evidence and boundary |
|---|---|---|
| Candidate population realism | Partially validated | Pinned aggregate evidence and 1,000 paired profiles. Ankara-specific joint distributions, mobility and finances remain unsupported. |
| Synthetic survey consistency | Validated | All three synthetic arms met the rounded broad-field targets and preserved IDs, circumstances, academics and demographics. Answers mapped to the stored weights and interests. |
| Placement algorithm correctness | Validated | Within the implemented hypothetical rules, replay, ordered-list hashes, eligibility, quotas, invariant checks and regression fixtures passed. Official ÖSYM equivalence is outside this check. |
| Historical aggregate forecasting accuracy | Partially validated | Four models reproduced a known temporal holdout with a separate expanded-campus sensitivity check. Snapshot survivorship, one test year and uncertain vintage limit external validity. |
| Integrated simulation predictive accuracy | Not validated | Historically comparable candidate frame, catalog, costs and choices missing. No defensible 2024 simulation prediction. |
| Individual human preference accuracy | Not validated | Real-survey template contains zero respondents. Neither donor draws nor published aggregate studies establish individual predictive accuracy. |

Track A checks the two persisted Step 3 runs. It compares cohorts, answers, bridge records, preferences, configurations and placement bundles byte for byte, and checks the engine's fixed-list invariants. Each arm contains 1,000 Ankara-origin profiles with 987 nonempty lists. The three synthetic arms use 100 ChatGPT donors. This replay tests computational consistency. Track B learns from historical program-level administrative counts. It has no survey or placement inputs. Track C is blocked pending independently collected, consented preference observations with reliable sampling, timing and origin information. The executable track checker refuses to score a populated template without independent provenance review. tracks.json keeps the results separate.

## Sources, unit of observation and provenance

The empirical target is the reported number placed on the **genel** track in one program in one admission year at an Ankara physical campus, across all origins. It does not count Ankara residents applying anywhere, individual choices, or subsequent enrollment. The registry also includes Ankara campuses of institutions headquartered elsewhere. The broader guide includes Northern Cyprus (KKTC) programs. Keep geography explicit.

* The [ÖSYM 2024 guide](https://dokuman.osym.gov.tr/pdfdokuman/2024/YKS/TERCIH/tkilavuz_02082024.pdf) records the preference window from 25 July through 4 August. ÖSYM published [placement statistics and Tables 3 and 4](https://www.osym.gov.tr/2024yks-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler) and [announced results](https://www.osym.gov.tr/2024yks-yerlestirme-sonuclari-aciklandi). The 2024 guide rows cite tablo3_25072024d.xls and tablo4_25072024d.xls. Original publication timestamps and byte fidelity for every historical spreadsheet were not independently verified. Local files are derived extracts. No dataset-specific redistribution grant was established. Retain extracts and derived row-level files locally pending source-by-source permission review.
* Koray's tuik_province_data/osym/ contains ankara_kilavuz_preplacement_2019_2026.csv, ankara_programs_2019_2026_validated.csv and ankara_admissions_tracks_2019_2026_validated.csv. The 10,301 guide rows span 2019, 2020, 2021, 2023, 2024 and 2026. No 2022 or 2025 guide is present. Annual program and track files span 2019–2026. All 13,939 program-year keys and 22,648 program-year-track keys are unique. There are 13,939 general-track records. No duplicate guide year-code keys were found. Official Ankara-campus program counts by year are 1,599, 1,525, 1,602, 1,641, 1,695, 1,751, 1,855 and 1,814.
* data/processed/university/university.sqlite3 uses only verified snapshot sha256:e0e6cbb3e91e4a9dce26dde346f1d8af518cc97f682f65bb13887e96ac96aada, retrieved 2026-09-01 and imported 2026-11-30. Excluded the legacy workbook snapshot. Checked database and LF-normalized guide hashes against Step 1. The importer in src/societytwin/university/osym_importer.py selects general-track quota and placed counts for programs active in 2026 with matching historical institution, degree and score type. It excludes some closed or changed programs. The registry has 1,025, 1,212, 1,308, 1,387, 1,438, 1,531, 1,638 and 1,814 records by year from 2019. No null quota or placed count was found in that snapshot.
* Join admission year and nine-digit string program_code. SQLite program_id and university_id are internal snapshot keys. Use official institution names for reporting. The guide's university_name_kilavuz supplies the categorical predictor. Twelve sponsored rows under a ministry heading explain 23 guide labels versus 22 official institutions. Across the raw panel 12 distinct codes changed institution, degree or score-type identity, 194 changed title and 31 changed scholarship tier. Text changes can reflect renaming. None of the 1,531 matched codes changed the three identity fields across the panel. Code reuse remains a risk. The repository's historical exclusion-row counts and distinct affected codes are different units.
* The primary join agrees with raw general-track quota and placed for all 4,969 training and 1,531 scored rows. In 227 scored rows, recorded placements exceed general quota. Preserve the reported counts. The local overplacement audit discusses rollover, but the mechanism for each row is not established here. No summing special tracks, capping targets, or treating missing counts as zero.
* DST_Ankara_Historical_Train_Test.zip SHA-256 a5ad28f0fa969e3dc7cd18ad9031c1d6f69483fd5559c45e9b878a116a443e6b. The archive was used for specification and post-freeze reconciliation. Fresh data loading and fitting use repository files. All program-year labels and all 7,240 integer predictions matched the reference. Tiny log-feature representation differences did not change any predictions.

## Chronology, predictors and learned parameters

| Year | Positive guide rows | Training rows | Role |
|---|---:|---:|---|
|2019|1636|1022|Fit|
|2020|1567|1207|Fit|
|2021|1655|1303|Fit|
|2022|Unavailable|0|Outcome lag for 2023 only|
|2023|1751|1437|Fit and lag for 2024|
|2024|1810|0|Predict all, score 1531 primary matches|

The protocol uses one previously inspected temporal holdout. The original benchmark was known in Step 1. No tuning, cross-validation, neural network, provider call or survey selection was performed. With any future tuning, use expanding windows entirely inside training before a new lockbox is opened.

* General quota is the positive preplacement_genel_quota from the same year's guide. The quota rule predicts that count. The historical mean rule multiplies it by total training placements divided by total training general seats, 0.9821095335. This is a quota-weighted rate.
* The package's lag rule multiplies current quota by the same code's immediately preceding placed/quota ratio, with the training global rate as fallback. It is not a raw copy of last year's count. Nine seen test programs lack a usable immediate lag. In total 94 matched test rows have no lag. The training set has 1,379 missing prior outcomes and 741 missing log ranks. The 2024 guide has 207 missing prior ranks before matching.
* Ridge predicts placed divided by general quota, using quota, log(1 + prior success rank) with explicit prior-year reference, log(1 + prior placed), prior fill ratio, prior-availability flag, guide university, degree and score type. Missing numeric values use training medians and missingness indicators, followed by training standardization. One-hot categories are learned in training and unseen categories ignored. Ridge learns coefficients and intercept with fixed alpha 10 and LSQR. Negative fitted rates clip to zero. All predictions round to nearest integer with ties to even. Above-quota counts are permitted. Program code, year, title, filename and lag year are keys or audit metadata. No target-year outcome rank, placement count, realized quota, tuition or field label enters the model.

## Forecast results

Errors are prediction minus observation. MAE and RMSE are in students per reporting unit. Bias is mean signed error. WAPE is 100 times total absolute error divided by total observed placements, undefined at zero. Totals compare matched programs only.

| Model | MAE | RMSE | WAPE | Bias | Predicted | Observed |
|---|---:|---:|---:|---:|---:|---:|
|Quota|0.9334|4.4649|2.4745%|+0.3547|58,293|57,750|
|Historical mean|1.5389|5.3076|4.0797%|−0.3070|57,280|57,750|
|Prior fill lag|0.7858|3.8386|2.0831%|+0.6016|58,671|57,750|
|Ridge|1.5526|4.7523|4.1160%|+0.1444|57,971|57,750|

Ridge's smaller total bias masks opposing errors. It has worse program MAE than all three simple rules. For uncertainty, resampling the 22 official universities as clusters 2,000 times with seed 42 gives descriptive 2.5th–97.5th percentile MAE ranges of 0.582–1.338 for quota, 1.099–2.056 for mean, 0.480–1.245 for lag and 1.180–1.982 for Ridge. These conditional ranges do not quantify future-year, data-vintage or sampling-frame uncertainty. There is only one historical holdout year.

| Group | N | Quota MAE | Mean MAE | Lag MAE | Ridge MAE |
|---|---:|---:|---:|---:|---:|
|Code seen in training|1445|0.9384|1.5571|0.7599|1.4360|
|Code absent in training|86|0.8488|1.2326|1.2209|3.5116|
|First appearance in raw panel|85|0.8471|1.2235|1.2235|3.5412|
|Ankara omissions only|220|2.5818|3.0727|3.0727|3.5636|
|Expanded Ankara campus frame|1751|1.1405|1.7316|1.0731|1.8053|

One unseen training code has 2023 history. The 85 first appearances are relative to 2019–2023 coverage. Quota has the lowest error on the 86 unseen codes, where Ridge WAPE reaches 14.20%. No post-test subgroup model switch was applied.

**Selection audit.** Of the 279 unmatched guide rows, 59 are KKTC and 220 are Ankara programs outside the snapshot match. All 220 have raw general outcomes totaling 7,935 and lack a registry lag. The post-freeze sensitivity analysis uses exactly the same predictions for all 1,751 Ankara rows. Actual placements total 65,685 versus 66,874 for lag, WAPE 2.8606%. This widened scoring frame does not repair the 2026-conditioned training and lag data. The narrower result should not be advertised as citywide performance.

| Aggregation of matched counts | Quota MAE | Mean MAE | Lag MAE | Ridge MAE |
|---|---:|---:|---:|---:|
|22 official universities|61.95|89.18|43.23|51.95|
|12 field groups including unknown|79.08|126.17|80.08|103.08|

For example, lag error was +3 for Ankara University, +29 for Gazi and +8 for Hacettepe. Engineering was overpredicted by 585 in aggregate. The existing Method A title mapper was used only after prediction. Its unknown group contains 413 programs and 17,471 placements. Fields are descriptive proxies, not official classifications. Use official_university_errors.csv for canonical totals. university_errors.csv and within_university.csv preserve the guide's 23 original labels. The field and program files include signed residuals. metrics.json and source_audit.json provide RMSE, bias, WAPE, totals and coverage diagnostics.

## Leakage audit and simulation feasibility

The fit stage selects only registry years 2019–2023. Each lag lookup uses year minus one. Tested guards reject wrong years, duplicate keys, injected outcome columns, invalid lag provenance, unexpected vintages and changed artifacts. Numeric transforms and categorical vocabulary are fitted before the test feature frame is passed to predict. The freeze stage writes all 1,810 predictions, train rows, model state, versions, policy and hashes. Scoring requires a separately retained receipt and verifies the frozen files before querying 2024 labels. Hashing the full pinned SQLite file for provenance does not supply its held-out values to the predictor. This is a reproducible audit boundary, not an independent label custodian or blind evaluation. The source audit is a later evaluation-only step.

The release dates of every input cannot be proven from the archived extracts. The importer uses future survival and identity, including when constructing historical lags. The protocol explicitly marks prospective use false. A true prospective replay needs dated, immutable guide revisions and a contemporaneous program panel reconstructed without future joins. Later 2025 and 2026 outcomes are already in the registry and project evidence. A 2025 guide is absent and 2026 helped define the registry and synthetic survey. Neither is certified unseen. Reserve a future unreleased cycle with independent custody.

| Historical requirement | Evidence and decision |
|---|---|
|Population and achievement|National applicants and binned scores exist from 2019. The Ankara-specific joint distribution of origin, cohort status, score types, rank, school background and finances is missing. Current V2 also uses later entrant and graduate evidence.|
|Programs and capacity|2024 guide quotas, titles, score types and special-condition codes exist. The active service catalog and quota scaling target a 2026 experiment. 860 simulated seats for 1,000 Ankara residents have no established scaling to the all-origin 2024 target.|
|Finance and awards|Historical program names and tiers exist. The selected registry has only 62 tuition entries starting 2025 and 1,814 starting 2026, with 1,780 known net amounts in 2026. No comparable 2024 cost, aid and budget frame was found.|
|Mobility and alternatives|YÖK 2021 Ankara flows and national summaries provide partial context. No complete 2024 origin-by-program competition frame, outside options or independently observed individual preference lists were supplied.|
|Outcomes|Verified general-track counts support aggregate forecasting. These counts cannot recover applicants' rankings, satisfaction, or preferences. The 2026 donor and broad-field evidence postdates the holdout.|

Consequently no defensible multiple-seed integrated comparison was performed. A future protocol must predefine the all-origin eligible population, unscaled comparable capacities and outcome scope, acquire dated financial and mobility data, train only on prior cohorts, and freeze multiple common seeds and all four arms before outcome release. Score identical keys against lag and quota with between-seed variability. Do not select an arm from the current results.

## Reproduction and tests

From the repository root with the existing audit environment, Python 3.12, scikit-learn 1.8.0, NumPy 2.4.4 and pandas 3.0.2, use a new folder each time. Keep the printed receipt independently of the output directory. The audit expects the extracted package's historical_train_test/results directory. The track checker accepts two distinct Step 3 output roots and the header-only real survey template.

```powershell
$env:PYTHONPATH = "$PWD\src"
$receipt = python -m societytwin.forecasting.ankara_history freeze $newFolder
python -m societytwin.forecasting.ankara_history score $newFolder --receipt $receipt
python scripts/audit_ankara_history.py $newFolder $receipt $archiveResults
python scripts/check_ankara_validation_tracks.py $firstRun $replayRun $template $newFolder $receipt
```

This run's receipt is 3863c2d61f4a73572b8e2bc2d8034cd0aa1f82f4e2db25c4eb29af64c524c226. The evidence folder is Desktop/DST-Step4-Report-71865f9. freeze.json, parameters.json, train.csv and predictions.csv are frozen inputs to evaluation. Keep the two test logs for traceability.

The initial focused run had 113 passes, one test failure and eight skips. The new chronological rejection fixture converted all training years to 2024, triggering duplicate program-year protection first. The corrected fixture shifts only unique 2023 rows. No forecast code or predictions changed. The final run passed 114 tests with eight skips and zero failures or errors. This adds six tests to Step 3's 108 with the same skips. Coverage includes tests/candidates, Candidate V2 API, placement/leakage, placement scenario suites and the new historical tests. Seven optional data fixture checks and one upstream MatrAIx runtime remained skipped. The wider Step 1 training, shell provisioning and frontend failures were outside this run. No paid calls, commit, merge or push.

## Repository state

HEAD 71865f902e921f60e40fdc6f420031db6b065bfc. New files are the historical forecasting module, source audit, track checker, historical tests and this report. The other nine untracked files were preserved. No tracked changes.

```text
## feature/ankara-candidate-train-test-validation
?? docs/ankara_historical_step4.md
?? docs/ankara_placement_step3.md
?? docs/ankara_survey_step2.md
?? scripts/analyze_ankara_preferences.py
?? scripts/audit_ankara_history.py
?? scripts/check_ankara_validation_tracks.py
?? scripts/run_ankara_placement.py
?? scripts/validate_ankara_survey.py
?? src/societytwin/candidates/survey_placement.py
?? src/societytwin/candidates/survey_v2.py
?? src/societytwin/forecasting/ankara_history.py
?? tests/candidates/test_survey_placement.py
?? tests/candidates/test_survey_v2.py
?? tests/university/test_ankara_history.py
```
