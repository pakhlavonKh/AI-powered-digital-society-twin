# Deliverable F: Scientific Validation Framework & Redesigned Ankara Policy Experiment Plan

**Purpose:** Define a rigorous, falsifiable **Five-Level Scientific Validation Methodology** (Section 10) where every acceptance criterion is mathematically anchored to statistical sampling theory, baseline skill scores, Bayes error floors, or empirical human test–retest ceilings—never invented arbitrary percentages—followed by a scientifically defensible **Multi-Arm Ankara Public Transportation Policy Protocol** (Section 6).

---

## 1. Epistemic Rule on Acceptance Criteria

In computational social science, fixed arbitrary thresholds (e.g., *"the model is valid if accuracy $> 80\%$"*) are scientifically invalid: on deterministic statutory rules, $80\%$ is unacceptably low (a 5-line rule achieves $100\%$), whereas on noisy 4-option subjective human attitudes whose irreducible Bayes accuracy ceiling is $55\%$ and 2-week human self-consistency is $78\%$, $80\%$ is mathematically impossible without data leakage. Therefore, every acceptance criterion below is defined **relativistically** against:
1. **Finite-sample Monte Carlo / multinomial sampling bounds** (Level 1);
2. **Hard logical/statutory zero-contradiction invariants** (Level 2);
3. **Empirical human test–retest reliability $R_{\text{human}}$ and zero-cost econometric baselines** (Levels 3 & 4);
4. **Historical quasi-experimental confidence intervals and falsification placebos** (Level 5).

---

## 2. Five-Level Scientific Validation Framework (Section 10)

### Level 1: Population Validity (Micro-Demographic & Joint Socioeconomic Fidelity)

- **Scientific Hypothesis:**
  - $H_0$: The synthetic Turkish population $\hat{P}_{\text{synth}}$ exhibits statistically significant divergence from held-out official TÜİK/Eurostat marginal and multi-way joint distributions beyond finite-sample synthesis noise, or fails to preserve empirical microdata rank correlations.
  - $H_1$: $\hat{P}_{\text{synth}}$ reproduces 81-province calibrated margins within numerical tolerance, matches held-out multi-way cross-tabulations significantly better than an unseeded/independent IPF baseline, and preserves empirical pairwise associations within survey sampling error.
- **Datasets:**
  1. *Calibration Inputs (Strictly $\le 2023$ seeds + $2025$ 1D/2D province margins):* TÜİK ADNKS 2025 `province × age_group × sex`, `marital_status × sex`, `education × sex`, `urbanicity × sex`; Eurostat 2023 `demo_pjanmarsta`, `lfsa_pgaed`, `lfsa_pganws`.
  2. *Held-Out Validation Targets (Never used in seed construction):* Eurostat/TÜİK **2025** national `age × sex × marital_status` (`demo_pjanmarsta`), **2025** `age_group × sex × ISCED_education` (`lfsa_pgaed`), **2025** NUTS-2 regional `age_group × sex × labour_status`, TÜİK NIP household `type × size` distributions, and pairwise Polychoric / Cramér's $V$ correlation matrices from `WVS Wave 7` ($N=2,415$) and `EBRD LiTS IV` ($N=1,109$).
- **Experimental Procedure:**
  1. Generate $M = 5$ independent $N = 100,000$ national builds across seeds $\{42, 43, 44, 45, 46\}$ under both (a) *Flat-Seed Independent Baseline* and (b) *Age+HLFS+Copula+IPU Seeded Generator*.
  2. Compute weighted marginal errors on all 81 provinces, held-out 2025 joint discrepancies, subgroup coverage across all $81 \times 2 \times 19 = 3,078$ `province × sex × age_group` cells, and correlation-matrix Frobenius error $\|\mathbf{V}_{\text{synth}} - \mathbf{V}_{\text{micro}}\|_F$.
- **Metrics:**
  - Marginal absolute relative error $\max_c |\hat{T}_c / T_c - 1|$;
  - Total Variation Distance $\text{TVD}(p, \hat{p}) = \frac{1}{2}\sum_k |p_k - \hat{p}_k|$;
  - Base-2 Jensen–Shannon Divergence $\text{JSD}(p \,\|\, \hat{p}) \in [0, 1]$;
  - Standardized Root Mean Square Error $\text{SRMSE} = \frac{\sqrt{K \sum_{k=1}^K (\hat{p}_k - p_k)^2}}{\sum_{k=1}^K p_k}$;
  - Cramér's $V$ / Spearman $\rho$ pairwise correlation difference $|\Delta V_{ab}|$ across `(age, education, marital, labour, income_quintile, household_size)`.
- **Evidence-Grounded Acceptance Criteria:**
  1. **Hard Structural Rules:** Exactly `0` impossible records (e.g., married age $< 16$, doctorate age $< 24$, negative/NaN weights, orphan `household_id`).
  2. **Calibrated Province Margins:** Raked weighted residual $\le 10^{-6}$ on all converged margins; unweighted record shares pass familywise $\alpha = 0.01$ Bonferroni binomial z-test on cells with $n \ge 30$.
  3. **Held-Out 2025 Joint Tables:** Held-out `age × sex × marital` and `age × sex × education` TVD must achieve **$\ge 60\%$ relative error reduction** over the flat-seed independent baseline (verified current benchmark: marital TVD `0.0109` vs `0.3125` [$-96.5\%$]; education TVD `0.0586` vs `0.2051` [$-71.4\%$]) and stay below the **inter-annual 2-year natural demographic drift** $\text{TVD}(P_{2023}, P_{2025}) + 0.02$.
  4. **Joint Correlation Preservation:** Pairwise Cramér's $V$ differences $|\hat{V}_{ab} - V_{ab}^{\text{LiTS/SILC}}|$ lie within the $95\%$ bootstrap CI of the reference survey microdata ($\pm 0.06$ at $N_{\text{LiTS}} = 1,109$).
- **Limitations:** National Eurostat seeds test national joint fidelity; province-specific higher-order interaction deviations (e.g., unique marriage-by-education curvature in a single small province) remain unobservable without TÜİK restricted microdata (`E-VAM`).

---

### Level 2: Persona Validity (Plausibility, Provenance & Non-Contradiction)

- **Scientific Hypothesis:**
  - $H_0$: Constructed Turkish personas exhibit internal attribute/household contradictions, leak fabricated precision from `ASSUMED` fields, or are distinguishable as incoherent caricatures by blinded Turkish domain raters.
  - $H_1$: Personas satisfy 100% deterministic consistency & provenance rules and achieve human plausibility ratings statistically non-inferior to real anonymized Turkish survey profiles (`WVS`/`LiTS` cards rendered in the identical template).
- **Dataset:** Stratified sample of $n = 150$ synthetic personas across Türkiye's 12 NUTS-1 regions mixed blindly with $n = 50$ real KVKK-safe `EBRD LiTS IV Türkiye` respondent profiles formatted in the exact same `tr-persona-card` schema (plus $n = 30$ deliberately corrupted "foil" profiles containing subtle Turkish institutional contradictions, e.g., 20-year-old PhD or 68-year-old denied Law 4736 transit exemption, to test rater attentiveness).
- **Experimental Procedure:**
  1. Run automated programmatic schema, provenance, and Turkish institutional consistency assertions across all $100,000$ records.
  2. Conduct a **Blinded Turkish Plausibility Audit** with $K \ge 3$ native Turkish social-science/engineering raters scoring all 230 shuffled cards on a 5-point plausibility rubric and flagging implausible attribute pairs.
- **Metrics:**
  - Programmatic Contradiction Rate $C_{\text{prog}}$ & Unlabelled-Assumption Leak Rate $L_{\text{prov}}$;
  - Inter-rater reliability ( Krippendorff's $\alpha$ / Gwet's AC1 );
  - Synthetic-vs-Real Plausibility Gap $\Delta \bar{S} = \bar{S}_{\text{synth}} - \bar{S}_{\text{real\_LiTS}}$ and AUROC of raters distinguishing synthetic cards from real LiTS cards (ideal $\text{AUROC} \approx 0.50$).
- **Evidence-Grounded Acceptance Criteria:**
  1. $C_{\text{prog}} = 0.0\%$ and $L_{\text{prov}} = 0.0\%$ across $100\%$ of personas; foil detection sensitivity by human raters $\ge 85\%$ (confirming audit validity).
  2. Non-inferiority against real Turkish survey cards: lower 95% CI bound of $\Delta \bar{S} \ge -0.35$ points (on 1–5 scale) and rater discrimination $\text{AUROC} \in [0.42, 0.62]$.
- **Limitations:** Plausibility confirms a persona *could* exist in Türkiye, **not** that an LLM conditioned on that persona will choose like that citizen.

---

### Level 3: Behavioural Validity (Individual & Subgroup Replication vs. Real Turkish Humans)

- **Scientific Hypothesis:**
  - $H_0$: Hybrid/LLM agent choices do not improve upon a demographic baseline (majority class or statistical prior $M_2$) on real held-out Turkish human respondents, or exhibit severe demographic stereotyping/variance collapse.
  - $H_1$: The behavioural model achieves positive skill over statistical demographic baselines, approaches the empirical 2-week human test–retest consistency ceiling, and preserves within-subgroup behavioural entropy.
- **Datasets:**
  1. *Existing Secondary Microdata:* `EBRD LiTS IV Türkiye 2022–2023` ($N = 1,109$) and `WVS Wave 7 Türkiye 2018` ($N = 2,415$) held-out respondents.
  2. *Primary Turkish Policy Choice Panel (`Dataset B`, Required New Collection):* Ethics-cleared 2-wave Ankara resident & university student survey ($N \ge 250$ Wave 1; $n \ge 60$ Wave 2 14-day test–retest) measuring revealed baseline mode/boardings and stated discrete choices across randomized transit fare (`+10%, +20%, +30%`) and tuition/aid conjoint vignettes.
- **Experimental Procedure:**
  1. Split human participants 50/50 by participant ID into **Calibration/Training Fold** and **Locked Held-Out Test Fold** (zero participant overlap).
  2. Evaluate 5 engines on the exact same held-out humans: (i) *Marginal Prior $M_0$*, (ii) *Demographic Ridge/Logit $M_2$*, (iii) *Zero-Shot Frontier LLM*, (iv) *Human-Trained QLoRA* (**no synthetic rule items mixed into the metric!**), and (v) *Hybrid Neuro-Symbolic Model (RUM + gated LLM)*.
  3. Compute Stanford-style normalized replication accuracy relative to Wave 2 human self-consistency $R_{\text{human}}$.
- **Metrics:**
  - **Normalized Test–Retest Replication Ratio:** $\mathcal{R}_{\text{norm}} = \frac{\text{Acc}(\text{Agent}, \text{Human}_{W1})}{\text{Acc}(\text{Human}_{W2}, \text{Human}_{W1})}$ and Cohen's $\kappa_{\text{norm}}$;
  - **Excess Brier Score:** $\text{BS}_{\text{excess}} = \text{BS}(\hat{p}, y) - \text{BS}_{\text{Bayes}}$ and **Brier Skill Score** $\text{BSS} = 1 - \frac{\text{BS}_{\text{model}}}{\text{BS}_{M_2}}$;
  - **Within-Subgroup Entropy Ratio:** $\rho_H = \frac{\frac{1}{G}\sum_g H(\hat{P}_{\text{model}}(\cdot \mid g))}{\frac{1}{G}\sum_g H(P_{\text{human}}(\cdot \mid g))}$ (detects mode collapse where $\rho_H \to 0$!);
  - **Subgroup Parity Gap:** $\max_g \text{TVD}_g - \min_g \text{TVD}_g$ across income, age (18–24 student, 25–64 adult, 65+ Law 4736), and sex.
- **Evidence-Grounded Acceptance Criteria:**
  1. **Beats Zero-Cost Statistical Baseline (`estimator.py::gated_estimates` rule):** Upper 95% cluster-bootstrap bound of $\Delta \text{TVD}(\text{Model} - M_2) < 0$ and $\text{BSS} > 0$. (If an LLM fails this gate, $\gamma$ is automatically set to $0$ and the econometric baseline is served!)
  2. **Human Ceiling Proximity:** Normalized replication $\mathcal{R}_{\text{norm}} \ge 0.80$ on grounded Wave 1 profiles (anchored to Park et al., 2024 benchmark: $0.74$ demographic-only baseline, $0.85$ interview-grounded benchmark).
  3. **Anti-Collapse Variance Guard:** Entropy ratio $\rho_H \in [0.75, 1.25]$ (immediately rejecting any adapter like `qwen3_4b_empirical_v1` where $\rho_H = 0.0$!) and statutory 65+ Law 4736 negative-control invariance $\ge 0.95$.
- **Limitations:** Stated-preference survey choices remain subject to hypothetical bias relative to real Ankarakart tap deductions, motivating Level 4 & Level 5 validation.

---

### Level 4: Aggregate Predictive Validity (Population-Level Out-of-Time Forecasting)

- **Scientific Hypothesis:**
  - $H_0$: Aggregate population/program forecasts produced by SocietyTwin do not outperform naive persistence (`last_observation_carried_forward`) or have miscalibrated prediction intervals ($\text{PICP} < 1 - \alpha$).
  - $H_1$: Post-stratified / $\text{PPI++}$ aggregate forecasts achieve well-calibrated empirical interval coverage and competitive or superior MAE/RMSE relative to persistence and linear baselines on out-of-time Turkish releases.
- **Datasets:**
  1. TÜİK provincial demographic & youth satisfaction annual panels (`2018–2024` train/cal $\rightarrow$ `2025` held-out test; prospective locked `2026` forecast in `preregistration.sqlite3`).
  2. ÖSYM program admissions & cutoff ranks (`2019–2024` train/cal $\rightarrow$ `2025` and nationwide `2026` Tablo-3/4 held-out tests across $1,661\text{--}21,493$ programs).
  3. EGO Annual Activity Reports (aggregate annual/monthly Ankarakart boardings by card category `2019–2025`).
- **Experimental Procedure:**
  - Strictly ex-ante walk-forward backtesting (`as_of_year = t - 1` enforced programmatically with label-permutation invariance tests) comparing point accuracy (MAE, RMSE, Spearman $r$) and $90\%$ Conformal / CQR / Hurdle-Conformal interval coverage (PICP) and width (MPIW) against naive persistence.
- **Metrics:** MAE, RMSE, Wasserstein-1 distance, Spearman rank correlation $r_s$, Adaptive ECE, Prediction Interval Coverage Probability ($\text{PICP}_{0.90}$), Mean Prediction Interval Width (MPIW), Continuous Ranked Probability Score (CRPS).
- **Evidence-Grounded Acceptance Criteria:**
  1. **Finite-Sample Conformal Coverage:** $\text{PICP}_{0.90} \in [0.87, 0.95]$ on strictly disjoint calibration/test years (consistent with $\pm 1.96\sqrt{0.9\times 0.1 / n_{\text{test}}}$ binomial tolerance; already achieved on Ankara 2025 placement: `fill PICP = 0.896`, `rank PICP = 0.905`).
  2. **Baseline Skill on Shocked Subsets:** While naive persistence has tiny MAE (`0.0284`) on *unchanged* programs, on **programs experiencing $\ge 15\%$ quota or real-tuition changes**, the calibrated structural model must achieve strictly lower MAE and CRPS than naive persistence ($p < 0.05$ Diebold–Mariano / paired Wilcoxon test).
  3. **Tamper-Evident Prospective Verification:** Pre-registered SHA-256 forecasts in `preregistration.sqlite3` scored unaltered upon official TÜİK Feb 2027 ADNKS release.
- **Limitations:** Macro shocks occurring *after* `as_of_year` (earthquakes, abrupt macro-monetary shifts, sudden YÖK regulation changes) violate residual exchangeability and widen realized errors.

---

### Level 5: Policy Counterfactual & Causal Validity

- **Scientific Hypothesis:**
  - $H_0$: Simulated policy treatment effects $\hat{\tau}_{\text{sim}} = \overline{Y}_{\text{sim}}(p_1) - \overline{Y}_{\text{sim}}(p_0)$ are systematically biased in sign or magnitude relative to quasi-experimental causal estimates from historical Turkish policy interventions.
  - $H_1$: Simulated policy elasticities and subgroup CATE rankings align in direction and lie within the $95\%$ quasi-experimental confidence + confounding-sensitivity bounds of historical Turkish interventions.
- **Datasets:**
  1. *Historical Transit Fare Revisions:* Historical Ankara UKOME tariff adjustments (e.g., 2022, July 2023, Feb/Aug 2024 EGO fare hikes) paired with monthly EGO boarding counts by card category (*Tam Bilet* vs. untreated *65+ Serbest* control cards), TÜİK monthly CPI, and EPDK/pump fuel prices.
  2. *Historical Higher-Education Shocks:* 2021–2026 YÖK *baraj* abolition (2022) and program-specific quota/real-tuition jumps in `university_registry.sqlite3`.
- **Experimental Procedure:**
  1. Estimate empirical causal effects of historical interventions using:
     - **Within-Ankara Difference-in-Differences & Interrupted Time Series:** Treated full-fare boardings vs. untreated 65+ free-card boardings around UKOME effective dates (controlling for seasonal school/holiday dummies and real fuel prices).
     - **Synthetic Control:** Foundation university programs raising real CPI-adjusted tuition by $>25\%$ compared against convex donor pools of peer programs with stable real tuition.
  2. Re-run the SocietyTwin Parallel-World simulator set to `as_of_year` immediately prior to the historical shock, applying the exact historical real-TRY percentage shock, and compare $\hat{\tau}_{\text{sim}}$ against $\hat{\tau}_{\text{quasi-exp}}$.
  3. Compute **Cinelli & Hazlett (2020) sensitivity bounds** ($RV_{q=1}$) and placebo-in-time falsification tests (6 months prior to the real decree).
- **Metrics:**
  - Implied Arc Price Elasticity $\hat{\epsilon}_{\text{arc}} = \frac{\Delta Q / \bar{Q}}{\Delta P_{\text{real}} / \bar{P}_{\text{real}}}$;
  - Causal Attenuation / Magnification Bias Ratio $B_\tau = \hat{\tau}_{\text{sim}} / \hat{\tau}_{\text{DiD/SCM}}$;
  - Pre-trend falsification $p$-value and Placebo permutation rank;
  - Subgroup CATE rank concordance (Kendall's $\tau$ across income/track strata).
- **Evidence-Grounded Acceptance Criteria:**
  1. **Quasi-Experimental Identification Gate:** Historical DiD/SCM benchmark passes pre-trend parallel-trends test ($p > 0.10$ on pre-intervention leads) before being used as ground truth; if parallel trends fail, report partial-identification sensitivity bounds instead of point causal claims.
  2. **Elasticity Calibration Alignment:** Simulated short-run Ankara full-fare ridership elasticity $\hat{\epsilon}_{\text{sim}}$ falls within the empirical $95\%$ CI of historical EGO ITS/DiD estimates (and urban transit econometric literature bounds $[-0.15, -0.45]$—eliminating the current $5\times\text{--}10\times$ LLM over-reaction!).
  3. **Zero Effect on Untreated Statutory Control:** Simulated ridership change on 65+ Law 4736 exempt citizens under an adult-only tariff hike is within $\pm 1.0\text{ pp}$ of zero (up to minor congestion/crowding spillovers).
- **Limitations:** Historical UKOME nominal hikes during $50\%\text{--}75\%$ annual inflation represent much smaller *real* CPI-deflated price shocks than naive nominal percentages suggest—all historical and simulated shocks **must** be evaluated in CPI-deflated real TRY!

---

## 3. Scientifically Strengthened Ankara Transportation Policy Scenario Methodology (Section 6)

To replace the invalid 6-persona Sprint 0 heuristic report (`ankara_fare_hike_results.md`) and single-shot opinion prompt, the Ankara fare experiment (`40 TL` baseline in real 2026 TRY, or `21 TL` in Aug 2024 TRY—explicitly CPI-indexed) must be executed as a **Paired Multi-Arm Factorial Parallel-World Experiment**:

### 3.1 Experimental Design Matrix

1. **Four Dose-Response Tariff Arms (Common Random Numbers Across All Arms):**
   - **Arm 0 (Baseline $\mathcal{W}_0$):** `0%` change ($p_0 = 40.00\text{ TL}$ full adult, $20.00\text{ TL}$ student single, $0\text{ TL}$ 65+ Law 4736, student *abonman* cap unchanged). Establishes each agent's baseline mode share and weekly boardings $M_{i,0}$!
   - **Arm 1 (Mild Real Adjustment $\mathcal{W}_{10}$):** `+10%` ($44.00\text{ TL}$ full adult; sub-inflation or modest real hike).
   - **Arm 2 (Reference Intervention $\mathcal{W}_{20}$):** `+20%` ($48.00\text{ TL}$ full adult).
   - **Arm 3 (Severe Real Shock $\mathcal{W}_{30}$):** `+30%` ($52.00\text{ TL}$ full adult).
2. **Three Alternative-Transport Context Sub-Scenarios ($\times$ Dose Arms):**
   - **Alt-A (Status Quo EGO + Dolmuş):** Current car ownership (~34% of Ankara households), *dolmuş* fares adjusting by $0\%$ vs. $+15\%$ pass-through, central parking fees active.
   - **Alt-B (Protected Student Abonman + Feeder Micro-Mobility):** Adult fare rises $+20\%$, while student monthly *abonman* is held fixed and last-mile walking/feeder access time drops by $15\%$.
   - **Alt-C (High Fuel/Parking Cost Co-Shock):** $+20\%$ transit fare concurrent with $+20\%$ motor fuel cost (realistic Turkish macro co-movement test showing cross-price substitution attenuation!).
3. **Mandatory Disaggregated Subgroup Strata ($N_{\text{cohort}} = 600$ Ankara adults, stratified $n \ge 30$ per key cell):**
   - **Income Quintiles ($Q_1 \dots Q_5$):** Captures diminishing marginal utility of income and household food/rent crowd-out in $Q_1, Q_2$.
   - **Student Sub-Cohort (Ages 18–25 in Higher/Upper-Secondary Education):** Split explicitly into **Abonman Subscribers** (marginal cost per ride $= 0\text{ TL}$ up to 225 rides!) vs. **Single-Ticket Users**, and **Walkable Central Districts ($\le 3\text{ km}$, e.g., Çankaya/Kolej/Beşevler)** vs. **Long-Haul Corridor Commuters ($> 8\text{ km}$, e.g., Sincan/Etimesgut/Mamak/Keçiören)**.
   - **Statutory Negative-Control Cohort (Ages 65+ under Law No. 4736):** Must exhibit $\Delta P_{\text{PT}} \approx 0$ (verifying the statutory bug in `ankara_04` Ahmet Öztürk is permanently eliminated).
4. **Repeated Runs, Sensitivity Analysis & Confidence Intervals:**
   - Execute $R = 5$ stochastic replications $\times M = 3$ neutral prompt paraphrases (for the hybrid LLM component) $\times B = 500$ stratified Rao–Wu bootstrap draws + parameter sensitivity grid over price-elasticity scale $\beta_{\text{cost}} \in [0.7\hat{\beta}, 1.3\hat{\beta}]$ and Prospect Theory loss-aversion $\lambda_{\text{loss}} \in \{1.0, 1.75, 2.25\}$.
   - Report 4-way variance decomposition (`sampling`, `parameter`, `model_stochasticity`, `prompt_paraphrase`) and $\text{PPI++}$ human-rectified intervals once `Dataset B` is collected.

### 3.2 Required Output Schema Taxonomy (Numerical vs. Categorical vs. Explanatory)

| Output Dimension | Required Data Type | Exact Mathematical Quantity Reported | Why This Type Is Required |
|---|---|---|---|
| **1. Mode Share Vector & Policy Shift ($\Delta P_j$)** | **Numerical** (`float` in $[0,1]$ + $95\%$ CI) | Baseline share $P_j(\mathcal{W}_0)$, post-policy share $P_j(\mathcal{W}_k)$, and paired CRN difference $\Delta P_j = P_j(\mathcal{W}_k) - P_j(\mathcal{W}_0)$ across `{EGO_Transit, Dolmus_Alt, Private_Car, Walk, Trip_Foregone}` | Enables direct comparison with EGO modal-split data and prevents ambiguous prose percentages. |
| **2. Implied Ridership Volume & Arc Elasticity ($\hat{\epsilon}$)** | **Numerical** (`float` + $90\%$ prediction interval) | Percentage change in total weekly boardings $\frac{\sum_i w_i (B_i(p_k) - B_i(p_0))}{\sum_i w_i B_i(p_0)}$, implied arc elasticity $\hat{\epsilon}$, and EGO gross farebox revenue delta $\Delta \text{Rev} = p_k B(p_k) - p_0 B(p_0)$ | Core fiscal and transport-planning metrics required by UKOME/EGO; directly backtestable against historical boarding series. |
| **3. Household Welfare & Expenditure Crowd-Out** | **Numerical** (`real 2026 TRY/month` by quintile $Q_1 \dots Q_5$) | Monthly transit spend change $\Delta E_{q,\text{trans}}$, Compensating Variation welfare loss $\Delta \text{CV}_q$, and discretionary budget share $\Delta E_{q,\text{trans}} / Y_q$ | Quantifies distributional equity burden on captive low-income commuters who *cannot* switch modes (whose hardship is invisible in mode-share-only metrics!). |
| **4. Spatial / Stratum KL Expectance & Entropy Indices** | **Numerical** (`bits` $\ge 0$) | Sabancı-style $D_{\text{KL}}(P_k(\cdot \mid g) \,\|\, P_0(\cdot \mid g))$ and choice entropy $H_k(g)$ per Ankara subgroup/corridor | Pinpoints high-disruption tipping-point groups and flags pathological zero-entropy mode collapse. |
| **5. Primary Individual Transition Regime** | **Categorical** (`closed enum`) | Individual transition state $T_i \in \{\text{EXEMPT\_65PLUS}, \text{CAPTIVE\_MAINTAIN}, \text{ABONMAN\_INSULATED}, \text{CURTAIL\_DISCRETIONARY}, \text{SHIFT\_ACTIVE\_WALK}, \text{SHIFT\_DOLMUS}, \text{SHIFT\_PRIVATE\_CAR}, \text{ABSTAIN\_MISSING\_DATA}\}$ | Clean, mutually exclusive classification distinguishing *why* usage stayed constant (exempt vs. captive high-burden vs. wealthy indifferent). |
| **6. Public Support / Opposition & Epistemic Tier** | **Categorical** (`ordinal Likert_5` + `EpistemicTier` enum) | `strongly_support` .. `strongly_oppose` + mandatory run badge (`EXPLORATORY_UNCALIBRATED`, `HISTORICAL_QUASI_CALIBRATED`, or `HUMAN_PPI_VALIDATED`) | Separates normative political acceptability from actual travel demand while preventing epistemic overclaiming. |
| **7. Grounded Behavioural Rationale & Policy Caveat Synthesis** | **Explanatory** (`structured text` audited by NLI/schema validator) | Auditable natural-language explanation per archetype citing only visible persona endowments (distance, car access, statutory status, budget share) + executive summary of qualitative friction mechanisms and confounding caveats | Explains *mechanisms* (e.g., why Batıkent students curtail weekend trips while Çankaya students walk) for policymakers without letting free text invent numerical aggregates. |
