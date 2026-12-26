# SocietyTwin: System Mechanics, Algorithms, "Predictions," and Confidence Level Report

> **Superseded:** This report reflects an earlier repository state and contains outdated claims about model training and uncertainty methods. Use the current [Full System Flow, Experiments, Training, and Confidence report](system-overview-and-confidence-report.md) for the current implementation.

> **Scope & Purpose:** This technical report explains how **SocietyTwin** works end-to-end as currently implemented in this repository, how it produces simulated/counterfactual outcomes, which mathematical and computational algorithms power each subsystem, what every "confidence" metric in the codebase actually measures, and whether any models were trained or calibrated. Every statement, parameter, and equation below is grounded directly in the current source code and documentation.

---

## Executive Summary

| Question | Short Answer |
| :--- | :--- |
| **How does the project work in general?** | SocietyTwin is a modular research platform with two main active pipelines backed by FastAPI (`/api/v2`, `/api/v1`) and a Next.js UI: **(1)** a **National Synthetic Population & AI Survey/Policy Pipeline** grounded in official TÜİK aggregate tables, and **(2)** **University Placement & Multi-Semester Policy Simulators** (plus an experimental staged Candidate v2 pipeline). |
| **How does it make "predictions"?** | It explicitly **does not claim to predict real-world human or individual behavior**. Instead, it runs **exploratory counterfactual simulations** via **(a)** zero-shot LLM roleplay on synthetic persona cards, or **(b)** deterministic/parametric random-utility and matching algorithms using uncalibrated assumptions. |
| **What algorithms does it use?** | Hamilton largest-remainder allocation, 2-way Iterative Proportional Fitting (IPF) with structural zeros, weight raking, SHA-256 deterministic RNG streams, PPS/stratified sampling, Horvitz–Thompson + Kish effective-sample-size weighting, Candidate-Proposing Deferred Acceptance (Gale–Shapley), Common Random Numbers (CRN) random-utility / softmax logit choice models, Gaussian copulas, and zero-shot JSON-validated LLM orchestration. |
| **What is the confidence level?** | There is **no single overall prediction accuracy or confidence score**. Different subsystems compute specific, narrow uncertainty or parsing metrics: **95% Wilson intervals** (persona sampling only), **$\alpha = 0.01$ Bonferroni z-tests** (source-table fit only), **`LOW CONFIDENCE` flags** for subgroups $n < 15$, **5th–95th percentile spreads (`p05`–`p95`)** across Monte Carlo seeds, and a **0.25–0.88 heuristic prompt-parsing confidence score**. |
| **Was it trained to report confidence?** | **No.** Zero ML models are trained in this codebase, no LLMs are fine-tuned, no prompt asks an LLM to self-report confidence, and all utility coefficients are uncalibrated (`coefficients_calibrated = False`). All reported confidence figures come from closed-form statistics or hardcoded rule thresholds. |

---

## 1. General Architecture & How the Project Works

SocietyTwin separates **synthetic population records** (purely statistical, no LLM), **personas** (deterministic views controlling what facts are visible), and **active AI agents / mechanistic simulators** (run only on bounded cohorts). Generating 100,000 synthetic residents therefore never requires 100,000 LLM calls.

```mermaid
flowchart TD
    TUIK["Official Aggregate Data (TÜİK 81 Provinces / ÖSYM & YÖK Evidence)"] --> CTRL["Control Store & Mapping (sources.py, controls.py)"]
    CTRL --> POP["National Population Generator (generator.py, fitting.py, constraints.py)"]
    POP --> VAL["Source-Fit Validation (validation.py)"]
    POP --> COH["Seeded Cohort Sampling (cohorts.py: SRS, PPS, Stratified)"]

    COH --> PERS["Persona Cards (personas.py: visible vs hidden attributes)"]
    SCEN["Natural Language Prompt / Scenario YAML (compiler.py)"] --> EXP["Experiment Definition & Plan Guard (experiments.py)"]
    PERS --> EXP
    EXP --> RUN["National Runner (runner.py: stub / matraix fake or live / replay)"]
    RUN --> AGG["Weighted Aggregation & 95% Wilson CIs (results.py)"]

    POP --> CAND["TÜİK-Anchored Synthetic Candidates (placement/cohort_synth.py)"]
    UNIDB["University SQLite Registry (university/importer.py, db.py)"] --> PLAC["Milestone 1: Placement Simulator (placement/engine.py)"]
    CAND --> PLAC
    UCOMP["University Query Compiler (university_compiler.py)"] --> PLAC
    PLAC --> URET["Milestone 2: Multi-Semester Simulator (university/semester_engine.py)"]
    PLAC --> ULLM["Optional Live LLM Applicant Panel (university_llm.py)"]
```

### 1.1 National Synthetic Population & Experiment Pipeline (`src/societytwin/national/`)
1. **Data Ingestion & Control Store** ([sources.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/sources.py), [controls.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/controls.py)):
   - Ingests aggregate TÜİK province-level tables (covering all 81 provinces from the local TÜİK package or historical Ankara extracts) into standardized control tables: `population_age_sex` (root), `marital_status_sex`, `education_sex`, and `urbanicity_sex` (2025 reference year), alongside 472–497 province-level context indicators (kept in `ProvinceEnvironment`, never copied into person rows).
   - Enforces strict missingness semantics (`OBSERVED`, `NOT_REPORTED`, `UNKNOWN`, `NOT_APPLICABLE`, `STRUCTURALLY_UNAVAILABLE`) so missing cells are never turned into zeros. Labour status and person-level household attributes remain `UNAVAILABLE` (`None`) on the core national path because only survey rates or household-unit counts exist at province level ([docs/national-pipeline.md §3.4](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/national-pipeline.md#L201-L230)).
   - Excludes KVKK Article 6 special-category attributes (ethnicity, religion, political opinion, health) and uses fictional IDs (`ST2025-06-0000123`), never real citizens.
2. **Population Generation & Constraints** ([generator.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/generator.py), [constraints.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/constraints.py), [vocab.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/vocab.py)):
   - Generates a Parquet build (`records.parquet` + `manifest.json`) of $N$ records (up to `MAX_SIZE = 1,000,000`, typically 10K or 100K representing all `86,092,168` residents via `population_weight`).
   - Records every field's provenance class (`DIRECT_SOURCE`, `CONDITIONAL_SOURCE`, `MARGINAL_INFERENCE`, `RULE_CONSTRAINED`, `DERIVED`, `ASSUMED`, `UNAVAILABLE`).
   - Validates source-fit and hard constraints (`0` constraint violations required) in [validation.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/validation.py).
3. **Cohort Sampling & Persona Building** ([cohorts.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/cohorts.py), [personas.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/personas.py)):
   - Filters and draws reproducible samples up to `MAX_SAMPLE = 10,000` (experiment cap `HARD_MAX_AGENTS = 1,000`).
   - Renders deterministic persona cards (`tr-persona-card-1`). By default, single-year `age` is hidden from the AI model with an explicit note that showing an `ASSUMED` uniform draw within the 5-year band would create false precision.
4. **Controlled Experiment Execution & Aggregation** ([experiments.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/experiments.py), [runner.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/runner.py), [results.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/results.py), [compiler.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/compiler.py)):
   - Compiles natural-language prompts or YAML definitions into a reviewed experiment plan with `plan_hash`, `idempotency_key`, `confirm: true`, call cap (`HARD_MAX_CALLS = 5000`), and optional cost cap.
   - Executes via `StubBackend` (offline deterministic prompt-hash selector), `MatraixBackend` (`fake` smoke client or gated `live` provider calls), or `ReplayBackend` (exact cache replay).
   - Parses structured JSON answers strictly (never guessing choices from malformed text) and computes weighted population shares and 95% Wilson intervals.

### 1.2 University Placement, Multi-Semester Retention & Candidate v2 Pipelines
1. **Milestone 1 — University Placement Simulator** ([src/scenarios/placement/](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/engine.py), [cohort_synth.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/cohort_synth.py)):
   - Anchors candidate demographics to a saved TÜİK population (or standalone test fixtures) while synthesizing YKS exam scores (`TYT`, `SAY`, `EA`, `SÖZ`, `DİL`), budgets, and preferences explicitly tagged `Evidence.ASSUMED`.
   - Applies policy levers (`UNI-001` tuition %, `UNI-002` aid budget, `UNI-005` quota changes, `UNI-006` installment plans, *baraj* rank shifts, scholarship tiers) and runs centralized placement against a program catalog (either demo offerings or the SQLite university registry of Ankara institutions).
   - Produces paired baseline-vs-policy comparison metrics, cutoffs, fill rates, revenue, and candidate migration flows ([comparison.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/comparison.py), [university_analytics.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_analytics.py)).
2. **Milestone 2 — Multi-Semester University Decision Simulator** ([src/scenarios/university/](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/semester_engine.py)):
   - Consumes placed cohorts via handoff ([cohort.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/cohort.py)) or builds synthetic multi-year student cohorts.
   - Steps semester-by-semester through financial aid allocation, enrollment decision choice, course seat waitlisting, attendance/stress feedback, grading, GPA updates, and retention/dropout/graduation tracking.
   - Optionally invokes a live LLM applicant/student panel ([university_llm.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_llm.py)) on a sampled subset of candidates.
3. **Experimental Modules & Staged Candidate v2**:
   - **Candidate v2** ([src/societytwin/candidates/](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/academic_v2.py)): Experimental staged pipeline (`demographics_v2` → `academic_v2` → `economic_v2` → `intelligence_v2`) feeding deterministic utility preference lists (`Method A`) vs. bounded shortlist / MatrAIx ranking (`Method B`).
   - **Optional Population Extensions (Off by Default)**: Broad-age marital transfer ([marital.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/marital.py)), unlinked household size/type builds ([src/societytwin/households/](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/households/generator.py)), and DEGURBA resident sidecars ([src/societytwin/enrichment/](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/enrichment/engine.py)).

---

## 2. How Can It Make "Predictions"?

**Epistemic Boundary:** SocietyTwin explicitly forbids presenting outputs as real-world predictions. The backend (`INFERENCE_NOTE` in [results.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/results.py#L20-L22)), the placement disclaimers ([placement/models.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/models.py#L22-L26), [university/models.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/models.py#L16-L20)), and the frontend banner ([Notices.tsx](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/frontend/src/components/Notices.tsx#L2)) all state:
> *"Synthetic personas and AI-generated responses. Not real people. Not a prediction of real behaviour."*

Rather than forecasting reality, the platform generates **counterfactual simulation outcomes** through **two mechanisms** (plus two non-predictive test modes):

1. **Zero-Shot Pre-Trained LLM Persona Conditioning** ([runner.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/runner.py#L119-L220), [university_llm.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_llm.py#L181-L250)):
   - In live mode (`SOCIETYTWIN_ENABLE_LIVE_EXECUTION=1` with configured API keys), each sampled synthetic persona card, province statistics, and policy scenario is passed to an external LLM (`openai/gpt-4o`, `openai/gpt-4o-mini`, `gemini/gemini-2.5-flash`, etc.).
   - The LLM predicts what a resident or applicant *might* choose using its **general pre-trained world priors** conditioned on the supplied prompt—not from any locally trained Turkish behavioral model.
   - As demonstrated in the historical Ankara A/B proof-of-concept ([EXPERIMENT_RESULTS.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/experiments/matraix_simulation/EXPERIMENT_RESULTS.md#L101-L104)), when attributes like income or digital literacy are absent from the persona card, the LLM imputes them from pre-training stereotypes/priors.
2. **Parametric / Mechanistic Utility & Clearing Models** ([preference_model.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/preference_model.py#L49-L120), [decision_engine.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/decision_engine.py#L80-L208)):
   - The University simulators project policy impacts (e.g., application drop after a tuition hike, cutoff score shifts, multi-semester retention deltas) by evaluating deterministic utility formulas and hard eligibility/financial constraints over synthetic agents.
   - Because behavioral parameters (such as income-band price sensitivities `beta_cost_by_income` and utility `beta_*` weights) are **uncalibrated defaults** (`coefficients_calibrated=False`), these models answer *"what follows logically from these assumed behavioral elasticities and ÖSYM-style rules?"* rather than *"what will real Turkish students actually do?"*.
3. **Offline Pipeline-Testing Placeholders (Non-Predictive)**:
   - `StubBackend` ([runner.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/runner.py#L68-L95)) chooses an option via `sha256(system + user + sample_index + seed) % len(options)`.
   - MatrAIx `fake` transport and Method B offline stubs produce schema-valid dummy JSON with zero model intelligence.
4. **Deferred / Unimplemented ML Forecasting**:
   - The superseded v1 architecture ([architecture-v1-demographic.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/archive/architecture-v1-demographic.md#L228-L234)) proposed a `scikit-learn` Ridge / Gradient Boosting demographic forecasting baseline, which [docs/methodology.md §11](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/methodology.md#L54) records as **future work**. No ML forecasting code exists in `src/`.

---

## 3. Algorithms Used Across Subsystems

### 3.1 National Synthetic Population Synthesis
- **Hamilton / Largest-Remainder Integer Allocation** (`largest_remainder` in [fitting.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/fitting.py#L13-L36)): Allocates integer record counts across 81 provinces (with optional `--min-per-province` floor) and across `age_group × sex` cells deterministically without changing totals. Empty cells at small sample sizes are collapsed into the nearest allocated band of the same sex ([generator.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/generator.py#L204-L224)).
- **2-Way Iterative Proportional Fitting (IPF)** (`ipf_2d` in [fitting.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/fitting.py#L48-L79)): Maximum-entropy Deming–Stephan fitting used when TÜİK publishes only `sex × category` marginals rather than full `age × sex × category` joints.
  - For **education**, IPF runs over **single years of age** (assuming uniform population within 5-year bands) with **structural zeros** below lenient school-completion ages (`primary: 9`, `basic_8yr: 13`, `lower_secondary: 13`, `upper_secondary: 16`, `higher_education: 18`, `masters: 21`, `doctorate: 24` in [constraints.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/constraints.py#L27-L35)).
  - For **marital status** and **settlement type**, IPF without structural zeros reduces algebraically to conditioning on sex within the `15+` or full universe ([model.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/model.py#L9-L12)). An optional experimental Ankara marital transfer ([marital.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/marital.py)) uses `ipf_2d` on a `15–24 / 25+` national seed.
- **Weight Raking / Raking Ratio Estimation** (`rake` in [fitting.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/fitting.py#L98-L144)): Starting from `design_weight = cell_population / cell_records`, iteratively scales record `population_weight` values across province margins (`tol = 1e-10`, `RAKE_MAX_ITER = 5000`). Margins are dropped and logged rather than forced if weights violate `WEIGHT_RATIO_BOUNDS = (0.05, 20.0)` ([generator.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/generator.py#L43-L47)).
- **Counter-Based SHA-256 Streams** ([rng.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/rng.py)): Independent deterministic PRNG streams keyed by `(province, attribute, seed)` ensure adding a province or attribute never perturbs draws for another.

### 3.2 Cohort Sampling, Survey Aggregation & Source-Fit Validation
- **Three Seeded Sampling Designs** ([cohorts.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/cohorts.py#L74-L189)):
  1. `simple_random`: Equal-probability sampling without replacement via seeded Fisher–Yates shuffle.
  2. `weighted` (`weighted_pps`): Systematic Probability Proportional to Size (PPS) sampling on a seeded random order, promoting high-weight records to certainty (`inclusion_probability = 1.0`).
  3. `stratified`: Proportional allocation across one stratum field via `largest_remainder`, followed by SRS within each stratum.
- **Horvitz–Thompson Analysis Weighting** ([cohorts.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/cohorts.py#L61-L64), [results.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/results.py#L34-L59)): Each valid response receives weight $w_i = \frac{\text{population\_weight}_i}{\pi_i \cdot R}$ (where $\pi_i$ is inclusion probability and $R$ is repetitions).
- **Source-Fit Validation Metrics** ([validation.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/validation.py#L54-L131)): Computes **Total Variation Distance (TVD)** ($\frac{1}{2}\sum |p_i - q_i|$), **Jensen–Shannon Divergence (JSD, base 2)**, **SRMSE**, maximum percentage-point error, and cell $z$-scores against official tables.

### 3.3 University Placement & Multi-Semester Decision Algorithms
- **Candidate-Proposing Deferred Acceptance (Gale–Shapley)** ([placement/engine.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/engine.py#L75-L215)):
  - Processes candidate preference queues against each program's `general` quota using min-heaps (`heapq`) keyed by `_WorstFirst`.
  - Uses fixed-point score quantization (`score_precision_decimals = 5`) and a strict total-order tie-break chain (`effective_score` → `raw_score` → `obp_contribution` → optional `pref_rank` → optional `age` → terminal `canonical_id` or `seeded_hash`).
  - Verifies post-run capacity conservation, unique assignment, eligibility, and **stability (zero justified envy)**.
- **Random-Utility Preference Model with CRN** ([preference_model.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/preference_model.py#L49-L210)):
  - Scores candidate $i$ for program $p$ as:
    $$U(i, p) = \beta_{\text{rank}}\cdot\text{rank\_score}_p - \beta_{\text{cost}}(\text{income}_i)\cdot\frac{\text{net\_tuition}_{i,p}}{\text{cost\_unit}} + \beta_{\text{home}}\cdot\mathbb{I}(\text{same\_province}) + \beta_{\text{fit}}\cdot\text{score\_fit}_{i,p} + \text{dept\_aff}_{i,p} + \varepsilon_{i,p}$$
  - Uses Common Random Numbers (CRN) via `Stream` or vectorized SplitMix64 hashing (`_splitmix_u01_pair`) so baseline and counterfactual runs share identical $\varepsilon_{i,p} \in [-0.45, +0.45]$ taste shocks. Programs failing affordability, eligibility, or `outside_option_threshold` are dropped before Gale–Shapley runs.
- **Constrained Softmax Multinomial Logit Choice** ([university/decision_engine.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/decision_engine.py#L42-L208)):
  - First filters to the strictly feasible choice set $A(i,t) \subseteq \{\text{enroll\_full\_load}, \text{enroll\_reduced\_load}, \text{transfer\_lower\_cost\_program}, \text{pause\_stop\_out}, \text{withdraw}\}$ (checking holds, `hard_exclude` affordability, stop-out limits).
  - Evaluates $U(i,a,t) = \beta_0(a) + \beta_{\text{cost}}\cdot\text{NetCost} + \beta_{\text{credits}}\cdot\text{ExpectedCredits} + \beta_{\text{gpa}}\cdot\text{ExpectedGPA} + \beta_{\text{ttd}}\cdot\text{TimeToDegree} + \beta_{\text{personal}}\cdot\text{PersonalFactors}$, applies numerically stabilized softmax $P(a) = \frac{\exp(U_a - \max U)}{\sum_{a'} \exp(U_{a'} - \max U)}$, and draws via deterministic CRN streams.
- **Discrete-Event Semester Loop** ([semester_engine.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/semester_engine.py#L1-L218), [financial_ledger.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/financial_ledger.py)):
  - Enforces accounting identities ($\text{NetTuition} = \text{PublishedTuition} - \text{Grants} - \text{Discounts}$; $\text{LiquidityGap} = \max(0, \text{PaymentsDue} - \text{AvailableCash})$), allocates course seats prioritizing failed prerequisites and upper-year students, and models financial-stress feedback loops lowering attendance and grades.

### 3.4 Experimental Candidate v2 Algorithms (`src/societytwin/candidates/`)
- **Gaussian Copula for Exam Scores** ([academic_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/academic_v2.py#L22-L170)): Performs Cholesky decomposition on a $5 \times 5$ score-type correlation matrix (`TYT`, `SAY`, `EA`, `SOZ`, `DİL`), maps correlated standard normals through `NormalDist().cdf(...)` onto empirical ÖSYM cumulative score-threshold bins (`osym_cumulative_score_distributions_2019_2026.csv`), and interpolates uniformly within each score interval.
- **Behavioral Traits & Priority Softmax** ([intelligence_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/intelligence_v2.py#L38-L65)): Generates $\text{Beta}(2,2)$ traits via the median of 3 uniform draws (`sorted(3 uniforms)[1]`) and draws 5-factor priority weights via conditional logistic-normal softmax.
- **Interval-Bounded Multi-Attribute Utility (`Method A`)** ([method_a_engine.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/method_a_engine.py#L104-L128)): Computes exact `lower` and `upper` utility bounds alongside configured-default utility when catalog attributes (e.g., tuition or language) are missing.

---

## 4. Confidence Levels in the Codebase

There is **no global confidence score** for real-world predictive accuracy. Instead, five distinct confidence or uncertainty concepts exist in separate modules—each with a narrow, strictly defined scope:

| Metric / Flag | Exact Value / Threshold | Where Computed | What It Actually Measures | What It Does **NOT** Measure |
|---|---|---|---|---|
| **95% Wilson Score Confidence Interval (`ci95`)** | $95\%$ confidence ($z = 1.959964$) on Kish $n_{\text{eff}} = \frac{(\sum w_i)^2}{\sum w_i^2}$ | [results.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/results.py#L25-L47) | **Persona sampling variance only** when drawing a finite cohort sample from the synthetic population (`MIN_GROUP_PERSONAS = 10` suppression). | LLM stochasticity, prompt phrasing sensitivity, demographic inference error, or real-world validity. |
| **Bonferroni Binomial Noise Test ($\alpha$)** | Familywise $\alpha = 0.01$ ($99\%$ familywise confidence), `min_group_records_for_noise_test = 30` | [validation.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/validation.py#L33-L51) | Whether unweighted synthetic record shares lie within binomial sampling noise of the input TÜİK control tables. | Behavioral realism or held-out attribute accuracy. |
| **Subgroup `LOW CONFIDENCE` Flag** | Sample size $n < 15$ | [reports.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/validation/reports.py#L791-L808), [reports.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/validation/reports.py#L1749-L1755) | Marks small demographic subgroups in K7 evaluation reports as `LOW CONFIDENCE` and omits intervals to avoid misleading inference. | Real-world empirical calibration. |
| **CRN Monte Carlo Spread (`p05`–`p95`)** | 5th to 95th percentile ($90\%$ empirical interval) across paired replications | [university/experiments.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/experiments.py#L44-L67) | Monte Carlo variance across random seeds under **assumed** logit utility parameters (supplemented by Low/Med/High elasticity presets in placement). | Parameter estimation error or real student behavior. |
| **Heuristic Query-Parser `confidence`** | `0.88` (default), `0.78` (directional phrasing), `0.45` (unresolved entities), `0.25` (out of scope) | [university_compiler.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_compiler.py#L793-L821) | Hardcoded rule confidence in how cleanly a natural-language prompt parsed into `UniversityQuerySpec` fields. | Accuracy or reliability of the simulation results. |
| **Historical Answer `confidence` Slot** | `float \| None` (default `None` / omitted) | [historical.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/experiments/historical.py#L62-L67), [AnswerCell.tsx](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/frontend/src/components/AnswerCell.tsx#L13) | Schema pass-through if an imported external MatrAIx run recorded a numeric confidence field per answer. | Never populated or requested by current SocietyTwin prompts. |

---

## 5. Was It Trained to Say Anything About Confidence Level?

**No.** Neither the population/simulation engines nor the AI prompts involve any model training, fine-tuning, or learned uncertainty estimation:

1. **Zero ML Training Code or Libraries:** [`pyproject.toml`](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/pyproject.toml#L11-L24) and [`requirements-api.lock`](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/requirements-api.lock) contain only web/data/numerical packages (`fastapi`, `pydantic`, `pyarrow`, `numpy`, `openpyxl`, `PyYAML`, optional `openai`). There is no `scikit-learn`, `pytorch`, `tensorflow`, `xgboost`, or model-training script in the repository.
2. **External Zero-Shot LLMs Only:** Live experiments call pre-trained third-party models (`openai/gpt-4o`, `gpt-4o-mini`, `gemini-2.5-flash`) via zero-shot prompting ([runner.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/runner.py#L119-L220), [university_llm.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_llm.py#L36-L72)). No model was trained or fine-tuned on Turkish citizens, TÜİK surveys, or ÖSYM placement records.
3. **Prompts Do Not Request Confidence:** Neither the national experiment JSON schema ([experiments.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/national/experiments.py#L314-L327)) nor the university LLM prompt ([university_llm.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university_llm.py#L211-L220)) asks the model to report a confidence score—they request only structured option choices (`choice` / `baseline_action` / `policy_action`) and brief rationales.
4. **Uncalibrated Behavioral Coefficients:** Every mechanistic utility parameter in [preference_model.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/placement/preference_model.py), [university/models.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/scenarios/university/models.py#L40-L63), and [intelligence_v2.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/candidates/intelligence_v2.py#L18-L35) is manually specified (`coefficients_calibrated = False`), not estimated via maximum likelihood, regression, or Bayesian inference from empirical choice data.

### Summary Table: Origin of Every System Component

| Component | Statistical Fitting (From Aggregate Tables) | Deterministic Rules / Uncalibrated Assumptions | Zero-Shot External LLM | Custom ML Training / Fine-Tuning |
|---|---|---|---|---|
| **Demographic Population Records** | Yes (IPF, raking, Hamilton allocation) | Yes (uniform within 5-yr age band, 90+ top-code, school min ages) | No | **None** |
| **National Survey Responses** | Weighted back via Horvitz–Thompson + Wilson CIs | Yes (`stub` hash / `fake` transport placeholders) | Yes (optional gated `live` mode) | **None** |
| **University Placement & Retention** | Optional ÖSYM cumulative score bins / YÖK OD weights | Yes (Gale–Shapley, uncalibrated logit $\beta$'s, synthetic budgets) | Optional (`university_llm.py` panel) | **None** |
| **Confidence Levels & Intervals** | Closed-form sampling statistics (Wilson CI, Kish $n_{\text{eff}}$, Bonferroni $z$) | Hardcoded parser scores (`0.25–0.88`) & subgroup thresholds (`n < 10` / `n < 15`) | Not requested in prompts | **None** |

---

## 6. Known Evidence & Validation Gaps

As documented in [docs/national-pipeline.md §1 & §15](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/national-pipeline.md#L77-L98), [docs/validation-strategy.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/validation-strategy.md#L1-L15), and [docs/university-validation.md](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/docs/university-validation.md#L167-L198):
- **Source-fit validation is implemented and passing** (e.g., 100K national build reproduces the 81-province 2025 ADNKS population of `86,092,168` with `0` constraint violations and national record shares within sampling noise).
- **Held-out demographic validation** (comparing unobserved cross-tabulations against withheld TÜİK tables) is **not implemented**.
- **Behavioral validation & empirical calibration** (comparing LLM persona choices or university logit coefficients against real Turkish survey microdata, revealed transit elasticities, or historical ÖSYM applicant preference lists) is **not implemented**—in part because key ground-truth microdatasets (person-level labour/income by province, EGO econometric elasticities, individual YKS preference rankings) are unavailable or blocked ([behavioral.py](file:///d:/Uni/EngDesign/AI-powered-digital-society-twin/src/societytwin/validation/behavioral.py#L209-L250)).
