# SocietyTwin: System Audit, Confidence Calibration, Fine-Tuning, and Temporal Validation Roadmap

> **Purpose:** This document consolidates a full technical audit of what is currently wrong, disconnected, or leaking in **SocietyTwin**, and provides a complete engineering and mathematical blueprint to **(1)** add calibrated confidence intervals to every forecast and prediction, **(2)** surpass MatrAIx with a fast, Türkiye- and university-tuned architecture (including open-weight LLM fine-tuning), and **(3)** enable clean out-of-time validation such as running as of `2024` to predict `2025` and scoring against real `2025` TÜİK and ÖSYM outcomes.
>
> **Companion baseline report:** [system-mechanics-and-confidence-report.md](system-mechanics-and-confidence-report.md)

---

## Executive Summary

| Dimension | Current State | Target State (After Roadmap) |
|---|---|---|
| **Architecture** | Fragmented islands (`national/`, `candidates/`, `placement/`, `university/`, `validation/reports.py`) plus slow external MatrAIx subprocesses. | Unified pipeline with native async `LiteLLM`/`vLLM` router, `Candidate v2` copula bridged into placement, and unified K5/K7 validation reporting. |
| **Calibration & Training** | Zero trained models; utility weights are uncalibrated guesses (`coefficients_calibrated = False`); LLMs run zero-shot without Turkish calibration. | ÖSYM `2019–2024` Simulated Method of Moments (SMM) calibration; TÜİK `2016–2024` time-series forecaster; QLoRA SFT + Subgroup KL-Matching + Brier-calibrated open-weight LLM. |
| **Confidence Levels** | Only cohort sampling CIs (`wilson`), CRN seed spreads (`p05–p95`), subgroup size flags (`n < 15`), and hardcoded parser confidence (`0.25–0.88`). | True predictive confidence intervals via **Split Conformal Prediction**, **Rao–Wu Survey Bootstrap + MRP**, **Temperature Scaling on logprobs**, **Prediction-Powered Inference (PPI)**, and **ABC/Bootstrap parameter posteriors**. |
| **Temporal Validation (`2024 -> 2025`)** | National TÜİK controls enforce `<= reference_year`, **but** University Placement has **4 temporal-leakage bugs** (leaking same-year `success_rank`, 2026 tuition, 2026 score CDFs, and 2026-only catalog). | Strict `as_of_year` / `prediction_year` isolation across both TÜİK and ÖSYM pipelines, enabling rigorous out-of-time `2024 -> 2025` backtests plus pre-registered prospective scoring. |

---

## 1. Comprehensive Audit: What Is Wrong or Incomplete Right Now

Direct inspection of the repository reveals **six structural/modeling flaws** and **four temporal-leakage bugs**.

### 1.1 Disconnected Subsystems ("Parallel Islands")
- **Two competing candidate generators:** [src/societytwin/candidates/academic_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/academic_v2.py#L22-L170) implements a **5×5 Cholesky Gaussian Copula** over ÖSYM cumulative score distributions (`TYT`, `SAY`, `EA`, `SÖZ`, `DİL`), paired with MEB/YÖK evidence ([economic_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/economic_v2.py), [intelligence_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/intelligence_v2.py)). However, the active Placement service ([university_service.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/university_service.py#L464-L472)) calls [cohort_synth.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/cohort_synth.py#L337-L343), which draws `TYT` and a single primary score **independently** (losing cross-track correlation) and cannot bridge Candidate v2 cleanly because [compatibility_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/compatibility_v2.py#L40-L62) fails `strict=True` whenever diploma eligibility or need-based aid is unknown.
- **TÜİK-anchored placement ignores YÖK geographic inflows:** In [cohort_synth.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/cohort_synth.py#L450-L506), `build_tuik_anchored_candidates` never calls `_load_ankara_od_provinces` (`yok_2021_ankara_od_flows.csv`), whereas `build_standalone_test_cohort` (`line 554`) does. Sampling a national TÜİK population weights applicants by overall youth share instead of observed university mobility flows; filtering to `"06"` omits all out-of-province applicants.
- **Scenario filter drops:** [adapter.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/adapter.py#L52) enforces only 5 filters (`minimum_age`, `maximum_age`, `province_codes`, `adult_only`, `required_attributes`). Filters like `education_levels`, `sexes`, and `marital_statuses` are marked as `unenforced_filters` and block execution.
- **Disconnected evaluation & reporting:** [results.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/results.py#L17-L46) (`MIN_GROUP_PERSONAS = 10`, Wilson CIs) runs independently from the K5/K7 validation suite ([validation/reports.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/validation/reports.py#L793), [behavioral.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/validation/behavioral.py)), which is not wired into live `/api/v2/runs/{id}/aggregate`.

### 1.2 Severe Quota-Scaling Distortion at Default Cohort Sizes
Look at `_scale_quotas_to_cohort` in [university_service.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/university_service.py#L351-L385):
- Every open program is clamped to `new_cap = max(1, int(round(p.capacity * factor)))` (`line 377`), and `target_total = max(len(open_progs), int(round(cohort_size * 0.86)))` (`line 362`).
- When simulating the validated Ankara catalog (~1,200+ open programs) at the default `cohort_size = 200`, **every open program—whether its real quota is 5 seats or 300 seats—clamps to 1 seat**, producing **1,200+ seats for 200 applicants**. That eliminates real seat competition, distorts fill rates, and invalidates cutoff calibration unless cohort size scales substantially above program count or capacities are handled proportionally/probabilistically.

### 1.3 Validated Historical Data Sitting Uncalibrated on Disk
Rich local datasets already exist in the workspace ([evidence_availability_and_gaps_matrix.csv](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/tuik_province_data/osym/evidence/evidence_availability_and_gaps_matrix.csv), [data/raw/tuik_package/](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/data/raw/tuik_package/)):
- **ÖSYM / YÖK / MEB (2019–2026):** `ankara_programs_2019_2026_validated.csv`, `ankara_admissions_tracks_2019_2026_validated.csv`, `ankara_tuition_2026_2027_complete_validated.csv`, `osym_cumulative_score_distributions_2019_2026.csv`, `osym_preference_rank_shares_2024_2026.csv`, `yok_2021_ankara_od_flows.csv`, `meb_province_12th_grade_cohorts_2025_2026.csv`, and `osym_2021_gender_by_score_bin.csv` / `retake_count_by_score_bin.csv`.
- **TÜİK Package (2016–2025):** 33 province-level datasets (vital fertility/mortality, migration by reason, labor force rates, SES shares, wellbeing, 2024–2030 projections) plus 10 national/NUTS-1/2 surveys listed in `not_province_level.csv` (SILC, HBA, HLFS, ICT use, family structure).
- **Gap:** None of these are used to calibrate `PreferenceModelConfig` ([university_query.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_query.py#L30-L88)), `UtilityWeights` ([university/models.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/models.py#L40-L63)), held-out demographic checks ([validation.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/validation.py#L226)), or out-of-time demographic/placement backtests.

### 1.4 Missing Person-Level Socioeconomic & Mobility Variables
- In [generator.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/generator.py#L38-L40), resident rows lack `labour_status`, `household_size_class`, `household_type`, `income`, `car_ownership`, and `district`.
- As [matraix-findings-and-implementation-roadmap.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/matraix-findings-and-implementation-roadmap.md#L74-L82) and [EXPERIMENT_RESULTS.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/experiments/matraix_simulation/EXPERIMENT_RESULTS.md#L101-L104) showed, without these decision-salient attributes, LLMs fall back on generic pre-training stereotypes.
- `marital_status` and `education_level` condition only on `sex` (ignoring `age × sex` correlations on the default path), and `education_attainment_by_sex` scales an ~1.34M smaller universe per sex without tracking foreign-resident status ([tuik_package_mapping.yaml](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/data/tuik_package_mapping.yaml#L84-L87)).

### 1.5 Slow External MatrAIx Subprocess & Missing Baselines
- [MatraixBackend](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/runner.py#L119-L220) + [matraix_batch.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/agents/matraix_batch.py) shells out to a separate external Python interpreter, writes per-trial YAML/TOML files to disk sequentially, drops Turkish-specific fidelity through [matraix_projection.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/matraix_projection.py#L36-L62), and never captures **token logprobs**.
- The async `LiteLLM` + `BehaviorFrame` + **Rule-Based & Elasticity Baseline** architecture proposed in [societytwin-v2.1-architecture.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/societytwin-v2.1-architecture.md#L74-L169) has not been implemented.
- [university_llm.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_llm.py#L188-L250) defaults to `sample_size=15`, creates a fresh `OpenAI` client per thread, and outputs unweighted counts with no confidence intervals.

### 1.6 Simplified University Rules & Static Rivals
- [placement/engine.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/engine.py) models **general quotas only** (omitting *okul birincisi*, 34+ women, earthquake-affected, and *şehit/gazi* sub-quotas) and holds rival institutions fixed (`rivals_fixed = True`).
- [university/cohort.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/cohort.py#L44-L58) and [semester_engine.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/semester_engine.py#L130-L204) use uncalibrated retention, attendance, and grading equations.

---

## 2. Temporal Year Handling & Leakage Audit (`2024 -> 2025` Validation)

To validate forecasts by **setting the system to year `2024`, predicting `2025`, and comparing against real `2025` data**, every input must obey a strict causal cutoff (`observed_year <= as_of_year`).

### 2.1 Current Year-Control Status Across Modules

| Subsystem | Parameter | Leakage-Safe Today? | Verified Behavior |
|---|---|---|---|
| **National TÜİK Controls & Context** | `reference_year` | **Yes** | `ControlStore.best` ([controls.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/controls.py#L239-L249)) filters `y <= reference_year`; `province_environment` ([environment.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/environment.py#L43-L52)) filters `period_end <= reference_year` and blocks `is_projection` rows. |
| **Candidate v2** | `reference_cycle` | **Yes** | [academic_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/academic_v2.py#L46-L141) locks score tables to `exam_year == str(reference_cycle)` and blocks mismatched cycles unless explicitly overridden. |
| **University Placement Simulator** | `admission_year` | **NO (4 bugs)** | Leaks same-year outcome ranks, `2026` tuition, `2026` score CDFs, and `2026`-only catalog rows. |

### 2.2 The 4 University Temporal-Leakage Bugs to Fix
1. **Same-year outcome rank leaks into input prestige:** [university/service.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/university/service.py#L466-L485) (`line 471`, `line 528`) loads `success_rank` from `admission_year <= target_year` and prefers `target_year`'s own realized `success_rank` as the candidate-visible `university_rank`. **Fix:** For predicting year $T$, candidate-visible ranks must strictly query `admission_year <= T - 1`, reserving year $T$'s realized `success_rank` and `placed_students` strictly for post-run evaluation.
2. **2026 tuition leaks into earlier years:** [university/service.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/university/service.py#L486-L500) picks `MAX(t2.academic_year_start)` with no `<= target_year` filter, silently attaching `2026–2027` TRY tuition to `2024` or `2025` runs. **Fix:** Filter `academic_year_start <= target_year` (leaving tuition explicitly `unavailable` / `None` when historical fees are absent, or restricting unpriced historical backtests to State `0 TL` programs unless historical fee CSVs are added).
3. **2026 score CDFs leak into earlier years:** [cohort_synth.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/cohort_synth.py#L60-L63) sets `latest_year = max(r["exam_year"] for r in rows)` (**2026**), ignoring `admission_year`. **Fix:** Parameterize `_load_osym_cdf_bins(evidence_dir, exam_year=...)` to select the exact `target_year` (or `<= target_year - 1` for strictly ex-ante pre-exam forecasts).
4. **Catalog restricted to 2026 active programs:** [osym_importer.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/university/osym_importer.py#L93-L103) builds the `programs` table from `admission_year == 2026` (`active_2026`), dropping programs that closed or merged before 2026. **Fix:** Store per-year active program rows or generate year-indexed snapshots (`--target-year 2024`, `--target-year 2025`).

### 2.3 Separating Model Types for `2024 -> 2025` Validation
- **Statistical, Demographic & Placement Models:** Out-of-time `2024 -> 2025` testing is 100% mathematically valid once leakage bugs are fixed. Note that historical foundation-university tuition (`2019–2024`) is absent from the current CSVs ([university-validation.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/university-validation.md#L82)), so fee-free `2024 -> 2025` validation applies directly to **State (`Devlet`) programs (`0 TL`)** unless historical tuition records are ingested.
- **Pre-Trained Cloud LLMs:** Any LLM released in 2025–2026 has 2025 knowledge baked into its weights (**pretraining hindsight leakage**). To validate LLMs without hindsight leakage:
  1. Benchmark **pre-2025 open-weight checkpoints** (with training/fine-tuning strictly `<= 2024`),
  2. Run **anonymized / counterfactual prompt ablations** (testing response sensitivity to policy deltas rather than memorized facts), and
  3. Run **pre-registered prospective predictions** ([validation-strategy.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/validation-strategy.md#L86))—hashing forecasts today (`2026`) for unreleased `2026/2027` TÜİK/ÖSYM releases and scoring upon publication.

---

## 3. Algorithms for True Confidence Levels Across Every Prediction Type

```mermaid
flowchart LR
    U1["University Placement & Retention"] --> A1["SMM Calibration (CMA-ES / Powell) on 2019-2024"]
    A1 --> A2["ABC-SMC / Parametric Bootstrap Posterior"]
    A2 --> A3["Split Conformal Prediction on Validation Residuals"]
    A3 --> C1["Calibrated 90% / 95% Cutoff & Fill Intervals"]

    U2["LLM Survey & Policy Experiments"] --> B1["Token Logprobs + Temperature Scaling"]
    B1 --> B2["MRP + Rao-Wu Survey Bootstrap (Cohort x Draws x Paraphrases)"]
    B2 --> B3["Prediction-Powered Inference (PPI) with Real Survey Anchors"]
    B3 --> C2["Total-Uncertainty CIs + Calibrated Self-Confidence"]

    U3["Demographic & Macro Time-Series"] --> D1["Cohort-Component + LightGBM Quantile Regression"]
    D1 --> D2["Conformalized Quantile Regression (CQR) on 2016-2024 Folds"]
    D2 --> C3["Guaranteed Coverage PICP / MPIW Forecasts"]
```

### 3.1 University Placement & Retention Confidence (`src/scenarios/placement/` & `university/`)
1. **Simulated Method of Moments (SMM) Calibration:**
   - Estimate $\theta = (\beta_{\text{rank}}, \beta_{\text{cost,low}}, \beta_{\text{cost,mid}}, \beta_{\text{cost,high}}, \beta_{\text{home}}, \beta_{\text{fit}}, \tau_{\text{outside}})$ by minimizing weighted moment discrepancy against observed ÖSYM/YÖK moments (program cutoffs, fill rates, preference-rank `1..24` shares, and YÖK province OD inflows):
     $$\hat{\theta} = \arg\min_\theta \bigl(m_{\text{sim}}(\theta) - m_{\text{obs}}\bigr)^\top W \bigl(m_{\text{sim}}(\theta) - m_{\text{obs}}\bigr)$$
   - Optimize using **CMA-ES** or **Powell / Nelder–Mead** over CRN-matched Gale–Shapley evaluations on `2019–2023` (validate on `2024`, test on `2025`).
2. **Parameter & Cohort Uncertainty Propagation:**
   - Sample $B = 100\text{–}200$ parameter vectors $\theta^{(b)}$ via **Approximate Bayesian Computation (ABC-SMC)** or **Cluster Bootstrap across years/programs**, paired with fresh synthetic cohort/CRN seeds, yielding full posterior predictive distributions.
3. **Split Conformal Prediction Intervals:**
   - On held-out validation years (`2024`), compute normalized absolute residuals $r_{p,t} = \frac{|y_{p,t}^{\text{actual}} - \hat{y}_{p,t}|}{\hat{\sigma}_{p,t}}$ for cutoffs, fill rates, and demand.
   - Set $q_{1-\alpha} = \text{Quantile}_{1-\alpha}(\{r_{p,t}\})$ to issue prediction intervals $\hat{y}_{p,T} \pm q_{1-\alpha}\hat{\sigma}_{p,T}$ with guaranteed finite-sample marginal coverage.

### 3.2 LLM Survey & Policy Confidence (`src/societytwin/national/` & `agents/`)
1. **Logprob Extraction + Temperature Scaling:**
   - Capture raw token **logprobs** over closed option IDs (or run $k=5$ stochastic draws) to obtain probability distributions $p_{\text{raw}}(y \mid x_i)$ rather than hard single choices.
   - Fit temperature $T > 0$ (or Dirichlet calibration) by minimizing Negative Log-Likelihood (NLL) on real Turkish survey calibration items, tracking **Expected Calibration Error (ECE)** and **Brier Score**.
2. **Rao–Wu Survey Bootstrap + Multilevel Regression & Poststratification (MRP):**
   - Fit a regularized multilevel model predicting choice probabilities across demographic cells (`province × age × sex × education × income`), then post-stratify to the 86.09M TÜİK control totals.
   - Compute `95%` confidence intervals over $B = 500$ **Rao–Wu rescaled bootstrap** replicates spanning **(a)** cohort sampling, **(b)** LLM logprob/draw variance, and **(c)** prompt-paraphrase perturbations—so intervals reflect sampling, model, and prompt uncertainty together.
3. **Prediction-Powered Inference (PPI):**
   - Where small real Turkish survey samples exist ($n_{\text{real}}$), combine cheap LLM predictions on large synthetic cohorts with the observed residual bias on the real sample:
     $$\hat{\mu}_{\text{PPI}} = \frac{1}{N}\sum_{i=1}^N f_{\text{LLM}}(x_i^{\text{synth}}) + \frac{1}{n_{\text{real}}}\sum_{j=1}^{n_{\text{real}}} \bigl(y_j^{\text{real}} - f_{\text{LLM}}(x_j^{\text{real}})\bigr)$$
   - This produces **asymptotically unbiased estimates and valid confidence intervals** even when the LLM has systematic bias in Türkiye.

### 3.3 Demographic & Macro Time-Series Forecasting
- Implement a **Cohort-Component Projection** alongside a **LightGBM / Ridge Conformalized Quantile Regression (CQR)** model predicting age-group/province shares $q_{0.05}, q_{0.50}, q_{0.95}$ using lagged `population_by_age_sex`, `vital_fertility`, `vital_mortality`, and `internal_migration` (`2016–2024` rolling folds).
- Report **Pinball Loss**, **PICP** (Prediction Interval Coverage Probability), **MPIW** (Mean Prediction Interval Width), **TVD**, **JSD**, and **MAE**, benchmarked against TÜİK's `population_projections_2024_2030.csv`.

---

## 4. Surpassing MatrAIx: Türkiye & University Architecture + Fine-Tuning

MatrAIx relies on 1,290 global/US-centric dimensions, heavy external subprocess/Docker harnesses, zero-shot prompting, and no calibrated institutional clearing. SocietyTwin can outperform it across four upgrades:

### 4.1 Native Async Inference Router (`src/societytwin/agents/router.py`)
- Implement the `v2.1` native `asyncio` + `LiteLLM` / `OpenAI`-compatible router outputting a strict `BehaviorFrame`:
  - Persistent connection pooling + `asyncio.Semaphore` concurrency,
  - Cryptographic response cache (`SQLite`/`DuckDB`), hard USD budget guard, and **token logprob capture**,
  - **Mandatory 3-engine comparison** on every run: **(1) Rule-Based Micro-Agent**, **(2) Calibrated Elasticity/Logit Baseline**, and **(3) LLM Agent** on the exact same cohort.

### 4.2 Türkiye-Grounded Persona & Context Enrichment
- Bridge the 10 national/NUTS-1/2 surveys in `not_province_level.csv` (SILC income, HBA transport/education expenditure shares, HLFS employment status, ICT use) onto person records via **IPF / Conditional Copula** tagged explicitly as `REGIONAL_SURVEY_INFERENCE`, plus proxies for `car_ownership`, `occupation_or_student_status`, and `concession_eligibility` (e.g., 65+ free transit Law 4736).
- Inject salient `ProvinceEnvironment` indicators (provincial GDP, unemployment, local fare levels, housing/rent context) directly into prompts so LLMs anchor on real Turkish economic constraints rather than inventing Western defaults.
- Maintain **Hybrid Neuro-Symbolic Separation**: deterministic Python computes all arithmetic, budget gaps, YKS *baraj* gates, and Gale–Shapley matching; LLMs handle only subjective trade-offs and qualitative rationales among feasible options.

### 4.3 3-Stage Fine-Tuning Pipeline for Open-Weight Turkish Personas
Using an open-weight 7B–14B backbone (`Qwen2.5-7B-Instruct`, `Qwen2.5-14B-Instruct`, or Turkish-adapted `Llama-3-8B`) with **4-bit QLoRA** (trainable on a single 24–48 GB GPU and served locally via `vLLM`/`Ollama` at $0 API cost with full logprobs):

1. **Stage 1 — Turkish Grounding Corpus:**
   - Build `(Persona Card + Turkish Province Context + Scenario) -> (Choice + Rationale + Confidence)` pairs anchored to TÜİK Life Satisfaction / HBA / SILC aggregates, WVS/EVS Türkiye items, and ÖSYM/YÖK preference/mobility patterns (strictly KVKK Art. 6 compliant).
2. **Stage 2 — Distributional Alignment (Solving Mode Collapse):**
   - Standard SFT causes **variance collapse** (every persona picks the subgroup mode). Follow SFT with **Subgroup KL-Matching / GRPO**: over batches grouped by demographic stratum $g$, minimize
     $$\mathcal{L}_{\text{dist}} = D_{\text{KL}}\!\left(p_{\text{empirical}}(\cdot \mid g) \;\Big\|\; \frac{1}{|B_g|} \sum_{i \in B_g} p_\theta(\cdot \mid x_i)\right)$$
     forcing the fine-tuned model to preserve real within-group diversity across Türkiye.
3. **Stage 3 — Calibrated Confidence & Abstention Training:**
   - Extend `BehaviorFrame` with `"confidence": <float in [0,1]>` and `"uncertainty_reason": <str>`.
   - Train with **Brier Score** $(\text{conf}_i - \text{correct}_i)^2$ + **ECE regularization** + explicit **abstention examples** when decision-critical facts (like car ownership or income) are `unavailable`, followed by post-hoc Temperature Scaling on validation logprobs.

---

## 5. Phased Implementation Plan

### Phase 1 — Fix Architectural Disconnects & Temporal Leakage (Priority: Immediate)
- **Files:** [university/service.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/university_service.py), [societytwin/university/service.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/university/service.py), [osym_importer.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/university/osym_importer.py), [cohort_synth.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/cohort_synth.py), [compatibility_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/compatibility_v2.py), [adapter.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/adapter.py)
- **Deliverables:**
  1. Fix the **4 temporal-leakage bugs** (`as_of_year` / `prediction_mode`: lagged `success_rank < target_year`, `tuit_map <= target_year`, parameterized `_load_osym_cdf_bins(..., exam_year=...)`, year-scoped catalog snapshots).
  2. Fix `_scale_quotas_to_cohort` so small cohorts never clamp every program to `1` seat (`cohort_size >= 3,000` for full Ankara runs or proportional probabilistic/weighted quota scaling).
  3. Bridge `Candidate v2` (5×5 Gaussian Copula + MEB/YÖK flows) cleanly into `placement/` (relaxing `strict=True` defaults via explicit provenance warnings in `compatibility_v2.py`).
  4. Enforce `sexes`, `marital_statuses`, `education_levels`, `urbanicities` in `adapter.py` and unify `results.py` with `validation/reports.py` (K5/K7).

### Phase 2 — Calibration, Backtesting & Conformal Uncertainty Engine
- **New / Updated Modules:** `src/scenarios/placement/calibration.py`, `src/societytwin/uncertainty/` (`conformal.py`, `bootstrap.py`, `calibration.py`), `src/societytwin/forecasting/` (`cohort_component.py`, `cqr.py`), [validation.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/validation.py)
- **Deliverables:**
  1. Implement SMM optimizer (CMA-ES / Powell) calibrating `PreferenceModelConfig` on `2019–2023` ÖSYM data, validating on `2024`, and locking `2025` test evaluation (`coefficients_calibrated = True`).
  2. Implement **Split Conformal Prediction**, **ABC/Bootstrap parameter intervals**, and **Rao–Wu Survey Bootstrap + MRP + PPI**.
  3. Add **Held-Out Demographic Validation** and the **TÜİK 2016–2024 $\rightarrow$ 2025 Cohort-Component + LightGBM CQR** time-series forecaster with PICP/MPIW/TVD/JSD scoring.

### Phase 3 — Native Async `LiteLLM`/`vLLM` Router & Turkish Socioeconomic Enrichment
- **New / Updated Modules:** `src/societytwin/agents/router.py`, `src/societytwin/agents/baselines.py`, [enrichment/engine.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/enrichment/engine.py), [runner.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/runner.py), [university_llm.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_llm.py)
- **Deliverables:**
  1. Build async router supporting logprobs, SQLite prompt caching, hard spend cap, `BehaviorFrame` + `confidence` schema, and prompt-paraphrase ensembles ($m \times k$).
  2. Run deterministic Rule-Based and Elasticity/Logit baselines automatically alongside every LLM run.
  3. Enrich persons with NUTS-1/2 survey conditionals (SILC income, HBA budgets, HLFS status) + `ProvinceEnvironment` prompt context injection.

### Phase 4 — QLoRA Fine-Tuning & Automated Behavioral Validation Gates
- **New / Updated Modules:** `training/` (dataset builder, QLoRA SFT + Subgroup KL-Matching + Brier calibration trainer, Temperature Scaler), [behavioral.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/validation/behavioral.py), CI tests
- **Deliverables:**
  1. Fine-tune `Qwen2.5-7B/14B-Instruct` strictly on `<= 2024` Turkish survey/ÖSYM distributions for clean `2025` evaluation, then deploy via `vLLM`.
  2. Enforce automated pytest gates before publishing results: attribute adherence checks, prompt sensitivity $\le 5\%$, district-name bias ablation, ECE / Brier calibration bounds, Conformal PICP $\ge 1 - \alpha$, and LLM vs. Rule/Logit baseline comparison.
