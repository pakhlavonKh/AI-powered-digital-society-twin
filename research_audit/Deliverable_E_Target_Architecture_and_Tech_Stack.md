# Deliverable E: Proposed Ideal Hybrid Neuro-Symbolic Architecture & Technology Stack

**Design Philosophy:** Do **not** discard SocietyTwin's working FastAPI, Next.js, PyArrow/Parquet, SQLite, SHA-256 RNG, CQR, or Gale–Shapley engines, and do **not** introduce heavyweight enterprise bloat (no Kubernetes, Neo4j clusters, or full OWL triple stores). Instead, evolve the current platform into a **Scientifically Defensible Hybrid Neuro-Symbolic Digital Society Twin** where:
- **Symbolic / Econometric Engines** enforce statutory Turkish law (Law No. 4736, ÖSYM rules, KVKK Art. 6), household budget identities, multivariate demographic copulas, calibrated Random Utility elasticities, market clearing, congestion feedback, and quasi-experimental causal identification; and
- **Neural / LLM Engines** provide bounded-rational qualitative context appraisal, natural-language policy compilation, institutional edge-case reasoning, rationale generation, and $\text{PPI++}$ bias-rectified survey priors over stratified archetypes.

---

## 1. End-to-End Hybrid Neuro-Symbolic Architecture Diagrams

### 1.1 System Module & Data-Flow Architecture

```mermaid
flowchart TD
    subgraph L1["Layer 1: Empirical Data & Semantic Base World"]
        M1["M1. Real-World Data Ingestion & Sync<br/>(TÜİK ADNKS/HLFS/HBA, Eurostat, TCMB EVDS CPI, ÖSYM, EGO/UKOME)"]
        M12["M12. Shared Entity & Relational Knowledge Graph<br/>(DuckDB/SQLite Ontology: Province ↔ Household ↔ Person ↔ Program ↔ TransitZone)"]
        M2["M2. Joint Synthetic Population & IPU Household Engine<br/>(Age-Seeded IPF + HLFS Labour + Copula Income + IPU Linked Households)"]
        M3["M3. Multi-View Persona & Endowment Serializer<br/>(Provenance-Tagged Views, Statutory Flags, Narrative Archetypes)"]
    end

    subgraph L2["Layer 2: Policy Intervention & Parallel World Engine"]
        M9["M9. Policy Intervention & Parallel-World Forker<br/>(Base World W0 vs Counterfactual W1..Wk with Common Random Numbers)"]
        M8["M8. Environmental & Market-Clearing Simulation<br/>(Gale-Shapley Quotas, BPR Road/Transit Congestion, Sabancı KL Expectance Maps)"]
        M7["M7. Sparse Social Network & Contagion Layer<br/>(Household Cliques + Homophilous SBM + Friedkin-Johnsen / Linear Threshold)"]
    end

    subgraph L3["Layer 3: Hybrid Neuro-Symbolic Behavioural Core"]
        M4["M4. Mathematical Behavioural Models<br/>(Nested/Mixed Logit, Prospect Theory Loss Aversion, LES Budget Identity)"]
        M5["M5. Calibrated LLM & Archetype Agent Engine<br/>(Prefix-Trie QLoRA / Async Frontier Router over Stratified Archetypes)"]
        M6["M6. Dynamic Behavioural State Manager<br/>(Short-Run Habit Inertia vs Medium-Run Pass/Mode/Retention Transitions)"]
    end

    subgraph L4["Layer 4: Causal, Uncertainty, Validation & Workbench"]
        M10["M10. Causal Analysis & Econometric Backtester<br/>(SCM Causal DAGs, DiD, ITS, Synthetic Control, Cinelli-Hazlett Bounds)"]
        M11["M11. Uncertainty, Calibration & PPI++ Engine<br/>(Isotonic/Dirichlet Scaling, 3-Way Rao-Wu, Hurdle Conformal, Weighted PPI++)"]
        M13["M13. Five-Level Validation & Pre-Registration Suite<br/>(Pop/Persona/Human Test-Retest/Backtest/Policy Gates + SHA-256 Ledger)"]
        M14["M14. Digital Society Twin Dashboard<br/>(Next.js 16 Parallel-World Explorer, KL Shock Maps, Causal & Uncertainty Cards)"]
    end

    M1 --> M12
    M12 --> M2
    M2 --> M12
    M12 --> M3
    M12 --> M9
    M3 --> M4
    M3 --> M5
    M9 --> M4
    M9 --> M5
    M9 --> M8
    M4 <--> M6
    M5 --> M4
    M6 <--> M7
    M6 <--> M8
    M7 --> M8
    M8 --> M10
    M8 --> M11
    M1 --> M10
    M10 --> M13
    M11 --> M13
    M13 --> M14
    M10 --> M14
    M11 --> M14
```

### 1.2 Paired Parallel-World Execution Sequence (Base World $\mathcal{W}_0$ vs. Policy World $\mathcal{W}_1$)

```mermaid
sequenceDiagram
    participant U as Researcher / Policymaker
    participant M9 as M9. Policy Forker (CRN)
    participant M12 as M12. Base World Snapshot
    participant M4 as M4. Nested Logit + Budget
    participant M5 as M5. LLM Archetype / QLoRA
    participant M8 as M8. Equilibrium & KL Map
    participant M11 as M11. PPI++ & Rao-Wu UQ
    participant M10 as M10. Causal & Sensitivity

    U->>M9: Define Policy Shock (e.g. Ankara EGO +10%, +20%, +30%)
    M9->>M12: Lock immutable Base World W0 + SHA-256 CRN Seed Stream
    M9->>M4: Evaluate Baseline Utilities U(W0, eps) -> Mode & Spend Y(0)
    M9->>M5: Query Stratified Archetypes ( qualitative friction & rationale delta )
    M5-->>M4: Calibrated prior / bounded utility adjustment delta_V
    loop Equilibrium Ticks t = 1..K (until mode share delta < 1e-4)
        M4->>M8: Individual mode & program choices Y^(t)(1)
        M8-->>M4: Updated BPR congestion time, seat cutoffs & Sabancı KL Expectance Map
    end
    M8->>M11: Paired micro-transitions Delta_i = Y_i(1) - Y_i(0)
    M11->>M10: Debias via Human Anchor Survey (PPI++) + 3-Way Bootstrap + Conformal Intervals
    M10-->>U: Counterfactual Delta, Subgroup CATE, KL Shock Map, Historical DiD/ITS Comparison
```

---

## 2. Detailed Specification of the Fourteen Target Modules (Section 8)

### Module 1: Real-World Data Layer (`src/societytwin/ingestion/` & `empirical/`)
- **Purpose:** Automated, versioned, KVKK-compliant ingestion and temporal harmonization of official Turkish demographic, labour, price, transportation, higher-education, and attitudinal survey datasets.
- **Inputs:** TÜİK Veri Portalı / NIP province tables (ADNKS, HLFS, HBA, GYKA, Youth, HE Employment), Eurostat REST JSON-stat (`demo_pjanmarsta`, `lfsa_pgaed`, `lfsa_pganws`), TCMB EVDS / TÜİK monthly CPI (`TÜFE`) & fuel price indices, ÖSYM Tablo-3/4 catalogs, EGO/UKOME published tariff & monthly boarding series, KVKK-scrubbed human microdata (`WVS`, `EBRD LiTS`, primary Ankara survey).
- **Outputs:** Checksum-pinned, CPI-deflated (constant-year real TRY) Parquet/SQLite tables in `ControlStore` with explicit `as_of_year` release timestamps and missingness states.
- **Algorithms:** Automated REST/file connectors, deterministic CPI real-price deflator $P_{\text{real}, 2026} = P_{\text{nominal}, t} \cdot \frac{\text{CPI}_{2026}}{\text{CPI}_t}$, 48-column KVKK Art. 6 denylist & MERNİS TCKN checksum scrubber.
- **Scientific Justification:** Eliminates nominal-currency distortion under Turkish inflation (fixing EUROSTUDENT VII 2018–2021 nominal TRY) and establishes Digital Twin temporal synchronization.
- **Dependencies:** `pyarrow`, `openpyxl`, `httpx` (already installed).
- **Complexity & Compute:** Low–Medium complexity; `< 15 s` CPU batch sync, `< 200 MB` disk.
- **Validation Method:** 100% SHA-256 manifest verification, long-vs-wide zero-mismatch reconciliation, KVKK zero-PII unit assertions.

### Module 2: Synthetic Population & Linked Household Engine (`src/societytwin/national/` & `households/`)
- **Purpose:** Synthesize Türkiye's 81-province resident population **jointly linked into multi-person private households** with preserved correlations across `(age, sex, marital_status, education_level, labour_status, income_quintile, car_ownership, district_tier)`.
- **Inputs:** `ControlStore` margins + Eurostat/TÜİK 2023 age-by-sex seeds (`demo_pjanmarsta`, `lfsa_pgaed`, **plus `lfsa_pganws` employment by age $\times$ sex $\times$ education**) + empirical microdata correlation seed (`WVS`/`LiTS` or TÜİK SILC).
- **Outputs:** Linked `persons.parquet` ($N = 10^5\text{--}10^6$) and `households.parquet` sharing foreign key `household_id` and calibrated household/person weights.
- **Algorithms:** (1) Single-year 2D/3D IPF with structural completion/retirement zeros; (2) Mixed Gaussian/Vine Copula (`scipy.stats` Cholesky rank correlation) for `(education, labour_status, household_income, car_ownership)`; (3) **Two-Layer Iterative Proportional Updating (IPU)** (Ye et al., 2009; Yameogo et al., 2021) + Truncate-Replicate-Sample (TRS) integerization pairing spouses/parents/children under demographic compatibility rules.
- **Scientific Justification:** Fixes the critical `labour_status = None` defect and conditional-independence fallacy while enabling household-level budget and vehicle sharing.
- **Dependencies:** Module 1; `numpy`, `scipy`, `pyarrow`.
- **Complexity & Compute:** High algorithmic care; $N = 100,000$ generates in `~10–18 s` on 1 laptop CPU core (`< 600 MB` RAM).
- **Validation Method:** Level 1 held-out multi-way TVD/JSD ($\le 0.03$), Cramér's $V$ correlation matrix preservation error, zero impossible family-age/role combinations.

### Module 3: Individual Persona & Endowment Representation (`src/societytwin/persona/`)
- **Purpose:** Project synthetic person + household records into strictly provenance-tagged computational views (`econometric_feature_vector`, `structured_persona_card`, `grounded_vignette_view`) without leaking `ASSUMED` noise as observed facts.
- **Inputs:** Linked person + household rows from Module 2, provincial/district context from Module 12, field-visibility policy.
- **Outputs:** Typed `CanonicalPersona` + statutory entitlement flags (`law4736_free_transit`, `student_abonman_eligible`, `yks_diploma_track`) + baseline travel/financial endowment bounds.
- **Algorithms:** Deterministic projection functor $\Pi_{\text{domain}}(x_i, h_{g(i)})$ with explicit `Evidence` tags and field-count budget guard.
- **Scientific Justification:** Enforces Stage 2 representation discipline so econometric models and LLMs consume identical underlying endowments.
- **Dependencies:** Modules 2, 12.
- **Complexity & Compute:** Low complexity; $O(N)$ streaming (`< 50 ms` per 1,000 personas).
- **Validation Method:** Level 2 contradiction detection, schema determinism replay tests, district-label ablation checks.

### Module 4: Mathematical Behavioural Models (`src/societytwin/behavior/` — upgrading `baselines.py` & `preference_model.py`)
- **Purpose:** Provide empirically calibrated microeconometric choice probabilities, budget allocations, and price/income elasticities across all synthetic agents at near-zero compute cost.
- **Inputs:** Agent feature vectors & endowments (Module 3), baseline/policy prices & travel times (Modules 8, 9), calibrated parameters $\hat{\beta}$ (Module 10/11).
- **Outputs:** Exact choice probability vector $P_{ni}(\mathcal{W}_k)$, indirect utility $V_{ni}$, consumer surplus change (Compensating Variation $\Delta \text{CV}_n$), and household discretionary spending crowd-out $\Delta C_n$.
- **Algorithms:** **Nested Logit & Mixed (Random-Coefficients) Logit** (McFadden, 1974; Train, 2009), **Prospect Theory reference-dependent loss-aversion** term on price hikes ($\lambda_{\text{loss}}$), Stone–Geary Linear Expenditure System (LES) budget constraint, and Interval Multi-Attribute Utility (`Method A`).
- **Scientific Justification:** Prevents order-of-magnitude LLM elasticity hallucinations ($78\%$ shifting vs. $4\text{--}8\%$ real transit elasticity) and guarantees exact statutory compliance (0 TL marginal cost for 65+ seniors).
- **Dependencies:** Modules 3, 9; `numpy`, `scipy.optimize`, `scikit-learn`.
- **Complexity & Compute:** Medium complexity; vectorized evaluation of $100,000$ agents $\times 5$ modes runs in **`< 40 ms` CPU (`$0.00`)**.
- **Validation Method:** Out-of-sample log-likelihood, excess Brier score, aggregate arc-elasticity bounds ($\epsilon \in [-0.15, -0.45]$ for short-run urban transit), Slutsky sign/monotonicity tests.

### Module 5: LLM-Based Archetype & Hybrid Residual Agents (`src/societytwin/agents/` & `training/`)
- **Purpose:** Capture qualitative, non-linear institutional frictions, bounded-rational reasoning, open-ended policy side effects, and human-like rationales that pure linear utility equations miss—without letting uncalibrated LLM priors override hard economics.
- **Inputs:** Stratified persona cohorts or **AgentTorch-style Archetype clusters** ($K \approx 100\text{--}300$ representative cells), scenario context, baseline econometric probabilities $P^{\text{RUM}}_{ni}$ from Module 4.
- **Outputs:** Log-odds residual tilt $\Delta \eta_{ni}$ (bounded by adoption gate!), structured `BehaviorFrame` probabilities via Prefix-Trie logits, abstention flags, and qualitative Turkish/English behavioral rationales.
- **Algorithms:** Hybrid log-linear pooling $\ln P^{\text{hybrid}}_{ni} \propto \ln P^{\text{RUM}}_{ni} + \gamma \cdot \ln P^{\text{LLM}}_{ni}/T_d$ where mixing weight $\gamma \in [0, 1]$ is learned via cross-validated development data (`estimator.py::gated_estimates` $\implies \gamma = 0$ automatically if LLM degrades held-out human fit!); 4-bit QLoRA trained strictly on **real human microdata** (never circular Python rule labels!) + async `httpx` frontier router with SQLite cache.
- **Scientific Justification:** Combines the scalability and econometric calibration of RUM with the qualitative expressiveness of LLMs, while mathematically preventing mode collapse from corrupting quantitative forecasts.
- **Dependencies:** Modules 3, 4; `httpx`, optional `torch`/`transformers`/`peft`.
- **Complexity & Compute:** Medium complexity (reuses 90% of `router.py`, `qlora_trainer.py`, `estimator.py`, fixing adapter registration & per-domain $T_d$); 150 archetypes $\times 3$ paraphrases = 450 calls (`~60 s` on RTX 5060 or `~$0.05` API).
- **Validation Method:** Level 3 human survey comparison (`ΔTVD` upper 95% CI $< 0$ required to unlock $\gamma > 0$), 27 controlled statutory/abstention probes, paraphrase TVD $\le 0.05$.

### Module 6: Dynamic Behavioural States (`src/societytwin/dynamics/`)
- **Purpose:** Maintain agent state persistence $s_i(t)$ across discrete policy horizons ($t = 0$: baseline, $t = 1$: immediate 1-month shock, $t = 2$: 6-month pass/schedule adaptation, $t = 3$: 1-year vehicle/enrollment/relocation adjustment).
- **Inputs:** Prior state $s_i(t-1)$, current choices (Modules 4–5), peer states (Module 7), environmental congestion/cutoffs (Module 8).
- **Outputs:** Updated state $s_i(t) = (\text{habit\_mode}, \text{abonman\_status}, \text{cumulative\_liquidity\_stress}, \text{reference\_price}_t, \text{enrollment\_status})$.
- **Algorithms:** Markov state-transition kernel with state-dependence (habit inertia $\delta_{\text{habit}}$) and adaptive Prospect Theory reference-price updating $p_{\text{ref}}(t+1) = (1 - \rho)p_{\text{ref}}(t) + \rho p(t)$ (generalizing `semester_engine.py` beyond universities).
- **Scientific Justification:** Distinguishes inelastic short-run captive commuting ($\epsilon_{\text{SR}} \approx -0.25$) from more elastic medium-run adaptation ($\epsilon_{\text{LR}} \approx -0.55$).
- **Dependencies:** Modules 4, 5, 7, 8.
- **Complexity & Compute:** Medium complexity; `< 100 ms` per time step for $100,000$ agents.
- **Validation Method:** Short-run vs. medium-run elasticity ratio check against historical multi-month EGO/ÖSYM post-intervention trajectories.

### Module 7: Social Interaction & Contagion Model (`src/societytwin/networks/`)
- **Purpose:** Model intra-household resource coordination and sparse peer-network diffusion of policy awareness, carpooling, and public support/opposition norms.
- **Inputs:** Linked households & spatial/demographic strata (Module 2), intrinsic individual priors $y_i(0)$ (Modules 4–5).
- **Outputs:** Sparse adjacency matrix $A \in \{0,1\}^{N \times N}$, updated policy awareness $I_i(t) \in \{0,1\}$, and social-norm-adjusted attitude/adoption states $y_i(t)$.
- **Algorithms:** (1) Household clique + homophilous Stochastic Block Model (`scipy.sparse` CSR matrix, mean degree $\bar{k}=15$); (2) **Independent Cascade** for welfare/subsidy awareness take-up; (3) **Friedkin–Johnsen anchored opinion dynamics** $y(t+1) = \Lambda W y(t) + (I - \Lambda)y(0)$ for public policy support/opposition; (4) **Linear Threshold** for local carpool/collective action.
- **Scientific Justification:** Captures genuine micro-to-macro social emergence at zero LLM API cost while preventing unrealistic DeGroot total-consensus collapse.
- **Dependencies:** Module 2, 6; `scipy.sparse` (optional `networkx` for graph diagnostics on subgraphs).
- **Complexity & Compute:** Low–Medium complexity; `< 50 ms` for 10 iterations at $N = 100,000$.
- **Validation Method:** Degree/homophily assortativity checks, sensitivity sweep over susceptibility $\lambda \in [0, 0.5]$, ablation against non-network ($\lambda = 0$) baseline.

### Module 8: Environmental & Market-Clearing Simulation (`src/scenarios/placement/` + `src/societytwin/environment/`)
- **Purpose:** Enforce physical capacity limits, market-clearing cutoffs, road/transit congestion feedback, and Sabancı-style information-theoretic shock maps.
- **Inputs:** Aggregate agent mode/program demands $\{a_i(t)\}_{i=1}^N$, transit/road capacities, ÖSYM program quotas.
- **Outputs:** Updated travel times $T_{\text{Car}}(t)$, transit crowding index, market-clearing university cutoff ranks, **Provincial/Stratum Shannon Entropy Map $H_t(c)$**, and **KL-Divergence Expectance Map $D_{\text{KL}}(P_t \,\|\, P_0)$**.
- **Algorithms:** Candidate-Proposing Gale–Shapley Deferred Acceptance (`placement/engine.py`), Bureau of Public Roads (BPR) congestion equilibrium via damped fixed-point iteration (MSA — Method of Successive Averages), and Türkay–Koç–Balcısoy (2009) analytical Entropy/KL maps.
- **Scientific Justification:** Closes the micro-to-macro-to-micro ABM feedback loop so naive partial-equilibrium mode switches self-correct under realistic urban capacity bottlenecks.
- **Dependencies:** Modules 4, 6, 12.
- **Complexity & Compute:** Medium complexity (`placement/engine.py` already exists; BPR fixed-point takes 5–10 vectorized iterations, `< 0.3 s`).
- **Validation Method:** Gale–Shapley zero-justified-envy assertion, Wardrop equilibrium convergence residual $< 10^{-4}$, KL Expectance map zero-baseline identity ($D_{\text{KL}}(P_0 \,\|\, P_0) = 0$).

### Module 9: Policy Intervention & Parallel-World Engine (`src/scenarios/`)
- **Purpose:** Compile policy specifications into immutable **Parallel Worlds** ($\mathcal{W}_0, \mathcal{W}_1, \dots, \mathcal{W}_K$) sharing exact Base World population state and Common Random Number (CRN) streams.
- **Inputs:** Builtin YAML, structured API payload, or natural-language policy prompt.
- **Outputs:** Paired multi-arm execution plan (`baseline_0pct`, `+10pct`, `+20pct`, `+30pct`), statutory incidence map (identifying who is legally exempt vs. exposed), and CRN seed bindings.
- **Algorithms:** Deterministic statutory incidence compiler + CRN SplitMix64 / SHA-256 stream fork across all $K$ policy arms.
- **Scientific Justification:** Variance reduction via CRN ensures simulated policy differences $\Delta_i = Y_i(\mathcal{W}_k, \varepsilon_i) - Y_i(\mathcal{W}_0, \varepsilon_i)$ reflect the policy lever rather than Monte Carlo noise.
- **Dependencies:** Modules 3, 12.
- **Complexity & Compute:** Low–Medium (extends existing `src/scenarios/` and `placement/comparison.py` to national policy scenarios).
- **Validation Method:** Zero-intervention identity check ($\mathcal{W}_1 = \mathcal{W}_0 \implies \Delta_i \equiv 0$ for all $i$).

### Module 10: Causal Analysis & Policy Backtesting Layer (`src/societytwin/causal/` — *New Module*)
- **Purpose:** Provide formal causal identification graphs, historical quasi-experimental policy benchmarks, and unobserved-confounding sensitivity bounds so simulated counterfactuals are anchored to real causal estimates.
- **Inputs:** Explicit domain Causal DAG specification, historical Turkish panel datasets (monthly EGO boardings by card type around UKOME hikes; 2019–2026 ÖSYM program panels around quota/tuition shocks; primary conjoint vignette data), simulated Parallel-World outputs.
- **Outputs:** Causal estimand identification report, historical ATE/CATE estimates ($\hat{\tau}_{\text{DiD}}, \hat{\tau}_{\text{ITS}}, \hat{\tau}_{\text{SynthCtrl}}$), Cinelli–Hazlett confounding robustness values ($RV_q$), and Simulation-vs-Quasi-Experiment calibration gap.
- **Algorithms:** Pearl backdoor/frontdoor graph identification, Two-Way Fixed Effects / Callaway–Sant'Anna **Difference-in-Differences** (e.g., Full-Fare vs. 65+ Free-Card boardings), **Interrupted Time Series** with CPI/fuel controls, Abadie **Synthetic Control** via constrained quadratic programming (`scipy.optimize.minimize`), and Cinelli–Hazlett omitted-variable bounds.
- **Scientific Justification:** Bridges the gap between *simulated software contrast* and *credible public-policy evaluation* (Section 4.6).
- **Dependencies:** Modules 1, 8, 9; `scipy`, `scikit-learn` (optional `dowhy` / `statsmodels`).
- **Complexity & Compute:** Medium complexity; `< 2 s` per historical backtest.
- **Validation Method:** Placebo-in-time (fake pre-intervention UKOME dates) and placebo-in-space (untreated donor programs/card types) falsification tests requiring $p > 0.05$ on pre-trends.

### Module 11: Uncertainty, Calibration & $\text{PPI++}$ Engine (`src/societytwin/uncertainty/`)
- **Purpose:** Propagate and decompose all sources of uncertainty (sampling, parameter, model/LLM stochasticity, prompt phrasing, and finite-sample prediction error) and debias synthetic estimates using real human anchors.
- **Inputs:** Raw model logits/probabilities, multi-seed/multi-paraphrase draws, SMM parameter covariance, and real human survey anchor rows.
- **Outputs:** Cross-fitted calibrated probabilities, 4-way decomposed Rao–Wu confidence intervals, Hurdle/CQR prediction intervals, and survey-weighted **$\text{PPI++}$ debiased population estimates**.
- **Algorithms:** Per-domain Temperature Scaling + **Cross-Fitted Isotonic / Dirichlet Calibration**, stratified Rao–Wu $(n_h-1)$ bootstrap + parametric $\hat{\beta}$ bootstrap, Hurdle Split-Conformal & CQR, and **Weighted Power-Tuned $\text{PPI++}$** ($\hat{\lambda}^*$ variance-minimizing rectifier).
- **Scientific Justification:** Guarantees that adding LLM predictions can never worsen human-survey estimator variance ($\text{Var}(\hat{\theta}_{\text{PPI++}}) \le \text{Var}(\hat{\theta}_{\text{human}})$) and prevents misleading zero-variance badges.
- **Dependencies:** Modules 4, 5, 8; `numpy`, `scipy`, `scikit-learn`.
- **Complexity & Compute:** Low–Medium (upgrades existing `src/societytwin/uncertainty/`).
- **Validation Method:** Empirical coverage PICP $\in [1-\alpha - 0.03, 1]$ on disjoint holdouts, Excess Brier $\le 0.05$, Monte Carlo nominal 95% CI coverage check.

### Module 12: Shared Entity & Relational Knowledge Graph (`src/societytwin/knowledge_graph/` — *New Lightweight Layer*)
- **Purpose:** Provide a single source of semantic truth connecting `Province`, `District`, `Household`, `Person`, `TransitTariffZone`, and `UniversityProgram` entities across demographic, mobility, economic, and higher-education domains.
- **Inputs:** Outputs of Modules 1 and 2 + institutional catalogs (`university_registry.sqlite3`, UKOME tariff tables).
- **Outputs:** Unified queryable entity graph (DuckDB over Parquet + SQLite foreign-key views + JSON-LD provenance export) supporting cross-domain joins and Base-World snapshot versioning.
- **Algorithms:** Relational property-graph schema with typed Pydantic ontology contracts (`OntoSocietyTR-v1`) and copy-on-write delta tables for Parallel Worlds.
- **Scientific Justification:** Achieves Cambridge *World Avatar* cross-domain interoperability and Base-vs-Parallel-World discipline using fast columnar storage already compatible with the codebase.
- **Dependencies:** `duckdb` (already in `pyproject.toml` `[ml]`), `pyarrow`, `sqlite3`.
- **Complexity & Compute:** Medium complexity; sub-50 ms cross-domain SQL/graph traversal over $10^6$ nodes.
- **Validation Method:** Referential integrity invariants (0 orphan foreign keys), ontology unit/currency consistency checks (all monetary edges typed with currency + real price year).

### Module 13: Five-Level Evaluation, Validation & Pre-Registration Framework (`src/societytwin/validation/`)
- **Purpose:** Enforce automated scientific quality gates across Levels 1–5 (Population, Persona, Behavioural, Aggregate Predictive, Policy Counterfactual) and lock prospective forecasts before official data releases.
- **Inputs:** Synthetic builds, agent outputs, human Wave 1/Wave 2 benchmarks, historical backtests, pre-registered 2026/2027 predictions.
- **Outputs:** 5-Level Validation Report, separated Synthetic-Rule vs. Real-Human scorecard metrics, reliability-diagram JSON, and SHA-256 pre-registration audit trail.
- **Algorithms:** Excess-Brier & adaptive-ECE calibration gates, normalized human test–retest ratio $\text{Acc}_{\text{model}} / R_{\text{human}}$, paired cluster-bootstrap adoption gate (`estimator.py::gated_estimates`), and cryptographic pre-registration (`pre_registration.py`).
- **Scientific Justification:** Prevents circular synthetic benchmarks from being misreported as human predictive validity.
- **Dependencies:** Modules 10, 11.
- **Complexity & Compute:** Low–Medium (upgrades existing `src/societytwin/validation/`).
- **Validation Method:** Meta-tests verifying gates fail on injected synthetic-only collapse, label permutation, or temporal leakage.

### Module 14: Digital Society Twin Dashboard (`frontend/src/`)
- **Purpose:** Decision-support and scientific-inspection interface presenting Parallel-World comparisons, Sabancı-style provincial KL Expectance / Entropy choropleths, decomposed uncertainty bars, causal assumptions, and separated structural-vs-human validation scorecards.
- **Inputs:** `/api/v2` typed REST responses.
- **Outputs:** Interactive Next.js 16 visualizations, reliability diagrams, transition Sankey/flow tables, downloadable reproducible run bundles.
- **Algorithms:** React 19 server-proxied rendering, accessible SVG Türkiye 81-province map (`ProvinceMap.tsx`), Recharts uncertainty intervals + tabular screen-reader twins.
- **Scientific Justification:** Operationalizes Cambridge CDBB socio-technical transparency—every policy chart displays its epistemic tier (`EXPLORATORY_SIMULATION`, `QUASI_EXPERIMENTALLY_CALIBRATED`, or `HUMAN_PPI_RECTIFIED`) and full decomposed interval.
- **Dependencies:** Existing Next.js 16 + TypeScript + Recharts stack.
- **Complexity & Compute:** Low–Medium incremental UI additions.
- **Validation Method:** TypeScript strict check, Vitest component tests, Playwright E2E + `check_bundle.sh` zero-secret gate.

---

## 3. Technology Stack Evaluation & Recommendations (Section 9)

### 3.1 Currently Inspected Active Stack
- **In Active Core Use:** Python `3.12`, `FastAPI`, `Pydantic v2`, `PyArrow` (Parquet), `NumPy`, `SciPy`, `SQLite3` (WAL mode), `openpyxl`, `PyYAML`, `httpx`; Optional `[ml]`/`[qlora]` installed in `.venv`: `scikit-learn`, `lightgbm`, `duckdb`, `torch 2.11+cu128`, `transformers`, `peft`, `bitsandbytes`, `trl`, `datasets`; Frontend: `Next.js 16.3.8`, `React 19.3`, `TypeScript 5.9`, `Recharts 3.10`, `Vitest`, `Playwright`, GitHub Actions.

### 3.2 Rigorous Technology-by-Technology Evaluation Matrix

| Technology | Verdict | Essential or Optional? | Current Implementation Status | Technical & Scientific Justification (Problem Solved vs. Unnecessary Complexity) |
|---|---|---|---|---|
| **1. Python (3.12)** | **KEEP** | **Essential** | Core backend language (`pyproject.toml`) | Ideal ecosystem unifying numerical IPF/copulas, econometrics, QLoRA, and FastAPI. Zero reason to change. |
| **2. PyTorch** | **KEEP (Optional Extra)** | **Optional** *(for local QLoRA)* | Installed in `[qlora]` (`torch 2.11+cu128`) | Needed only for local GPU QLoRA training/inference on RTX 5060; core population/econometric pipeline rightly stays pure NumPy/SciPy so CI and CPU laptops run fast. |
| **3. Hugging Face Transformers** | **KEEP (Optional Extra)** | **Optional** | Installed in `[qlora]` | Powers `Qwen2.5` / `Qwen3` tokenization and Prefix-Trie option-logit extraction in `qlora_trainer.py`. |
| **4. PEFT / QLoRA (`peft` + `bitsandbytes`)** | **KEEP (Optional Extra)** | **Optional** | Installed in `[qlora]` | Enables 4-bit NF4 fine-tuning of 1.5B–4B Turkish persona adapters within `< 6.2 GB` VRAM. Fix training data (use real human microdata, not Python rule labels) and fix `runner.py` adapter resolution. |
| **5. PostgreSQL** | **DO NOT ADOPT NOW** | **Unnecessary Complexity** | `DOCUMENTATION ONLY` (SQLite WAL is live) | Current `registry.sqlite3` (62 MB) + `university_registry.sqlite3` (23 MB) + DuckDB/Parquet easily serve single-node academic research with zero daemon setup. Migrate to Postgres *only* if deployed as a multi-user cloud web service. |
| **6. PostGIS** | **DO NOT ADOPT NOW** | **Optional (Future Stretch)** | Not implemented | Province/district OD distance matrices and 81-province SVG polygons do not require a spatial RDBMS server. Only needed if modeling street-level GIS routing in Ankara. |
| **7. NetworkX / `scipy.sparse`** | **ADD `NetworkX` (Lightweight)** | **Important** | Not installed (`scipy` is installed) | Use `scipy.sparse` CSR matrices for fast $100\text{K}$-node Friedkin–Johnsen / threshold diffusion, and add lightweight pure-Python `networkx` for small-world/SBM graph generation, assortativity validation, and causal DAG topology checks. |
| **8. PyMC or Stan** | **OPTIONAL (`PyMC` for Hierarchical Discrete Choice)** | **Optional (Research Upgrade)** | Not installed | Useful *offline* if estimating hierarchical Bayesian Mixed Logit / MRP parameters with full posterior covariance on the $N=300$ Ankara human survey; however, `scipy.optimize` + `statsmodels` MLE/Hessian or `scikit-learn` suffices for MVP without C++ compiler friction on Windows. |
| **9. Scikit-learn** | **PROMOTE TO CORE** | **Essential** | Optional `[ml]` extra | Already installed in `.venv`; needed directly in core calibration/behavioral modules for **cross-fitted Isotonic Regression**, Logistic/Multinomial Logit MLE, and Stratified K-Fold CV. |
| **10. DoWhy** | **ADD (`[causal]` Extra)** | **Important** | Not installed | Formalizes Pearl's Structural Causal Models (causal DAG declaration, automated backdoor criterion identification, and placebo refutation tests) directly addressing Section 4.6 with minimal boilerplate. |
| **11. EconML** | **OPTIONAL (`[causal]` Extra)** | **Optional** | Not installed | Useful once primary human survey / panel microdata ($N \ge 500$) is collected to estimate heterogeneous CATE elasticities via Double Machine Learning; overkill before human policy data exists. |
| **12. DuckDB** | **PROMOTE TO ACTIVE USE** | **Important** | Declared in `[ml]` extra, currently unused in `src/` | Zero-server, in-process columnar SQL engine that queries `records.parquet`, `households.parquet`, and `university_registry.sqlite3` simultaneously in milliseconds—the cleanest, lowest-complexity engine for **Module 12 (Shared Relational Knowledge Graph)** and $1\text{M}+$ population analytics! |
| **13. PyG (PyTorch Geometric)** | **REJECT** | **Unnecessary Complexity** | Not installed | Graph Neural Networks (GNNs) require massive labeled node/edge training graphs that do not exist for Turkish citizen policy responses; analytical sparse-matrix contagion (`scipy.sparse`) is interpretable, calibrated, and $100\times$ simpler. |
| **14. RDF / OWL (`rdflib` vs. Triple Store)** | **LIGHTWEIGHT JSON-LD / `rdflib` EXPORT ONLY** | **Optional** | Not installed | Do **not** replace Parquet/SQLite with a SPARQL triple store. Use typed Pydantic ontology schemas over DuckDB/SQLite internally, with optional `rdflib`/JSON-LD metadata export for *World Avatar*-style semantic interoperability. |
| **15. Neo4j or Graph Databases** | **REJECT** | **Unnecessary Complexity** | Not installed | Introduces a heavy JVM server, licensing/memory overhead, and dual-database sync bugs for social graphs that fit in `< 25 MB` of `scipy.sparse` / DuckDB edge tables. |
| **16. FastAPI** | **KEEP** | **Essential** | Core API (`app.py`, `v2.py` — 101 routes) | Clean, fast, typed; only improvement needed is adding `response_model=` Pydantic contracts to `/api/v2` routes so OpenAPI auto-generates `v2.ts` types without manual drift. |
| **17. React / Next.js 16** | **KEEP** | **Essential** | Core frontend (`frontend/`, 26 routes, 163 passing tests) | Already mature, accessible, and tested. Do not rewrite. |
| **18. Celery (or Task Queue)** | **REJECT** | **Unnecessary Complexity** | Custom `LocalWorker` (`worker.py`) | Celery requires Redis/RabbitMQ daemons that break single-command Windows student reproducibility. Fix `worker.py` on Windows by adding `msvcrt.locking` (10 lines of stdlib Python) instead of adding Celery! |
| **19. Experiment Tracking & Reproducible Pipelines** | **KEEP & HARDEN EXISTING** | **Essential** | Custom SHA-256 `build-<sha256>`, `registry.sqlite3`, `preregistration.sqlite3` | SocietyTwin's custom cryptographic manifest + SQLite run/pre-registration ledger is already cleaner and more domain-specific than MLflow/Weights & Biases SaaS dependencies; simply add a deterministic Python `scripts/provision_all.py` runner (replacing POSIX-only `.sh` scripts on Windows). |
