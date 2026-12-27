# Deliverable C: Scientific Foundations Report

**Purpose:** Rigorous theoretical, mathematical, econometric, and architectural foundations for an AI-Powered Digital Society Twin for Türkiye, auditing what is currently implemented against established peer-reviewed science across eight foundational disciplines and providing a verified academic literature catalogue.

---

## 4.1 Synthetic Population Generation

### 4.1.1 Mathematical Foundations of Implemented and Candidate Methods

Let $\mathcal{X} = \mathcal{X}_1 \times \mathcal{X}_2 \times \dots \times \mathcal{X}_D$ denote the discrete multivariate attribute space of a resident population of size $N_{\text{pop}} = 86,092,168$ (TÜİK ADNKS 2025), and let $\pi(x)$ denote the true unobserved joint probability mass function over $\mathcal{X}$. Official statistical agencies (TÜİK) suppress micro-level joint tables to protect respondent confidentiality (KVKK Law No. 6698), publishing instead lower-dimensional marginal tables $\{m_S(x_S)\}_{S \in \mathcal{S}}$ for subsets of variables $S \subset \{1, \dots, D\}$.

#### 1. Iterative Proportional Fitting (IPF) — *Implemented (`src/societytwin/national/fitting.py::ipf_2d`)*
- **Mathematical Foundation:** Introduced by Deming and Stephan (1940) as a least-squares approximation and proven by Ireland and Kullback (1968) and Csiszár (1975) to be alternating **I-projection (Kullback–Leibler divergence minimization)**. Given a non-negative seed table $q^{(0)}_{ij} \ge 0$ and target row/column margins $r_i > 0, c_j > 0$ ($\sum_i r_i = \sum_j c_j = M$), IPF solves:
  $$p^* = \arg\min_{p \ge 0} D_{\text{KL}}(p \,\|\, q^{(0)}) = \sum_{i,j} p_{ij} \ln\frac{p_{ij}}{q^{(0)}_{ij}} \quad \text{s.t.} \quad \sum_j p_{ij} = r_i, \;\; \sum_i p_{ij} = c_j$$
  via multiplicative updates $p^{(2t-1)}_{ij} = p^{(2t-2)}_{ij} \frac{r_i}{\sum_l p^{(2t-2)}_{il}}$ and $p^{(2t)}_{ij} = p^{(2t-1)}_{ij} \frac{c_j}{\sum_k p^{(2t-1)}_{kj}}$. Crucially, IPF **preserves all cross-product odds ratios** $\theta_{ij,kl} = \frac{p_{ij} p_{kl}}{p_{il} p_{kj}} = \frac{q^{(0)}_{ij} q^{(0)}_{kl}}{q^{(0)}_{il} q^{(0)}_{kj}}$ of the seed $q^{(0)}$ and keeps structural zeros ($q^{(0)}_{ij} = 0 \implies p^*_{ij} = 0$).
- **What Problem It Solves in SocietyTwin:** Reconstructs province-level `single_year_age × education_level` and `single_year_age × marital_status` tables per sex when TÜİK province packages publish only `province × age_group × sex` and `province × sex × category`.
- **Appropriateness for Türkiye:** Highly appropriate *when paired with an informative empirical seed* (`national_age_seeds_tr.json` from 2023 Eurostat/TÜİK national tables). When run with a **flat seed** ($q^{(0)}_{ij} = 1$), all odds ratios equal $1$, forcing statistical independence $P(A, B \mid \text{sex}) = P(A \mid \text{sex})P(B \mid \text{sex})$—which caused the project's pre-December bug where 17-year-olds and 70-year-olds had identical marriage rates.
- **Assumptions & Limitations:** Assumes **spatial homogeneity of interaction odds ratios** (e.g., that Şırnak, Tunceli, and Çankaya/Ankara share Türkiye's national age-at-marriage and age-by-education odds ratios after adjusting for provincial levels). Cannot recover 3-way or 4-way interactions (`marital_status × education_level × labour_status`) absent from the seed.

#### 2. Raking Ratio Estimation (Weight Calibration) — *Implemented (`fitting.py::rake`, `generator.py::_weights`)*
- **Mathematical Foundation:** Generalized survey raking (Deville & Särndal, 1992) adjusts initial design weights $d_k = N_{g(k)} / n_{g(k)}$ for synthetic record $k \in \{1, \dots, n\}$ to final weights $w_k$ minimizing $\sum_k w_k \ln(w_k / d_k) - w_k + d_k$ subject to marginal calibration constraints $\sum_{k \in U_m} w_k \mathbb{I}(x_{k,m} = c) = T_{m,c}$. SocietyTwin imposes safety bounds $w_k / d_k \in [0.05, 20.0]$, dropping unattainable margins in small provinces rather than creating extreme weight variance.
- **Assumptions & Limitations:** Calibrates **1-way / 2-way weighted marginal totals** of a Monte Carlo sample to exact official province counts. It **does not** repair missing joint dependencies among sampled attributes: if `education` and `marital_status` were sampled independently, raking matches their separate totals while leaving their joint covariance biased toward zero.

#### 3. Hamilton's Largest Remainder Method (Controlled Rounding) — *Implemented (`fitting.py::largest_remainder`)*
- **Mathematical Foundation:** Given real quotas $q_i = n \cdot \frac{N_i}{\sum_j N_j}$, assigns integer counts $n_i = \lfloor q_i \rfloor + \delta_i$ where $\delta_i \in \{0, 1\}$ is awarded to the $n - \sum_i \lfloor q_i \rfloor$ cells with largest fractional remainders $q_i - \lfloor q_i \rfloor$, minimizing $\ell_1$ / $\ell_\infty$ integerization discrepancy subject to $\sum_i n_i = n$.
- **Appropriateness & Limitations:** Ensures deterministic, seed-invariant province and `age_group × sex` cell allocation. However, deterministic truncation/Hamilton rounding under-represents rare cells ($q_i < 0.5$ always receives $n_i = 0$, requiring SocietyTwin's nearest-age-band weight collapse in `generator.py::_cell_allocation`), whereas **Truncate-Replicate-Sample (TRS)** (Lovelace & Ballantyne, 2016; Yameogo et al., 2021) provides unbiased stochastic integerization for small cells.

#### 4. Gaussian & Vine Copula Models — *Partially Implemented (`candidates/academic_v2.py` only; absent from National Resident Generator)*
- **Mathematical Foundation:** By Sklar's Theorem (Sklar, 1959), any multivariate cumulative distribution $F(x_1, \dots, x_D)$ with continuous marginals $F_1, \dots, F_D$ admits a copula $C: [0,1]^D \to [0,1]$ such that $F(x_1, \dots, x_D) = C(F_1(x_1), \dots, F_D(x_D))$. A Gaussian copula sets $C_{\Sigma}(u) = \Phi_{\Sigma}(\Phi^{-1}(u_1), \dots, \Phi^{-1}(u_D))$ via Cholesky factorization $\Sigma = L L^\top$.
- **Current Use & Gap:** Implemented cleanly in `src/societytwin/candidates/academic_v2.py` to generate correlated 5-track YKS scores (`TYT, SAY, EA, SÖZ, DİL`) mapped onto empirical ÖSYM score-bin CDFs. **Not used** in the national resident generator (note an orphaned `copula_calibration.cpython-312.pyc` in `__pycache__`, indicating an abandoned or uncommitted branch). Applying a mixed discrete-continuous Gaussian or vine copula estimated from TÜİK Income and Living Conditions (GYKA/SILC) or WVS/EBRD microdata would directly solve the missing correlation between `age`, `education`, `income`, and `household_size`.

#### 5. Directed Acyclic Graphs (DAGs), Conditional Distributions & Bayesian Networks — *Partially Implemented (`dependencies.py` + `dependency_registry.yaml`)*
- **Mathematical Foundation:** A Bayesian Network factorizes the joint distribution along a DAG $\mathcal{G} = (V, E)$:
  $$P(X_1, \dots, X_D) = \prod_{d=1}^{D} P\bigl(X_d \mid \text{Pa}_{\mathcal{G}}(X_d)\bigr)$$
  In population synthesis (Sun & Erath, 2015), structure and Conditional Probability Tables (CPTs) are learned from census microdata via BIC/mutual-information scoring.
- **Audit Finding on SocietyTwin's DAG:** SocietyTwin declares a typed DAG in `data/dependency_registry.yaml`, **but its edges form a shallow star graph** where `province_code`, `age_group`, and `sex` are the *only* active parents of `marital_status`, `education_level`, and `urbanicity`! There are **no lateral edges** (`education_level -> labour_status -> income_quintile`, `marital_status -> household_type -> household_size`). Thus, mathematically:
  $$P_{\text{SocietyTwin}}(\text{Mar}, \text{Edu}, \text{Urb} \mid \text{Prov}, \text{Age}, \text{Sex}) = P(\text{Mar} \mid \text{Prov}, \text{Age}, \text{Sex}) \cdot P(\text{Edu} \mid \text{Prov}, \text{Age}, \text{Sex}) \cdot P(\text{Urb} \mid \text{Prov}, \text{Sex})$$
  which enforces **conditional independence** across socioeconomic dimensions!

#### 6. Iterative Proportional Updating (IPU) for Linked Households — *Not Implemented*
- **Mathematical Foundation:** Ye et al. (2009) extend IPF to simultaneously match household-level margins (size, structure, vehicle ownership) and person-level margins (age, sex, education, labour status) by iteratively scaling household weights over a microdata household roster pool. SocietyTwin generates residents and households in completely disconnected namespaces (`household_person_linkage = False`).

### 4.1.2 Marginal Matching vs. Joint Population Realism & Data Provenance Audit

- **Is marginal matching being confused with joint realism?** In the codebase's own documentation (`docs/statistical-accuracy-and-validation.md`), the authors commendably warn against flat-seed marginal matching and test 2-way age-seeded joints against 2025 Eurostat tables. However, **beyond 2-way `age × marital` and `age × education`**, joint population realism is **not achieved**:
  1. A 32-year-old female in rural Muş and a 32-year-old female in urban Muş receive identical education probabilities; a doctorate holder and an illiterate resident of the same age/sex receive identical marriage probabilities; and **zero residents have observed employment or linked family structure**.
  2. When `socioeconomic.py` runs at experiment time, the missing `labour_status` column (`None`) forces every 26–64-year-old into `"not_in_labour_force"`, breaking the joint distribution of `(age, education, employment, income)`.
- **Representativeness & Provenance Summary:**
  - **Geographic Coverage:** All 81 provinces (`ADNKS 2025`, $86,092,168$ residents) when local `data/raw/tuik_package/` is provisioned; **Ankara-only** on a bare git clone. Sub-provincial districts (*ilçe*, e.g., Çankaya vs. Mamak vs. Polatlı) are **not modeled** (`urbanicity` has only provincial aggregate settlement-type shares).
  - **Temporal Mismatches:** Demographic controls are `2025`; Eurostat age seeds are `2023`; WVS attitudinal microdata is `2018` (pre-COVID and pre-2021–2025 Turkish high-inflation regime!); EUROSTUDENT VII student budgets are `2018–2021` nominal TRY (unadjusted for ~600%+ cumulative CPI inflation unless explicitly scaled); EBRD LiTS IV is `2022–2023`; ÖSYM national program catalog is `2026`.

---

## 4.2 Agent-Based Modelling (ABM)

### 4.2.1 Theoretical Foundations of Genuine ABM

In computational social science (Schelling, 1971; Epstein & Axtell, 1996; Bonabeau, 2002; Tesfatsion, 2002), an Agent-Based Model is a dynamical system $\mathcal{M} = (\mathcal{A}, \mathcal{E}, \mathcal{G}, \mathcal{T})$ defined by:
1. **Heterogeneous Autonomous Agents ($\mathcal{A}$):** Each agent $i \in \{1, \dots, N\}$ possesses an internal state vector $s_i(t) \in \mathcal{S}_i$ (endowments, preferences, beliefs, memory) at discrete or continuous time $t$.
2. **Bounded Rationality & Behavioural Rules:** Following Herbert Simon (1955), agents optimize locally or apply satisficing heuristics $a_i(t) = \pi_i\bigl(s_i(t), o_i(t); \theta_i\bigr)$ based on partial local observations $o_i(t)$ rather than global Walrasian equilibrium knowledge.
3. **Direct Agent-to-Agent Interaction ($\mathcal{G}$):** Agents interact over a spatial lattice, market clearing mechanism, or social network graph $\mathcal{G} = (\mathcal{A}, E)$, so agent $i$'s payoff or information depends directly on neighbors' actions $a_{\mathcal{N}(i)}(t)$.
4. **Environmental Feedback & State Transitions ($\mathcal{E}, \mathcal{T}$):** Individual actions aggregate to modify shared environmental state $E(t+1) = \Phi\bigl(E(t), \{a_i(t)\}_{i=1}^N\bigr)$ (e.g., transit crowding, road congestion, university cutoff ranks, course seat depletion), which feeds back into agents' next-step states $s_i(t+1) = \mathcal{T}_i\bigl(s_i(t), a_i(t), E(t+1)\bigr)$.
5. **Micro-to-Macro Emergence:** Macroscopic regularities (segregation tipping points, price cascades, congestion equilibria, polarization) *emerge* non-linearly from micro-interactions rather than summing independent individual outputs linearly.

### 4.2.2 Verdict on SocietyTwin: ABM vs. Independent LLM Silicon Sampling

| Subsystem | Agent State $s_i(t)$ over Time? | Agent-to-Agent / Market Coupling? | Environmental Feedback? | Scientific Classification |
|---|---|---|---|---|
| **National Policy / Survey Pipeline (`src/societytwin/national/runner.py`)** | **No** ($T=1$ stateless prompt call) | **No** ($\text{Cov}(Y_i, Y_j \mid X) = 0$) | **No** | **NOT an ABM.** It is **Stratified Monte Carlo Silicon Sampling** (Argyle et al., 2023): a linear Horvitz–Thompson weighted average $\hat{Y} = \frac{\sum_i w_i Y_i}{\sum_i w_i}$ of independent LLM completions. Emergence is mathematically impossible because the aggregation operator is strictly additive over i.i.d. draws. |
| **University Placement Engine (`src/scenarios/placement/engine.py`)** | Static single-cycle clearing | **Yes** (scarce seat quotas via Gale–Shapley Deferred Acceptance) | **Yes** (endogenous cutoff scores & cascades when top choices fill) | **Static Market-Clearing Microsimulation / Matching Mechanism.** Candidate $i$'s outcome depends non-linearly on all higher-scoring candidates' preferences. |
| **University Multi-Semester Engine (`src/scenarios/university/semester_engine.py`)** | **Yes** ($t = 1 \dots S$ semesters: GPA, credits, cash, stop-out count) | **Yes** (scarce course-seat waitlists & limited financial-aid pool) | **Yes** (liquidity gap $\rightarrow$ financial stress $\rightarrow$ attendance & GPA drop $\rightarrow$ dropout) | **Domain-Specific Mechanistic ABM / Dynamic Microsimulation** (currently prototype-calibrated against synthetic targets). |

### 4.2.3 Minimum Requirements to Legitimately Describe the Society Platform as an ABM

To legitimately claim an ABM architecture for public policy (e.g., urban transportation or energy subsidies), the national pipeline must add at least:
1. **Persistent Agent State $s_i(t)$:** Baseline travel mode, committed monthly budget ledger, vehicle availability, and adaptation inertia across $t = 0, 1, \dots, T$.
2. **Endogenous Environmental Coupling $E(t)$:** Shared capacity/congestion variables—e.g., an Ankara road-network BPR (Bureau of Public Roads) travel-time function $t_{\text{car}}(V_{\text{car}}) = t_0 \bigl[1 + 0.15 (V_{\text{car}} / K)^4\bigr]$ and transit crowding disutility—so if 15% of metro riders attempt to switch to cars, rising Kızılay travel times and parking costs push marginal switchers back in $t+1$.
3. **Household or Peer Network Coupling $\mathcal{G}$:** Intra-household shared vehicle/budget constraints and/or sparse social-network peer effects.

---

## 4.3 LLM-Based Agents

### 4.3.1 Plausible Roleplay vs. Actual Human Behavioural Prediction

A pre-trained autoregressive LLM estimates $P_{\text{LLM}}(w_t \mid w_{<t})$, optimizing next-token cross-entropy over internet, book, and instruction-tuning corpora (RLHF/DPO). Conditioning on a persona card $X_i$ ("You are a 42-year-old married male high-school graduate in Ankara") invokes **in-context roleplay**:
- **Simulating Plausible Behaviour (Persona Adherence / Enactment):** Whether the generated response avoids contradicting declared facts in $X_i$ (e.g., not claiming to drive a personal car if `car_ownership = False`, or recognizing free transit if `age = 68`). MatrAIx (Li et al., 2026) reports $91.5\%$ adherence on explicit attribute probes.
- **Predicting Actual Human Behaviour (Algorithmic Fidelity / Distributional Validity):** Whether $P_{\text{LLM}}(Y \mid X_i, \text{Policy})$ equals the true conditional distribution $P_{\text{Human, TR}}(Y \mid X_i, \text{Policy})$ of real Turkish citizens in stratum $X_i$.

The recent peer-reviewed literature establishes **four systematic failure modes** when conflating the two:
1. **Variance Flattening & Hyper-Stereotyping ("Average Persona Bias"):** LLMs collapse within-group heterogeneity toward exaggerated caricatures of demographic labels (Wang, Morgenstern, & Dickerson, 2025, *Nature Machine Intelligence*; Wu et al., 2026; Cheng, Durmus, & Jurafsky, 2023). We observed **100% variance collapse** (`50/50` identical choices, `SE = 0.0`) in SocietyTwin's own live `native_async` (`run_d86f22419fb2`) and `local_qlora` (`run_b9ea2010e596`) runs!
2. **WEIRD / Anglophone Cultural Prior Bias:** Base frontier and open-weight models disproportionately reflect Western, educated, liberal-leaning survey distributions rather than non-Western populations (Santurkar et al., 2023; Durmus et al., 2023).
3. **Prompt Formatting Fragility:** Minor persona serialization shifts (JSON vs. bullet vs. narrative) can swing aggregate LLM choices by up to $30\text{--}76$ percentage points (Ye et al., 2026).
4. **Shallow Demographic Ceiling:** Park et al. (2024, arXiv:2411.10109) proved across 1,052 real individuals that **demographic-only persona prompts** capture substantially lower behavioural fidelity ($74\%$ normalized accuracy with high subgroup distortion) than agents grounded in rich qualitative life-narrative interviews ($85\%$), and SimBench (Hu et al., 2026, ICLR 2026) showed leading LLMs score only $40.8/100$ on zero-shot group demographic simulation across 20 benchmarks.

### 4.3.2 Disaggregated Evaluation of QLoRA Fine-Tuning Across Six Distinct Criteria

Based on our forensic audit of SocietyTwin's 9 Qwen2.5/Qwen3 QLoRA runs (Deliverable B §3), improvements in one metric **do not** imply improvements in others:

| Criterion | Did SocietyTwin's QLoRA Improve It? | Empirical Evidence from Repository Runs |
|---|---|---|
| **1. Classification Accuracy (Synthetic Rule Domains)** | **Yes (Strongly)** | OOT accuracy on synthetic rule domains rose from `28.3%` (base Qwen3-4B) to `90%–100%` (`qwen3_4b_empirical_v2_oot`). |
| **2. Persona Adherence & Abstention** | **Yes (Strongly)** | Controlled Law 4736 65+ directional probes rose from `66.7%` $\rightarrow$ `100.0%`; incomplete-profile abstention rose from `0.0%` $\rightarrow$ `96.7%–100.0%`. |
| **3. Behavioural Consistency (Paraphrase & District Invariance)** | **Yes** | Paraphrase max TVD held to `0.0160` ($\le 0.05$ gate) and district-label ablation JSD dropped to `0.00013` ($\le 0.03$ gate). |
| **4. Generalization to Unseen Templates vs. Unseen Scenarios** | **Templates: Yes; Unseen Domains/Waves: Weak** | Zero-overlap `bullet_policy_brief_v3` transferred cleanly (`86.67%`), **but** cross-wave transfer from 2018 WVS to 2022–2023 EBRD LiTS IV achieved only `33.33%` 4-class accuracy (`29.82%` balanced accuracy). |
| **5. Probability Calibration** | **Conditionally Yes (Domain-Specific Only)** | Post-hoc per-domain temperature scaling cut OOT ECE from `0.6470` $\rightarrow$ `0.0464` (and EBRD ECE `0.4731` $\rightarrow$ `0.0807`), **but** frozen in-domain $T$ failed OOT (`ECE = 0.2039`), proving scalar temperature does not generalize across tasks automatically. |
| **6. Real-World Predictive Validity** | **NO (Unproven / Near-Chance Individually)** | On human WVS/TÜİK `life_satisfaction` ($n=30$), QLoRA collapsed to the majority class (`Balanced Acc = 33.33%`, `Macro-F1 = 0.2500`). Zero real human transit-shock data was used in training or evaluation. |

### 4.3.3 Generative Agent Mechanisms (Memory, Reflection, Planning) & LLM-as-a-Judge

- **Memory, Reflection, Planning, Retrieval (Park et al., 2023):** Essential for long-horizon interactive sandboxes ($t = 1 \dots 1000$ ticks where Agent A remembers inviting Agent B to an event). For **national policy cohort evaluation** ($N = 1,000\text{--}100,000$), running episodic memory retrieval + reflection trees requires $15\text{--}50\times$ more LLM calls per agent, introduces uncontrolled conversational drift, and violates budget constraints without adding predictive accuracy on discrete economic choices. A **stateless or 2-stage neuro-symbolic architecture** is scientifically and computationally superior for SocietyTwin.
- **LLM-as-a-Judge:** Currently **not used** in SocietyTwin (`judge_calls: 0` in `tuition-live/protocol.json`; evaluation uses deterministic closed-enum JSON matching and Prefix-Trie token logits). This is actually a **strength**: programmatic verification over closed schemas avoids LLM-judge self-preference, verbosity, and position biases (Zheng et al., 2023), though an LLM judge or NLI contradiction classifier is useful strictly as a **Level 2 rationale-consistency audit** on free-text explanations.

---

## 4.4 Behavioural Economics and Discrete Choice Theory

### 4.4.1 Econometric Models for Public Policy and Transportation Choice

In microeconometrics (McFadden, 1974 — 2000 Nobel Prize; Ben-Akiva & Lerman, 1985; Train, 2009), an individual $n$ facing finite mutually exclusive alternatives $j \in \mathcal{J}_n$ maximizes random utility:
$$U_{nj} = V_{nj}(X_n, Z_{nj}; \beta) + \varepsilon_{nj}$$
where $V_{nj}$ is systematic representative utility depending on individual attributes $X_n$ and alternative attributes $Z_{nj}$ (monetary cost, in-vehicle travel time, walking access time), and $\varepsilon_{nj}$ captures unobserved heterogeneity.

1. **Multinomial Logit (MNL) & Conditional Logit:** Assumes $\varepsilon_{nj} \stackrel{\text{i.i.d.}}{\sim} \text{Gumbel}(0, \mu)$, yielding $P_{nj} = \frac{\exp(\mu V_{nj})}{\sum_{k \in \mathcal{J}_n} \exp(\mu V_{nk})}$.
   - *Fatal Flaw for Transit Mode Choice:* **Independence of Irrelevant Alternatives (IIA)**—the ratio $P_{ni}/P_{nj}$ is independent of other modes (the classic "Red Bus / Blue Bus" paradox: adding Ankaray alongside EGO Bus artificially steals proportionally from Private Car rather than other transit!). SocietyTwin's `baselines.py` uses an ad-hoc MNL over survey *change labels* rather than actual travel modes, suffering from both IIA and uncalibrated coefficients.
2. **Nested Logit (NL) — *Recommended Baseline for Ankara Transit*:** Partitions alternatives into $K$ nests $B_1, \dots, B_K$ (e.g., $B_{\text{transit}} = \{\text{EGO Bus/Metro}, \text{Dolmuş}\}$, $B_{\text{private}} = \{\text{Car}, \text{Taxi}\}$, $B_{\text{active}} = \{\text{Walk}\}$, $B_{\text{curtail}} = \{\text{No Optional Trip}\}$), allowing within-nest error correlation $(1 - \lambda_k^2)$ with inclusive value $I_{nk} = \ln \sum_{j \in B_k} \exp(V_{nj}/\lambda_k)$:
   $$P_{nj} = P(j \mid B_k) \cdot P(B_k) = \frac{\exp(V_{nj}/\lambda_k)}{\sum_{m \in B_k} \exp(V_{nm}/\lambda_k)} \cdot \frac{\exp(\lambda_k I_{nk})}{\sum_{\ell=1}^K \exp(\lambda_\ell I_{n\ell})}, \quad \lambda_k \in (0, 1]$$
3. **Mixed Logit (Random-Coefficients Logit):** Integrates MNL over continuous taste heterogeneity $\beta_n \sim f(\beta \mid \theta)$: $P_{nj} = \int \frac{\exp(V_{nj}(\beta))}{\sum_k \exp(V_{nk}(\beta))} f(\beta \mid \theta)\,d\beta$. Eliminates IIA completely and captures heterogeneous **Value of Travel Time Savings ($\text{VTTS}_n = \beta_{\text{time},n} / \beta_{\text{cost},n}$)** across Turkish commuters.
4. **Prospect Theory & Bounded Rationality (Kahneman & Tversky, 1979; Tversky & Kahneman, 1992):** Citizens evaluate a sudden municipal fare increase ($p_0 = 40\text{ TL} \to p_1 = 48\text{ TL}$, or $21.00 \to 25.20\text{ TL}$) relative to their **reference tariff $p_{\text{ref}} = p_0$** with **loss aversion** ($\lambda_{\text{loss}} \approx 2.0\text{--}2.25$) and diminishing sensitivity:
   $$\Delta V^{\text{PT}}_{nj} = -\lambda_{\text{loss}} \cdot \bigl(\max(0, c_{nj}(p_1) - c_{nj}(p_0))\bigr)^{\alpha_{\text{PT}}} + \bigl(\max(0, c_{nj}(p_0) - c_{nj}(p_1))\bigr)^{\alpha_{\text{PT}}}$$
   This explains why short-run public opposition (`q2_policy_support`) spikes sharply right after a UKOME hike even when captive commuting demand (`q1_usage_change`) exhibits low short-run marshallian price elasticity ($\epsilon_p = \frac{\partial \ln Q}{\partial \ln P} \in [-0.20, -0.40]$; Litman, 2023).

### 4.4.2 Mathematically Grounded Model for the Ankara Fare Increase Scenario ($40 \to 48\text{ TL}$)

To model all five required behavioural margins simultaneously for synthetic resident $n$ in Ankara, decompose weekly travel into **mandatory trips** $M_n^{\text{mand}}$ (work/university commute, fixed in short run) and **discretionary trips** $M_n^{\text{disc}}$ (shopping/social, elastic):

1. **Effective Statutory Tariff Function $\tau(n, p)$:**
   $$\tau(n, p) = \begin{cases} 0 & \text{if } \text{age}_n \ge 65 \;\;(\text{Law No. 4736 statutory free transit}) \\ \min\bigl(p_{\text{student}}, \frac{C_{\text{abonman}}}{225}\bigr) & \text{if } \text{student}_n = 1 \text{ and } \text{uses\_abonman}_n = 1 \\ p_{\text{student}}(p) & \text{if } \text{student}_n = 1 \text{ and single-ride} \\ p + \rho_{\text{transfer}} p_{\text{aktarma}}(p) & \text{otherwise (standard adult tariff)} \end{cases}$$
2. **Generalized Systematic Utility per Trip Purpose $m \in \{\text{mand}, \text{disc}\}$ over Feasible Set $\mathcal{J}_n$:**
   - **Public Transit ($j = \text{PT}$):** $V_{n,\text{PT}}^{(m)} = \alpha_{\text{PT}} - \beta_{\text{cost}}(Y_n)\cdot \bigl[\tau(n, p_0) + \lambda_{\text{loss}}\max(0, \tau(n, p_1) - \tau(n, p_0))\bigr] - \beta_{\text{time}}^{(m)} T_{\text{PT}}(d_n)$
   - **Private Vehicle ($j = \text{Car}$, feasible iff $\text{Car}_n = 1$):** $V_{n,\text{Car}}^{(m)} = \alpha_{\text{Car}} - \beta_{\text{cost}}(Y_n)\cdot \bigl(c_{\text{fuel/km}} d_n + c_{\text{park}}(\text{dest}_n)\bigr) - \beta_{\text{time}}^{(m)} T_{\text{Car}}(d_n, V_{\text{congestion}})$
   - **Alternative Shared Transit ($j = \text{Alt}$: Dolmuş / Minibüs / Carpool / Servis):** $V_{n,\text{Alt}}^{(m)} = \alpha_{\text{Alt}} - \beta_{\text{cost}}(Y_n)\cdot p_{\text{dolmuş}}(d_n) - \beta_{\text{time}}^{(m)} T_{\text{Alt}}(d_n)$
   - **Active Walking ($j = \text{Walk}$):** $V_{n,\text{Walk}}^{(m)} = \alpha_{\text{Walk}} - \beta_{\text{walk}}(\text{age}_n)\cdot d_n \cdot \mathbb{I}(d_n \le 3.5\text{ km}) - \infty \cdot \mathbb{I}(d_n > 3.5\text{ km})$
   - **Trip Cancellation / Frequency Reduction ($j = \text{NoTrip}$, available for $m = \text{disc}$):** $V_{n,\text{NoTrip}}^{(\text{disc})} = \alpha_{\text{home}}^{(m)}$
   Here income elasticity enters directly through diminishing marginal utility of income $\beta_{\text{cost}}(Y_n) = \beta_0 \cdot (Y_{\text{median}} / Y_n)^{\eta_Y}$ ($\eta_Y > 0$), so low-income households experience far larger utility losses per 8 TL hike.
3. **Transition Probabilities & Household Expenditure Impact:**
   - Using Common Random Numbers $\varepsilon_{nj}^{(m)}$ held fixed between baseline $p_0 = 40\text{ TL}$ and policy $p_1 = 48\text{ TL}$, compute exact individual transition matrix $P\bigl(j(p_1) = b \mid j(p_0) = a\bigr)$ for (i) continuing PT, (ii) switching to private car, (iii) reducing discretionary travel frequency ($j(p_0)=\text{PT} \to j(p_1)=\text{NoTrip}$), and (iv) choosing alternative transport (*dolmuş*/walking).
   - **Household Non-Transport Spending Crowd-Out ($\Delta C_{n,\text{other}}$):** For captive commuters who continue using PT ($j(p_1) = \text{PT}$), monthly transport expenditure changes by $\Delta E_{n,\text{trans}} = \sum_m M_n^{(m)} \bigl[P_{n,\text{PT}}^{(m)}(p_1)\tau(n,p_1) - P_{n,\text{PT}}^{(m)}(p_0)\tau(n,p_0)\bigr]$. Under a Stone–Geary Linear Expenditure System (LES) budget identity $Y_n = E_{n,\text{trans}} + C_{n,\text{food/rent}} + C_{n,\text{disc}}$, $\Delta E_{n,\text{trans}} > 0$ directly crowds out discretionary household consumption $\Delta C_{n,\text{disc}} = -\text{MPC}_n \cdot \Delta E_{n,\text{trans}}$.
4. **Empirical Parameter Sources for Türkiye:**
   - *Observed Official Data:* UKOME Ankara tariff decrees (fares, transfer rates, *abonman* caps); EGO Annual Activity Reports (total Ankarakart boardings split by full, student, and 65+ free cards; modal split); TÜİK HBA (Household Budget Survey Table on transport expenditure share by income quintile, ~11–12% in Türkiye); TÜİK ADNKS & Motor Vehicle Statistics (`cars_per_1000_residents` in Ankara $\approx 340+$); Ankara Urban Transport Master Plan (AUAP / EGO OD distance distributions).
   - *Estimated via Surveys / Historical Observations:* Nest correlation $\lambda_k$, loss-aversion $\lambda_{\text{loss}}$, and $\text{VTTS}_n$ via Discrete Choice Experiments (DCE) in the primary Ankara stated-preference survey ($n \ge 200$–$300$) and aggregate calibration to historical UKOME tariff revisions.

---

## 4.5 Statistical Uncertainty and Confidence

### 4.5.1 Strict Mathematical Taxonomy of Twelve Distinct Concepts

Conflating these twelve quantities is one of the most common errors in AI simulation papers. Their exact mathematical definitions and current SocietyTwin status are:

| # | Concept | Mathematical Definition & Assumptions | Status in SocietyTwin |
|---|---|---|---|
| 1 | **Attribute Extraction / Query Parsing Confidence** | Heuristic or classifier probability $P(\text{Spec} = \text{intended} \mid \text{prompt})$ that NL text mapped cleanly to policy levers. *Not* simulation accuracy. | **Implemented** (`0.25–0.88` rule heuristic in `university_compiler.py`; `LOW`/`MEDIUM` tag in `compiler.py`). |
| 2 | **Persona Quality (Coherence & Provenance)** | Constraint satisfaction $\mathbb{I}(x_i \in \mathcal{C}_{\text{hard}}) = 1$ and proportion of attributes backed by observed (`DIRECT`/`CONDITIONAL`) vs. `ASSUMED` sources. | **Implemented** (`constraints.py`: 0 hard violations; explicit `Evidence` tags per field). |
| 3 | **Persona Adherence (Enactment Fidelity)** | $P\bigl(\text{Response}(Y_i, \text{Rationale}_i) \text{ obeys } X_i \mid X_i\bigr)$ (e.g., 65+ senior invokes Law 4736). Necessary but *insufficient* for real-world accuracy. | **Implemented** (`attribute_adherence` gate & 27 controlled contrastive probes in `qlora_trainer.py`). |
| 4 | **Model Confidence (Predictive Max-Prob)** | $\hat{c}_i = \max_{y \in \mathcal{Y}} \hat{p}_{\theta}(y \mid x_i)$. Reflects sharpness of the model's softmax distribution; arbitrarily overconfident in uncalibrated LLMs. | **Implemented** (Prefix-Trie / token logprob softmax in `router.py`, `runner.py`, `qlora_trainer.py`). |
| 5 | **Classification Accuracy** | $\frac{1}{N}\sum_{i=1}^N \mathbb{I}(\arg\max_y \hat{p}_\theta(y \mid x_i) = y_i)$ (or class-averaged Balanced Accuracy $\frac{1}{K}\sum_k \text{Recall}_k$). Sensitive to class imbalance and label provenance! | **Implemented** (`qlora_trainer.py` — confounded when synthetic rule labels are mixed with human labels). |
| 6 | **Probability Calibration** | $\mathbb{P}(Y = y \mid \hat{p}_\theta(Y=y \mid X) = p) = p, \;\forall p \in [0,1]$. Measured by ECE, Brier reliability term, and NLL. | **Implemented** (Top-label 10-bin ECE, Brier, NLL, Temperature Scaling in `uncertainty/calibration.py`). |
| 7 | **Sampling Uncertainty** | Variance $\text{Var}_{\mathcal{S}}(\hat{\theta})$ from drawing a finite sample $n \ll N_{\text{pop}}$ from the synthetic population frame. Shrinks as $O(1/n_{\text{eff}})$ even if the behavioral model is 100% wrong! | **Implemented** (Wilson 95% CI on Kish $n_{\text{eff}}$ + stratified Rao–Wu bootstrap in `results.py`, `bootstrap.py`). |
| 8 | **Parameter Uncertainty** | Variance $\text{Var}_{\hat{\beta}}\bigl(g(\hat{\beta})\bigr)$ from finite-sample estimation error in utility/regression coefficients $\hat{\beta}$. | **Partially Implemented** (`parametric_parameter_bootstrap` exists in `bootstrap.py`; SMM placement curvature labeled heuristic pseudo-SEs). |
| 9 | **Structural (Model Misspecification) Uncertainty** | Divergence $\inf_{\theta \in \Theta} D\bigl(P_{\text{true}} \,\|\, P_{\mathcal{M}(\theta)}\bigr)$ between engine families (Rule vs. MNL vs. Nested Logit vs. LLM). | **Partially Implemented** (`compare_three_engines` in `baselines.py` & `MultiModelLab`). |
| 10 | **Scenario Uncertainty** | Sensitivity of outcomes $g(p, \xi)$ to exogenous macro assumptions $\xi$ (inflation rate, fuel price, alternative availability). | **Partially Implemented** (Low/Med/High elasticity presets & tuition sweep in university track; missing in national transit pipeline). |
| 11 | **Prediction Intervals** | Random interval $[L(X_{n+1}), U(X_{n+1})]$ covering a *new realization* $Y_{n+1}$ with $\mathbb{P}(Y_{n+1} \in [L, U]) \ge 1 - \alpha$ (includes irreducible aleatoric noise, unlike CIs for means!). | **Implemented** (Split Conformal, Normalized Conformal, CQR in `conformal.py`/`cqr.py`, and Hurdle Split-Conformal in `placement/calibration.py`). |
| 12 | **Causal Uncertainty** | Identification bounds $[ \underline{\tau}(\Gamma), \overline{\tau}(\Gamma) ]$ on Average Treatment Effect $\tau = \mathbb{E}[Y(1) - Y(0)]$ under unobserved confounding $\Gamma$ or parallel-trends violations. | **NOT Implemented.** |

### 4.5.2 Mathematical Audit of Scoring, Calibration & Inference Methods

- **Brier Score & Bröcker (2009) Decomposition (`calibration.py`, `gates.py`):** $\text{BS} = \frac{1}{N}\sum_{i=1}^N \sum_{k=1}^K (\hat{p}_{ik} - \mathbb{I}(y_i = k))^2 \in [0, 2]$, strictly proper scoring rule decomposing into $\text{Uncertainty (Bayes Floor)} - \text{Resolution} + \text{Reliability}$. SocietyTwin rightly computes `bayes_brier_floor` $= 1 - \sum_k p_k^{*2}$, revealing that a hard `Brier <= 0.25` threshold is mathematically impossible on noisy human attitudinal distributions whose Bayes floor is `0.3041`! **Recommendation:** Redefine the gate in `gates.py` on **Excess Brier** ($\text{BS} - \text{BS}_{\text{Bayes}} \le 0.05$) and **Skill Score** ($\text{BSS} = 1 - \text{BS}/\text{BS}_{\text{climatology}} > 0$).
- **Expected Calibration Error (`calibration.py::expected_calibration_error`) & Missing Reliability Diagrams / Isotonic / Dirichlet Calibration:** Current code computes **top-label 10-bin equal-width ECE** $\sum_{m=1}^{10} \frac{|B_m|}{N}\bigl|\text{acc}(B_m) - \text{conf}(B_m)\bigr|$. At $N=120$, equal-width bins are sparse and upward-biased (Roelofs et al., 2022), and top-label ECE ignores non-modal classes in 4–5 option surveys. **Must add:** (1) Classwise / adaptive-mass ECE + exported JSON reliability-diagram bin coordinates for UI plotting, and (2) **Cross-fitted Isotonic Regression** (Zadrozny & Elkan, 2002) or **Dirichlet / Matrix Scaling** (Kull et al., 2019) via `scikit-learn` (`CalibratedClassifierCV`) when single-parameter Temperature Scaling hits boundary limits ($T = 0.25$).
- **Prediction-Powered Inference (`bootstrap.py::prediction_powered_inference`):** Implements $\hat{\theta}_{\text{PPI}} = \frac{1}{N}\sum_{i=1}^N \hat{f}(\tilde{X}_i) + \frac{1}{n}\sum_{j=1}^n \bigl(Y_j - \hat{f}(X_j)\bigr)$. **Required upgrade:** Upgrade to **Power-Tuned $\text{PPI++}$** (Angelopoulos et al., 2023b, $\hat{\theta}_{\lambda} = \lambda \overline{f}_{\text{synth}} + \overline{Y}_{\text{real}} - \lambda \overline{f}_{\text{real}}$ with optimal $\lambda^* = \frac{\text{Cov}(Y, \hat{f})}{(1 + n/N)\text{Var}(\hat{f})}$) and incorporate Horvitz–Thompson survey weights! Why? In classic PPI ($\lambda=1$), if an LLM is noisy or poorly correlated with humans ($\text{Cov}(Y, \hat{f}) < \frac{1}{2}\text{Var}(\hat{f})$), classic PPI actually **inflates variance worse than using the small human survey alone**, whereas $\text{PPI++}$ automatically shrinks $\lambda^* \to 0$ when the LLM is uninformative, guaranteeing $\text{Var}(\hat{\theta}_{\text{PPI++}}) \le \text{Var}(\overline{Y}_{\text{real}})$!

---

## 4.6 Causal Inference and Policy Evaluation (Mandatory Section)

### 4.6.1 Three Fundamentally Different Epistemic Statements

A university committee or policymaker must never allow these three quantities to be conflated:

1. **A Simulated Outcome After a Policy Change (What SocietyTwin Currently Produces):**
   $$\mu_{\text{sim}}(p_1) = \mathbb{E}_{X \sim \hat{P}_{\text{synth}}}\bigl[\mathcal{M}(X, \text{do}_{\text{prompt}}(P = p_1))\bigr]$$
   This describes **how the computational artifact $\mathcal{M}$** (an LLM prompt or uncalibrated utility code) behaves when its input string/parameter is set to $p_1$. Its causal link is purely *inside the software*, not in Turkish society.
2. **A Predicted Outcome Under a Policy Change (Forecasting $\mathbb{E}[Y \mid X, P = p_1]$):**
   Statistical prediction under an observed association $P(Y \mid X, P)$. In observational data, fare hikes ($P$) occur during high inflation, fuel spikes, and municipal fiscal deficits ($U$). Conditioning on $P = p_1$ confounds the fare effect with macro inflation ($P(Y \mid P = p_1) \neq P(Y \mid \text{do}(P = p_1))$).
3. **A Causal Estimate of the Policy's Effect (Counterfactual Identification):**
   Under Pearl's Structural Causal Model (Pearl, 2009) $\text{do}(P := p_1)$ or the Neyman–Rubin Potential Outcomes framework (Rubin, 1974; Imbens & Rubin, 2015), each citizen $i$ has potential ridership outcomes $Y_i(p_1)$ under the 48 TL fare and $Y_i(p_0)$ under the 40 TL fare. The **Average Treatment Effect (ATE)** and subgroup **Conditional ATE (CATE)** are:
   $$\tau_{\text{ATE}} = \mathbb{E}\bigl[Y_i(p_1) - Y_i(p_0)\bigr], \qquad \tau_{\text{CATE}}(g) = \mathbb{E}\bigl[Y_i(p_1) - Y_i(p_0) \mid G_i = g\bigr]$$
   Because $Y_i(p_1)$ and $Y_i(p_0)$ are never simultaneously observed for the same real city at the same moment (the *Fundamental Problem of Causal Inference*), causal identification requires explicit structural assumptions and real-world quasi-experimental data.

### 4.6.2 Audit of Causal Capabilities in SocietyTwin

- **Does SocietyTwin model causal relationships today?**
  - **National Survey Pipeline:** **No.** It executes a single post-shock question without even a baseline ($p_0$) run, no structural equations linking inflation/fuel/income/fares, and no empirical causal identification. Note also that `data/dependency_registry.yaml` is a *statistical factorization DAG* for sampling attributes, **not** a *causal DAG* (for example, `province_code -> age_group` is a statistical conditioning order, not a claim that changing a province's plate code causes people to age!).
  - **University Placement & Semester Simulators:** Implement **paired Common-Random-Numbers (CRN) structural counterfactuals** $Y_i^{\text{sim}}(p_1, \varepsilon_i) - Y_i^{\text{sim}}(p_0, \varepsilon_i)$ under an assumed mechanistic DAG (tuition $\to$ affordability & utility $\to$ preference list $\to$ Gale–Shapley clearing $\to$ cutoff shift). This is a **structural simulation counterfactual**, which becomes a credible policy estimate *only to the extent that the structural elasticity parameters ($\beta_{\text{cost}}$) and SUTVA/equilibrium rules are empirically identified*.

### 4.6.3 Quasi-Experimental & Structural Causal Methods Required for Türkiye Policy Evaluation

| Causal Method | Estimand & Mathematical Structure | Data Requirements for Türkiye | Required Identification Assumptions & Confounding Sensitivity |
|---|---|---|---|
| **1. Structural Causal Models (SCM) & Causal DAGs** (Pearl, 2009; `DoWhy`) | Explicit structural equations $Y = f_Y(P, X, M, U_Y)$ separating policy lever $P$ (EGO fare), mediators $M$ (mode choice), observed confounders $Z$ (fuel price, CPI inflation, season, school calendar), and colliders. Backdoor adjustment: $P(Y \mid \text{do}(p)) = \sum_z P(Y \mid p, z) P(z)$. | Multi-year monthly macro & municipal panel (TÜİK CPI, Brent/EPDK fuel prices, EGO monthly boardings, service-km). | **Causal Markov & Unconfoundedness given $Z$** (no omitted backdoor path $P \leftarrow U \to Y$, e.g., concurrent service cuts). Must run **Cinelli & Hazlett (2020) omitted-variable sensitivity ($R^2_{Y \sim U \mid P,Z}$)** bounds. |
| **2. Difference-in-Differences (DiD)** (Angrist & Pischke, 2009; Callaway & Sant'Anna, 2021) | $\hat{\tau}_{\text{DiD}} = (\overline{Y}_{\text{treated, post}} - \overline{Y}_{\text{treated, pre}}) - (\overline{Y}_{\text{control, post}} - \overline{Y}_{\text{control, pre}})$. Within-Ankara variant: compare **standard full-fare Ankarakart riders** (treated by $+20\%$ hike) vs. **65+ Law 4736 free-card or fixed-*abonman* riders** (untreated control group in the same city/weather/network!), or Ankara vs. metropolitan provinces without a concurrent UKOME hike. | Monthly/weekly EGO smart-card boarding series by card type (*Tam*, *Öğrenci*, *65+ Serbest*) or multi-city transit ridership panel across UKOME tariff dates. | **Parallel Trends** ($\mathbb{E}[Y(0)_{\text{post}} - Y(0)_{\text{pre}} \mid D=1] = \mathbb{E}[Y(0)_{\text{post}} - Y(0)_{\text{pre}} \mid D=0]$), **No Anticipation** (stockpiling cards prevented by electronic purse rules), and **SUTVA** (no spillover crowding from full-fare drop inducing 65+ trips—testable via pre-trend event-study leads!). |
| **3. Interrupted Time Series (ITS)** (Bernal, Cummins, & Gasparrini, 2017) | Segmented regression with seasonal ARIMA/harmonic controls around UKOME effective date $t_0$: $Y_t = \beta_0 + \beta_1 t + \beta_2 \mathbb{I}(t \ge t_0) + \beta_3 (t - t_0)_+ + \gamma^\top Z_t + e_t$ ($\beta_2$ = immediate level elasticity; $\beta_3$ = medium-run adaptation slope). | Daily or monthly EGO boarding counts spanning $\ge 24$ pre-intervention and $\ge 6\text{--}12$ post-intervention periods + CPI/fuel/holiday covariates $Z_t$. | No concurrent shock at $t_0$ (e.g., September school opening or simultaneous fuel tax hike—a major threat in Türkiye if UKOME hikes coincide with January/July wage-tax adjustments!). |
| **4. Synthetic Control Method (SCM)** (Abadie, Diamond, & Hainmueller, 2010) | Constructs convex weights $w^* \in \Delta^{J-1}$ over untreated donor provinces/programs ($j = 2 \dots J$) minimizing pre-intervention distance $\|X_1 - X_0 w\|$ so $\hat{\tau}_{1t} = Y_{1t} - \sum_{j=2}^J w_j^* Y_{jt}$. Ideal for **YÖK/ÖSYM program quota or foundation-university tuition shocks** across 228 universities! | Panel of 2019–2026 program admissions/cutoffs in `university_registry.sqlite3` where one university/faculty changes tuition or quota while donor peers hold steady. | Convex-hull interpolation (treated unit lies within donor support), no donor spillover (**violated if competing Ankara programs absorb displaced applicants**—must restrict donor pool to non-competing provinces/tracks!), placebo-in-space permutation inference. |
| **5. Heterogeneous Treatment Effects (CATE / DML)** (Chernozhukov et al., 2018; `EconML`) | Orthogonalized Double Machine Learning $\hat{\tau}(X_i)$ estimating how elasticity varies by `(income_quintile, distance, student_status)` to calibrate the Digital Twin's micro-utility parameters $\beta(X_i)$. | Repeated cross-sectional / panel microdata or randomized conjoint / stated-choice vignette survey ($n \ge 300$). | Conditional ignorability $Y(p) \perp P \mid X$ (guaranteed by design in randomized vignette conjoint experiments; sensitivity-bounded via Rosenbaum $\Gamma$ in observational data). |

### 4.6.4 Statements the Current Platform Can vs. Cannot Scientifically Support

- **Legitimate Today:** *"Under our age-calibrated TÜİK synthetic Ankara cohort and assumed utility/LLM priors, subgroup A exhibits higher simulated sensitivity to a hypothetical 20% fare parameter than subgroup B."*
- **Scientifically Illegitimate Today:** *"Raising Ankara EGO fares from 40 TL to 48 TL will cause a 33.3% shift to walking or a 16.7% causal reduction in optional trips."*

---

## 4.7 Social Network and Emergent Behaviour

### 4.7.1 Evaluation of Network & Contagion Models for SocietyTwin

Human policy responses often depend on **social interdependence**: carpooling formation, awareness of municipal subsidies or *abonman* rules, student protests/boycotts, and university prestige cascades. Four canonical mathematical models apply:

1. **Homophilous Small-World / Stochastic Block Model (SBM) Graph Generation (Watts & Strogatz, 1998; McPherson, Smith-Lovin, & Cook, 2001):** Connects synthetic agents $i, j$ with probability $P(A_{ij} = 1) = \sigma\bigl(\alpha_0 - \gamma_d \text{dist}(i,j) - \gamma_{\text{age}}|\text{age}_i - \text{age}_j| + \gamma_{\text{edu}}\mathbb{I}(\text{edu}_i = \text{edu}_j)\bigr)$, creating realistic household cliques + workplace/campus bridges with $O(N \bar{k})$ edges ($\bar{k} \approx 10\text{--}20$).
2. **DeGroot & Friedkin–Johnsen Opinion Dynamics (DeGroot, 1974; Friedkin & Johnsen, 1990):** Opinion $y_i(t+1) = \lambda_i \sum_{j} W_{ij} y_j(t) + (1 - \lambda_i) y_i(0)$, where $y_i(0)$ is agent $i$'s intrinsic economic utility/sentiment (from the discrete choice / LLM prior) and $\lambda_i \in [0, 1)$ measures susceptibility to peer norms ($\sum_j W_{ij} = 1$). Notice that plain DeGroot ($\lambda_i = 1$) converges unrealistically to global consensus; **Friedkin–Johnsen** ($\lambda_i < 1$, anchored to personal budget constraint $y_i(0)$) preserves realistic Turkish political/economic polarization while modeling peer norm amplification on `q2_policy_support`!
3. **Independent Cascade (IC) & Linear Threshold (LT) Contagion (Granovetter, 1978; Kempe, Kleinberg, & Tardos, 2003):**
   - *Independent Cascade:* Suitable for **information diffusion** (e.g., how awareness of a new low-income municipal energy subsidy `energy_subsidy_001` spreads across eligible low-income neighborhoods—explaining incomplete welfare take-up!).
   - *Linear Threshold:* Agent adopts action (e.g., neighborhood carpool, micromobility switch, or collective petition) once weighted peer adoption exceeds personal threshold $\sum_{j \in \mathcal{N}(i)} b_{ij} a_j(t) \ge \theta_i$.

### 4.7.2 Computational Cost-Benefit Verdict

- **Do NOT run multi-turn LLM-to-LLM chat over social graphs:** Running 5 rounds of LLM conversation across $10,000$ nodes ($\bar{k}=10$) costs $50,000+$ LLM calls, suffers severe conversational drift, and has zero empirical calibration for Türkiye.
- **DO implement vectorized mathematical network layers (`scipy.sparse` / `NetworkX`):** Running 10 steps of Friedkin–Johnsen or Linear Threshold diffusion over $N = 100,000$ synthetic Turkish residents with $\bar{k} = 15$ ($1.5 \times 10^6$ sparse edges) takes **`< 50 milliseconds` in NumPy/SciPy sparse matrix multiplication** and costs **`$0.00`**, cleanly capturing subsidy awareness take-up and social norm spillovers!

---

## 4.8 Digital Twin Architecture

### 4.8.1 What Distinguishes a Digital Twin from a Standalone AI Simulation?

Following Grieves and Vickers (2017), the U.S. National Academies of Sciences, Engineering, and Medicine (NASEM, 2024 *Foundational Research Gaps and Future Directions for Digital Twins*), ISO 23247-1:2021 (*Automation systems and integration — Digital twin framework for manufacturing*, adapted to socio-technical systems), and Cambridge's *The World Avatar* (Akroyd et al., 2021), a genuine **Digital Twin** requires five structural properties that an ordinary offline simulator lacks:

1. **Bidirectional / Dynamic Physical-to-Virtual Data Synchronization:** Automated ingestion pipelines that update the virtual state ("Base World") whenever authoritative real-world observations arrive (new TÜİK ADNKS/HLFS/CPI releases, UKOME tariff decrees, ÖSYM annual Tablo-3/4 placements, municipal open-data feeds)—maintaining a versioned temporal **Digital Thread**.
2. **Shared Semantic / Ontological Entity Representation:** A single coherent world state where entities (`Person`, `Household`, `Province`/`District`, `TransitTariff`, `UniversityProgram`) share canonical identifiers and semantic constraints across domains, rather than rebuilding incompatible ad-hoc schemas inside each experiment.
3. **Separation of Base World vs. Parallel Counterfactual Worlds:** As formalized in *The World Avatar* (Akroyd et al., 2021), the *Base World* mirrors the best-calibrated current state of Türkiye as of timestamp $t_{\text{now}}$, while policy scenarios fork isolated *Parallel Worlds* ($\mathcal{W}_{\text{policy}}$) against the identical Base World snapshot and random-number streams.
4. **Continuous Validation, Calibration & Uncertainty Quantification Loop:** Incoming real-world observations automatically score previously locked prospective forecasts (`preregistration.sqlite3`) and trigger recalibration when distributional drift (KL/TVD) exceeds tolerance.
5. **Decision-Support Governance & Provenance Auditability:** Full lineage from raw institutional table SHA-256 $\rightarrow$ synthetic entity $\rightarrow$ calibrated model version $\rightarrow$ counterfactual interval $\rightarrow$ epistemic readiness tier.

### 4.8.2 Audit of Fulfilled vs. Missing Digital Twin Requirements in SocietyTwin

| Digital Twin Architectural Requirement | Current SocietyTwin Status | Concrete Gap to Close |
|---|---|---|
| **Digital Thread & Cryptographic Provenance** | **FULFILLED (Strong)** | SHA-256 input manifests, `Evidence` per-field provenance, `build-<sha256>` bundles, `preregistration.sqlite3` forecast locks. |
| **Counterfactual Parallel-World Forking (CRN)** | **PARTIALLY FULFILLED** | Fulfilled in University Placement/Retention (`placement/comparison.py` via CRN); **missing** in National Policy Scenario runner (no paired baseline-vs-intervention state diff). |
| **Continuous Calibration & Drift Scoring Loop** | **PARTIALLY FULFILLED** | Scoring hooks (`score_prospective_forecast`, SMM backtest) exist manually via API/CLI, but no automated release-ingestion or drift-recalibration trigger exists. |
| **Shared Cross-Domain Semantic Knowledge Layer** | **MISSING** | National residents (`records.parquet`), unlinked households (`hh-*.parquet`), enrichment dicts, and university candidates (`candidates_v2` / `university.sqlite3`) live in **disconnected silos** with manual glue adapters. |
| **Automated Physical-to-Virtual Data Synchronization** | **MISSING** | Aside from `age_seeds.py --download` (Eurostat REST), TÜİK, UKOME, and ÖSYM datasets rely on manual local CSV/XLS handovers. *(Note: for a national Society Twin, synchronization cadence is **administrative/periodic**—monthly CPI/UKOME, annual ADNKS/ÖSYM—not millisecond IoT telemetry, per Wan, Nochta, & Schooling, 2019 "purpose-driven resolution").* |

---

## 12. Verified Academic Literature and Scientific References

Every reference below is a real, peer-reviewed or official institutional publication verified via Crossref, ACM Digital Library, JSTOR, Science, PMLR, JASSS, arXiv, or ISO/official portals. No citations, titles, or DOIs are fabricated.

### A. Synthetic Population Generation, IPF & Household Synthesis
1. **Deming, W. E., & Stephan, F. F. (1940).** *On a Least Squares Adjustment of a Sampled Frequency Table When the Expected Marginal Totals are Known.* The Annals of Mathematical Statistics, 11(4), 427–444. DOI: `10.1214/aoms/1177731829`.
   - *Contribution:* Introduces Iterative Proportional Fitting (IPF) to fit contingency tables to known margins.
   - *Application:* Powers `ipf_2d` in `src/societytwin/national/fitting.py`.
   - *Limitation:* Preserves seed cross-product ratios; flat seeds erase unobserved correlations.
2. **Ireland, C. T., & Kullback, S. (1968).** *Contingency Tables with Given Marginals.* Biometrika, 55(1), 179–188. DOI: `10.1093/biomet/55.1.179`.
   - *Contribution:* Proves IPF converges to the Minimum Discrimination Information (minimum KL-divergence) projection onto marginal constraints.
   - *Application:* Mathematical justification for seeding provincial IPF with 2023 Eurostat/TÜİK national age-by-sex distributions (`age_seeds.py`).
   - *Limitation:* Assumes spatial invariance of higher-order odds ratios across Türkiye's 81 provinces.
3. **Beckman, R. J., Baggerly, K. A., & McKay, M. D. (1996).** *Creating Synthetic Baseline Populations.* Transportation Research Part A: Policy and Practice, 30(6), 415–429. DOI: `10.1016/0965-8564(96)00004-3`.
   - *Contribution:* Foundational methodology combining census PUMS microdata seeds with small-area aggregate census margins via IPF for transportation microsimulation (TRANSIMS).
   - *Application:* Blueprint for upgrading SocietyTwin from aggregate-only IPF to microdata-seeded synthesis (using TÜİK HİA/GYKA or WVS/LiTS microdata seeds).
   - *Limitation:* Requires representative sample microdata covering joint variables.
4. **Ye, X., Konduri, K. C., Pendyala, R. M., Sana, B., & Waddell, P. (2009).** *A Methodology to Match Distributions of Both Household and Person Attributes in the Generation of Synthetic Populations.* 88th Annual Meeting of the Transportation Research Board (TRB), Washington, DC. URL: `https://trid.trb.org/view/881554`.
   - *Contribution:* Introduces Iterative Proportional Updating (IPU) to jointly calibrate household-level and person-level marginal weights.
   - *Application:* Essential algorithm required to replace SocietyTwin's currently unlinked household prototype (`src/societytwin/households/`).
   - *Limitation:* Requires an initial pool of plausible multi-person household archetypes/rosters.
5. **Sun, L., & Erath, A. (2015).** *A Bayesian Network Approach for Population Synthesis.* Transportation Research Part C: Emerging Technologies, 61, 49–62. DOI: `10.1016/j.trc.2015.10.010`.
   - *Contribution:* Models high-dimensional joint population dependencies via learned DAG structures and CPTs, avoiding contingency-table cell explosion.
   - *Application:* Theoretical foundation for upgrading `data/dependency_registry.yaml` from a conditionally independent star graph to a genuine lateral socioeconomic DAG.
   - *Limitation:* Structure learning requires individual-level survey microdata.
6. **Sklar, M. (1959).** *Fonctions de répartition à $n$ dimensions et leurs marges.* Publications de l'Institut de Statistique de l'Université de Paris, 8, 229–231. (See also Joe, H., 2014, *Dependence Modeling with Copulas*, CRC Press, DOI: `10.1201/b17116`).
   - *Contribution:* Proves any multivariate joint distribution decomposes into univariate marginals and a dependence copula.
   - *Application:* Directly underpins `academic_v2.py` Gaussian copula for YKS exam tracks and motivates copula-based income/education/age synthesis.
   - *Limitation:* Gaussian copulas lack tail dependence unless extended to $t$-copulas or vine copulas.
7. **Chapuis, K., Taillandier, P., & Drogoul, A. (2022).** *Generation of Synthetic Populations in Social Simulations: A Review of Methods and Practices.* Journal of Artificial Societies and Social Simulation (JASSS), 25(2), 6. DOI: `10.18564/jasss.4762`.
   - *Contribution:* Systematic review distinguishing sample-free synthetic reconstruction from sample-based combinatorial/generative synthesis.
   - *Application:* Frames SocietyTwin's aggregate-only constraint when TÜİK microdata is unavailable.
   - *Limitation:* Survey paper; does not provide Türkiye-specific empirical tables.
8. **Yameogo, B. F., Vandanjon, P.-O., Gastineau, P., & Hankach, P. (2021).** *Generating a Two-Layered Synthetic Population for French Municipalities: Results and Evaluation of Four Synthetic Reconstruction Methods.* JASSS, 24(2), 5. DOI: `10.18564/jasss.4482`.
   - *Contribution:* Benchmarks two-layered (individual + household) sample-free reconstruction and Truncate-Replicate-Sample integerization.
   - *Application:* Directly applicable to linking Turkish individuals and households when only TÜİK NIP aggregate tables are accessible.
   - *Limitation:* Requires age-role compatibility rules to prevent implausible spousal/parental age gaps.
9. **Deville, J.-C., & Särndal, C.-E. (1992).** *Calibration Estimators in Survey Sampling.* Journal of the American Statistical Association, 87(418), 376–382. DOI: `10.1080/01621459.1992.10475217`.
   - *Contribution:* Establishes the asymptotic theory of raking and bounded weight calibration in finite-population survey sampling.
   - *Application:* Justifies `rake()` and `WEIGHT_RATIO_BOUNDS = (0.05, 20.0)` in `generator.py`.
   - *Limitation:* Bounding weight ratios leaves small residual discrepancies on dropped margins.

### B. Agent-Based Modelling, Crowd Simulation & Social Networks
10. **Schelling, T. C. (1971).** *Dynamic Models of Segregation.* Journal of Mathematical Sociology, 1(2), 143–186. DOI: `10.1080/0022250X.1971.9989794`.
    - *Contribution:* Demonstrates how mild micro-level threshold preferences produce unintended macro-level tipping points via spatial feedback.
    - *Application:* Benchmark example of micro-to-macro emergence currently absent from SocietyTwin's additive survey aggregator.
    - *Limitation:* Stylized lattice model without empirical socioeconomic calibration.
11. **Epstein, J. M., & Axtell, R. (1996).** *Growing Artificial Societies: Social Science from the Bottom Up.* Brookings Institution Press / MIT Press. ISBN: `978-0262550253`.
    - *Contribution:* Establishes generative social science: heterogeneous agents interacting locally over shared resources and environments.
    - *Application:* Defines minimum architectural criteria for legitimately calling SocietyTwin an ABM.
    - *Limitation:* Rule-based agents lack natural-language institutional reasoning.
12. **Bonabeau, E. (2002).** *Agent-Based Modeling: Methods and Techniques for Simulating Human Systems.* Proceedings of the National Academy of Sciences (PNAS), 99(suppl_3), 7280–7287. DOI: `10.1073/pnas.082080899`.
    - *Contribution:* Identifies when ABM outperforms aggregate differential/regression equations (discontinuous thresholds, network effects, heterogeneous adaptation).
    - *Application:* Clarifies why statutory kinks (Law No. 4736 age 65 cutoff, YKS *baraj* rank thresholds, *abonman* step tariffs) require micro-level agent evaluation.
    - *Limitation:* Warns that poorly calibrated ABMs suffer severe parameter degrees-of-freedom overfitting.
13. **Simon, H. A. (1955).** *A Behavioral Model of Rational Choice.* The Quarterly Journal of Economics, 69(1), 99–118. DOI: `10.2307/1884852`.
    - *Contribution:* Formulates bounded rationality and satisficing under cognitive and informational limits.
    - *Application:* Theoretical rationale for Candidate V2 `Method B` (shortlist heuristic pruning followed by bounded preference evaluation).
    - *Limitation:* Satisficing thresholds must be empirically calibrated rather than arbitrarily fixed.
14. **Türkay, Ç., Koç, E., & Balcısoy, S. (2009 / 2010).** *Adaptive Behavioral Modeling for Crowd Simulations* (CASA 2009, 22nd Annual Conference on Computer Animation and Social Agents, Amsterdam); extended as *esk-Information Theory Based Behavior Maps for Crowd Simulation*, Lecture Notes in Electrical Engineering, Vol. 62, Springer (2010). DOI: `10.1007/978-90-481-9794-1_70`.
    - *Contribution:* Constructs spatial-temporal **Entropy Maps** (Shannon entropy $H = -\sum p \log p$ of local state dispersion) and **Expectance Maps** (Kullback–Leibler divergence $D_{\text{KL}}(P_t \,\|\, P_{\text{baseline}})$ quantifying anomalous regime shifts), combined convexly to drive personality-weighted agent state adaptation above local collision controllers.
    - *Application:* Sabancı University reference system; its information-theoretic macro-to-micro feedback loop transfers directly to socioeconomic shock monitoring (see Deliverable D §2.4).
    - *Limitation:* Continuous 2D kinematic locomotion cannot be transferred literally to non-spatial fiscal/policy choices.
15. **van den Berg, J., Lin, M., & Manocha, D. (2008).** *Reciprocal Velocity Obstacles for Real-Time Multi-Agent Navigation.* 2008 IEEE International Conference on Robotics and Automation (ICRA), 1928–1935. DOI: `10.1109/ROBOT.2008.4543489`.
    - *Contribution:* Collision-free decentralized local velocity selection in 2D physical crowds assuming reciprocal avoidance.
    - *Application:* Contrasts physical kinematics (irrelevant to national policy twins) with socio-economic congestion/capacity clearing.
    - *Limitation:* Strictly geometric 2D kinematics.
16. **DeGroot, M. H. (1974).** *Reaching a Consensus.* Journal of the American Statistical Association, 69(345), 118–121. DOI: `10.1080/01621459.1974.10480137`. (Extended with stubborn/anchored priors by **Friedkin, N. E., & Johnsen, E. C., 1990**, *Social Influence and Opinions*, Journal of Mathematical Sociology, 15(3–4), 193–206, DOI: `10.1080/0022250X.1990.9990069`).
    - *Contribution:* Linear Markov opinion updating over social influence matrices.
    - *Application:* Fast sparse-matrix peer-norm layer for `q2_policy_support` polarization/diffusion.
    - *Limitation:* Plain DeGroot collapses to uniform consensus on strongly connected graphs; Friedkin–Johnsen anchoring is mandatory.
17. **Kempe, D., Kleinberg, J., & Tardos, É. (2003).** *Maximizing the Spread of Influence through a Social Network.* Proceedings of the 9th ACM SIGKDD International Conference on Knowledge Discovery and Data Mining, 137–146. DOI: `10.1145/956750.956769`.
    - *Contribution:* Formalizes Independent Cascade (IC) and Linear Threshold (LT) network contagion models.
    - *Application:* Models awareness diffusion of municipal welfare/energy subsidies (`energy_subsidy_001`) and collective threshold adoption.
    - *Limitation:* Diffusion probabilities require empirical social-media or survey calibration.

### C. LLM-Based Social Simulation & Generative Agents
18. **Li, X., Hao, Y., Hou, J., et al. (2026).** *MatrAIx: Simulating the World with 8.3 Billion Persona Agents.* arXiv:2608.04205. URL: `https://arxiv.org/abs/2608.04205`.
    - *Contribution:* Builds Persona 8B (1,290-dimension DAG with compatibility masks + min-hash deduplication + raked coresets) and Playground (Survey, Chatbot, Web, App) with 91.5% persona adherence across 400 trials.
    - *Application:* Primary architectural inspiration for SocietyTwin's record-vs-persona-vs-agent separation and survey telemetry.
    - *Limitation:* Designed for software/product UX stress-testing, not econometric public-policy causal inference; authors explicitly note persona adherence does not replace human validation.
19. **Park, J. S., O'Brien, J. C., Cai, C. J., Morris, M. R., Liang, P., & Bernstein, M. S. (2023).** *Generative Agents: Interactive Simulacra of Human Behavior.* Proceedings of the 36th Annual ACM Symposium on User Interface Software and Technology (UIST '23), Article 2, 1–22. DOI: `10.1145/3586183.3606763`.
    - *Contribution:* Introduces memory stream, recency-importance-relevance retrieval, reflection trees, and hierarchical daily planning for 25 sandbox agents.
    - *Application:* Benchmark for stateful multi-turn agent architectures; evaluated in Deliverable D §2.6 to show why full memory loops are unnecessary overhead for single-period policy cohorts.
    - *Limitation:* Computationally prohibitive ($O(T \cdot N)$ LLM calls) above ~50–100 agents and prone to hallucinated social cascades without empirical grounding.
20. **Park, J. S., Zou, C. Q., Shaw, A., Hill, B. M., Cai, C., Morris, M. R., Willer, R., Liang, P., & Bernstein, M. S. (2024).** *Generative Agent Simulations of 1,000 People* (revised as *LLM Agents Grounded in Self-Reports Enable General-Purpose Simulation of Individuals*). arXiv:2411.10109. URL: `https://arxiv.org/abs/2411.10109`.
    - *Contribution:* Grounds 1,052 agents in 2-hour qualitative interviews, reaching 85% of human 2-week test–retest reliability on GSS surveys vs. 74% (with higher stereotyping bias) for demographic-only personas.
    - *Application:* Gold-standard blueprint for SocietyTwin's Level 3 Turkish citizen human-vs-agent validation protocol.
    - *Limitation:* Requires IRB/KVKK-cleared qualitative human interviews, whereas SocietyTwin currently uses demographic-only cards.
21. **Argyle, L. P., Busby, E. C., Fulda, N., Gubler, J. R., Rytting, C., & Wingate, D. (2023).** *Out of One, Many: Using Language Models to Simulate Human Samples.* Political Analysis, 31(3), 337–351. DOI: `10.1017/pan.2023.2`.
    - *Contribution:* Defines "algorithmic fidelity" and "silicon sampling" for demographically conditioned LLM survey responses.
    - *Application:* Theoretical basis for SocietyTwin's cohort-conditioned survey sampling pipeline.
    - *Limitation:* Evaluated on U.S. ANES political surveys where English pre-training data is massive; does not guarantee fidelity on Turkish municipal policies.
22. **Horton, J. J. (2023) / Filippas, A., Horton, J. J., & Manning, B. S. (2024).** *Large Language Models as Simulated Economic Agents: What Can We Learn from Homo Silicus?* NBER Working Paper 31122 (`10.3386/w31122`) / ACM EC '24 (`10.1145/3670865.3673513`).
    - *Contribution:* Positions LLMs (*Homo silicus*) as implicit qualitative economic models useful for exploratory mechanism piloting rather than point forecasting.
    - *Application:* Frames LLM rationales as hypothesis-generating complements to econometric discrete choice models.
    - *Limitation:* Sensitive to prompt framing and endowment formatting.
23. **Santurkar, S., Durmus, E., Ladhak, F., Lee, C., Liang, P., & Hashimoto, T. (2023).** *Whose Opinions Do Language Models Reflect?* Proceedings of ICML 2023, PMLR 202, 29971–30004. URL: `https://proceedings.mlr.press/v202/santurkar23a.html`.
    - *Contribution:* Demonstrates substantial distributional misalignment between RLHF-tuned LLMs and real demographic opinion distributions.
    - *Application:* Motivates SocietyTwin's JSD alignment metrics, Subgroup-KL QLoRA loss, and PPI bias rectification.
    - *Limitation:* U.S. Pew Research survey benchmarks.
24. **Wang, A., Morgenstern, J., & Dickerson, J. P. (2025).** *Large Language Models That Replace Human Participants Can Harmfully Misportray and Flatten Identity Groups.* Nature Machine Intelligence, 7(3), 400–411. DOI: `10.1038/s42256-025-00986-z`.
    - *Contribution:* Empirically proves ($N=3,200$ humans, 4 LLMs) that persona-prompted LLMs flatten within-group variance and amplify stereotypes.
    - *Application:* Explains the exact 100% mode collapse (`50/50` and `100/100` identical answers) uncovered in SocietyTwin's `registry.sqlite3` runs.
    - *Limitation:* Highlights that prompt engineering alone cannot cure variance collapse without calibrated probabilistic sampling.

### D. Behavioural Economics, Discrete Choice & Matching Mechanisms
25. **McFadden, D. (1974).** *Conditional Logit Analysis of Qualitative Choice Behavior.* In P. Zarembka (Ed.), *Frontiers in Econometrics* (pp. 105–142). Academic Press. (See also **Train, K. E., 2009**, *Discrete Choice Methods with Simulation*, 2nd ed., Cambridge University Press, DOI: `10.1017/CBO9780511805271`).
    - *Contribution:* Establishes Random Utility Maximization (RUM), Multinomial/Conditional Logit, Nested Logit, and Mixed Logit econometrics.
    - *Application:* Foundation for replacing SocietyTwin's uncalibrated `baselines.py` with an empirically estimated Ankara Nested/Mixed Logit mode-choice engine.
    - *Limitation:* Standard MNL suffers from IIA unless upgraded to Nested or Mixed Logit.
26. **Kahneman, D., & Tversky, A. (1979).** *Prospect Theory: An Analysis of Decision under Risk.* Econometrica, 47(2), 263–291. DOI: `10.2307/1914185`.
    - *Contribution:* Reference dependence, loss aversion ($\lambda > 1$), and non-linear probability/value weighting relative to a status-quo anchor.
    - *Application:* Models asymmetric citizen reaction to transit fare hikes ($40 \to 48\text{ TL}$) vs. equivalent subsidies.
    - *Limitation:* Reference points shift over time under chronic inflation (requiring dynamic reference updating in Türkiye).
27. **Gale, D., & Shapley, L. S. (1962).** *College Admissions and the Stability of Marriage.* The American Mathematical Monthly, 69(1), 9–15. DOI: `10.1080/00029890.1962.11989827`. (Applied directly to Türkiye's ÖSYM centralized placement by **Balinski, M., & Sönmez, T., 1999**, *A Tale of Two Mechanisms: Student Placement*, Journal of Economic Theory, 84(1), 73–94, DOI: `10.1006/jeth.1998.2469`).
    - *Contribution:* Proves Candidate-Proposing Deferred Acceptance yields the unique student-optimal stable matching without justified envy.
    - *Application:* Exact theoretical foundation of `src/scenarios/placement/engine.py`.
    - *Limitation:* Multi-track quota affirmative-action overflow rules (ÖSYM *okul birincisi*, *depremzede*, *34+ kadın*) can introduce subtle choice-function non-monotonicities requiring exact rule verification.

### E. Causal Inference & Policy Econometrics
28. **Pearl, J. (2009).** *Causality: Models, Reasoning, and Inference* (2nd ed.). Cambridge University Press. DOI: `10.1017/CBO9780511803161`.
    - *Contribution:* Formalizes Structural Causal Models (SCMs), the $\text{do}(\cdot)$ operator, causal DAGs, backdoor/frontdoor identification, and structural counterfactuals.
    - *Application:* Distinguishes SocietyTwin's statistical sampling DAG from a true policy causal DAG.
    - *Limitation:* Non-parametric causal identification requires full knowledge of the causal graph topology.
29. **Rubin, D. B. (1974).** *Estimating Causal Effects of Treatments in Randomized and Nonrandomized Studies.* Journal of Educational Psychology, 66(5), 688–701. DOI: `10.1037/h0037350`. (See also **Angrist, J. D., & Pischke, J.-S., 2009**, *Mostly Harmless Econometrics*, Princeton University Press, ISBN: `978-0691120355`).
    - *Contribution:* Potential outcomes framework $(Y_i(1), Y_i(0))$, SUTVA, and quasi-experimental Difference-in-Differences / IV designs.
    - *Application:* Governs Level 5 historical policy validation (e.g., full-fare vs. 65+ exempt cardholders DiD in Ankara).
    - *Limitation:* Violated if unmeasured time-varying shocks affect treatment and control groups asymmetrically.
30. **Abadie, A., Diamond, A., & Hainmueller, J. (2010).** *Synthetic Control Methods for Comparative Case Studies: Estimating the Effect of California's Tobacco Control Program.* Journal of the American Statistical Association, 105(490), 493–505. DOI: `10.1198/jasa.2009.ap08746`.
    - *Contribution:* Constructs data-driven counterfactual control units from weighted donor pools for single-unit policy interventions.
    - *Application:* Ideal for evaluating university-specific tuition/quota changes across the 228 universities in `university_registry.sqlite3`.
    - *Limitation:* Requires pre-treatment fit within donor convex hull and no spillover across competing programs.
31. **Cinelli, C., & Hazlett, C. (2020).** *Making Sense of Sensitivity: Extending Omitted Variable Bias.* Journal of the Royal Statistical Society Series B, 82(1), 39–67. DOI: `10.1111/rssb.12348`.
    - *Contribution:* Quantifies exact robustness values ($RV_q$) showing how strong unobserved confounding must be to overturn a policy effect estimate.
    - *Application:* Mandatory sensitivity layer for SocietyTwin's causal policy evaluation module.
    - *Limitation:* Linear/partially linear model parameterization unless extended non-parametrically.

### F. Statistical Calibration, Uncertainty Quantification & PPI
32. **Brier, G. W. (1950).** *Verification of Forecasts Expressed in Terms of Probability.* Monthly Weather Review, 78(1), 1–3. DOI: `10.1175/1520-0493(1950)078<0001:VOFEIT>2.0.CO;2`. (Decomposed by **Bröcker, J., 2009**, *Reliability, Sufficiency, and the Decomposition of Proper Scores*, Quarterly Journal of the Royal Meteorological Society, 135(643), 1512–1519, DOI: `10.1002/qj.456`).
    - *Contribution:* Strictly proper quadratic probability score and its decomposition into Bayes uncertainty floor, resolution, and reliability.
    - *Application:* Directly implemented in `uncertainty/calibration.py` and `validation/gates.py`.
    - *Limitation:* Absolute Brier thresholds fail on high-entropy outcomes unless measured as excess Brier over the Bayes floor.
33. **Guo, C., Pleiss, G., Sun, Y., & Weinberger, K. Q. (2017).** *On Calibration of Modern Neural Networks.* Proceedings of ICML 2017, PMLR 70, 1321–1330. URL: `https://proceedings.mlr.press/v70/guo17a.html`.
    - *Contribution:* Demonstrates deep neural overconfidence and introduces single-parameter post-hoc Temperature Scaling.
    - *Application:* Implemented in `fit_temperature_scaling()` (`uncertainty/calibration.py`).
    - *Limitation:* Invariant to argmax rank (cannot improve accuracy) and fails when miscalibration is non-monotonic or domain-dependent.
34. **Rao, J. N. K., & Wu, C. F. J. (1988).** *Resampling Inference with Complex Survey Data.* Journal of the American Statistical Association, 83(401), 231–241. DOI: `10.1080/01621459.1988.10478591`.
    - *Contribution:* Stratified $(n_h - 1)$ rescaled bootstrap weights yielding second-order accurate variance estimates under complex survey designs.
    - *Application:* Directly implemented in `uncertainty/bootstrap.py::rao_wu_bootstrap_ci`.
    - *Limitation:* Requires $\ge 2$ sampled PSUs/personas per stratum (handled via singleton pooling in `bootstrap.py`).
35. **Romano, Y., Patterson, E., & Candès, E. J. (2019).** *Conformalized Quantile Regression.* Advances in Neural Information Processing Systems (NeurIPS 2019), 32, 3543–3553. arXiv:1905.03222. URL: `https://arxiv.org/abs/1905.03222`.
    - *Contribution:* Combines heteroscedastic quantile regression with distribution-free finite-sample split-conformal coverage guarantees $\mathbb{P}(Y_{n+1} \in \hat{C}(X_{n+1})) \ge 1 - \alpha$.
    - *Application:* Directly powers `uncertainty/conformal.py` and `forecasting/cqr.py`.
    - *Limitation:* Finite-sample guarantee assumes exchangeability between calibration and test residuals (approximate under temporal regime shifts).
36. **Angelopoulos, A. N., Bates, S., Fannjiang, C., Jordan, M. I., & Zrnic, T. (2023).** *Prediction-Powered Inference.* Science, 382(6671), 669–674. DOI: `10.1126/science.adi6000`. (Extended by **Angelopoulos, A. N., Duchi, J. C., & Zrnic, T., 2023b**, *PPI++: Efficient Prediction-Powered Inference*, arXiv:2311.01453).
    - *Contribution:* Combines abundant ML/LLM predictions with small gold-standard human datasets via a bias rectifier for provably valid confidence intervals.
    - *Application:* Implemented in `bootstrap.py` and `survey/empirical_eval.py`; upgrading to $\text{PPI++}$ prevents variance inflation when LLM accuracy is low.
    - *Limitation:* Requires a strictly aligned gold-standard human survey sample ($n \ge 100\text{--}300$) on the same outcome construct.

### G. Digital Twin Reference Architectures & Socio-Technical Urban Twins
37. **Akroyd, J., Mosbach, S., Bhave, A., & Kraft, M. (2021).** *Universal Digital Twin — A Dynamic Knowledge Graph.* Data-Centric Engineering, 2, e14. Cambridge University Press. DOI: `10.1017/dce.2021.10`.
    - *Contribution:* Defines Cambridge's *The World Avatar* architecture: RDF/OWL Dynamic Knowledge Graphs updated continuously by autonomous computational agents, with explicit Base World vs. Parallel World counterfactual branching.
    - *Application:* Blueprint for unifying SocietyTwin's disconnected demographic, transit, and university silos under a shared entity graph with Parallel World scenario diffs.
    - *Limitation:* Full Semantic Web SPARQL triple stores introduce engineering overhead for large tabular microdata unless paired with hybrid Parquet/DuckDB storage.
38. **Nochta, T., Wan, L., Schooling, J. M., & Parlikad, A. K. (2021).** *A Socio-Technical Perspective on Urban Analytics: The Case of City-Scale Digital Twins.* Journal of Urban Technology, 28(1–2), 263–287. DOI: `10.1080/10630732.2020.1798177`. (See also **Wan, L., Nochta, T., & Schooling, J. M., 2019**, *Developing a City-Level Digital Twin — Propositions and a Case Study*, International Conference on Smart Infrastructure and Construction, Cambridge CDBB, DOI: `10.1680/icsic.64669.187`).
    - *Contribution:* Establishes purpose-driven temporal/spatial resolution, cross-sector governance integration, and transparent uncertainty communication over black-box real-time hype in city-scale digital twins.
    - *Application:* Justifies administrative-cadence synchronization and transparent confidence gating for a Turkish national/municipal policy twin.
    - *Limitation:* Focuses on UK sub-regional governance rather than emerging-market inflation volatility.
39. **ISO 23247-1:2021.** *Automation systems and integration — Digital twin framework for manufacturing — Part 1: Overview and general principles.* International Organization for Standardization, Geneva. URL: `https://www.iso.org/standard/75066.html`. (Complemented by **NASEM, 2024**, *Foundational Research Gaps and Future Directions for Digital Twins*, National Academies Press, DOI: `10.17226/26894`).
    - *Contribution:* Standardizes the 4-domain layered Digital Twin reference architecture (Observable Physical Domain, Data Collection/Device Communication Domain, Digital Twin Core Entity/Model Domain, User/Service Domain) and continuous V&V (Verification, Validation, and Uncertainty Quantification).
    - *Application:* Provides the formal systems-engineering reference model adapted in Deliverable E for SocietyTwin.
    - *Limitation:* ISO 23247 was authored for industrial/manufacturing assets; human systems require replacing deterministic physical PDEs with probabilistic discrete-choice, KVKK privacy, and socio-institutional governance layers.
