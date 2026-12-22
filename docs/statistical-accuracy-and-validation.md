# Statistical accuracy and validation: methodology

This page documents the statistical-accuracy work on the national population and the survey pipeline. It covers what
was changed, the formulas, which data is used for what, how to reproduce the evaluation, and the remaining limits.

**Results are not in this document.** The evaluation outputs are generated locally into a git-ignored file and shown
on the **Validation** page (*Accuracy benchmarks*). Every number on that page carries an evidence label:

| Label | Meaning |
|---|---|
| measured | computed from official data with the production code |
| estimated | model- or assumption-based (assumption stated) |
| hypothetical simulation | simulated under a stated assumption; never AI performance |
| stub placeholder | offline stub backend (a hash, not a model) |
| unavailable | cannot be measured with the data or resources present |

There is no overall "accuracy %". Each metric answers a different question.

## 1. Data roles (no leakage)

| Role | Data |
|---|---|
| Calibration (used to build things) | TÜİK province control tables 2025 (the existing margins); Eurostat `demo_pjanmarsta` and `lfsa_pgaed` **2023 only** (national age seed) |
| Development (used for design choices) | Eurostat 2024 of the same series; TÜİK Life Satisfaction Survey (LSS) 2013 service-satisfaction items |
| Final evaluation (used only to report) | Eurostat 2025 (`demo_pjanmarsta`, `edat_lfse_03`); TÜİK 2025 mean age at first marriage and mean years of schooling by province × sex; TÜİK LSS 2013 happiness by province × sex, on held-out provinces |
| Reserved, untouched | TÜİK 2015 Provincial Well-being Index survey items, frozen in the pre-registration (§7) |

The Eurostat 2025 series is a **temporal** hold-out of the same register or survey as the 2023 seed. It is weaker
evidence than an independent source, and is reported as such. The independent province-level tests (age at first
marriage from vital statistics; schooling) never touch the generator.

All Eurostat tables used here carry data supplied by TÜİK. Eurostat permits reuse with acknowledgement (Commission
Decision 2011/833/EU). The raw files are git-ignored and recorded in `data/manifest.yaml`.

## 2. Population: national age seeds (marital status, education)

**Defect fixed.** TÜİK publishes marital status and education per province **by sex only**. The generator fitted
each with a two-way IPF per sex from a *flat* seed. With a flat seed, IPF reduces to "independent of age within sex",
so 15–19-year-olds and 90-year-olds got the same marital distribution.

**Method.** For province *p* and sex *s*, let *r_a* be the root population at exact age *a* (band count spread
uniformly over the band) and *c_k* the province's sex × category count. IPF finds the table *x_ak* with

    Σ_k x_ak = r_a,   Σ_a x_ak = c_k,   minimising  Σ x_ak log(x_ak / θ_ak)

where θ is the **seed**: the national share of category *k* at age *a* and sex *s* in the calibration year. The result
keeps the national odds ratios between ages and categories and matches the province margins exactly. Zero seed cells
stay zero, so a combination the national register never records (e.g. widowed at 15) is never generated. Records
are still raked to the province margins, exactly as before.

- **Marital status:** single years 15…90+ from `demo_pjanmarsta` (legal marital status, ADNKS register).
- **Education:** ISCED groups 0–2, 3–4 and 5–8 by five-year band from `lfsa_pgaed` (LFS). Each of the ten national
  categories takes its ISCED group's seed share; `unknown` has no age pattern. The 70–74 band is derived as
  Y50-74 minus the published bands. Ages 75+ carry the 70–74 shape, an **ASSUMED** extrapolation that is documented in
  the seed file and in record provenance.

**Provenance and reproducibility.**
- Each attribute's provenance records `age_seed` (dataset, calibration year, raw and seed SHA-256) and
  `conditioning: ["age", "sex"]`.
- The manifest records the seed under `source_versions.age_seeds`.
- The generator version becomes `national-generator-1.1+national-age-seeds-1`, and the population ID carries
  `as<year>`.
- Without the seed file, or with `SOCIETYTWIN_AGE_SEEDS=none`, the generator behaves exactly as before: same records,
  same IDs. Seeded builds are deterministic.

**Plausibility.**
- **Impossible card:** a persona whose (sex, exact age, marital status) cell is empty in the national register.
- **Implausible card:** one holding less than 1% or less than 0.1% of that age.

Both are measured on adults in the evaluation year. No rule beyond the data is invented: the register does record a
few marriages at 15–16, so no hard "minimum marriage age" constraint is added.

## 3. Statistical and technical fixes

| Defect | Fix | Test |
|---|---|---|
| `validation.py` divided by zero when a province had no record of one sex (any small national build) | The note reports "no records at this size"; the national roll-up excludes zero scales | `test_validation_handles_provinces_without_records_of_one_sex` (fails on the old code) |
| Wilson CIs counted repeated answers of one persona as independent; *n_eff* was inflated by the number of repetitions | The persona is the unit (see the formula below) | `test_repeated_identical_answers_do_not_narrow_the_interval` and related tests |
| `SOCIETYTWIN_MAX_AGENTS` accepted any value, and live runs with no price table were only warned | Limits validated (1–1000); `SOCIETYTWIN_MAX_CALLS`, `SOCIETYTWIN_MAX_COST_USD`; unpriced live runs are allowed by default with an explicit unknown-cost warning, and can be blocked with `SOCIETYTWIN_ALLOW_UNPRICED_LIVE=0` | `test_plan_blocks_runs_beyond_installation_limits_but_allows_unpriced_live_runs` |

**Persona-clustered interval.** With persona weights *a_i* and *y_i* the share of persona *i*'s answers choosing an
option:

- p̂ = Σ a_i y_i / Σ a_i
- Var(p̂) ≈ n/(n−1) · Σ a_i² (y_i − p̂)² / (Σ a_i)²
- n* = min( p̂(1−p̂)/Var(p̂), Kish n_eff over all answers )

The interval is the Wilson interval at n*. With one answer per persona the result is identical to the former Kish
interval. The cap is the answer-level n_eff because, with non-negative within-persona correlation, repeated answers are
never worth more than independent respondents. A Monte Carlo check (heterogeneous personas, 1–5 repetitions,
n = 50–200) gives coverage of about 0.94–0.96. Treating answers as independent, the former behaviour, gives 0.87–0.92.
A first fix that capped n* at the persona count over-covered (about 0.995) and was corrected.

The **default 200-persona limit** remains the installation default. It gives a 95% half-width of about ±7 percentage
points for a national share. The schema maximum is 1000. Raise the limit per installation only with call and cost
caps in place.

## 4. Survey benchmarks and baselines

Ground truth is the published TÜİK LSS 2013 happiness item (happy / neutral / unhappy) for 162 province × sex cells.
Provinces are split 50/50 within each NUTS-1 region, with 50 seeded splits.

| Baseline | Definition |
|---|---|
| M0 | Uniform |
| M1 | National average of the training provinces, weighted by adult population |
| M1s | M1 by sex |
| M2 | Ridge regression on additive log-ratios of the shares, from province × sex features of the synthetic population: ages 20–29, ages 65+, higher education, low education, married, widowed, town/village, plus sex. The penalty is chosen by leave-one-out inside the training provinces. |

**Metrics**, per cell, on test provinces (definitions in `societytwin.survey.metrics`):
- TVD, JSD, MAE and RMSE (pp), overlap, ordinal Wasserstein-1;
- Pearson and Spearman correlation of the happy share across cells;
- skill = 1 − MSE / MSE(M1s);
- calibration slope and intercept;
- national TVD.

Paired differences use a province-cluster bootstrap with 2000 replicates. No χ² test is used: TÜİK publishes shares,
not respondent counts.

**Prediction intervals.** Coverage and width are reported separately.
- **Construction:** split-conformal intervals for M2's happy share. The scores are |truth − prediction| for training
  cells, each predicted with its own province left out. The finite-sample quantile is
  ⌈(n+1)(1−α)⌉/n (teammate module `societytwin.uncertainty`).
- **Validation:** coverage is measured on held-out provinces.
- **Interpretation:** these intervals include model error. A 95% interval is not 95% accuracy.
- **Measured coverage and width** are reported separately in the local report. Coverage was checked against the
  nominal 95% on two independent split streams; it varies by split because each split has only about 40 test
  provinces. Re-choosing the penalty inside each leave-one-province-out fold, or using province-level scores, did not
  change coverage. The intervals are wide.

## 5. Hybrid estimator (persona responses + statistics)

`societytwin.survey.estimator` turns persona responses from any source (stub, MatrAIx, an approved live model, or a
labelled simulation) into province × sex estimates:

1. Persona outcome y_i = the persona's answer shares. Repetitions are averaged; the persona is the unit.
2. For each option: ridge regression (`mrp_poststratify`, pakhlavonKh) on province indicators, sex, age group,
   education group, marital status and settlement, weighted by analysis weight. The ridge penalty shrinks province
   effects toward the national pattern, like a random effect. The penalty is chosen by 5-fold cross-validation on the
   **persona responses only**.
3. Post-stratification over population cells (province × sex × age × education × marital × settlement).
4. Optional statistical prior M2 as an **offset**. Persona responses fit only a shrunk correction, so a source with
   no extra signal leaves M2 unchanged.
5. **Level anchoring.** The weighted national distribution is raked back to the prior's. A level bias in the response
   source (e.g. a model that is too negative) cannot shift the national level. This is the rectifier idea of
   prediction-powered inference, with the data-based baseline as anchor.
6. **Persona bootstrap**, stratified by province. These intervals describe sampling of synthetic personas only; they
   are not intervals around real values (the report measures their coverage of real values to show this).

7. **Adoption gate** (`gated_estimates`). Persona-based estimates replace the statistical baseline only if they beat it
   on development provinces with published ground truth. The test is a province-cluster bootstrap, and the upper 95%
   bound of the paired TVD difference must be below 0. Otherwise the baseline is returned and the decision is
   recorded. Unreliable AI responses therefore cannot silently degrade estimates.

The evaluation runs every estimator against three response sources:
- the **stub**;
- a **hypothetical oracle** (personas answer from the true distribution: the best case);
- a **hypothetical demographic-only** source (personas answer from M2: the "no extra signal" null).

The null shows whether the estimator manufactures improvements; the oracle shows the best achievable at a given
persona count. The stub shows a hazard: a source asserting wrong *relative* differences can degrade the estimate even
after level anchoring. AI responses must therefore pass the pre-registered test before they are used.

## 5b. Education: why raw TVD does not reach the 0.05 target

The province margins come from the TÜİK education register; the held-out reference is the LFS. A model-free bound settles
which source causes the gap. Put every resident aged 75+ at one extreme, then the other, and the register's ISCED 0–2
share for ages 15–74 has a hard range. For men in 2025 the LFS value lies **outside** that range, so no age model that
keeps the official register totals can close the gap. For women the irreducible part is small. The exact bounds are in
the local report (`python -m societytwin.survey report`).

The likely causes are coverage differences:
- the register (NESD) leaves out most foreign nationals (the documented D2 discrepancy);
- the LFS samples private households only.

No official education data for foreign residents exists to harmonise this. The generator therefore keeps the official
register margins and is not tuned towards the LFS, which would also overfit the evaluation source. The level-adjusted
TVD (age structure only) is reported next to the raw TVD.

## 6. Employment, income and household data: availability

| Attribute | Official data available | Status |
|---|---|---|
| Labour status | Province: headline 15+ rates with 95% CIs only (no sex, no age, no counts). National: LFS by age × sex (Eurostat `lfsa_ergan`, `lfst_hhindws`) | **Feasible next step:** IPF of the national age × sex seed to a province one-dimensional rate margin. Needs a new method in the dependency registry (registry owner), so not implemented here. |
| Income | SILC at NUTS-2 and national only; no person-level joint by age × sex × province | Not modelled. Region-level income would be context, not a personal attribute. |
| Household size / type | Province household counts (household units, not persons); no person-to-household linkage | Existing optional household modules (disabled by default) document the unresolved linkage. |
| SES | Province SES household class shares, HDI/HCI indices | Context only (`ProvinceEnvironment`). |

No missing attribute is imputed. Persona cards omit unavailable fields.

## 6b. Calibration availability and integrity

- **Every population carries `calibration`** (`national_age_seeds` / `ankara_marital_transfer` / `flat_seed`) in the API.
  The UI shows it as a badge in the population bar.
- **Uncalibrated populations get a visible warning.** Populations built without the seed are marked "Not age-calibrated"
  on the Population and Validation pages and in every experiment plan, so an old build is never presented as the
  improved generator.
- **Seed status** (`available` / `missing` / `disabled` / `invalid` / `integrity_warning`) is shown in the Generate form
  and in `/api/v2/capabilities`. Run `python -m societytwin.national age-seeds-status` to check it from the command line.
- **Generation without a seed returns a warning** in the API response and the CLI output.
- **Integrity:** the seed records the SHA-256 of its raw inputs, and the status check recomputes and compares them.
  `build-age-seeds` also compares the downloads with the checksums in `data/manifest.yaml`. A mismatch means Eurostat
  revised the series; the seed records the new value, and the manifest needs review.

**Setup for teammates** (public data; Eurostat reuse with acknowledgement; nothing is committed):

```bash
PYTHONPATH=src .venv/bin/python -m societytwin.national build-age-seeds --download   # writes git-ignored files
PYTHONPATH=src .venv/bin/python -m societytwin.national age-seeds-status             # expect "available", checksums "match"
PYTHONPATH=src .venv/bin/python -m societytwin.national generate --seed 42           # 100,000 records by default
```

## 7. Pre-registered real-model evaluation

`python -m societytwin.survey prereg` freezes `societytwin.survey.preregistration.SPEC` with its SHA-256 before any
real-model run. The spec fixes:
- items: four primary 2015 personal-life items and one secondary item; excluded items with reasons;
- question wording and options, in English and Turkish;
- population: 100K seeded build;
- cohorts: 3 × 1000, stratified by province, adults;
- model arms: temperature 0 / 1, original and reversed option order;
- baselines, estimators, metrics, splits, the decision rule, a no-interim-look rule, and the contamination caveat.

The spec also defines **stages**:

| Stage | Content |
|---|---|
| 0 | Offline verification. Done. |
| 1 | Engineering pilot on two *development* items: 1000 personas × 2 option orders = 4000 calls for one model. Stop rule: valid-response rate < 95% or option-order TVD > 0.10. |
| 2 | Confirmatory test on the four reserved primary items at 5000 personas (40 000 calls): the smallest size at which a perfect-signal source beats M2 in simulation. |
| 3 | Model and language comparison, only if stage 2 adopts the hybrid. |

The spec contains item **identifiers only**, never reserved values. The command prints the call and token plan. A USD
estimate is given only when a price table is configured (`SOCIETYTWIN_MODEL_PRICES`); prices are never assumed.
**No paid call is made by any code in this work.**

## 8. Reproducing the evaluation

```bash
PYTHONPATH=src .venv/bin/python -m societytwin.national build-age-seeds --download   # Eurostat 2023 seed (git-ignored)
PYTHONPATH=src .venv/bin/python -m societytwin.survey report --download-eval          # writes <state>/benchmarks/latest.json
PYTHONPATH=src .venv/bin/python -m societytwin.survey prereg                          # frozen spec + call plan
```

`report` regenerates populations in memory (flat seed vs age seed; 10K and 100K; seeds 1–3). It runs the population
metrics for development 2024 and final 2025, the survey benchmarks (50 splits), and the hybrid evaluation (1000 and
5000 personas, 10 splits). It takes about 1–2 minutes on a laptop and needs no network after the downloads.

## 8b. Starting the platform

```bash
# once
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
(cd frontend && npm ci)
PYTHONPATH=src .venv/bin/python -m societytwin.national build-controls        # rerun after updating the TÜİK package
PYTHONPATH=src .venv/bin/python -m societytwin.national build-age-seeds --download
PYTHONPATH=src .venv/bin/python -m societytwin.national generate --seed 42
PYTHONPATH=src .venv/bin/python -m societytwin.survey report                    # optional: Validation page benchmarks

# every time: two terminals
PYTHONPATH=src .venv/bin/python -m uvicorn --factory societytwin.api.app:app_factory --host 127.0.0.1 --port 8000
cd frontend && npm run dev      # http://127.0.0.1:3000
```

**TÜİK package v2** (41 datasets, 2026-11-24) has a nested `osym/` folder and four Ankara district-level files. Package
discovery reads only top-level files. It lists subfolders and district (`district_name`) files in the audit and warns
about them instead of importing them as province rows. Rebuild the controls after updating the package.

**Sync-conflict copies.** If the repository lives in a synced folder (iCloud "Documents", Dropbox), copies such as
`.next/types/routes.d 2.ts` can appear and break `tsc`. `npm run typecheck` and `npm run build` remove them first
(`frontend/scripts/clean-sync-duplicates.mjs`: only inside `.next/`, and only when the original file exists). Moving
the repository out of a synced folder avoids the problem altogether.

## 9. Limitations

- **Age patterns are national.** Province-specific age patterns of marriage and education are not published and are
  not modelled.
- **Education level gap.** The LFS and the TÜİK education register disagree on attainment *levels* at ages 20–64. The
  report shows raw TVD (includes the gap) and level-adjusted TVD (age structure only, as a diagnostic).
- **Small builds.** 10K builds are too small for province-level analysis; use 100K.
- **Old survey ground truth.** It is from 2013; the population reference year is 2025. Published survey tables may
  be in model pre-training data.
- **Linear estimator.** The hybrid estimator is a linear-probability ridge model, not a full multinomial multilevel
  model. Its bootstrap covers persona sampling only.
- **Province age-at-first-marriage correlation varies across seeds.** It is positive but not stable. The schooling correlation does not improve measurably over the flat seed.
- **AI accuracy unknown.** AI persona survey accuracy is **not established**; it needs an approved, pre-registered run.
