# Deliverable A: Executive Technical Assessment

**Project Audited:** SocietyTwin — AI-Powered Digital Society Twin for Türkiye  
**Repository:** `d:\Uni\EngDesign\AI-powered-digital-society-twin`  
**Audit Date:** December 26, 2026  
**Audit Classification:** Multidisciplinary Scientific & Software Engineering Audit (Read-Only)  
**Test Suite Verification:** Backend `pytest`: **1,164 passed, 22 skipped, 0 code failures** (1 Windows sandbox Git-Bash DLL spawn block; passes unsandboxed); Frontend `tsc --noEmit` + `vitest`: **0 type errors, 22/22 test files (163/163 tests) passed**.

---

## 1. What the Current System Actually Is

SocietyTwin is **not yet a dynamic, causally identified, or interacting Digital Society Twin of Türkiye**. Evaluated against its actual source code, SQLite state (`registry.sqlite3`, `university.sqlite3`, `university_registry.sqlite3`, `preregistration.sqlite3`), Parquet builds, and GPU experiment artifacts, the repository is an **exceptionally well-engineered dual-track exploratory simulation and statistical workbench** consisting of two distinct systems under one FastAPI (`/api/v1`, `/api/v2`) and Next.js 16 interface:

1. **Track 1 — National Synthetic Population & Persona-Conditioned AI Survey Pipeline (`src/societytwin/national/`, `src/scenarios/`, `src/societytwin/training/`, `src/societytwin/survey/`):**
   - A deterministic synthetic population reconstructor that synthesizes up to $1,000,000$ person-level records (`10,000` and `100,000` builds present on disk) representing Türkiye's **86,092,168** residents across all **81 provinces** from official aggregate TÜİK ADNKS 2025 tables and Eurostat/TÜİK 2023 age-structure seeds.
   - A reproducible cohort sampler (Simple Random Sampling, Systematic PPS, Stratified) and persona serializer (`tr-persona-card-1`) that evaluates single-shot, non-interacting policy questionnaires via pluggable backends: deterministic hash stub (`stub`), hand-specified multinomial logit (`calibrated_logit`), local 4-bit QLoRA (`local_qlora`), async REST LLM router (`native_async`), or external subprocess (`matraix`).
   - A statistical aggregation and uncertainty layer implementing Horvitz–Thompson estimation, Kish effective sample sizes, 95% Wilson intervals, 3-way stratified Rao–Wu rescaled bootstrap, ridge Multilevel Regression and Poststratification (MRP), and Prediction-Powered Inference (PPI).

2. **Track 2 — Mechanistic University Placement & Multi-Semester Retention Simulators (`src/scenarios/placement/`, `src/scenarios/university/`, `src/societytwin/candidates/`, `src/societytwin/university/`):**
   - A domain-specific microsimulation and market-clearing engine backed by local SQLite catalogs of **3,096 Ankara programs** (2019–2026) and **21,493 nationwide ÖSYM 2026 associate/bachelor programs** across 228+ universities.
   - Implements Candidate-Proposing Deferred Acceptance (Gale–Shapley) market clearing over Common-Random-Numbers (CRN) Random Utility preference lists (calibrated via Powell Simulated Method of Moments [SMM] on 2022–2024 historical program fill rates and cutoff ranks with Hurdle Split-Conformal prediction intervals), Gaussian-copula exam score generation (`Candidate V2`), and a discrete-event multi-semester student financial/academic state-transition simulator.

---

## 2. What the System Already Does Successfully

Unlike typical LLM-wrapper prototypes, the engineering discipline in this repository is remarkably strong in several areas:

1. **Rigorous Reproducibility, Provenance, and Leakage Hygiene:**
   - Counter-based SHA-256 PRNG streams (`src/societytwin/national/rng.py`) isolate randomness by `(province, attribute, seed)`, guaranteeing that adding attributes or provinces never perturbs unrelated draws.
   - Every population field carries explicit epistemic provenance (`DIRECT_SOURCE`, `CONDITIONAL_SOURCE`, `MARGINAL_INFERENCE`, `RULE_CONSTRAINED`, `DERIVED`, `ASSUMED`, `UNAVAILABLE`) rather than silently fabricating zeros or defaults.
   - Temporal cutoff enforcement (`validate_temporal_cutoff`, `predict_year_placement` split from `score_year_predictions`) provably prevents future-year target leakage in walk-forward university placement backtests (`2022–2023` train $\rightarrow$ `2024` conformal calibration $\rightarrow$ `2025` test, achieving empirical coverage PICP $= 0.896\text{--}0.916$ against a $0.90$ nominal target).
2. **Age-Seeded Demographic IPF & Raking Across All 81 Provinces:**
   - Incorporating 2023 Eurostat/TÜİK national age-by-sex seeds (`demo_pjanmarsta`, `lfsa_pgaed`) into single-year-of-age 2D Iterative Proportional Fitting (`src/societytwin/national/age_seeds.py`, `generator.py`) resolved the earlier flat-seed flaw, reducing held-out 2025 marital Total Variation Distance (TVD) from **`0.3125` to `0.0109` ($-96.5\%$)** and education TVD from **`0.2051` to `0.0586` ($-71.4\%$)** across $N = 100,000$ synthetic residents with zero hard-constraint violations.
3. **KVKK Article 6 Privacy & Security Architecture:**
   - Enforces automated TCKN checksum scrubbing and 48-column special-category denylists (`src/societytwin/empirical/kvkk.py`, `src/societytwin/training/corpus.py`) over staged empirical surveys (`WVS Wave 7 2018`, $N=2,415$; `EBRD LiTS IV 2022–2023`, $N=1,109$), loopback-only mutation middleware, reviewed cost/call budget guards, and CI static bundle secret scanning.
4. **Honest Epistemic Self-Auditing (`src/societytwin/validation/scorecard.py`):**
   - The platform's own readiness scorecard refuses to award `CALIBRATED_EMPIRICAL` status (`overall_readiness_score = 0.72–0.75`, `survey_behavioral = 0.40`), explicitly flagging missing human policy-shock ground truth and unverified ÖSYM rulesets in both API payloads and UI banners.

---

## 3. Current Scientific Foundations

The implemented modules draw on legitimate mathematical foundations where completed, though several remain disconnected:

- **Contingency-Table Information Projection:** 2-way Iterative Proportional Fitting (Deming & Stephan, 1940; Ireland & Kullback, 1968 minimum discrimination information / KL projection), raking ratio estimation, and deterministic Hamilton largest-remainder integerization (`src/societytwin/national/fitting.py`).
- **Complex Survey Sampling & Small-Area Estimation:** Horvitz–Thompson inverse-probability weighting, Kish design-effect effective sample sizes, Taylor-linearized persona-cluster variance, stratified Rao–Wu $(n_h - 1)$ rescaled bootstrap (Rao & Wu, 1988), Ridge Multilevel Regression and Poststratification (MRP; Park, Gelman, & Bafumi, 2004), and Prediction-Powered Inference bias rectification (Angelopoulos et al., 2023).
- **Two-Sided Matching & Discrete Choice Microsimulation (University Track Only):** Gale–Shapley Deferred Acceptance (Gale & Shapley, 1962; Balinski & Sönmez, 1999 Turkish centralized placement mechanism), Gaussian copula rank dependence via Cholesky factorization, Common Random Numbers (CRN) Random Utility Models (McFadden, 1974), and Simulated Method of Moments (McFadden, 1989).
- **Distribution-Free Uncertainty & Post-Hoc Calibration:** Split Conformal Prediction, Conformalized Quantile Regression (Romano, Patterson, & Candès, 2019) over cohort-component demographic projections, Hurdle Split-Conformal intervals for point-mass-saturated program fill rates, and post-hoc Temperature Scaling (Guo et al., 2017) with Bröcker (2009) Brier decomposition.

---

## 4. Biggest Scientific and Technical Limitations (Code-Verified)

Despite strong software engineering, our code-level audit uncovered **eight foundational scientific and technical defects** that currently block the platform from making defensible behavioural, policy, or Digital Twin claims:

### 4.1 Circular Synthetic Evaluation in the 86.67% QLoRA Benchmark (`corpus.py` / `qwen3_4b_empirical_v2_oot`)
The headline QLoRA benchmark (`Accuracy = 86.67%`, `Balanced Accuracy = 80.33%`, `Macro-F1 = 0.7846`, `ECE = 0.0464`, `n = 120` in `out_of_template_eval.json`) **does not measure real human behavioural prediction**. Inspection of `src/societytwin/training/corpus.py` (lines 817–1120) proves that **90 of the 120 held-out test items** (`transit_fare_policy`, `university_preference`, `abstention_safety`) have **synthetic labels sampled from hardcoded Python `if/elif` probability vectors** (`[0.92, 0.04, 0.02, 0.02]`, `[0.89, 0.05, 0.04, 0.02]`, etc.) authored to mirror `predict_rule_based_choice()`. On those 90 synthetic items, QLoRA achieves $90\%\text{--}100\%$ accuracy (`Rule JSD = 0.0000`)—proving only that a 4B LLM can learn a 50-line Python `if/else` tree across paraphrased templates. On the **only human-derived domain in that evaluation** (`life_satisfaction`, $n=30$, WVS/TÜİK), accuracy drops to **`60.0%` (exact majority-class share)** with **`Balanced Accuracy = 33.33%` (exact 3-class random chance)** and `Macro-F1 = 0.2500`. Similarly, on held-out future human respondents (`EBRD LiTS IV 2022–2023`, $n=120$ in `empirical_v5_cross_wave.json`), 4-class balanced accuracy is **`29.82%` vs `25.00%` random chance**.

### 4.2 Broken Default Runtime Adapter Resolution Causing 100% Mode Collapse (`runner.py` & Live `registry.sqlite3`)
In `src/societytwin/national/runner.py` (line 183), `_KNOWN_LOCAL_QLORA_ADAPTERS` lists `("qwen3_4b_empirical_v1", "Qwen/Qwen3-4B", 1.0)` **first**, and omits `qwen3_4b_empirical_v2_oot` entirely. Because `qwen3_4b_empirical_v1` (`BLOCKED`, $66.47\%$ skeleton overlap, uncalibrated $T=1.0$) exists on disk, actual workbench runs using `local_qlora` (verified in `registry.sqlite3` run `run_b9ea2010e596`, $n=100$ personas) loaded the wrong adapter and suffered **total mode collapse**: **`100 / 100` personas (`100.0%`) chose `reduce_optional_trips`** (`JSD = 1.0` divergence alert). Live zero-shot `native_async` runs (`run_d86f22419fb2`, $n=50$; `run_b944524e106e`, $n=20$) likewise collapsed **`100.0%`** onto `financially_strained`.

### 4.3 Missing Joint Socioeconomic Correlations & Broken `labour_status=None` Cascade (`generator.py` $\rightarrow$ `socioeconomic.py`)
The national generator (`src/societytwin/national/generator.py`) draws `marital_status`, `education_level`, and `urbanicity` **conditionally independently given `(province, age, sex)`** and leaves `labour_status`, `household_size_class`, and `household_type` permanently `None` (`UNAVAILABLE`), while households (`src/societytwin/households/`) remain strictly unlinked (`household_person_linkage = False`). Worse, when `enrich_resident_socioeconomic()` (`src/societytwin/enrichment/socioeconomic.py`, lines 211–236) enriches a national resident at experiment runtime, `record.get("labour_status")` is `None` for 100% of national records—causing **every synthetic adult aged 26–64 in Türkiye to be classified as `"not_in_labour_force"`** and assigned the non-employed income tilt!

### 4.4 No Genuine Agent-Based Interaction, Social Network, or Dynamic Feedback in the National Pipeline
In the national policy pipeline, "agents" are stateless, isolated single-turn prompt completions ($N$ independent conditional samples $Y_i \sim P_{\theta}(Y \mid X_i, \text{Policy})$). There is **no agent-to-agent interaction, no social network graph, no peer diffusion, no household budget coupling, no congestion/capacity feedback loop, and no time-stepping state transition**. Calling the national survey pipeline an "Agent-Based Model" is scientifically inaccurate; it is **stratified Monte Carlo LLM silicon sampling** (only the university placement Gale–Shapley clearing and multi-semester simulator exhibit genuine multi-agent coupling and state transitions).

### 4.5 Uncalibrated Behavioural Elasticities & Order-of-Magnitude Transit Distortion
In the Ankara $+20\%$ public transit fare scenario, empirical urban transport econometrics (documented in the repository's own `transport_data_notes.md`) places short-run transit price elasticity at $\epsilon \in [-0.2, -0.4]$, implying a **$4\%\text{--}8\%$ ridership reduction** for a $+20\%$ fare rise. Yet the recorded Sprint 0 report (`ankara_fare_hike_results.md`, $N=6$, $0.09\text{ ms}$ static heuristic fixture containing an American persona `"Casey Brooks"` and a 68-year-old pensioner paying full fare in violation of Turkish Law No. 4736!), the live 100-persona `native_async` run (`run_40cd8cb274cc`: **$78\%$ shifting/unsure**, only $22\%$ maintaining usage), and the uncalibrated `baselines.py` Logit/Rule engines (**$74\%\text{--}89\%$ shifting**) overestimate behavioural switching by **5× to 10×** because categorical stated-attitude prompts confound *marginal discontent* with *quantitative trip-volume elasticity*.

### 4.6 Zero Causal Identification Layer
Comparing a post-shock prompt ("If fares rise by 20%, what would you do?") or even paired baseline-vs-intervention simulations yields a **model-implied simulated contrast**, *not* a causal Average Treatment Effect (ATE). No Structural Causal Model (SCM), causal DAG with backdoor/confounding adjustment, Difference-in-Differences (DiD), Interrupted Time Series (ITS), or Synthetic Control estimator is implemented.

### 4.7 Missing Digital Twin Synchronization, Shared Semantic State, and Cross-Domain Coupling
Compared against ISO 23247 and Cambridge's *The World Avatar*, SocietyTwin lacks automated real-world data synchronization (ADNKS/ÖSYM imports are manual batch scripts), lacks a shared semantic graph linking residents $\leftrightarrow$ households $\leftrightarrow$ transit zones $\leftrightarrow$ universities, and runs its demographic, transit survey, and university placement subsystems as **disconnected silos**.

### 4.8 Documentation-vs-Code Drift & Operational Config Hazards
Several documents contradict the live codebase in opposite directions: `system-mechanics-and-confidence-report.md` claims *"Zero ML models are trained in this codebase, no scikit-learn or PyTorch exists, held-out validation is not implemented"* (stale—all three now exist), while `societytwin-v2-architecture.md` describes PostgreSQL, Docker, Polars, and 86.1M partitioned Parquet builds (`DOCUMENTATION ONLY`). Meanwhile, local `.env` has `SOCIETYTWIN_ENABLE_LIVE_EXECUTION=true` with an active `OPENAI_API_KEY` and a misspelled/invalid `MATRIX_PERSONA_MODEL=openai/gpt-6.2`, and `build_phase5_cost_engine_db.py` hardcodes `c:\Users\Korai\Desktop\...`.

---

## 5. What Must Change to Reach a Scientifically Defensible Digital Society Twin

To present this work confidently before an academic committee and transform it into a defensible **AI-Powered Digital Society Twin for Türkiye**, the team should execute five targeted shifts (prioritizing incremental fixes to working code over rewrites):

1. **Fix Immediate Runtime & Socioeconomic Integrity Bugs (Week 1 — Essential):**
   - Fix `_KNOWN_LOCAL_QLORA_ADAPTERS` in `runner.py` so `local_qlora` resolves calibrated, gate-audited adapters with per-domain temperature scaling instead of the broken `qwen3_4b_empirical_v1` ($100\%$ mode-collapse) checkpoint.
   - Populate person-level `labour_status` (via Eurostat/TÜİK HLFS `lfsa_pganws` age $\times$ sex $\times$ education IPF + province labour-force margins) before `socioeconomic.py` runs, eliminating the bug where all 26–64-year-olds become `"not_in_labour_force"`.
   - Separate **rule-cloning verification** from **human empirical accuracy** in all QLoRA reports and UI badges so synthetic rule labels are never pooled with human WVS/EBRD labels into a single "86.67% accuracy" headline.
2. **Adopt a Hybrid Neuro-Symbolic Choice Architecture (Essential):**
   - Stop asking LLMs to invent quantitative price elasticities in a vacuum. Anchor modal split and trip-frequency probabilities in an **empirically calibrated Random Utility / Nested Logit model** (incorporating Turkish Law No. 4736 65+ free transit, student *abonman* caps, generalized time/money cost, and income-dependent marginal utility of money), and use **LLM agents strictly for bounded-rational qualitative friction appraisal, justification synthesis, open-ended policy edge cases, and Prediction-Powered Inference (PPI) residual adjustment**.
3. **Upgrade Population Synthesis from Marginal IPF to Joint Microdata-Seeded Copula/IPU Synthesis (Important):**
   - Link individuals into coherent multi-person households via **Iterative Proportional Updating (IPU)** (Ye et al., 2009) seeded with empirical joint correlation structures from TÜİK HİA/GYKA or WVS/LiTS microdata, preserving `age × education × employment × household income` joint distributions.
4. **Add Real Human Validation & Quasi-Experimental Causal Backtesting (Essential):**
   - Administer the already-drafted ethics-cleared Ankara/campus stated-preference & revealed-commute survey (`data/empirical_data/drafts/campus_policy_survey_v1/`, $n \ge 200$) for Stanford-style human-vs-agent replication and PPI debiasing, and implement historical quasi-experimental policy backtesting (Interrupted Time Series / Synthetic Control / DiD on historical UKOME fare revisions and ÖSYM quota shifts).
5. **Introduce Lightweight Graph Interaction & Shared Entity State (Important / Advanced):**
   - Connect residents, households, provinces/districts, transit tariffs, and universities in a unified relational/semantic entity layer (Base World vs. Parallel Counterfactual Worlds) with optional sparse Watts–Strogatz / stochastic-block-model social network diffusion for multi-period policy adoption scenarios.
