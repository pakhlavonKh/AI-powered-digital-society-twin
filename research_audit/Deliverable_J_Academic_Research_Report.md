# Deliverable J: Academic Research Report

# Toward a Scientifically Defensible AI-Powered Digital Society Twin for Türkiye: Literature Review, Empirical System Audit, and Hybrid Neuro-Symbolic Methodology

**Course / Program:** Engineering Design II — Multidisciplinary Systems & Computational Social Science Research Report  
**Date:** December 2026  

---

## Abstract

Evaluating public policy interventions in emerging, institutionally complex societies such as Türkiye requires modeling heterogeneous micro-level responses under strict personal-data privacy laws (KVKK Law No. 6698) that restrict public access to linked individual microdata. Recent advances in Large Language Models (LLMs) have inspired "silicon sampling" and persona-conditioned social simulations; however, conflating natural-language persona adherence with real-world behavioural or causal validity introduces severe scientific errors, including demographic variance collapse, cultural prior distortion, and order-of-magnitude elasticity misestimation. This report presents a comprehensive empirical audit and methodological redesign of **SocietyTwin**, an open-source Digital Society Twin prototype grounded in official Turkish Statistical Institute (TÜİK ADNKS 2025; $86,092,168$ residents across 81 provinces) and Measuring, Selection and Placement Center (ÖSYM; $21,493$ nationwide higher-education programs) data. First, we synthesize foundational literature across synthetic population reconstruction, agent-based modelling (ABM), discrete choice econometrics, causal inference, distribution-free uncertainty quantification, and Dynamic Knowledge Graph digital twins (benchmarking against MatrAIx, Cambridge's *The World Avatar* and City-Scale Digital Twin, Sabancı University's information-theoretic crowd maps, and Stanford's Generative Agents). Second, we report verified empirical results from the existing platform: seeding single-year Iterative Proportional Fitting (IPF) with 2023 Eurostat/TÜİK national age distributions reduces held-out 2025 marital Total Variation Distance (TVD) from $0.3125$ to $0.0109$ ($-96.5\%$) and educational attainment TVD from $0.2051$ to $0.0586$ ($-71.4\%$), while walk-forward Gale–Shapley university placement calibration with Hurdle Split-Conformal intervals achieves $89.6\%\text{--}91.6\%$ empirical coverage at the $90\%$ nominal target. Third, we expose critical negative findings from nine 4-bit QLoRA (`Qwen2.5-1.5B/3B`, `Qwen3-4B`) and live LLM experiments: while out-of-template statutory rule adherence reaches $86.67\%$ overall ($90\%\text{--}100\%$ on synthetic rule domains), individual balanced accuracy on real human Turkish survey microdata (`WVS Wave 7`, `EBRD LiTS IV`) remains near random chance ($29.8\%\text{--}33.3\%$), and uncalibrated LLM prompts overestimate urban transit fare switching by $5\times\text{--}10\times$ or suffer $100\%$ mode collapse. Finally, we formulate a **Hybrid Neuro-Symbolic Target Architecture** combining Iterative Proportional Updating (IPU) linked households, Nested Logit + Prospect Theory discrete choice engines, BPR congestion and Kullback–Leibler expectance feedback maps, gated LLM residual pooling, Power-Tuned Prediction-Powered Inference ($\text{PPI++}$), and historical quasi-experimental backtesting.

---

## 1. Introduction and Research Problem Formulation

Public policy interventions in urban transportation, household energy pricing, and higher-education admissions rarely act uniformly across a national population. In Türkiye, institutional rules introduce sharp non-linearities and kinks: Law No. 4736 grants free municipal public transit to citizens aged $65$ and older; metropolitan transport authorities (such as Ankara's UKOME and EGO General Directorate) administer tiered single-ride (*tam bilet*), discounted student, and monthly quota-capped subscription (*abonman*) tariffs; and centralized university admissions (YKS) match millions of applicants across $21,493$ associate and bachelor programs via rank thresholds (*baraj*) and strict statutory tie-breaking rules. At the same time, rapid macroeconomic inflation alters real purchasing power unevenly across income quintiles and provinces.

Evaluating counterfactual adjustments to these levers ex ante requires a **micro-founded computational laboratory**. Yet researchers in Türkiye face three interlocking scientific challenges:
1. **The Aggregate Reconstruction Problem:** Under Türkiye's Personal Data Protection Law (KVKK Law No. 6698), official statistical releases from TÜİK provide rich 1-way and 2-way provincial aggregate tables (e.g., `province × age_group × sex`, `province × sex × education`, `province × sex × marital_status`) without publicly redistributable person-level census microdata linking employment, household rosters, income, and mobility.
2. **The Enactment-versus-Prediction Fallacy in LLM Agents:** Conditioning an LLM on a demographic persona prompt ("silicon sampling"; Argyle et al., 2023) can produce fluent rationales and high *persona adherence* (obeying stated prompt constraints). However, recent multi-dataset benchmarks demonstrate that persona-prompted LLMs systematically flatten within-group variance (Wang, Morgenstern, & Dickerson, 2025), reflect WEIRD pre-training priors (Santurkar et al., 2023), and react dramatically to superficial prompt formatting changes (Ye et al., 2026).
3. **The Simulation-versus-Causality Gap:** Running a forward simulation under a modified price parameter yields a *model-implied software contrast*, not an empirically identified causal Average Treatment Effect (ATE), unless structural elasticities are calibrated against real human decisions and historical quasi-experimental shocks (Pearl, 2009; Rubin, 1974).

This report addresses three research questions:
- **RQ1:** To what extent can information-theoretic contingency projection (age-seeded IPF, raking, copulas, and IPU) reconstruct Türkiye's 81-province joint demographic and household structure from public official aggregates?
- **RQ2:** What are the empirical capabilities and failure modes of parameter-efficient fine-tuned LLMs (4-bit QLoRA) versus econometric discrete-choice and market-clearing models on Turkish behavioural and institutional benchmarks?
- **RQ3:** How should mathematical discrete-choice theory, bounded LLM reasoning, distribution-free uncertainty quantification, and quasi-experimental causal inference be integrated to construct a scientifically defensible Digital Society Twin?

---

## 2. Literature Review and Comparative Systems Analysis

### 2.1 Synthetic Population Reconstruction
Synthetic population generation bridges aggregate census tables and microsimulation models (Chapuis, Taillandier, & Drogoul, 2022). Classical **Iterative Proportional Fitting (IPF)** (Deming & Stephan, 1940; Beckman, Baggerly, & McKay, 1996) adjusts a prior seed contingency table $q^{(0)}$ to satisfy observed marginal totals while minimizing Kullback–Leibler divergence $D_{\text{KL}}(p \,\|\, q^{(0)})$ (Ireland & Kullback, 1968), thereby preserving the seed's cross-product odds ratios. When individual attributes must be grouped into multi-person households simultaneously matching person-level and household-level margins, **Iterative Proportional Updating (IPU)** (Ye et al., 2009) and two-layered reconstruction with Truncate-Replicate-Sample integerization (Yameogo et al., 2021) extend IPF across hierarchical units. For continuous or high-dimensional correlated attributes where contingency tables become sparse, **Bayesian Networks** (Sun & Erath, 2015) and **Copula models** via Sklar's (1959) theorem decouple marginal distributions from rank-dependence structures.

### 2.2 Agent-Based Modelling, Behavioural Econometrics, and Social Contagion
Genuine Agent-Based Models (ABMs) explain macroscopic social phenomena through bottom-up interactions among boundedly rational, heterogeneous agents adapting over time to endogenous environmental feedback (Simon, 1955; Schelling, 1971; Epstein & Axtell, 1996; Bonabeau, 2002; Tesfatsion, 2002). In urban crowd dynamics, Türkay, Koç, and Balcısoy (2009, 2010) at Sabancı University demonstrated that global **Shannon Entropy Maps** (measuring local behavioural disorder) and **Kullback–Leibler Expectance Maps** (quantifying distributional surprise relative to baseline expectations) can feed macro-level emergent anomalies back into individual agent state transitions—providing an analytical information-theoretic feedback mechanism distinct from purely geometric collision controllers such as Reciprocal Velocity Obstacles (van den Berg, Lin, & Manocha, 2008). Over social networks, anchored linear updating (**Friedkin & Johnsen, 1990**, extending DeGroot, 1974) and **Independent Cascade / Linear Threshold** contagion (Kempe, Kleinberg, & Tardos, 2003) capture peer norm polarization and incomplete welfare information diffusion without requiring unstructured multi-turn text chat.

For quantitative discrete choices (such as urban travel mode selection or university enrollment), **Random Utility Maximization (RUM)** (McFadden, 1974; Train, 2009) provides microeconometric consistency with consumer theory. Whereas standard Multinomial Logit (MNL) imposes Independence of Irrelevant Alternatives (IIA), **Nested Logit** and **Mixed Logit** capture correlated substitution patterns within modal nests and heterogeneous Value of Travel Time Savings (VTTS), while **Prospect Theory** (Kahneman & Tversky, 1979) accounts for asymmetric reference-dependent loss aversion following tariff hikes. In centralized two-sided admissions markets such as Türkiye's YKS, **Candidate-Proposing Deferred Acceptance** (Gale & Shapley, 1962; Balinski & Sönmez, 1999) yields the unique student-optimal stable matching free of justified envy.

### 2.3 LLM Persona Agents and Generative Social Simulation
Large-scale virtual user frameworks such as **MatrAIx** (Li et al., 2026) synthesize billions of persona records (`Persona 8B`, 1,290 DAG-ordered dimensions with binary compatibility masks and raked coresets) to instantiate LLM agents across Survey, Chatbot, Web, and App testing harnesses, achieving $91.5\%$ persona adherence on controlled behavioural probes. Conversely, Stanford's **Generative Agents** (Park et al., 2023) emphasize deep longitudinal agency (memory streams, reflection trees, and daily planning) across 25 sandbox inhabitants, while **Park et al. (2024)** scaled generative agents to **1,052 real interviewees**, proving that rich qualitative self-reports attain $85\%$ of human 2-week test–retest survey consistency compared to $74\%$ (with substantial demographic distortion) for shallow demographic-only persona prompts. Crucially, Hu et al. (2026, *SimBench*) and Wu et al. (2026) confirm that uncalibrated demographic LLM prompts tend toward low group distributional fidelity and modal variance collapse.

### 2.4 Digital Twin Architectures and Uncertainty Quantification
Unlike standalone batch simulations, a **Digital Twin** (ISO 23247-1:2021; NASEM, 2024) maintains an evolving virtual counterpart synchronized with physical/institutional data along an auditable **Digital Thread**. Cambridge University's **The World Avatar** (Akroyd, Mosbach, Bhave, & Kraft, 2021) achieves cross-sector interoperability through Dynamic Knowledge Graphs and explicit separation of the live **Base World** from counterfactual **Parallel Worlds**, while Cambridge CDBB's **City-Scale Digital Twin** research (Wan, Nochta, & Schooling, 2019; Nochta et al., 2021) establishes *purpose-driven temporal resolution* and democratic transparency over black-box automation. Statistically, credible decision support requires post-hoc probability calibration (Guo et al., 2017; Bröcker, 2009), complex survey variance estimation (Rao & Wu, 1988), finite-sample distribution-free prediction intervals (**Conformalized Quantile Regression**, Romano, Patterson, & Candès, 2019), and **Prediction-Powered Inference (PPI)** (Angelopoulos et al., 2023) to debias abundant model predictions using small gold-standard human samples.

---

## 3. Methodology and Audit of Current SocietyTwin Implementation

### 3.1 Implemented Dual-Track System Architecture
Code-level inspection and automated verification (**1,164 passing Python `pytest` tests and 163 passing TypeScript `vitest` tests** across 101 FastAPI endpoints and 26 Next.js 16 views) confirm two operational tracks:

1. **National Synthetic Population & Survey Pipeline (`src/societytwin/national/`):**
   - Allocates $N$ records (default $100,000$; `MAX_SIZE = 1,000,000`) across Türkiye's 81 provinces and `age_group × sex` cells deterministically via Hamilton's largest-remainder method from 2025 ADNKS tables ($86,092,168$ total population).
   - Reconstructs single-year-of-age conditional distributions for `marital_status` (ages $15+$) and `education_level` (with statutory minimum school-completion structural zeros) via 2D IPF (`fitting.py::ipf_2d`) initialized from 2023 Eurostat/TÜİK national age-by-sex seeds (`demo_pjanmarsta`, `lfsa_pgaed`), followed by bounded weight raking (`WEIGHT_RATIO_BOUNDS = (0.05, 20.0)`).
   - Samples cohorts via SRS, certainty-promoted systematic PPS, or stratified SRS; enforces KVKK Article 6 special-category exclusion and TCKN scrubbing; executes closed-schema JSON questionnaires across five pluggable backends (`stub`, `calibrated_logit`, `local_qlora`, `native_async`, `matraix`); and aggregates via Horvitz–Thompson weights, 3-way stratified Rao–Wu bootstrap (`uncertainty/bootstrap.py`), and Ridge-MRP post-stratification (`survey/estimator.py`).

2. **Mechanistic University Placement & Lifecycle Pipeline (`src/scenarios/placement/`, `university/`, `candidates/`):**
   - Couples relational SQLite registries of **3,096 Ankara programs (2019–2026)** and **21,493 nationwide ÖSYM 2026 programs** with Gaussian-copula 5-track exam score synthesis (`candidates/academic_v2.py`), CRN Random-Utility preference lists calibrated via Powell Simulated Method of Moments (SMM), Candidate-Proposing Gale–Shapley Deferred Acceptance (`osym_madde_3_2` tie-break + `okul_birincisi` quota overflow), Hurdle Split-Conformal prediction intervals, and a multi-semester financial/GPA retention simulator.

---

## 4. Empirical Audit Findings: Successes and Negative Results

### 4.1 Finding 1 — Age-Seeded IPF Eliminates Marginal-Only Demographic Distortion, But Lateral Socioeconomic Correlations Remain Unmodeled
Evaluating a $100,000$-record national build calibrated exclusively on 2023 Eurostat age seeds against held-out 2025 official distributions confirms dramatic gains over flat-seed IPF:
- **Marital Status $\times$ Age (2025 Held-Out TVD):** Reduced from **`0.3125` to `0.0109`** ($-96.5\%$), shifting female mean-age-at-marriage provincial correlation from $r = -0.1232$ to $+0.4185$.
- **Education $\times$ Age (2025 Held-Out TVD):** Reduced from **`0.2051` to `0.0586`** ($-71.4\%$; female schooling correlation $r = 0.9507$).
- **Identified Structural Defect:** Beyond `(province, age, sex)`, `dependency_registry.yaml` operates as a conditionally independent star graph: `marital_status`, `education_level`, and `urbanicity` are drawn independently, households (`src/societytwin/households/`) are completely unlinked from persons (`linked_residents = 0`), and `labour_status` is `None` for 100% of national rows—causing runtime enrichment (`enrichment/socioeconomic.py`) to misclassify all adults aged $26\text{--}64$ as `"not_in_labour_force"`.

### 4.2 Finding 2 — Walk-Forward University Placement Calibration Achieves Valid Finite-Sample Coverage
With strict pre-score temporal isolation (`train: 2022–2023`, `conformal calibration: 2024`, `test: 2025`, verified invariant under $10\times$ target-year label permutation), SMM calibration reduced loss by $28.6\%\text{--}30.7\%$ ($n=800$) and raw simulated fill MAE by $37.5\%\text{--}46.0\%$. Replacing standard clipped conformal bands (which failed at `PICP = 0.62–0.73` due to $98.4\%$ quota saturation and tied over-quota placements) with **Hurdle Split-Conformal calibration** achieved empirical test coverage of **`PICP = 0.8958–0.9161`** on fill rates and **`0.8889–0.9051`** on cutoff ranks against a $0.90$ nominal target.

### 4.3 Finding 3 — Dissecting the 86.67% QLoRA Benchmark Reveals Synthetic Rule-Cloning vs. Near-Chance Human Attitudinal Prediction
Across nine 4-bit NF4 QLoRA experiments on an RTX 5060 Laptop GPU (`Qwen2.5-1.5B/3B`, `Qwen3-4B`), the strict zero-skeleton-overlap out-of-template evaluation (`qwen3_4b_empirical_v2_oot`, $n=120$ held-out `bullet_policy_brief_v3` items) recorded **`Accuracy = 86.67%`**, `Balanced Accuracy = 80.33%`, `Macro-F1 = 0.7846`, `NLL = 0.4142`, `Brier = 0.2080`, and `ECE = 0.0464` (95% bootstrap CI `[0.0331, 0.1073]`). However, domain-level forensic auditing of `training/corpus.py` reveals a critical methodological divide:
- On the **90 synthetic decision items** (`transit_fare_policy`: $100.0\%$ acc; `abstention_safety`: $96.7\%$ acc; `university_preference`: $90.0\%$ acc), training and test labels were sampled from the **same hand-authored Python `if/elif` probability vectors** (`Rule JSD = 0.0000`). These scores prove high **out-of-template instruction, abstention, and statutory Law 4736 adherence** ($27/27$ controlled probes), *not* empirical human prediction.
- On the **only human-derived slice** (`life_satisfaction`, $n=30$, WVS/TÜİK), the adapter collapsed to the majority `"happy"` class (`Accuracy = 60.0% = majority_class_share`, **`Balanced Accuracy = 33.33%` = exact 3-class chance**, `Macro-F1 = 0.2500`). Likewise, cross-wave evaluation on real held-out `EBRD LiTS IV 2022–2023` Turkish respondents ($n=120$, 4 classes) yielded **`33.33%` accuracy (`29.82%` balanced accuracy vs. `25.00%` chance)**, although post-hoc temperature scaling substantially reduced distributional overconfidence (`ECE: 0.4731 -> 0.0807`).
- Furthermore, an adapter-priority bug in `runner.py` (`_KNOWN_LOCAL_QLORA_ADAPTERS[0] = "qwen3_4b_empirical_v1"`) caused live workbench runs (`run_b9ea2010e596`, $n=100$) to suffer **100% mode collapse** (`100/100` selecting `reduce_optional_trips`), mirrored by $100\%$ single-option collapse in zero-shot `native_async` runs (`run_d86f22419fb2`, $n=50$).

### 4.4 Finding 4 — Stated-Intention LLM Prompts Overestimate Urban Transit Elasticity by an Order of Magnitude
In the Ankara $+20\%$ public transit fare scenario (`40 TL -> 48 TL` / `21.00 TL -> 25.20 TL`), urban transport econometrics places short-run transit price elasticity at $\epsilon \in [-0.20, -0.40]$, implying a **$4\%\text{--}8\%$ ridership drop**. Yet single-shot LLM runs (`run_40cd8cb274cc`, $n=100$: $78\%$ non-maintaining) and uncalibrated `baselines.py` models ($74\%\text{--}89\%$ shifting) overpredict behavioural defection by $5\times\text{--}10\times$ because cross-sectional verbal prompts lack baseline mode endowments, *abonman* zero-marginal-cost caps, household budget identities, and road-congestion feedback.

---

## 5. Proposed Hybrid Neuro-Symbolic Methodology

To resolve these weaknesses without discarding working infrastructure, we specify a four-layer neuro-symbolic upgrade:

1. **Joint Socioeconomic & Household Synthesis Layer:** Extend `age_seeds.py` with Eurostat/TÜİK HLFS (`lfsa_pganws`) employment-by-age-sex-education IPF, couple socioeconomic variables via a microdata-calibrated mixed Gaussian/Vine Copula, and bind individuals into multi-person households via **Iterative Proportional Updating (IPU)** under demographic compatibility constraints, stored in an in-process **DuckDB Relational Entity Graph (`OntoSocietyTR`)**.
2. **Neuro-Symbolic Behavioural & Equilibrium Layer:** Model baseline and counterfactual choices in **paired Common-Random-Numbers (CRN) Parallel Worlds** ($\mathcal{W}_0$ vs. $\mathcal{W}_1 \dots \mathcal{W}_K$) using a **Nested Logit + Prospect Theory loss-aversion + Linear Expenditure System (LES)** utility core:
   $$\ln P^{\text{hybrid}}_{nj}(\mathcal{W}_k) \propto \ln P^{\text{NL}}_{nj}(\mathcal{W}_k; \hat{\beta}) + \gamma \cdot \frac{\ln P^{\text{LLM}}_{g(n), j}(\mathcal{W}_k)}{T_d}$$
   where LLM archetype log-odds enter *only* when the cluster-bootstrap adoption gate (`gated_estimates`) verifies $\Delta\text{TVD} < 0$ on held-out human data (defaulting $\gamma = 0$ otherwise), coupled to damped fixed-point **BPR road/transit congestion** and Sabancı-style provincial **KL-Divergence Expectance ($D_{\text{KL}}$) and Shannon Entropy ($H$) maps**.
3. **Power-Tuned $\text{PPI++}$ and Multi-Source Uncertainty Layer:** Replace unweighted classical PPI with survey-weighted **$\text{PPI++}$** ($\hat{\theta}_{\lambda^*} = \overline{Y}_{\text{human, }w} + \hat{\lambda}^*(\overline{f}_{\text{synth, }w} - \overline{f}_{\text{human, }w})$), cross-fitted Isotonic/Dirichlet calibration, Excess-Brier release gates, and 4-way variance decomposition (`sampling`, `parameter`, `model`, `paraphrase`).
4. **Two-Wave Turkish Human Validation & Quasi-Experimental Causal Layer:** Validate Level 3 micro-behaviour via an ethics-cleared $N = 250\text{--}300$ Ankara resident/student discrete-choice survey normalized against 14-day Wave 2 human test–retest reliability (Park et al., 2024), and validate Level 5 policy counterfactuals against historical UKOME tariff revisions (**Difference-in-Differences / Interrupted Time Series** comparing treated Full-Fare vs. untreated 65+ Law 4736 Free-Card boardings in CPI-deflated TRY) and ÖSYM program shocks (**Synthetic Control**, Abadie et al., 2010) with **Cinelli & Hazlett (2020)** omitted-variable sensitivity bounds.

---

## 6. Ethical, Legal (KVKK), and Epistemic Limitations

1. **Privacy & KVKK Article 6 Compliance:** All synthetic personas are statistical constructs without real-citizen linkage; sensitive categories (ethnicity, religion, sect, political affiliation, health, biometrics) are strictly excluded by denylist verification, inherently bounding explanatory power on ideologically driven attitudes.
2. **Macro-Inflation Non-Stationarity (Lucas Critique):** Under high inflation, nominal TRY anchors decay rapidly; all monetary utilities and historical backtests must operate in constant CPI-deflated real TRY with adaptive reference-price updating.
3. **Observational Identification Boundaries:** Even after quasi-experimental calibration, novel out-of-support policy regimes carry structural extrapolation uncertainty and must be presented as **bounded counterfactual intervals** rather than point causal certainties.

---

## 7. Selected Key References

*(For the complete 39-entry annotated bibliography with full DOIs, contributions, and limitations, see **Deliverable C §12**.)*

- Abadie, A., Diamond, A., & Hainmueller, J. (2010). Synthetic control methods for comparative case studies. *JASA*, 105(490), 493–505. `10.1198/jasa.2009.ap08746`
- Akroyd, J., Mosbach, S., Bhave, A., & Kraft, M. (2021). Universal Digital Twin — A Dynamic Knowledge Graph. *Data-Centric Engineering*, 2, e14. `10.1017/dce.2021.10`
- Angelopoulos, A. N., Bates, S., Fannjiang, C., Jordan, M. I., & Zrnic, T. (2023). Prediction-powered inference. *Science*, 382(6671), 669–674. `10.1126/science.adi6000`
- Argyle, L. P., et al. (2023). Out of one, many: Using language models to simulate human samples. *Political Analysis*, 31(3), 337–351. `10.1017/pan.2023.2`
- Balinski, M., & Sönmez, T. (1999). A tale of two mechanisms: Student placement. *Journal of Economic Theory*, 84(1), 73–94. `10.1006/jeth.1998.2469`
- Beckman, R. J., Baggerly, K. A., & McKay, M. D. (1996). Creating synthetic baseline populations. *Transportation Research Part A*, 30(6), 415–429. `10.1016/0965-8564(96)00004-3`
- Cinelli, C., & Hazlett, C. (2020). Making sense of sensitivity: Extending omitted variable bias. *JRSS Series B*, 82(1), 39–67. `10.1111/rssb.12348`
- Deming, W. E., & Stephan, F. F. (1940). On a least squares adjustment of a sampled frequency table when the expected marginal totals are known. *Ann. Math. Stat.*, 11(4), 427–444. `10.1214/aoms/1177731829`
- Gale, D., & Shapley, L. S. (1962). College admissions and the stability of marriage. *Amer. Math. Monthly*, 69(1), 9–15. `10.1080/00029890.1962.11989827`
- Guo, C., Pleiss, G., Sun, Y., & Weinberger, K. Q. (2017). On calibration of modern neural networks. *ICML 2017*, PMLR 70, 1321–1330.
- Ireland, C. T., & Kullback, S. (1968). Contingency tables with given marginals. *Biometrika*, 55(1), 179–188. `10.1093/biomet/55.1.179`
- Kahneman, D., & Tversky, A. (1979). Prospect theory: An analysis of decision under risk. *Econometrica*, 47(2), 263–291. `10.2307/1914185`
- Li, X., Hao, Y., Hou, J., et al. (2026). MatrAIx: Simulating the world with 8.3 billion persona agents. *arXiv:2608.04205*.
- McFadden, D. (1974). Conditional logit analysis of qualitative choice behavior. In *Frontiers in Econometrics* (pp. 105–142). Academic Press.
- Nochta, T., Wan, L., Schooling, J. M., & Parlikad, A. K. (2021). A socio-technical perspective on urban analytics: The case of city-scale digital twins. *Journal of Urban Technology*, 28(1–2), 263–287. `10.1080/10630732.2020.1798177`
- Park, J. S., O'Brien, J. C., Cai, C. J., Morris, M. R., Liang, P., & Bernstein, M. S. (2023). Generative agents: Interactive simulacra of human behavior. *ACM UIST '23*. `10.1145/3586183.3606763`
- Park, J. S., et al. (2024). Generative agent simulations of 1,000 people / LLM agents grounded in self-reports enable general-purpose simulation of individuals. *arXiv:2411.10109*.
- Pearl, J. (2009). *Causality: Models, Reasoning, and Inference* (2nd ed.). Cambridge University Press. `10.1017/CBO9780511803161`
- Rao, J. N. K., & Wu, C. F. J. (1988). Resampling inference with complex survey data. *JASA*, 83(401), 231–241. `10.1080/01621459.1988.10478591`
- Romano, Y., Patterson, E., & Candès, E. J. (2019). Conformalized quantile regression. *NeurIPS 2019*, 32, 3543–3553.
- Sun, L., & Erath, A. (2015). A Bayesian network approach for population synthesis. *Transportation Research Part C*, 61, 49–62. `10.1016/j.trc.2015.10.010`
- Train, K. E. (2009). *Discrete Choice Methods with Simulation* (2nd ed.). Cambridge University Press. `10.1017/CBO9780511805271`
- Türkay, Ç., Koç, E., & Balcısoy, S. (2009 / 2010). Adaptive behavioral modeling for crowd simulations (*CASA 2009*); Information theory based behavior maps for crowd simulation, *LNEE* 62, Springer. `10.1007/978-90-481-9794-1_70`
- Wang, A., Morgenstern, J., & Dickerson, J. P. (2025). Large language models that replace human participants can harmfully misportray and flatten identity groups. *Nature Machine Intelligence*, 7(3), 400–411. `10.1038/s42256-025-00986-z`
- Ye, X., Konduri, K. C., Pendyala, R. M., Sana, B., & Waddell, P. (2009). A methodology to match distributions of both household and person attributes in the generation of synthetic populations. *88th TRB Annual Meeting*.
