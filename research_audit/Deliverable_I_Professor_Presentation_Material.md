# Deliverable I: Professor Presentation Material & Oral Defense Q&A

**Purpose:** Academic slide-ready presentation blueprint and rigorous, evidence-backed oral defense answers enabling the engineering team to present **SocietyTwin** honestly, persuasively, and with complete scientific authority before university professors and external examiners.

---

## Part 1: Structured Academic Presentation Blueprint (12 Slides)

### Slide 1 — Project Description: What SocietyTwin Is (and Is Not)
- **Title:** *SocietyTwin: Toward a Hybrid Neuro-Symbolic Digital Society Twin for Türkiye*
- **Core Definition:** A reproducible computational social-science and policy-simulation platform anchored in official Turkish aggregate statistics (**TÜİK ADNKS 2025**: $86,092,168$ residents across all **81 provinces**, Eurostat/TÜİK demographic series, and **21,493 ÖSYM higher-education programs**).
- **Honest Scientific Positioning:** SocietyTwin is designed for **population-level counterfactual policy exploration, institutional mechanism stress-testing, and distributional equity analysis**—*not* for predicting specific named citizens (strictly compliant with **KVKK Law No. 6698 Article 6**).

### Slide 2 — Scientific Motivation
- **Why Türkiye Needs Micro-Founded Policy Simulation:**
  1. Macro averages hide **sharp statutory and socioeconomic discontinuities** in Türkiye: Law No. 4736 (free municipal transit at age $\ge 65$), student *abonman* step-tariffs, YKS centralized placement rank cutoffs (*baraj* & Madde 3.2 tie-breakers), and acute inflation/income-quintile asymmetry.
  2. Traditional econometric regressions struggle with qualitative institutional frictions and open-ended policy rules, whereas naive zero-shot LLM "persona chatbots" hallucinate elasticities, flatten demographic variance, and lack statistical calibration.

### Slide 3 — Research Problem
- **The Fundamental Tension in AI Social Simulation:**
  - *Aggregate Demographic Reconstruction Gap:* Official Turkish tables publish 1-way/2-way provincial margins (`age × sex`, `education × sex`, `marital × sex`) without person-level joint microdata.
  - *Behavioural Fidelity vs. Enactment Gap:* An LLM that *obeys* a persona prompt ($>90\%$ adherence) frequently **fails to predict real human choice distributions** (collapsing onto stereotypes or overstating price switching by $5\times\text{--}10\times$).
  - *Causal Gap:* Comparing simulated prompt answers does not automatically identify a causal policy treatment effect.

### Slide 4 — Core Research Questions
- **RQ1 (Population Synthesis):** How accurately can multi-source Iterative Proportional Fitting (IPF), national age-structure seeds, copulas, and Iterative Proportional Updating (IPU) reconstruct Türkiye's 81-province joint socioeconomic structure from aggregate TÜİK tables?
- **RQ2 (Neuro-Symbolic Behaviour):** Does a **hybrid neuro-symbolic architecture**—combining calibrated econometric Random Utility / market-clearing models with bounded, logprob-calibrated LLM agents and Prediction-Powered Inference ($\text{PPI++}$)—outperform pure LLMs and pure statistical baselines on held-out Turkish empirical benchmarks?
- **RQ3 (Counterfactual Policy Validity):** Under what structural and quasi-experimental conditions do Parallel-World simulations align with historical Turkish policy shocks (UKOME transit tariff revisions and ÖSYM quota/tuition shifts)?

### Slide 5 — Scientific Foundations
- **Information Projection & Survey Sampling:** Deming–Stephan (1940) / Ireland–Kullback (1968) minimum-KL IPF, Deville–Särndal (1992) bounded raking, Horvitz–Thompson estimation, Rao–Wu (1988) rescaled bootstrap, and Ridge-MRP post-stratification.
- **Microeconometrics & Market Clearing:** McFadden (1974) Random Utility / Nested Logit, Kahneman–Tversky (1979) reference-dependent loss aversion, and Gale–Shapley (1962) / Balinski–Sönmez (1999) student-optimal Deferred Acceptance.
- **Distribution-Free Uncertainty & Debiasing:** Romano et al. (2019) Conformalized Quantile Regression (CQR), Hurdle Split-Conformal intervals, Guo et al. (2017) Temperature/Isotonic calibration, and Angelopoulos et al. (2023) Prediction-Powered Inference.

### Slide 6 — Existing Implemented Architecture (Verified in Code)
- **Scale & Test Verification:** 101 FastAPI endpoints, 26 Next.js 16 pages, **1,164 passing Python tests + 163 passing frontend tests**, counter-based SHA-256 PRNG streams, tamper-evident pre-registration ledger (`preregistration.sqlite3`).
- **Two Working Tracks:**
  1. *National Pipeline:* 81-province 100K Parquet generator (cutting held-out 2025 marital TVD from `0.3125 -> 0.0109` [$-96.5\%$] and education TVD `0.2051 -> 0.0586` [$-71.4\%$]) $\rightarrow$ seeded cohort sampler $\rightarrow$ multi-backend runner (`stub`, `logit`, 4-bit `QLoRA`, async `httpx`, `MatrAIx`) $\rightarrow$ Rao–Wu + Ridge-MRP aggregator.
  2. *University Simulator:* 3,096 Ankara & 21,493 national ÖSYM programs $\rightarrow$ Candidate V2 Gaussian Copula scores $\rightarrow$ Powell SMM-calibrated Gale–Shapley placement (`2024 -> 2025` walk-forward Hurdle-Conformal coverage `PICP = 0.896–0.916` vs. `0.90` target).

### Slide 7 — Comparison With Related Research Systems
- **MatrAIx (Li et al., 2026):** Adopted record-vs-agent separation & JSON survey telemetry; *diverged* by grounding in official 81-province TÜİK statistics, survey weighting, and econometric baselines rather than UX/Web product testing.
- **Cambridge World Avatar (Akroyd et al., 2021) & City-Scale Twin (Nochta et al., 2021):** Adopted Parallel-World counterfactual branching, purpose-driven administrative resolution, and governance transparency; *adding* unified DuckDB entity graph.
- **Sabancı Crowd Simulation (Türkay et al., 2009):** Adapting **Shannon Entropy & KL-Divergence Expectance Maps** from 2D crowd pixels to 81-province socioeconomic shock surfaces.
- **Stanford Generative Agents (Park et al., 2023; 2024):** Rejected costly Smallville NL memory loops for 100K cohorts; adopting Park et al. (2024)'s **2-week human test–retest validation benchmark**.

### Slide 8 — Honest Audit of Current Limitations (What We Found & Disclose)
1. **QLoRA Synthetic-Label Confound:** The `86.67%` OOT QLoRA benchmark (`Qwen3-4B`) proves $90\%\text{--}100\%$ rule/statutory adherence on 90 synthetic items, **not** human prediction (human WVS/TÜİK life-satisfaction slice = `33.3%` balanced accuracy; cross-wave EBRD LiTS = `29.8%`), and a priority bug in `runner.py` loaded an older `BLOCKED` checkpoint causing mode collapse.
2. **Missing Joint Socioeconomic Links:** `labour_status` is `None` in core resident rows (breaking adult employment enrichment), attributes are conditionally independent given `(province, age, sex)`, and households are unlinked.
3. **Transit Elasticity & Causal Gap:** Single-shot LLM survey prompts overestimate transit mode switching ($78\%$ vs. $4\%\text{--}8\%$ empirical short-run elasticity) and lack formal causal identification or primary human policy-shock ground truth.

### Slide 9 — Proposed Target Hybrid Neuro-Symbolic Architecture
- **Division of Scientific Labor:**
  - *Symbolic/Econometric Core:* Linked IPU households + HLFS/Copula socioeconomics + calibrated **Nested Logit / Prospect Theory / LES budget identity** + **BPR congestion & Gale–Shapley market equilibrium** + sparse **Friedkin–Johnsen social contagion**.
  - *Neural/LLM Layer:* Stratified **Archetype Agents** + human-calibrated QLoRA/API router providing bounded qualitative utility residuals (gated by `ΔTVD < 0` on held-out human data) and auditable natural-language rationales.
  - *Causal & Twin Backbone:* Unified **DuckDB Entity Graph (`OntoSocietyTR`)**, CRN Parallel Worlds ($\mathcal{W}_0$ vs. $\mathcal{W}_1 \dots \mathcal{W}_K$), and historical DiD / ITS / Synthetic Control backtesting.

### Slide 10 — Five-Level Scientific Validation Strategy
- **Level 1 (Population):** Held-out 2025 Eurostat/TÜİK multi-way TVD/JSD & microdata Cramér's $V$ correlation matrix preservation.
- **Level 2 (Persona):** Zero programmatic statutory contradictions + blinded Turkish rater non-inferiority vs. real `EBRD LiTS` cards.
- **Level 3 (Behavioural):** Ethics-cleared $N = 250\text{--}300$ 2-wave Ankara human panel benchmarked against **14-day human test–retest consistency $R_{\text{human}}$** and demographic baseline $M_2$.
- **Level 4 (Aggregate Predictive):** Ex-ante walk-forward Conformal/CQR coverage (`PICP ~ 0.90`) + SHA-256 pre-registered 2026 forecasts awaiting Feb 2027 ADNKS release.
- **Level 5 (Policy Counterfactual):** Historical UKOME transit DiD/ITS (Full-Fare vs. 65+ Law 4736 exempt control) and ÖSYM Synthetic Control with Cinelli–Hazlett confounding bounds.

### Slide 11 — Prioritized Roadmap
- **Stage 1 (Essential — Weeks 1–4):** Fix `runner.py` QLoRA resolver & split rule-vs-human metrics; add HLFS `labour_status` IPF; implement Nested Logit + paired CRN Parallel-World transit engine; upgrade to weighted $\text{PPI++}$; launch Ankara 2-wave human survey & historical DiD/SCM backtests.
- **Stage 2 (Important — Weeks 5–8):** Copula + IPU linked households; BPR congestion & Sabancı KL/Entropy maps; DuckDB unified entity graph.
- **Stage 3 (Advanced — Weeks 9–12):** Sparse social-network contagion; multi-horizon elasticity adaptation; cross-domain University $\rightarrow$ Migration $\rightarrow$ Transit cascades.

### Slide 12 — Expected Academic & Engineering Contributions
1. First open, KVKK-compliant, 81-province synthetic population & linked microsimulation pipeline grounded in official Turkish statistics with cryptographic provenance and pre-registration.
2. Empirical demonstration—with negative results transparently reported—of why pure LLM silicon sampling fails on price-elasticity shocks (variance collapse & hypothetical framing bias) and how **gated neuro-symbolic RUM + $\text{PPI++}$** resolves it.
3. Validated centralized university placement & municipal transit policy twin uniting matching theory, discrete choice econometrics, conformal uncertainty, and information-theoretic shock maps.

---

## Part 2: Defensible Answers to the 15 Mandatory Professor Questions

### Q1. What scientific problem does our platform solve?
**Answer:** It addresses the **micro-to-macro policy evaluation gap under aggregate data privacy constraints in Türkiye**. Public agencies (TÜİK, ÖSYM, municipalities) publish aggregate marginals rather than linked individual microdata due to KVKK Law No. 6698, yet real policy interventions—such as UKOME transit tariff hikes or YÖK university quota/tuition shifts—operate non-linearly across heterogeneous citizens subject to statutory kinks (e.g., Law No. 4736 65+ exemptions, YKS rank cutoffs, household liquidity bounds). Our platform reconstructs statistically calibrated synthetic micro-populations from official aggregates and evaluates counterfactual interventions across subgroups with explicit uncertainty bounds.

### Q2. What scientific theories support it?
**Answer:** Five established pillars support the architecture:
1. **Information Theory & Contingency Projection:** Minimum Kullback–Leibler divergence Iterative Proportional Fitting (Deming & Stephan, 1940; Ireland & Kullback, 1968) and survey calibration raking (Deville & Särndal, 1992).
2. **Microeconometric Random Utility & Behavioural Economics:** McFadden's (1974) Random Utility Theory (Multinomial/Nested Logit) augmented with Kahneman & Tversky's (1979) reference-dependent loss aversion and Stone–Geary budget constraints.
3. **Market-Clearing Mechanism Design:** Gale–Shapley (1962) / Balinski–Sönmez (1999) Candidate-Proposing Deferred Acceptance for Türkiye's centralized YKS university placement.
4. **Complex Survey & Distribution-Free Statistical Inference:** Horvitz–Thompson estimation, Rao–Wu (1988) rescaled bootstrap, Multilevel Regression and Poststratification (MRP), Split/Hurdle Conformal Prediction (Romano et al., 2019), and Prediction-Powered Inference (Angelopoulos et al., 2023).
5. **Socio-Technical Digital Twin Theory:** Cambridge *World Avatar* Base-vs-Parallel-World separation (Akroyd et al., 2021) and Sabancı information-theoretic Entropy/KL Expectance feedback maps (Türkay et al., 2009).

### Q3. Why did we choose these algorithms?
**Answer:** Every algorithm was selected to match the exact mathematical structure of available Turkish data:
- **Age-Seeded 2D IPF + Bounded Raking** because TÜİK publishes provincial `sex × category` totals without provincial `age × category` cross-tabs; seeding IPF with 2023 Eurostat/TÜİK national single-year age curves preserves realistic age odds ratios while matching every province's 2025 total exactly (`marital_tvd` reduced by $96.5\%$).
- **Gaussian Copula (`academic_v2.py`)** because YKS track scores (`TYT, SAY, EA, SÖZ, DİL`) have non-Gaussian empirical ÖSYM marginals coupled by strong latent student-ability correlation.
- **Gale–Shapley Deferred Acceptance + Hurdle Split-Conformal (`placement/`)** because ÖSYM placement is a deterministic priority-matching market whose program fill rates have a point mass at $1.0$ plus tied over-quota overflow ($1.03$), where standard Gaussian or clipped conformal bands fail (`PICP = 0.62` before vs. `0.896–0.916` with Hurdle Conformal).
- **Rao–Wu Bootstrap + Ridge-MRP + $\text{PPI++}$** because sampled AI cohorts have unequal inclusion weights, small provincial sample sizes, and systematic LLM bias requiring gold-standard human rectification.

### Q4. Why do we need LLM agents at all if we have mathematical models?
**Answer:** We do **not** use LLMs to do arithmetic, population synthesis, or baseline price-elasticity math—vectorized econometrics does that $10,000\times$ cheaper and with provable calibration. LLMs are needed for **three specific capabilities where pure equations fail**:
1. **Natural-Language Policy & Institutional Rule Compilation:** Translating unstructured municipal/YÖK policy proposals into structured scenario parameters and detecting qualitative edge cases.
2. **Multi-Attribute Qualitative Friction Appraisal:** Reasoning over unstructured contextual trade-offs not captured in historical tabular regressors (e.g., winter walking feasibility vs. parking search friction in Kızılay vs. multi-modal transfer penalties).
3. **Explanatory Mechanism Generation:** Producing auditable qualitative rationales explaining *why* distinct socioeconomic archetypes face different adaptation barriers—while our adoption gate (`estimator.py::gated_estimates`) guarantees the LLM can only tilt quantitative probabilities when it demonstrably improves held-out human fit ($\Delta\text{TVD} < 0$).

### Q5. What makes our agents different from ordinary chatbot responses?
**Answer:** Six technical mechanisms separate our agents from an ordinary ChatGPT prompt:
1. **Population-Calibrated Sampling & Survey Weights:** Agents are drawn via known inclusion probabilities $\pi_i$ from an 81-province ADNKS-calibrated frame and aggregated via Horvitz–Thompson + Ridge-MRP weights, not ad-hoc persona anecdotes.
2. **Provenance & Visibility Firewall:** `ASSUMED` attributes (such as uniform single-year age inside a 5-year band) are hidden from prompts to prevent false precision, and missing critical facts trigger explicit `ABSTAIN` tokens rather than hallucination.
3. **Prefix-Trie First-Divergent-Token Logit Extraction:** Instead of sampling noisy free-text words, `qlora_trainer.py` and `router.py` extract exact normalized token log-probabilities over the closed option tree and apply disjoint post-hoc temperature calibration.
4. **Statutory Invariance Gates:** Automated controlled probes verify 100% compliance with Turkish law (e.g., Law No. 4736 65+ free transit) and district-label bias ablation ($\text{JSD} \le 0.03$).
5. **Three-Engine Divergence Auditing:** Every run is automatically benchmarked on the identical cohort against deterministic Rule and Random-Utility Logit baselines, firing a `divergence_alert` if $\text{JSD} > 0.20$.
6. **Cryptographic Replay & Pre-Registration:** Every prompt boundary, seed, and response is SHA-256 hashed for exact zero-cost deterministic replay.

### Q6. How does our synthetic population represent Türkiye?
**Answer:** Honestly and with explicit scope boundaries:
- **What It Represents Accurately Today:** All **81 provinces** ($86,092,168$ residents, TÜİK ADNKS 2025) across `province × age_group × sex`, age-calibrated `marital_status` ($\text{TVD} = 0.0109$), age-calibrated `education_level` ($\text{TVD} = 0.0586$), and `urbanicity`, with zero structural constraint violations.
- **What It Does NOT Yet Represent (and How We Are Fixing It):** Because provincial person-level labour and household-roster tables are unpublished, core resident rows currently lack observed `labour_status`, linked family rosters, and lateral `education × marital × income` joint correlations. Stage 1–2 of our roadmap adds Eurostat/TÜİK HLFS employment IPF, microdata-seeded copulas, and IPU person–household linkage.

### Q7. How do we simulate a policy intervention?
**Answer:** In our university placement simulator today—and across all national scenarios under our Stage 1 Parallel-World upgrade—we execute a **Paired Common-Random-Numbers (CRN) Parallel-World Protocol**:
1. Lock an immutable **Base World ($\mathcal{W}_0$)** snapshot as of `as_of_year` and fix each agent's idiosyncratic random utility/sampling seed stream.
2. Fork **Counterfactual Parallel Worlds ($\mathcal{W}_1 \dots \mathcal{W}_K$)** modifying *only* the statutory policy parameters (e.g., $+10\%, +20\%, +30\%$ adult fare while holding Law 4736 65+ and student *abonman* rules at their legal values).
3. Compute baseline choices $Y_i(\mathcal{W}_0, \varepsilon_i)$ and counterfactual choices $Y_i(\mathcal{W}_k, \varepsilon_i)$ through the hybrid choice + equilibrium clearing engine, isolating individual transitions $\Delta_i = Y_i(\mathcal{W}_k) - Y_i(\mathcal{W}_0)$ free of Monte Carlo seed noise.

### Q8. How do we model interactions and behavioural changes?
**Answer:** We distinguish current reality from our target architecture clearly:
- **Currently Implemented:** Our **University Placement & Multi-Semester engines** model genuine multi-agent market competition (Gale–Shapley scarce seat clearing where every higher-ranked applicant's preference list shifts lower-ranked applicants' cutoffs) and dynamic state feedback (course-seat waitlists and liquidity stress reducing attendance/GPA and driving stop-out/dropout). By contrast, our **National Survey pipeline** currently runs independent single-shot responses without interaction.
- **Target Upgrade:** Adding (1) BPR road/transit congestion fixed-point feedback, (2) Sabancı-style provincial KL-Divergence Expectance maps, (3) IPU intra-household budget/car sharing, and (4) sparse Friedkin–Johnsen / Linear Threshold peer contagion (`< 50 ms` sparse matrix math).

### Q9. How do we measure confidence?
**Answer:** We **never** output a single arbitrary "confidence %." Instead, we decompose uncertainty mathematically into distinct components:
1. **Finite-Sample Cohort Sampling Uncertainty:** 95% Wilson intervals on Kish effective sample size $n_{\text{eff}}$ and stratified Rao–Wu $(n_h - 1)$ rescaled bootstrap SEs.
2. **Model Stochasticity & Prompt Paraphrase Uncertainty:** Variance across $R$ stochastic draws and $M$ neutral prompt paraphrases inside the 3-way Rao–Wu bootstrap.
3. **Probability Calibration Quality:** Proper scoring rules—Negative Log-Likelihood, Excess Brier Score above the Bröcker Bayes floor, and Expected Calibration Error.
4. **Finite-Sample Out-of-Sample Prediction Intervals:** Distribution-free Conformalized Quantile Regression (CQR) for demographic projections and Hurdle Split-Conformal intervals for program fill rates & cutoff ranks (`PICP = 0.896–0.916` at $90\%$ nominal level).
5. **Epistemic Readiness Tier (`scorecard.py`):** Explicitly labels runs without human ground truth as `EXPLORATORY / PARTIAL_CALIBRATED` rather than hiding structural uncertainty.

### Q10. How do we know our results are accurate?
**Answer:** Only where out-of-sample empirical evidence proves it—and where it does not yet, we report negative results openly:
- **Proven Accurate Out-of-Sample:** (a) 2025 held-out national marital and education age distributions (`TVD = 0.0109` and `0.0586` using 2023 seeds); (b) strictly ex-ante walk-forward `2022–2023 -> 2024 -> 2025` Ankara ÖSYM placement conformal interval coverage (`89.6%–91.6%` vs `90%` nominal) and `2025 -> 2026` nationwide 1,661-program fill-rate backtest (`MAE = 0.0431`, Spearman $r = 0.7225$).
- **Proven NOT Yet Accurate (Disclosed Honestly):** Individual attitudinal prediction on held-out real humans (`WVS 2018` / `EBRD LiTS IV 2022–2023` balanced accuracy is `~30%–40%`), and uncalibrated zero-shot LLM transit switching (`78%` vs `4%–8%` econometric benchmark). Notably, our `86.67%` QLoRA OOT metric reflects **statutory/rule adherence on synthetic items (`90%–100%`)**, *not* human prediction (`33.3%` balanced accuracy on the life-satisfaction slice).

### Q11. How do we validate our predictions against real people and real-world data?
**Answer:** Through a **Five-Level Validation Pyramid**:
- *Level 1 & 2:* Held-out TÜİK/Eurostat multi-way cross-tabs, microdata Cramér's $V$ correlations, and blinded Turkish rater plausibility tests against real `EBRD LiTS` respondent cards.
- *Level 3 (Real Citizens):* Ethics-cleared 2-wave Ankara resident & student survey ($N = 250\text{--}300$, with 14-day Wave 2 test–retest) measuring normalized replication $\text{Acc}_{\text{agent}} / R_{\text{human}}$ (Park et al., 2024) and rectifying aggregate bias via **$\text{PPI++}$** (Angelopoulos et al., 2023).
- *Level 4 (Prospective Real-World Releases):* 5 SHA-256 tamper-evident 2026 forecasts already locked in `preregistration.sqlite3` to be scored upon TÜİK's February 2027 ADNKS release.
- *Level 5 (Real Policy Shocks):* Quasi-experimental Difference-in-Differences / Interrupted Time Series on historical EGO smart-card boardings (Full-Fare vs. 65+ exempt control cards) and Synthetic Control on ÖSYM program shocks.

### Q12. What makes this a Digital Society Twin rather than an ordinary AI application?
**Answer:** Today, SocietyTwin is a **foundational prototype toward a Digital Society Twin**, fulfilling **three** Digital Twin criteria (cryptographic Digital Thread provenance, authoritative 81-province + 21,493-program institutional grounding, and pre-registered validation/calibration loops) while still building the **remaining two** that separate a true Digital Twin from a standalone simulator: (1) automated periodic data synchronization as new TÜİK/EVDS/UKOME/ÖSYM releases arrive, and (2) a unified semantic entity graph (`OntoSocietyTR` on DuckDB) maintaining a synchronized **Base World** from which cross-domain **Parallel Counterfactual Worlds** branch.

### Q13. How does it compare with MatrAIx, Cambridge, and Sabancı?
**Answer:**
- **Versus MatrAIx:** MatrAIx optimizes breadth (8.3B global personas, 1,290 traits) for **software/UX testing**; SocietyTwin optimizes **sub-national statistical rigor, survey inference (Rao–Wu, MRP, PPI), statutory compliance, and market clearing** for **Turkish public policy**.
- **Versus Cambridge (*World Avatar* & CDBB City-Scale Twin):** Cambridge pioneers RDF/OWL Dynamic Knowledge Graphs for physical-chemical infrastructure and socio-technical urban governance; SocietyTwin adopts their **Parallel-World branching and purpose-driven administrative resolution**, using a lighter columnar DuckDB entity graph suited to micro-populations and adding micro-level behavioral/LLM agents.
- **Versus Sabancı (Türkay et al., 2009):** Sabancı pioneered **Shannon Entropy and KL-Divergence Expectance Maps** to drive adaptive 2D crowd locomotion above local RVO collision rules; we discard 2D physical kinematics (RVO) while transferring their **information-theoretic Entropy & KL Expectance Maps** to measure provincial policy shock surprise and macro-to-micro behavioral feedback.

### Q14. What are its limitations?
**Answer:** Five explicit boundaries:
1. **No Individual Prediction & KVKK Exclusion:** Synthetic records are fictional statistical representatives; KVKK Article 6 attributes (ethnicity, religion, political party, health) are excluded by law, bounding predictability on ideologically polarized questions.
2. **Aggregate Data Granularity:** Without restricted TÜİK `E-VAM` microdata, intra-province neighborhood (*mahalle*/*ilçe*) joints and exact household rosters rely on national/regional structural assumptions.
3. **LLM Mode Collapse & Framing Sensitivity:** Uncalibrated or poorly routed LLMs collapse variance (`100%` single-option runs observed in testing) and overreact to stated-intention price prompts unless anchored by calibrated econometric utility models.
4. **Inflation & Lucas Critique Dynamics:** High Turkish inflation shifts nominal reference prices rapidly; models calibrated in one macro regime require real-TRY CPI deflation and periodic re-anchoring.
5. **Observational Confounding:** Simulation diffs alone are not causal estimates without quasi-experimental calibration and confounding sensitivity bounds.

### Q15. What must be implemented next?
**Answer:** In strict priority order:
1. **Immediate Code Fixes (Days 1–5):** Fix `runner.py` `_KNOWN_LOCAL_QLORA_ADAPTERS` priority & per-domain temperatures; separate synthetic-rule vs. real-human QLoRA metrics; ingest Eurostat/TÜİK HLFS `labour_status` to fix the `socioeconomic.py` adult inactivity bug.
2. **Core Methodology Upgrades (Weeks 2–4):** Implement the mode-level **Nested Logit + Prospect Theory + Paired CRN Parallel-World** transit engine, upgrade to survey-weighted **$\text{PPI++}$**, execute the **$N = 250\text{--}300$ 2-wave Ankara human validation survey**, and run **historical UKOME DiD/ITS & ÖSYM Synthetic Control** backtests.
3. **Structural Twin Integration (Weeks 5–8):** Link individuals into households via **IPU + Copula**, close the **BPR congestion & Sabancı KL/Entropy feedback loop**, and unify all domains in the **DuckDB Entity Knowledge Graph**.
