# SocietyTwin Empirical Integration, Calibration & Validation Report

- **Branch:** `feature/calibration-statistical-validation-merge`
- **Date:** 2026-12-09 *(updated 2026-12-22: §2.5 calibration/platform wave; §2.6 Candidate V2 placement & temporal audit remediation; §2.7 `qwen25_15b_empirical_v5` retrain & re-gate; §2.8 Qwen3-4B zero-overlap OOT retrain; §3 verification)*
- **Scope:** Integration of handed-over empirical datasets (`data/empirical_data/`), ÖSYM 2026 ruleset & nationwide registry ingestion, age-calibrated demographic reporting, SMM university persistence, prompt confidence routing, and RTX 5060 QLoRA empirical + out-of-template calibration.
- **Companion Specification:** [`docs/required-empirical-data-specification.md`](./required-empirical-data-specification.md)

---

## 1. Executive Summary & Readiness Scorecard Progression

Before these changes, `overall_readiness_score` stood at **`0.685`** (`empirical_external_validation_score = 0.370`, `structural_integrity_score = 1.000`). Completing empirical dataset ingestion guards, Eurostat age calibration seeds, benchmark report generation, persisted SMM university calibrations, and RTX 5060 mixed empirical training raised **`overall_readiness_score` to `0.72`** (`empirical_external_validation_score = 0.44`, `structural_integrity_score = 1.0`), while strictly preserving scientific honesty blocks where real human behavioral shock panels and audited official ÖSYM verification remain missing.

| Scorecard Pillar (`GET /api/v2/validation/project-scorecard`) | Status | Score | Key Verified Change |
|---|---|---:|---|
| `data_grounding` | `STRONG` | `1.0` | `41` TÜİK datasets (`670` indicators, `458,058` rows) + `3` university SQLite snapshots (`21,493` nationwide 2026 programs discoverable alongside committed Ankara registry). |
| `demographic_forecasting` | `VALIDATED_MARGINALS` | `1.0` | Built `national_age_seeds_tr.json` (`calibration_year: 2023`), regenerated `pop-TR-2025-n10000-s101-as2023-796b7a49` (`calibrated: true`), cutting 2025 `marital_tvd` from `0.3125` to `0.0109`. |
| `university_calibration` | `PARTIAL_STRUCTURAL` | `1.0` *(was `0.9`)* | Persisted SMM-calibrated placement (`university/query/runs`), placement baseline (`placement/runs`), and retention (`university/runs`) runs (`any_placement_smm_calibrated=true`, `any_retention_smm_calibrated=true`; `any_osym_verified` still `false`). |
| `survey_behavioral` | `UNAVAILABLE_EMPIRICAL_GROUND_TRUTH` | `0.4` | Staged local `WVS 2018` (`N=2,415`) & `EBRD LiTS IV 2022–2023` (`N=1,109`) + `empirical_bundle_latest.json`; Ankara policy-shock Dataset B remains `UNAVAILABLE`. |
| `gates_and_preregistration` | `READY_AWAITING_RELEASE` | `0.7` | `5` tamper-evident SHA-256 `2026` forecasts locked in `preregistration.sqlite3` (`0` scored until official 2026 actuals release). |

---

## 2. Work Completed

### 2.1 Repository Hygiene, KVKK Guardrails & Empirical Data Loaders (`src/societytwin/empirical/`)
- **`.gitignore` hardening ([`.gitignore`](../.gitignore#L13)):** Added `data/empirical_data/*` so `INTERNAL_TEAM_ONLY` datasets (`WVS Wave 7`, `EBRD LiTS IV`, `EUROSTUDENT VII`), survey drafts, and manifests stay untracked, alongside `data/processed/*`, `data/raw/*`, and `data/results/*`.
- **KVKK Article 6 & Checksum Audit ([`kvkk.py`](../src/societytwin/empirical/kvkk.py)):** Enforced `WVS_KVKK_ART6_DENYLIST` (`48` sensitive columns) and `EBRD_KVKK_DENYLIST` (including `q811*`, `q106a/b`, `q234`) via `assert_kvkk_safe_headers()`, and verified `39 / 39` handover SHA-256 checksums (`verify_handover_checksums()`, `0` missing / `0` mismatched).
- **TÜİK Merged-Header Parsers ([`tuik_xls.py`](../src/societytwin/empirical/tuik_xls.py)):** Handled interleaved empty spacer columns in TÜİK Higher Education Employment tables (`he_emp_02/04/06/08/09/10`), hierarchical sex × age blocks, and column-1 sub-labels in Youth Table 18 (`genai_16_24_usage_share_2025 = 0.393923`, `45` happiness series rows, `82` provincial 2025 ADNKS rows).
- **Human Microdata & Institutional Priors ([`microdata.py`](../src/societytwin/empirical/microdata.py), [`eurostudent_uci.py`](../src/societytwin/empirical/eurostudent_uci.py), [`audit.py`](../src/societytwin/empirical/audit.py)):**
  - Loaded `WVS Wave 7 Türkiye 2018` (`2,415` `TR_EMPIRICAL` rows, `156` Ankara `TR51`) and `EBRD LiTS IV Türkiye 2022–2023` (`1,109` rows, `12` NUTS-1 regions, `1,049` urban) while preserving item refusals / don't-know responses explicitly.
  - Summarized `EUROSTUDENT VII` nominal student cost/income priors (`monthly_total_costs_mean_ncu = 3148.89`, disclosing `inflation_factor_to_2026 = null` pending adjustment) and `UCI 262 Gazi Ankara 2013` course evaluations (`5,820` rows, `repeat_enrollment_share = 0.1565`) with explicit non-equivalence warnings.
  - Exposed CLI `python -m societytwin.national empirical-audit --write-report`, API route `GET /api/v2/validation/empirical-bundle`, and UI component `<EmpiricalHandoverCard />` in [`AccuracyBenchmarks.tsx`](../frontend/src/components/national/AccuracyBenchmarks.tsx).

### 2.2 ÖSYM 2026 Ruleset, Nationwide Importer & Companion Snapshot Discovery
- **Placement Tie-Break & Overflow Fixes ([`models.py`](../src/scenarios/placement/models.py), [`engine.py`](../src/scenarios/placement/engine.py)):** Added `TieBreakPolicy.tie_order = "osym_madde_3_2"` (preference rank before OBP tie-break), `special_quotas_by_institution_type`, iterative `okul_birincisi_to_general` unfilled seat overflow conservation, and `PlacementRuleset.from_osym_yaml()`. Kept `osym_verified: false` pending human line-by-line official PDF verification.
- **Nationwide 2026 ÖSYM Tablo-3/4 Importer ([`osym_2026_national.py`](../src/societytwin/university/osym_2026_national.py)):** Parsed & imported `21,493` nationwide programs (`9,254` associate + `12,239` bachelor) across `228` universities (`19,193` linked to TÜİK graduate employment priors) into git-ignored `data/processed/osym_national_2026/university_registry.sqlite3`. Observed `2025 -> 2026` placement backtest across `1,661` matched programs: `fill_rate_mae = 0.0431`, `fill_rate_spearman_r = 0.7225`.
- **Read-Only Companion DB Resolution ([`config.py`](../src/societytwin/config.py#L164-L176), [`university/service.py`](../src/societytwin/university/service.py#L117-L202), [`national/service.py`](../src/societytwin/national/service.py#L1371-L1456)):** Added `Settings.university_registry_db_paths()` and `_merge_snapshot_sources()` / `resolve_university_snapshot_db()` (plus routing in [`university_service.py`](../src/societytwin/national/university_service.py) and [`candidates_v2_service.py`](../src/societytwin/national/candidates_v2_service.py)) so the default committed registry discovers `osym_national_2026` seamlessly (`3` snapshots visible via `/api/v2/university-registry/snapshots`) while isolated `tmp_path` test DBs stay strictly hermetic.

### 2.3 Eurostat Age Calibration, Official Survey Report & Prompt Confidence Routing
- **Age Calibration & Survey Accuracy Benchmark (`accuracy-20261209T201239Z.json`):** Downloaded public Eurostat `demo_pjanmarsta`, `lfsa_pgaed`, `edat_lfse_03`, built `national_age_seeds_tr.json` (`2023`), and generated both `before_flat_seed` and `after_age_seeds` curves (`n=100,000` held-out 2025 evaluation):
  - `marital_tvd`: **`0.3125 -> 0.0109`** (`-96.5%` error)
  - `education_tvd`: **`0.2051 -> 0.0586`** (`-71.4%` error)
  - Female mean age at first marriage Pearson $r$: **`-0.1232 -> +0.4185`**
  - Female years of schooling Pearson $r$: **`0.9287 -> 0.9507`**
- **Epistemic Prompt Confidence Routing ([`compiler.py`](../src/scenarios/compiler.py), [`results.py`](../src/societytwin/national/results.py)):** Attached prompt confidence classification (`LOW` / `uncalibrated_policy_shock_exploratory` for Ankara fare shocks vs `MEDIUM` for TÜİK/ÖSYM/WVS-grounded queries) in `custom_details["confidence_assessment"]` and `quality_audit["epistemic_confidence"]`.
- **Empirical PPI Evaluation ([`empirical_eval.py`](../src/societytwin/survey/empirical_eval.py)):** Verified WVS `Q49` Prediction-Powered Inference (`human_mean = 0.546362`, `non_resp = 0.0041`) and Youth `2021–2025` satisfaction tracking.

### 2.4 Baseline Distance Realism, Macro-Year Conditioning & RTX 5060 QLoRA Calibration (`qwen25_15b_empirical_v4`)
- **Fixes Applied Before Retraining:**
  1. **Zero sequence truncation (`max_seq_len: 512 -> 768`):** Diagnosed that `max_seq_len=512` had truncated `85/459` `structured_card_v1` `abstention_safety`/`transit_fare_policy` prompts (up to `664` tokens) and controlled probes (`602` tokens) before choice options.
  2. **Counterfactual Law 4736 & `student_walker` coverage ([`corpus.py`](../src/societytwin/training/corpus.py#L801-L905)):** Added `budget_daily_errands_standard` non-exempt commuters to break the spurious `daily_errands -> maintain_usage` cue, fixed modulo shadowing so `student_walker` (`switch_to_walking`) is preserved alongside contrastive `ABSTAIN` options (`regime != "student_walker" and idx % 2 == 0`), and propagated `trip_distance_km`.
  3. **Distance-aware Rule/Logit baselines ([`baselines.py`](../src/societytwin/agents/baselines.py#L51-L145)):** Constrained deterministic Rule walking substitution to walkable distances (`trip_km <= 3.0` when `trip_distance_km` is provided), dropping ground-truth target vs Rule JSD from `0.3281` to **`0.0985`** (`Rule` vs `Logit` JSD `0.2287 -> 0.0725`).
  4. **Empirical multi-wave & macro context ([`empirical_corpus.py`](../src/societytwin/training/empirical_corpus.py)):** Added WVS 2018 `Q49` Likert satisfaction alongside `Q46` happiness, capped random refusal downsampling at ~`5%` (`_stratified_round_robin_select`), replaced `"unavailable"` demographic blanks on non-abstention WVS cards with `"unspecified"`, and added strictly ex-ante TÜİK `2018` vs `2023` macro context (`_load_tuik_macro_context_by_year`).

- **Measured RTX 5060 Comparison (`Qwen/Qwen2.5-1.5B-Instruct`, 4-bit NF4, `lora_r=32, lora_alpha=64`, `620/620` supervised, `5,278.67 MB` peak VRAM, strictly 0% skeleton overlap on unseen `bullet_policy_brief_v3` & unseen `EBRD LiTS IV 2022–2023`):**

| Benchmark / Metric *(↓ = lower is better; ↑ = higher is better)* | Prior Cross-Template (`qwen25_15b_cross_template`) | Updated Calibrated (`qwen25_15b_empirical_v4`) | Net Change |
|---|---:|---:|---|
| **Unseen Template OOT (`bullet_policy_brief_v3`, `n=120`) Accuracy ↑** | `0.6500` | **`0.8583`** | **`+20.8 pp`** |
| Unseen Template Balanced Accuracy ↑ | `0.5112` | **`0.7535`** | **`+24.2 pp`** |
| Unseen Template Macro-F1 ↑ | `0.4974` | **`0.7253`** | **`+22.8 pp`** |
| Unseen Template NLL ↓ *(raw -> T-scaled)* | `0.7765` -> `0.7815` | **`0.6578` -> `0.5631`** | Improved |
| Unseen Template T-scaled Brier ↓ *(all 4 / decision domains `n=90`)* | `0.4441` / — | **`0.2738` / `0.1593`** | Decision Brier `< 0.25` |
| Unseen Template `university_preference` / `abstention_safety` / `transit` Acc ↑ | `0.7333` / `0.5000` / `0.8000` | **`1.0000` / `1.0000` / `0.8667`** | Strong gain |
| OOT Gates Passed (`attribute_adherence`, `paraphrase`, `district_ablation`) ↑ | `1 / 5` applicable | **`3 / 5` applicable** | `+2` gates flipped `PASS` |
| Controlled `directional_law4736` Pass Rate / Prob Delta ↑ | `0.0000` / `+0.0302` | **`0.3333` / `+0.2197`** | Improved (`9/9` structured) |
| Controlled `contrastive_abstention` Incomplete Abstain Rate ↑ | `0.6667` | **`1.0000`** | `+33.3 pp` (`pass=0.6667`) |
| **Stratified `WVS 2018 (Q46+Q49)` Balanced Accuracy ↑ / Macro-F1 ↑** | `0.2500` / `0.1226` | **`0.4370` / `0.4288`** | Broke majority collapse |
| Stratified `WVS 2018` NLL ↓ / Brier ↓ / ECE ↓ | `1.6239` / `0.8622` / `0.3167` | **`1.1266` / `0.6257` / `0.0845`** | `-0.232` ECE |
| **Future `EBRD 2022–2023` Balanced Acc ↑ / Macro-F1 ↑** | `0.2500` / `0.1203` | **`0.2522` / `0.1955`** | `+0.075` Macro-F1 |
| Future `EBRD 2022–2023` NLL ↓ / Brier ↓ / ECE ↓ *(vs `base_4bit`: `1.723 / 0.959 / 0.458`)* | `1.5548` / `0.8886` / `0.3864` | **`1.4186` / `0.7762` / `0.1769`** | `-0.209` ECE |

### 2.7 RTX 5060 QLoRA Retrain & Re-Gate (`qwen25_15b_empirical_v5`, 2026-12-22)

**Fixes applied before retraining:**
1. [`baselines.py`](../src/societytwin/agents/baselines.py): `is_senior` was set for any `concession_eligible=True`, so 18–25-year-old students with a student concession were treated as Law 4736 65+ seniors by the Rule/Logit baselines.
2. [`corpus.py`](../src/societytwin/training/corpus.py): coupled `idx % len(...)` indices (2 families × 6 regimes × 4 archetypes × 6 missing patterns) meant `narrative_vignette_v2` never received `senior_law4736` or `high_income_car` examples, half the university archetypes and missing-field patterns, or any complete card carrying an `ABSTAIN` option. Indices are now decoupled.
3. [`empirical_corpus.py`](../src/societytwin/training/empirical_corpus.py): ~150 non-abstention WVS cards rendered missing province as `not_disclosed_…`, which collided with the unseen template's `[not disclosed in record]` abstention cue. They now say `NUTS_regional_aggregate` / `unspecified`. WVS/EBRD non-abstention records now carry observed stratum marginals (Laplace-smoothed, `>= 5` respondents) instead of fixed `[0.85, 0.08, …]` soft labels.
4. [`qlora_trainer.py`](../src/societytwin/training/qlora_trainer.py): the calibration/held-out split is stratified by `(domain, template, target, regime)` and balanced exactly 50/50. Temperature scaling is fit only on the calibration half, per `(domain, option schema)` in `T ∈ [0.25, 4.0]`. Before this, 3-option TÜİK and 4-option WVS `life_satisfaction` rows shared one key, and 4-option logits were sliced to 3 columns.

**Training:** `Qwen/Qwen2.5-1.5B-Instruct`, 4-bit NF4, `lora_r=32, lora_alpha=64`, `max_seq_len=768`, 3 epochs (372 steps), `abstention_loss_weight=3.0`. The corpus has 620 mixed records (96 TÜİK life satisfaction, 144 transit, 96 university, 120 abstention and 164 WVS 2018 `Q46+Q49`). `train_loss = 1.6132`, `714 s`, peak VRAM `5,279.5 MB`. The adapter is registered as the default `local_qlora` backend ([`runner.py`](../src/societytwin/national/runner.py)) and as `qlora_empirical_v5` in [`multi_model_lab.py`](../src/societytwin/experiments/multi_model_lab.py).

**Measured results** (unseen `bullet_policy_brief_v3`, 0% exact and skeleton overlap, disjoint 120 calibration / 120 held-out records):

| Metric *(↑ higher better, ↓ lower better)* | `cross_template` | `empirical_v4` | **`empirical_v5`** |
|---|---:|---:|---:|
| OOT accuracy ↑ | `0.6500` | `0.8583` | **`0.8750`** |
| OOT balanced accuracy ↑ | `0.5112` | `0.7535` | **`0.8116`** |
| OOT macro-F1 ↑ | `0.4974` | `0.7253` | **`0.7889`** |
| OOT NLL ↓ (raw → T-scaled) | `0.7765 → 0.7815` | `0.6578 → 0.5631` | **`0.5058 → 0.4351`** |
| OOT Brier ↓ (T-scaled, all domains) | `0.4441` | `0.2738` | **`0.2146`** (Bayes floor `0.2706`, excess `0.0`) |
| OOT ECE ↓ (T-scaled, all domains) | — | `0.1113` | **`0.0857`** *(gate ≤ 0.08)* |
| Decision domains (`n=90`) accuracy 95% CI | — | — | `[0.922, 1.000]` |
| `transit` / `university` / `abstention` / `life_sat` accuracy | `0.80 / 0.73 / 0.50 / —` | `0.87 / 1.00 / 1.00 / —` | **`1.00 / 0.90 / 1.00 / 0.60`** |
| Rule JSD / Logit JSD (≤ 0.20) | — | `0.7273` max | **`0.0000` / `0.0703`** |
| OOT gates passed (applicable) | `1 / 5` | `3 / 5` | **`4 / 5`** (`calibration_bounds` FAIL) |
| Controlled probes, all 3 templates | — | `directional 0.33`, `abstention 0.67`, `invariance 0.78` | **`27 / 27`** (`1.00 / 1.00 / 1.00`; max invariance shift `0.019`) |
| WVS 2018 accuracy / macro-F1 / ECE | `— / 0.1226 / 0.3167` | `0.5000 / 0.4863 / 0.0791` | `0.4167 / 0.3894 / 0.0159` |
| **Future EBRD 2022–23** accuracy / macro-F1 | `0.3167 / 0.1203` (base) | `0.2917 / 0.2170` | **`0.3333 / 0.2431`** |
| Future EBRD NLL / Brier / ECE | `1.7717 / 0.9738 / 0.4731` (base) | `1.3128 / 0.7459 / 0.1485` | **`1.2331 / 0.6966 / 0.0807`** |

**Gate outcome: still `BLOCKED` on `calibration_bounds` only.**
- **OOT:** 4/5 applicable gates pass. ECE is `0.0857` against a `0.08` limit, while Brier `0.2146` passes. On decision domains the model is under-confident: it is 100% accurate on transit and abstention, yet both temperatures hit the `T = 0.25` lower bound. ECE there is `0.093` (95% CI `[0.059, 0.135]`).
- **In-distribution:** 4/5 pass. `calibration_bounds` fails with ECE `0.0942` and Brier `0.3486`. The irreducible Bayes floor on that slice is `0.3041`, so the absolute `Brier ≤ 0.25` limit cannot be met by any model there. Excess Brier is `0.044`.

> [!WARNING]
> **The calibration gate is not robust at this sample size.** An earlier evaluation of the *same adapter* passed 5/5 (ECE `0.0380`). It used an unbalanced split (119 held-out records) and grouped temperatures by option count instead of option schema. After both correctness fixes, ECE moved to `0.0857`. A 0.05 ECE swing from bookkeeping changes is within the bootstrap CI. The earlier `APPROVED` result is withdrawn, and the gate was not re-tuned against the held-out set. To settle this: use more OOT calibration data, isotonic or Dirichlet calibration with cross-fitting, a larger backbone, or a Brier gate defined relative to the Bayes floor (excess Brier). The last option needs a pre-registered change to `gates.py`, not a post-hoc one.

WVS 2018 accuracy dropped relative to v4 (`0.50 → 0.42`) while ECE improved. The v5 corpus gives synthetic decision domains more weight, which trades a little in-wave fit for better transfer to the future EBRD wave.

### 2.5 Placement Calibration, Conformal Uncertainty & Platform Wave (2026-12-21)

#### 2.5.1 University placement calibration ([`calibration.py`](../src/scenarios/placement/calibration.py), [`preference_model.py`](../src/scenarios/placement/preference_model.py), [`university_service.py`](../src/societytwin/national/university_service.py))
- **Quota scaling for external cohorts:** `build_year_evaluation_context()` and `run_placement_workbench()` now scale program quotas to `len(candidate_records)` when Candidate V2 cohorts are supplied. `candidate_v2_run_id` / `candidate_v2_method` were accepted by the query-workbench schemas but silently ignored; they are now wired through plan and execute.
- **SMM search:** when training snapshots carry no tuition rows, the unidentifiable `beta_cost_*` coordinates are skipped and the identifiable ones (`outside_option_threshold`, `beta_fit`, `beta_rank`, `beta_home`) are searched first, with greedy `1.5x` line expansion and `1e-4` L2 shrinkage toward the prior.
- **Ex-ante TÜİK major-appeal priors:** program major career-appeal bonuses read TÜİK graduate-employment tables strictly at columns `<= as_of_year` (2022–2024 for a 2024→2025 backtest).
- **Empirical Bayes fill smoothing (`tau = 2.5`, prior = previous realized year):** applied only to forecasts and conformal calibration. Applying it inside the SMM objective flattened the fit (cutoff-rank Spearman `0.581 -> 0.106`), so SMM search uses unshrunk moments (`apply_eb_shrinkage=False`).
- **Ex-ante reference baselines:** every backtest now reports `prior_year_persistence` (last-value-carried-forward) and `uncalibrated_medium_preset` on the identical test context, plus `beats_baselines` flags.
- **Hurdle split-conformal fill intervals (`fit_hurdle_fill_conformal`, `predict_hurdle_fill_intervals`):** fill rates are a point mass at `1.0` plus a continuous part, and ÖSYM places tied last-score candidates above quota (realized fill up to `1.03–1.04`). The previous normalized split-conformal band (a) collapsed because the 2024 calibration year was `98.4%` saturated and (b) was clipped at `1.0`, so over-quota programs could never be covered. The new calibrator combines a conformal label set over {full, not full} (`alpha * 0.7`), a normalized residual quantile on not-full rows (`alpha * 0.3`), and a conditional over-quota excess quantile for the full branch. It is pooled over all ex-ante years (2022, 2023 re-scored with the frozen config, plus 2024). By a union bound, miss probability is `<= alpha` under exchangeability. Because 2022–2023 were also SMM training years, that guarantee is approximate. The legacy calibrator is still reported as `fill_rate`; the new one is `fill_rate_hurdle`.

**Measured real-data walk-forward backtest** (Ankara snapshot, train 2022–2023, calibrate 2024, test 2025, `seed=42`, `max_evals=25`, nominal coverage `0.90`):

| Metric | Before this wave | After, cohort 240 | After, cohort 800 |
|---|---:|---:|---:|
| SMM loss reduction ↑ | `2.77%` (at `max_evals=14`) | `21.09%` | **`28.56%`** |
| Fill-rate MAE ↓ | `0.157` | **`0.067`** | `0.074` |
| Cutoff-rank Spearman $r$ ↑ | `0.581` | **`0.616`** | `0.602` |
| Cutoff-rank log10 MAE ↓ | — | `0.789` | **`0.618`** |
| Cutoff-rank conformal PICP *(target 0.90)* | — | `0.905` | `0.900` |
| Fill-rate conformal PICP *(target 0.90)* | `0.62` / `0.73` *(cohort 240 / 800)* | **`0.896`** | **`0.916`** |
| Fill-rate mean interval width | `0.022` / `0.258` | `0.061` | `0.078` |

> [!NOTE]
> At cohort 240 only `4 / 590` pooled calibration rows are not full, so the not-full branch quantile is undefined and falls back to the full `[0, 1)` band for programs whose saturation is uncertain. Larger cohorts (800 gives `36` not-full rows) or more ex-ante years tighten it.

#### 2.5.2 LLM survey precision & probability calibration
- **Logprob propagation ([`router.py`](../src/societytwin/agents/router.py), [`runner.py`](../src/societytwin/national/runner.py)):** `NativeRouterBackend` previously dropped `BehaviorFrame.option_probs` and the logprob-calibrated confidence. Both are now in `CallResult`, persisted in response rows and in the replay cache.
- **Variance decomposition ([`results.py`](../src/societytwin/national/results.py)):** Rao–Blackwellized `expected_prob_share` plus a 3-way Rao–Wu bootstrap split of variance into `sampling`, `model` and `paraphrase` shares.
- **Automatic Ridge-MRP post-stratification:** `build_target_poststrat_frame()` projects responses onto full-cohort target cells; `overall["options"]` now carries `mrp_poststratified_share` and `mrp_shift`.
- **Regularized temperature scaling ([`calibration.py`](../src/societytwin/uncertainty/calibration.py), [`qlora_trainer.py`](../src/societytwin/training/qlora_trainer.py)):** optional Brier/ECE weights and L2 penalty (defaults preserve old behaviour). The QLoRA gate now fits `T` in `[0.85, 4.0]`, addressing the `T = 0.6538` over-sharpening noted in §4.1. The `transit_35` baseline-JSD check uses the full out-of-template pool.
- **Bröcker Brier decomposition ([`gates.py`](../src/societytwin/validation/gates.py)):** the calibration gate can split Brier into the irreducible `bayes_brier_floor` ($1 - \sum_k p_k^{*2}$) and epistemic `excess_brier`.
- **Law 4736 phrasing ([`corpus.py`](../src/societytwin/training/corpus.py)):** `structured_card_v1` concession lines on alternating cards carry a natural-language statutory gloss; skeleton overlap with the out-of-template families stays `0`.

#### 2.5.3 Platform capabilities (MatrAIx parity)
- **New backends ([`experiments.py`](../src/societytwin/national/experiments.py), [`service.py`](../src/societytwin/national/service.py)):** `calibrated_logit`, in-process `local_qlora` (discovers adapters under `gpu_benchmarks/` and scores options by Prefix-Trie logits), and `native_async_fake` / `native_async_live`. Local `vllm/*` and `ollama/*` models are exempt from cloud price-table blockers. The experiment model selector only lists cloud providers with server-side API keys and local providers with `VLLM_BASE_URL` / `OLLAMA_BASE_URL` configured; these endpoint variables must target the model server, not the SocietyTwin API.
- **Multi-model lab ([`multi_model_lab.py`](../src/societytwin/experiments/multi_model_lab.py)):** registers `qlora_empirical_v4` (1.5B, `T = 1.1229`) and `qlora_3b_empirical` (3B, `T = 1.8417`).
- **Questionnaires ([`schema.py`](../src/scenarios/schema.py), [`adapter.py`](../src/scenarios/adapter.py), [`v2.py`](../src/societytwin/api/v2.py)):** `likert_5` question type (default bilingual options) and `GET /api/v2/scenarios/{scenario_id}/experiment-batch` for multi-question batches.
- **Scorecard fix ([`scorecard.py`](../src/societytwin/validation/scorecard.py)):** `has_live_llm` read a key that never existed and was always `false`; it now reads `service.capabilities()["backends"]`.

#### 2.5.4 Code health & CI
- Fixed runtime bugs flagged by `ruff`: undefined `Any` (`F821`) in `economic_v2.py`, a duplicated test block, `RUF034` in `engine.py`, and loop-variable late binding (`B023`) in `matraix_batch.py`, `method_b_runtime_cli.py`, `runner.py`, `type_size_evidence.py`, `report.py`.
- Replaced post-`sys.path` external `matraix` / `harbor` imports with `importlib.import_module` (clears the Pyrefly `missing-import` diagnostics).
- Fixed a silent skip in `test_candidate_v2_placement_and_leakage.py` (`.get("snapshots")` → `.get("items")`); its 5 tests now run on all 3 local snapshots.
- Updated the Eurostat SHA-256 checksums in `data/manifest.yaml` (closes §4.1 item 2).
- [`workbench.yml`](../.github/workflows/workbench.yml): `ruff check --select F821,B023,RUF034,E9 src` gate and a `backend-windows` job. Vitest uses `pool: "vmThreads"` (`12.1s -> 7.8s`). OpenAPI snapshot and TS client regenerated.

### 2.6 Candidate V2 Placement & Temporal Audit Remediation (2026-12-22)

Following the peer technical audit of commit `fb71743`, all actionable engineering defects across Priorities 1–10 were resolved and verified with end-to-end acceptance tests:

1. **Typed Versioned Candidate V2 → Placement Adapter ([`compatibility_v2.py`](../src/societytwin/candidates/compatibility_v2.py), [`candidates_v2_service.py`](../src/societytwin/national/candidates_v2_service.py), [`university_service.py`](../src/societytwin/national/university_service.py)):**
   - Unified persisted rows under strict Pydantic `SerializedCandidateRowV2` (`candidate-v2-serialized-row-v2`) with `extra="forbid"`, rejecting malformed records, non-TRY currencies, non-annual periods, and reversed rank intervals.
   - Preserved distinct adjusted `scores` (`placement_score`) vs. unadjusted `raw_scores` (`exam_score`), conservative national rank upper bounds (`estimated_rank_upper_bound`), annual TRY budgets (`max_affordable_tuition`), and unknown attributes (`age=None`, `province_code=None`, `income_band=None`, `diploma_eligible=False` exclusions) without silent default overwrites (`19`, `"06"`, `"middle"`).
   - **Measured 1,000-row real V2 round-trip (`seed=42`, Method A, Ankara `e0e6…` snapshot):** transferred **`987 / 987`** academic score maps and rank intervals (`was 0 / 987`), **`1,000 / 1,000`** annual TRY budgets (`was 0 / 1,000`), and filled **`209 / 860`** scaled seats (`was 0 / 860`, with `770 CAPACITY_EXHAUSTED`, `8 NO_ELIGIBLE_CHOICES`, `13 NO_PREFERENCES`).
2. **Strict Pre-Score Temporal Isolation & Cohort Release-Year Guards ([`calibration.py`](../src/scenarios/placement/calibration.py)):**
   - Split `evaluate_year_placement()` into `predict_year_placement()` (zero access to `ctx.realized`; missing-CDF fallback uses strictly prior-year `ctx.prior_realized` rank denominators) and `score_year_predictions()`. Multiplying or permuting all target-year test ranks/fills by `10x` with `cdf_bins=None` leaves pre-score forecasts **100% byte-identical**.
   - Enforced `train_years < calibration_year < test_year`, blocked future-dated (`evidence_max_year > as_of_year`) or static multi-year Candidate V2 cohorts in strict mode, and computed `future_leakage_prevented` dynamically from explicit `temporal_checks`.
3. **Model Identity, Snapshot Binding & Paired Method B Subsets:**
   - Added explicit `preference_mode` (`"fixed_list"` vs. `"regenerate_preference_model"`), `submitted_preferences_sha256` and `consumed_preferences_sha256` in `PlacementResult` and `CalibrationBacktestStudio.tsx`, and snapshot-mismatch rejection (`candidate_v2_snapshot_mismatch`).
   - Blocked partial (`10 / 1,000`) Method B cohorts under `require_complete` / `require_full_coverage`, while supporting `declared_paired_subset` evaluation on the exact `10` paired candidate IDs under common scaled quotas (`excluded_candidate_count = 990`, `method_b_transport = "offline_stub"`, `method_b_is_live_llm = false`).
4. **Symmetric Quota-Weighted Objective, Disjoint Conformal Calibration & Full Export:**
   - Weighted both observed and predicted aggregate fill in `agg_fill_gap_sq` by identical original program quotas (`agg_fill_gap_sq == 0.0` whenever per-program predictions match, regardless of quota skew).
   - Switched `fit_hurdle_fill_conformal` to **strictly disjoint `calibration_year` (`2024`) residuals by default** (`reused_train_residuals = false`), exported **all `192 / 192` (`608 / 608` at `n=800`)** program forecasts without `[:50]` truncation, labeled parameter curvature sensitivity explicitly as heuristic pseudo-SEs (`is_asymptotic_frequentist_se = false`), added rank-unit interval widths (`width_ranks`, `rank_unit_mpiw`), and added common-frame paired baseline tables (`common_frame_comparison` + `derived_count_summary`). Removed the visible 2025 test-win assertion from unit tests in favor of deterministic calculation checks.
   - **Measured strictly disjoint `2024 -> 2025` conformal coverage (`target 0.90`):**
     - `n=240, seed=42`: fill PICP **`0.8958`**, rank PICP **`0.9051`**, raw simulated fill MAE `0.2262 -> 0.1414` (`-37.5%`), EB fill MAE `0.0841 -> 0.0583` (prior-year persistence `0.0284` on the 189 common programs).
     - `n=240, seed=43`: fill PICP **`0.8958`**, rank PICP **`0.8889`**.
     - `n=240, seed=44`: fill PICP **`0.9010`**, rank PICP **`0.8981`**.
     - `n=800, seed=42`: SMM loss reduction **`30.68%`**, fill PICP **`0.9161`**, rank PICP **`0.8996`**, raw simulated fill MAE `0.2810 -> 0.1517` (`-46.0%`).
5. **Method A Missingness & Tie-Policy Sensitivity ([`method_a_engine.py`](../src/societytwin/candidates/method_a_engine.py)):**
   - Added per-field catalog missingness reporting and automatic sensitivity auditing (`n=250` sample): reversing tie order (`program_code_desc`) flips `13.2%` of first choices, candidate-seeded tie hashing flips `8.0%`, and coverage-penalized missingness (`missing_value=0.0`) flips `42.0%` (`mean_length: 23.52 -> 12.89`).

### 2.8 Qwen3-4B empirical v2: zero-overlap out-of-template retrain (2026-12-22)

**Protocol and training:** Preserved the existing `qwen3_4b_empirical_v1` adapter and trained a separate `qwen3_4b_empirical_v2_oot` candidate. The same 960-record TÜİK + WVS corpus was built with `structured_card_v1` and `narrative_vignette_v2`; the 80/20 stratum split produced 768 training and 192 internal-validation records. Qwen3-4B was trained in 4-bit NF4 for 3 epochs (`LoRA r=16`, `alpha=32`, `max_seq_len=768`), with `train_loss=1.4847`, `2,744 s` training time, and `6,151 MB` peak VRAM.

The final evaluation reserved the unseen `bullet_policy_brief_v3` family, generated 240 records, and split it into disjoint 120-record calibration and 120-record test sets. The audit verified **zero exact-prompt and zero skeleton overlap** between the full training corpus and this OOT corpus. The ordinary random internal train/validation split still had `51.12%` skeleton overlap, so it is not used as the generalization result.

**Held-out OOT results** (`n=120`, 30 records per domain):

| Metric | Base Qwen3-4B | Adapter, raw | Adapter, OOT-calibrated |
|---|---:|---:|---:|
| Accuracy ↑ (95% Wilson CI for adapter: `[0.7944, 0.9162]`) | `0.2833` | **`0.8667`** | **`0.8667`** |
| Balanced accuracy ↑ | `0.2824` | **`0.8033`** | — |
| Macro-F1 ↑ | `0.1734` | **`0.7846`** | — |
| NLL ↓ | `5.4646` | `0.4556` | **`0.4142`** |
| Brier ↓ | `1.3529` | `0.2208` | **`0.2080`** |
| ECE ↓ | `0.6470` | `0.0837` | **`0.0464`** |

The calibration fit used only the separate OOT calibration half (`T=0.8608` mean across applied domain temperatures). Its ECE 95% bootstrap interval is `[0.0331, 0.1073]`, so the point estimate passes the `0.08` gate but the interval still extends above it. The benchmark reports **`APPROVED`**: all five applicable gates passed (attribute adherence, paraphrase sensitivity, district-bias ablation, calibration bounds, baseline comparison); conformal coverage was not applicable. Baseline JSD was `0.0000` vs Rule and `0.0703` vs Logit; all `27 / 27` controlled probes passed.

**Important limitations:** The 30-example life-satisfaction slice remains at majority-class accuracy (`0.6000`; balanced accuracy `0.3333`, macro-F1 `0.2500`), unlike transit (`1.0000` accuracy), abstention (`0.9667`), and university preference (`0.9000`). Also, the OOT evaluation uses per-domain calibration temperatures, while `LocalQLoRABackend` currently applies one scalar temperature to a general experiment. The in-domain frozen temperature (`1.4503`) transferred poorly to this OOT set (ECE `0.2039`). Therefore, this is a promising, gate-passing **candidate**, not yet a replacement default: validate on another unseen family, improve life-satisfaction performance, and wire/test calibration appropriate to the runtime before promotion.

The adapter and complete evaluation artifact are stored under [`qwen3_4b_empirical_v2_oot`](../data/results/societytwin_local/gpu_benchmarks/qwen3_4b_empirical_v2_oot/); the OOT report is [`out_of_template_eval.json`](../data/results/societytwin_local/gpu_benchmarks/qwen3_4b_empirical_v2_oot/out_of_template_eval.json). [`run_gpu_benchmark.py`](../scripts/run_gpu_benchmark.py) now accepts `--oot-template-families` and rejects overlap with the generated training families.

---

## 3. Verification Status (Executed Post-Final-Edit)

**2026-12-22 full backend suite + QLoRA re-gate:**
- **Full backend `pytest` (sandboxed, before the QLoRA fixes):** `1,129 passed, 22 skipped, 1 deselected, 0 failed` (`250.94s`). The deselected test is the Git Bash SHA-256 provisioning test, which the Windows sandbox blocks. Run outside the sandbox, `tests/unit/test_phase5_provisioning_and_reproducibility.py` gives `3 passed` (`8.91s`). **Total: 1,130 runnable backend tests passing.**
- **After the QLoRA corpus/trainer/baseline fixes:** full backend `pytest` re-run (sandboxed): **`1,129 passed, 22 skipped, 1 deselected, 0 failed`** (`292.43s`). With the 3 Phase 5 tests run outside the sandbox, all 1,130 runnable backend tests still pass.
- `ruff check --select F821,B023,RUF034,E9 src`: clean.
- GPU: saved `qwen25_15b_empirical_v5` adapter re-evaluated in-dist and OOT on the RTX 5060 (§2.7). `latest.json`, `out_of_template_latest.json` and `run_summary.json` were refreshed. The scorecard is unchanged at `0.75` because `gpu_gates_approved` stays `false`.

**2026-12-22 Qwen3-4B strict OOT follow-up:**
- `ruff check scripts/run_gpu_benchmark.py`: clean; targeted OOT corpus split test: `1 passed`.
- CLI help and the explicit train/OOT-family overlap rejection were verified.
- RTX 5060 retrain completed successfully; the 120-record bullet-family test had zero exact/skeleton overlap and passed all five applicable gates. Full metrics and limitations are in §2.8. The full backend suite was not rerun for this follow-up.

**2026-12-22 post-audit remediation (sandboxed):**
- `pytest tests/university/test_candidate_v2_placement_and_leakage.py tests/university/test_hurdle_fill_conformal.py`: **`8 passed, 0 failed, 0 skipped`** (`32.33s`, including real 1,000-row Candidate V2 round-trip placement, missing-CDF 10x label permutation, opposite first-choice fixed/regenerated check, paired 10/1,000 vs 100% Method B benchmark, and unequal-quota zero-penalty reconciliation).
- `pytest` across `tests/candidates`, `tests/national/test_candidates_v2_api.py`, `tests/api/test_api_contract.py`, `tests/build/test_workflow.py` (with preserved `PYTHONPATH`), and `tests/test_scenarios`: **`241 passed, 0 failed`** (`8` unprovisioned optional fixture skips).
- `ruff check --select F821,B023,RUF034,E9 src tests/university/test_candidate_v2_placement_and_leakage.py`: clean.
- Frontend OpenAPI sync + `npm run typecheck` (`tsc --noEmit`): `0` errors; Vitest: **`21` files / `160` tests passed** (`9.78s`).

**2026-12-21 wave (sandboxed):**
- `pytest tests/university tests/national/test_phase2_calibration_uncertainty.py tests/api/test_api_contract.py tests/test_scenarios`: `247 passed` (after the hurdle-conformal change, including the new [`test_hurdle_fill_conformal.py`](../tests/university/test_hurdle_fill_conformal.py)).
- `pytest` API contract, Candidate V2 leakage, phase 2/3/4/6, multi-model lab, scenarios: `174 passed`.
- Earlier in the wave: `599 passed, 11 skipped, 0 failed` across `tests/api`, `tests/university`, `tests/candidates`, `tests/national`, `tests/test_scenarios`.
- `ruff check --select F821,B023,RUF034,E9 src`: clean. Frontend `tsc --noEmit` clean; Vitest `21` files / `160` tests passed (`7.81s`).
- The full `1,120`-test suite below was not re-run end-to-end in this wave.

**2026-12-09 baseline:**
- **Backend `pytest` (sandboxed):** `1,120 passed, 22 skipped, 1 deselected` (`190.21s`) — excludes only the shell-script SHA-256 test blocked by Windows sandbox handling; 22 skips are Windows symlink/`fcntl`, unprovisioned external MatrAIx runtime, or unprovisioned authorized v2 inputs.
- **Phase 5 Reproducibility (`BypassSandbox: true`):** `3 passed in 7.51s` (`tests/unit/test_phase5_provisioning_and_reproducibility.py`).
- **Frontend (`frontend/`):** `npm run typecheck` (`tsc --noEmit`) clean; `npm test -- --run` -> `21` files / `160` tests passed (`9.19s`).

---

## 4. What Needs to Be Done Next

### 4.1 Remaining Engineering & Model Refinements (No New External Permissions Needed)

> [!NOTE]
> **Status 2026-12-22:** The Qwen3-4B `qwen3_4b_empirical_v2_oot` candidate passes all five applicable gates on a 120-record, zero-skeleton-overlap `bullet_policy_brief_v3` test (§2.8), but is not promoted: life-satisfaction remains at majority-class performance, the ECE confidence interval crosses the gate threshold, and runtime calibration is scalar rather than per-domain. Validate a second unseen template family, improve that domain, and verify runtime calibration before changing the default. The `local_qlora` resolver currently chooses the first installed adapter in its priority list; therefore the earlier statement that it defaults to `qwen25_15b_empirical_v5` is stale and must be reconciled with the actual resolver before release. The text below is the original 2026-12-21 status.
>
> **Status 2026-12-21:** item 2 is done. Item 3 is implemented as the in-process `local_qlora` backend (vLLM serving config still optional). For item 1 the bounded temperature fit (`T >= 0.85`) and the full-pool `transit_35` baseline check are implemented, but the adapter has not been retrained or re-gated, so the gate results below are unchanged until re-run. New open item: re-run the full backend suite end-to-end, and add more ex-ante years (or larger cohorts) so the not-full branch of the hurdle fill intervals has enough calibration rows at cohort 240.

1. **Resolve remaining 2 OOT behavioral gates on `qwen25_15b_empirical_v4`:**
   - **`calibration_bounds` (`ECE 0.1113 > 0.08`, `Brier 0.2738 > 0.25`):** Temperature fit (`T = 0.6538`) on `n=120` slightly over-sharpened probabilities (`v3` achieved `ECE = 0.0590` with `T = 1.325`). Fit bounded/regularized temperature scaling (`T >= 0.85` or isotonic calibration) and step up to a **3B–7B backbone (`Qwen2.5-3B-Instruct` or `7B`)** on faster network/GPU hardware to push unseen `narrative_vignette_v2` Law 4736 probes (`1/9`) and `irrelevant_attribute_invariance` confidence shifts (`0.1444` max shift) cleanly into bounds.
   - **`baseline_comparison` (`max JSD = 0.7273 > 0.20` on `v4` held-out slice):** Ensure the held-out split inside `evaluate_out_of_template_qlora_adapter` evaluates baseline JSD against a larger (`n >= 16`) `35%`-shock cohort matching the Rule/Logit engine's regime coverage (`seed=99` split left low count / skew in the held-out half).
2. **Update Eurostat `data/manifest.yaml` checksum:** Review and update the revised upstream `demo_pjanmarsta` SHA-256 checksum flagged by `build-age-seeds --download`.
3. **Wire local QLoRA / vLLM adapter serving:** Connect the best verified adapter (`qwen25_15b_empirical_v4` or successor) cleanly to an optional local inference runtime (`build_vllm_serving_config`) instead of relying solely on external APIs or stub responses.

### 4.2 External Data & Human Audits Required for `CALIBRATED_EMPIRICAL` (`scorecard.py`)
As defined in [`docs/required-empirical-data-specification.md`](./required-empirical-data-specification.md), promotion past `PARTIAL_CALIBRATED` requires:
1. **Collect Dataset B — Ethics-Cleared Primary Ankara / Campus Survey (`n >= 150–300`):** Use the drafted bilingual instrument under `data/empirical_data/drafts/campus_policy_survey_v1/` to measure real resident/student reactions to EGO transit fare hikes and university tuition shifts, unblocking `behavioral_ground_truth_status`, empirical PPI de-biasing intervals, and the `0.25` `human_student_transcript_and_stated_choice_panels` scorecard weight.
2. **Audit Official ÖSYM YKS Tercih Kılavuzu (`osym_verified = True`):** Perform a human line-by-line legal check of `data/empirical_data/osym_ruleset/osym_kilavuz_ruleset_draft.yaml` against the official 2026 PDF rules (tie-break order, prior-placement `0.12 -> 0.06` OBP penalty, `ek puan`, and special-quota overflow) before enabling `osym_verified: true`.
3. **Run Approved Live Frontier LLM Benchmarks:** Execute the SHA-256 frozen `preregistration.json` call plan (`python -m societytwin.survey prereg`) against a configured live LLM endpoint across the Paired Multi-Model Lab (`Rule` vs `Logit` vs `QLoRA` vs `Frontier LLM` vs real human data).
4. **Institutional Microdata (`2–6` week lead):** Petition TÜİK (`Mikro Veri`: YMA, HBA, HİA) to remove NUTS-2 regional fallback gaps, and obtain an anonymized university registrar (`OBS`) longitudinal student-semester panel (`>= 500` transitions) for retention SMM calibration.
5. **Score Prospective `2026` Forecasts Post-Release:** Once **2026 TÜİK ADNKS** (~Feb 2027) and **realized 2026 ÖSYM placement outcomes** are released, score all `5` SHA-256 locked predictions in `preregistration.sqlite3` via `score_prospective_forecast()`.
