# Deliverable H: Prioritized Implementation Roadmap

**Guiding Engineering Principle:** Prioritize **working, high-leverage scientific improvements to the existing Python/FastAPI/Parquet/SQLite/Next.js codebase** over destructive architectural rewrites. Every task below specifies its scientific rationale, exact target files, dependencies, difficulty, expected outcome, and falsifiable validation criteria across **Essential**, **Important**, and **Advanced** tiers.

---

## 1. Roadmap Overview & Dependency Flow

```mermaid
flowchart LR
    subgraph P1["Stage 1: Essential Integrity & Econometric Core (Weeks 1–4)"]
        E1["E1. Fix Runtime QLoRA & Split Rule vs Human Metrics"]
        E2["E2. HLFS Labour IPF & Fix Socioeconomic Cascade"]
        E3["E3. Calibrated Nested Logit + LES Transit Choice Engine"]
        E4["E4. Paired CRN Parallel-World Policy Runner"]
        E5["E5. Weighted PPI++ & Cross-Fitted Isotonic Calibration"]
        E6["E6. Primary Ankara 2-Wave Human Validation Survey"]
        E7["E7. Causal Backtesting (DiD / ITS / Synthetic Control)"]
    end

    subgraph P2["Stage 2: Important Structural & Twin Integration (Weeks 5–8)"]
        I1["I1. Copula Socioeconomic Joints & IPU Linked Households"]
        I2["I2. BPR Congestion Equilibrium & Sabancı KL/Entropy Maps"]
        I3["I3. DuckDB Shared Entity Graph (OntoSocietyTR)"]
        I4["I4. Automated TÜİK/Eurostat/EVDS Sync & Ops Hardening"]
    end

    subgraph P3["Stage 3: Advanced Emergent & Cross-Domain Twin (Weeks 9–12)"]
        A1["A1. Sparse Social Network & Friedkin-Johnsen Contagion"]
        A2["A2. Multi-Horizon Dynamic Behavioural State Adaptation"]
        A3["A3. Cross-Domain University → Migration → Transit Coupling"]
    end

    E1 --> E4
    E2 --> E3
    E3 --> E4
    E4 --> E6
    E5 --> E6
    E3 --> E7
    E4 --> E7
    E2 --> I1
    E3 --> I2
    E4 --> I2
    I1 --> I3
    I4 --> I3
    I1 --> A1
    I2 --> A2
    I3 --> A3
```

---

## 2. Category 1: ESSENTIAL Tasks (Mandatory for Defensible Scientific Claims)

*Without these seven components, the project cannot legitimately defend behavioural accuracy, policy elasticity, uncertainty intervals, or Digital Society Twin validity before an academic committee.*

### Task E1: Fix Runtime QLoRA Adapter Resolution, Per-Domain Temperature Routing & Synthetic-vs-Human Metric Separation
- **Description:** Repair `_KNOWN_LOCAL_QLORA_ADAPTERS` in `runner.py`, pass domain-matched calibration temperatures at inference time, block `overall_passed=False` checkpoints by default, and split `qlora_trainer.py` / UI benchmark tables into **Statutory Rule Adherence** vs. **Empirical Human Prediction**.
- **Reason:** Live `local_qlora` currently loads `qwen3_4b_empirical_v1` ($66.5\%$ leakage, $T=1.0$), causing $100\%$ mode collapse (`100/100` identical answers in `run_b9ea2010e596`), while the `86.67%` OOT headline averages 90 synthetic Python rule items with 30 human items (`33.3%` balanced accuracy).
- **Scientific Reference:** Wang, Morgenstern, & Dickerson (2025, *Nature Machine Intelligence*, `10.1038/s42256-025-00986-z`); Guo et al. (2017, ICML).
- **Current Status:** `IMPLEMENTED BUT NOT VALIDATED` (contains active adapter-priority bug and metric-pooling confound).
- **Required Changes:** Edit `src/societytwin/national/runner.py` (`_KNOWN_LOCAL_QLORA_ADAPTERS`, `resolve_local_qlora_spec`, `LocalQLoRABackend`), `src/societytwin/training/qlora_trainer.py` (separate `synthetic_rule_metrics` and `empirical_human_metrics`), `src/societytwin/validation/gates.py` (switch absolute `Brier <= 0.25` to `excess_brier <= 0.05` + within-group entropy guard $\rho_H \ge 0.75$), and `frontend/src/components/national/AccuracyBenchmarks.tsx`.
- **Dependencies:** None (immediate code fix).
- **Estimated Difficulty:** Low (`2–3 days`).
- **Expected Result:** Zero 100%-collapse runs in `local_qlora`; completely transparent reporting distinguishing statutory rule adherence ($\ge 95\%$) from real human attitudinal accuracy.
- **Validation Criteria:** Re-running a 100-persona Ankara experiment via `local_qlora` passes entropy ratio $\rho_H \ge 0.75$, Law 4736 invariance $\ge 0.95$, and automated pytest assertions reject ungated adapters.

### Task E2: Ingest Eurostat/TÜİK HLFS Labour-Force Age Seeds & Fix the `socioeconomic.py` Working-Age Bug
- **Description:** Extend `age_seeds.py` and `generator.py` to synthesize person-level `labour_status` (`employed`, `unemployed`, `inactive_student`, `inactive_retired`, `inactive_other`) via 3-way IPF seeded with Eurostat/TÜİK HLFS (`lfsa_pganws`: employment by age $\times$ sex $\times$ ISCED education) raked to provincial `labor_force_indicators.csv`, and fix `enrich_resident_socioeconomic()` fallback when `labour_status` is missing.
- **Reason:** Currently `labour_status` is `None` on 100% of national residents, causing `socioeconomic.py` (lines 211–236) to classify every 26–64-year-old Turkish adult as `"not_in_labour_force"` and skew income quintiles downward.
- **Scientific Reference:** Ireland & Kullback (1968, *Biometrika*, `10.1093/biomet/55.1.179`); Beckman et al. (1996, *Transp. Res. A*).
- **Current Status:** `PARTIALLY IMPLEMENTED` (`labour_status` schema slot exists; data seed missing; `socioeconomic.py` bug active).
- **Required Changes:** Add `lfsa_pganws` downloader/builder to `src/societytwin/national/age_seeds.py`; wire `labour_status_sex` / provincial labour rates in `controls.py` & `generator.py`; update `src/societytwin/enrichment/socioeconomic.py` probabilistic fallback and SILC-calibrated quintile multipliers.
- **Dependencies:** Existing Eurostat JSON-stat parser in `age_seeds.py` and provincial `labor_force_indicators.csv`.
- **Estimated Difficulty:** Medium (`4–5 days`).
- **Expected Result:** Realistic age $\times$ sex $\times$ education $\times$ employment distributions across all 81 provinces, restoring accurate commuter vs. student vs. retiree proportions.
- **Validation Criteria:** Held-out 2025 national/NUTS-2 employment-by-age-and-education TVD $\le 0.04$; provincial raked employment rates match TÜİK HLFS within $\pm 0.5\text{ pp}$; zero adults silently defaulted to inactive due to `None`.

### Task E3: Replace Ad-Hoc Survey-Option Logit with an Empirically Grounded Nested Logit + Prospect Theory + Budget Choice Engine
- **Description:** Build `src/societytwin/behavior/transit_choice.py` implementing a two-stage mode & trip-frequency **Nested Logit** (`Transit {EGO, Dolmuş}`, `Private {Car, Taxi}`, `Active {Walk}`, `Curtail {NoOptionalTrip}`) incorporating exact Turkish Law No. 4736 (0 TL for 65+), student *abonman* marginal pricing, OD distance feasibility ($d_i \le 3.5\text{ km}$ for walking), Prospect Theory reference-price loss aversion, and Stone–Geary household discretionary spending crowd-out.
- **Reason:** Current `baselines.py` scores verbal change labels with uncalibrated weights, and zero-shot LLMs predict $78\%$ ridership defection on a $+20\%$ fare hike versus $4\%\text{--}8\%$ empirical urban transit elasticity.
- **Scientific Reference:** McFadden (1974); Train (2009, *Discrete Choice Methods with Simulation*, `10.1017/CBO9780511805271`); Kahneman & Tversky (1979, *Econometrica*, `10.2307/1914185`).
- **Current Status:** `NOT IMPLEMENTED` for national transit/energy scenarios (`preference_model.py` implements RUM only for university placement).
- **Required Changes:** Create `src/societytwin/behavior/transit_choice.py`; connect hybrid log-linear pooling $\ln P^{\text{hybrid}} \propto \ln P^{\text{NL}} + \gamma \ln P^{\text{LLM}}$ gated by `survey/estimator.py::gated_estimates`; expose as primary neuro-symbolic backend in `runner.py`.
- **Dependencies:** Task E2 (accurate employment, student, senior, car, and income endowments).
- **Estimated Difficulty:** Medium (`1 week`).
- **Expected Result:** Mathematically coherent baseline mode shares, individual transition matrices, ridership arc elasticities ($\epsilon \in [-0.15, -0.45]$), EGO farebox revenue deltas, and quintile welfare losses ($\Delta \text{CV}_q$).
- **Validation Criteria:** Slutsky negative own-price monotonicity across all strata; exact $\Delta P_{\text{PT}} = 0$ on 65+ Law 4736 seniors when only full adult fare changes; aggregate $+20\%$ hike ridership change aligns with historical EGO elasticity bounds.

### Task E4: Upgrade National Policy Execution to Paired Multi-Arm Common-Random-Numbers (CRN) Parallel Worlds
- **Description:** Extend `src/scenarios/` and `src/societytwin/national/runner.py` so every policy experiment executes a **paired Baseline World $\mathcal{W}_0$ and Counterfactual Intervention World(s) $\mathcal{W}_1 \dots \mathcal{W}_K$** (`0%, +10%, +20%, +30%`) over the exact same cohort and SplitMix64/SHA-256 random taste shocks, computing individual transitions $\Delta_i = Y_i(\mathcal{W}_k) - Y_i(\mathcal{W}_0)$.
- **Reason:** Asking a single post-shock question ("How would your usage change?") suffers severe hypothetical framing bias and cannot compute baseline ridership, revenue deltas, or counterfactual transitions.
- **Scientific Reference:** Akroyd et al. (2021, *The World Avatar* Parallel Worlds, `10.1017/dce.2021.10`); Law (2015, *Simulation Modeling and Analysis* CRN variance reduction).
- **Current Status:** `IMPLEMENTED AND VERIFIED` in `placement/comparison.py`, **`NOT IMPLEMENTED`** in national policy runner.
- **Required Changes:** Extend `ExperimentDefinition` and `runner.py` to support `arms: [baseline, +10%, +20%, +30%]` with shared CRN streams; add transition-matrix and dose-response curve aggregation to `results.py` and `frontend/src/app/results/[id]/page.tsx`.
- **Dependencies:** Tasks E1, E3.
- **Estimated Difficulty:** Medium (`5 days`).
- **Expected Result:** True dose-response curves, individual mode-transition matrices, and zero-noise null invariance ($\mathcal{W}_1 = \mathcal{W}_0 \implies \Delta \equiv 0$).
- **Validation Criteria:** Identity test ($\Delta = 0.0$ at `+0%` shock); monotonic dose-response across `+10%, +20%, +30%`; paired bootstrap SE strictly smaller than independent-seed SE.

### Task E5: Upgrade Uncertainty Engine to Survey-Weighted $\text{PPI++}$, Cross-Fitted Isotonic Calibration & Honest Multi-Draw Variance Flags
- **Description:** Upgrade `prediction_powered_inference()` in `uncertainty/bootstrap.py` to **survey-weighted Power-Tuned $\text{PPI++}$** ($\hat{\lambda}^*$), add cross-fitted Isotonic & Dirichlet multi-class calibration (`scikit-learn`) alongside Temperature Scaling in `uncertainty/calibration.py`, export reliability-diagram bin coordinates, and replace misleading `0.0` model/paraphrase variance shares in single-draw runs with explicit `unmeasured` flags or analytic logprob variance.
- **Reason:** Unweighted classical PPI ($\lambda=1$) can inflate variance when LLM correlation with humans is low; single-parameter temperature scaling hit boundary limits ($T=0.25$) in `empirical_v5`; `model_var = 0.0` misleads dashboard users.
- **Scientific Reference:** Angelopoulos, Bates, Fannjiang, Jordan, & Zrnic (2023, *Science*, `10.1126/science.adi6000`); Angelopoulos, Duchi, & Zrnic (2023b, *PPI++*, arXiv:2311.01453); Zadrozny & Elkan (2002, KDD).
- **Current Status:** `PARTIALLY IMPLEMENTED` (classical unweighted PPI and scalar Temperature Scaling exist).
- **Required Changes:** Update `src/societytwin/uncertainty/bootstrap.py`, `calibration.py`, `src/societytwin/national/results.py`, and render reliability diagrams + `PPI++` variance-reduction ratios in `AccuracyBenchmarks.tsx`.
- **Dependencies:** `scikit-learn` (promote from `[ml]` to core dependencies in `pyproject.toml`).
- **Estimated Difficulty:** Low–Medium (`4 days`).
- **Expected Result:** Guaranteed variance non-inflation ($\text{SE}_{\text{PPI++}} \le \text{SE}_{\text{human}}$), stable multi-class probability calibration, and honest uncertainty attribution.
- **Validation Criteria:** Monte Carlo simulation verifying $95\%$ nominal CI coverage under both informative ($\rho = 0.8$) and uninformative ($\rho = 0.0$, verifying $\hat{\lambda}^* \to 0$) synthetic predictors.

### Task E6: Execute Ethics-Cleared Two-Wave Turkish Human Validation & Conjoint Study (`Dataset B`)
- **Description:** Finalize *Etik Kurul* & KVKK consent for the drafted survey in `data/empirical_data/drafts/campus_policy_survey_v1/`, expand it to a stratified $N = 250\text{--}300$ Ankara resident & university student sample (with $n = 60$ 14-day Wave 2 test–retest), collect revealed baseline travel/tuition facts + randomized discrete-choice vignettes (`40 -> 44/48/52 TL` EGO fares & tuition/aid), estimate Nested Logit $\hat{\beta}$ on Fold 1, and evaluate Level 3 normalized human replication + $\text{PPI++}$ on locked Fold 2.
- **Reason:** Zero real human policy-shock ground truth currently exists in the repository (`survey_behavioral = 0.40`, `UNAVAILABLE_EMPIRICAL_GROUND_TRUTH`). Without real Turkish human data, no behavioural or policy accuracy claim can survive peer review.
- **Scientific Reference:** Park et al. (2024, *Generative Agent Simulations of 1,000 People*, arXiv:2411.10109); Louviere, Hensher, & Swait (2000, *Stated Choice Methods*).
- **Current Status:** `PROTOTYPE` (bilingual draft & consent note exist under `data/empirical_data/drafts/campus_policy_survey_v1/`; data uncollected).
- **Required Changes:** Administer Wave 1 & Wave 2 survey; ingest anonymized KVKK-checked CSV via `src/societytwin/empirical/`; retrain/calibrate Nested Logit + human-only QLoRA on Fold 1; publish locked Fold 2 Level 3 benchmark report.
- **Dependencies:** University Ethics Committee approval; Tasks E3, E5.
- **Estimated Difficulty:** Medium–High operational effort (`2–3 weeks` calendar time including 14-day retest).
- **Expected Result:** Unlocks empirical parameter calibration, Stanford-style human test–retest normalized benchmarking, and $\text{PPI++}$ rectified intervals, elevating project scorecard from `PARTIAL_CALIBRATED` to `CALIBRATED_EMPIRICAL`.
- **Validation Criteria:**KVKK checksum/denylist audit passes; locked Fold 2 Hybrid model beats demographic baseline $M_2$ ($\Delta\text{TVD}$ upper 95% CI $< 0$) and reaches $\mathcal{R}_{\text{norm}} \ge 0.80$ of Wave 2 human self-consistency.

### Task E7: Implement Causal Identification & Historical Quasi-Experimental Backtesting Module (`src/societytwin/causal/`)
- **Description:** Build `src/societytwin/causal/` declaring explicit domain Structural Causal Models (causal DAGs via `DoWhy`/NetworkX), implementing **(a) Within-Ankara Difference-in-Differences & Interrupted Time Series** comparing historical EGO Full-Fare vs. 65+ Free-Card monthly boardings across 2022–2025 UKOME fare revisions (in CPI-deflated real TRY), **(b) Synthetic Control** on 2019–2026 ÖSYM university program quota/tuition shocks, and **(c) Cinelli–Hazlett omitted-variable sensitivity bounds**.
- **Reason:** Mandatory to distinguish simulated associations from causal policy effects (Section 4.6) and validate Level 5 policy counterfactuals against real historical Turkish interventions.
- **Scientific Reference:** Pearl (2009); Angrist & Pischke (2009); Abadie, Diamond, & Hainmueller (2010, *JASA*, `10.1198/jasa.2009.ap08746`); Cinelli & Hazlett (2020, *JRSS-B*, `10.1111/rssb.12348`).
- **Current Status:** `NOT IMPLEMENTED`.
- **Required Changes:** Add `src/societytwin/causal/{dag.py, did_its.py, synthetic_control.py, sensitivity.py}`; ingest published EGO Annual Activity Report boarding series & TCMB/TÜİK monthly CPI; expose historical causal benchmark tab in `/validation`.
- **Dependencies:** Tasks E3, E4; `scipy`, `scikit-learn`, optional `dowhy`.
- **Estimated Difficulty:** Medium–High (`1.5 weeks`).
- **Expected Result:** Empirically identified historical Turkish policy elasticities with pre-trend falsification $p$-values and confounding robustness bounds benchmarked directly against SocietyTwin's Parallel-World predictions.
- **Validation Criteria:** Pre-intervention parallel-trends & placebo-in-time falsification tests pass ($p > 0.10$); simulated arc elasticity lies within historical DiD/ITS $95\%$ CI.

---

## 3. Category 2: IMPORTANT Tasks (Substantially Improve Realism & Twin Architecture)

### Task I1: Microdata-Seeded Socioeconomic Copula & Iterative Proportional Updating (IPU) Linked Households
- **Description:** Replace conditional independence across `(education, marital_status, labour_status, income_quintile, car_ownership)` with a mixed Gaussian/Vine Copula calibrated to WVS/LiTS/SILC empirical correlations, and implement **Iterative Proportional Updating (IPU)** pairing synthetic residents into demographically valid multi-person households (`persons.parquet` $\leftrightarrow$ `households.parquet` via `household_id`).
- **Reason:** Household vehicle access, housing rent/energy subsidies (`energy_subsidy_001`), and university tuition budgets are **household-level** constraints, not isolated individual traits.
- **Scientific Reference:** Ye et al. (2009, TRB IPU); Yameogo et al. (2021, *JASSS*, `10.18564/jasss.4482`); Sun & Erath (2015, *Transp. Res. C*).
- **Current Status:** `NOT IMPLEMENTED` (`household_person_linkage = False`; `membership.py` is an unlinked random-capacity test fixture).
- **Required Changes:** Implement `src/societytwin/households/ipu_linker.py` and `src/societytwin/national/copula_seed.py`; enable `linked_households` in `dependency_registry.yaml`.
- **Dependencies:** Task E2.
- **Estimated Difficulty:** High (`1.5–2 weeks`).
- **Expected Result:** Every synthetic resident belongs to a realistic household with valid spousal/parent-child age gaps and joint person+household calibrated weights.
- **Validation Criteria:** Both person margins and household `type × size` margins converge ($\text{TVD} \le 0.02$); `0` demographic role violations; pairwise Cramér's $V$ Frobenius error drops by $\ge 50\%$ vs. conditionally independent generator.

### Task I2: BPR Road/Transit Congestion Feedback & Sabancı-Style Information-Theoretic KL/Entropy Maps
- **Description:** Close the environmental feedback loop in Ankara transit scenarios via damped fixed-point BPR road travel-time / transit-crowding iteration, and compute provincial/corridor **Shannon Entropy Maps $H_t(c)$** and **KL-Divergence Expectance Maps $D_{\text{KL}}(P_t \,\|\, P_0)$** rendered on the Next.js Türkiye/Ankara map.
- **Reason:** Transforms the national policy pipeline from additive static sampling into an equilibrium multi-agent simulation while operationalizing Sabancı University's information-theoretic behavior-map framework.
- **Scientific Reference:** Türkay, Koç, & Balcısoy (2009/2010, `10.1007/978-90-481-9794-1_70`); Wardrop (1952) / Bureau of Public Roads congestion equilibrium.
- **Current Status:** `NOT IMPLEMENTED`.
- **Required Changes:** Create `src/societytwin/environment/congestion_and_maps.py`; integrate MSA fixed-point loop into `runner.py`; add KL Expectance & Entropy choropleth layers to `ProvinceMap.tsx` / `results/[id]/page.tsx`.
- **Dependencies:** Tasks E3, E4.
- **Estimated Difficulty:** Medium (`1 week`).
- **Expected Result:** Car-switching self-attenuates under corridor congestion; dashboard highlights exact tipping-point subgroups and anomalous policy shock intensities in bits.
- **Validation Criteria:** Fixed-point mode-share convergence $< 10^{-4}$ within $\le 15$ iterations; baseline self-divergence $D_{\text{KL}}(P_0 \,\|\, P_0) = 0.0$.

### Task I3: Lightweight Unified Entity Knowledge Graph via DuckDB (`OntoSocietyTR-v1`)
- **Description:** Unify `persons.parquet`, `households.parquet`, `ProvinceEnvironment`, UKOME transit zones, and `university_registry.sqlite3` behind a single in-process **DuckDB Relational Knowledge Graph** (`src/societytwin/knowledge_graph/`) with typed ontological views and JSON-LD provenance export.
- **Reason:** Eliminates siloed adapters between national demographics and university candidates (`Candidate V2`), fulfilling Cambridge *World Avatar* semantic interoperability without triple-store bloat.
- **Scientific Reference:** Akroyd et al. (2021, *Data-Centric Engineering*, `10.1017/dce.2021.10`).
- **Current Status:** `NOT IMPLEMENTED` (`duckdb` is installed in `.venv` `[ml]` but unused in `src/`).
- **Required Changes:** Add `src/societytwin/knowledge_graph/schema.py` & `engine.py` attaching SQLite + Parquet zero-copy views in DuckDB; expose cross-domain query API `/api/v2/graph/summary`.
- **Dependencies:** Task I1; `duckdb`.
- **Estimated Difficulty:** Medium (`1 week`).
- **Expected Result:** Sub-50 ms cross-domain queries linking household income, provincial macro context, transit tariffs, and university programs.
- **Validation Criteria:** 100% foreign-key & unit/currency ontology invariants pass across all 81 provinces and 21,493 university programs.

### Task I4: Automated Data Synchronization CLI, OpenAPI v2 Typing & Operational Hygiene Fixes
- **Description:** Replace POSIX-only `.sh` provisioning with cross-platform Python `python -m societytwin.ingestion sync`, fix `.env` (`MATRIX_PERSONA_MODEL` typo & explicit live-execution opt-in), remove hardcoded `c:\Users\Korai\...` path in `build_phase5_cost_engine_db.py`, add Windows `msvcrt` lock to `worker.py`, add `response_model=` to `/api/v2` FastAPI routes, archive `ankara_fare_hike_results.md`, and reconcile stale docs.
- **Reason:** Eliminates accidental paid API calls, Windows multi-worker race conditions, manual OpenAPI drift, and reproducibility barriers on fresh clones.
- **Scientific Reference:** ISO 23247-1:2021 (Digital Twin lifecycle & data synchronization); Peng (2011, *Science*, Reproducible Research).
- **Current Status:** `PARTIALLY IMPLEMENTED`.
- **Required Changes:** Edit `config.py`, `worker.py`, `api/v2.py`, `v2.ts`, `build_phase5_cost_engine_db.py`, create `.env.example` & `ingestion/sync.py`, update `docs/`.
- **Dependencies:** None.
- **Estimated Difficulty:** Low–Medium (`4–5 days`).
- **Expected Result:** Clean one-command Windows/Linux setup, zero stale doc contradictions, and strict automated OpenAPI v2 contract checking in CI.
- **Validation Criteria:** Fresh-directory smoke build + full pytest & Vitest pass on Windows PowerShell without Git-Bash dependencies.

---

## 4. Category 3: ADVANCED Tasks (Comprehensive Next-Generation Extensions)

### Task A1: Sparse Social Network Generation & Friedkin–Johnsen / Linear Threshold Contagion
- **Description:** Construct household-plus-homophilous Stochastic Block Model sparse graphs (`scipy.sparse`, $\bar{k}=15$) over $100,000$ agents to simulate (a) Independent Cascade awareness take-up of municipal welfare/energy subsidies and (b) Friedkin–Johnsen peer-norm polarization on policy support/opposition.
- **Reason:** Models realistic incomplete welfare take-up and social norm amplification that atomistic models miss.
- **Scientific Reference:** DeGroot (1974); Friedkin & Johnsen (1990, `10.1080/0022250X.1990.9990069`); Kempe, Kleinberg, & Tardos (2003, `10.1145/956750.956769`).
- **Current Status:** `NOT IMPLEMENTED`.
- **Required Changes:** Add `src/societytwin/networks/{graph_gen.py, contagion.py}` and optional `network_diffusion` toggle in `ExperimentDefinition`.
- **Dependencies:** Task I1 (`household_id` cliques).
- **Estimated Difficulty:** Medium (`1 week`).
- **Expected Result:** Fast (`< 50 ms` CPU) network contagion dynamics with sensitivity bounds over peer susceptibility $\lambda \in [0, 0.5]$.
- **Validation Criteria:** Graph assortativity matches sociological homophily targets; reduces strictly to baseline model at $\lambda = 0$.

### Task A2: Multi-Horizon Dynamic Behavioural Adaptation ($t = 0, 1\text{m}, 6\text{m}, 12\text{m}$)
- **Description:** Generalize `semester_engine.py`'s discrete-time state transitions to household mobility and energy budgets, modeling habit inertia, dynamic Prospect Theory reference-price adaptation under inflation, and delayed pass/vehicle switching.
- **Reason:** Captures the well-established econometric divergence between short-run ($\epsilon \approx -0.25$) and long-run ($\epsilon \approx -0.55$) policy elasticities.
- **Scientific Reference:** Ben-Akiva & Lerman (1985); Goodwin, Dargay, & Hanly (2004, *Transport Reviews* dynamic elasticities).
- **Current Status:** `PROTOTYPE` (university semester engine only).
- **Required Changes:** Add `src/societytwin/dynamics/multi_horizon.py` coupling `transit_choice.py` across 4 quarterly steps.
- **Dependencies:** Tasks E3, I2.
- **Estimated Difficulty:** Medium–High (`1.5 weeks`).
- **Expected Result:** Time-indexed trajectory charts showing immediate shock vs. 12-month behavioral equilibration.
- **Validation Criteria:** Long-run simulated elasticity strictly exceeds short-run elasticity in magnitude ($|\epsilon_{12m}| > |\epsilon_{1m}|$) and matches multi-month ITS slope $\beta_3$.

### Task A3: Cross-Domain Cascading Simulation (YÖK/ÖSYM Placement $\rightarrow$ Student Migration $\rightarrow$ Municipal Housing & EGO Transit Demand)
- **Description:** Connect the nationwide 21,493-program ÖSYM Placement Simulator directly into the DuckDB Entity Graph so counterfactual university quota or foundation-tuition changes propagate out-of-province student inflows into Ankara/İstanbul district student populations, student *abonman* transit demand, and rental burden indices.
- **Reason:** Demonstrates the defining scientific capability of a multi-sector **Digital Society Twin** (inspired by Cambridge's *The World Avatar*).
- **Scientific Reference:** Akroyd et al. (2021); Nochta et al. (2021).
- **Current Status:** `NOT IMPLEMENTED` (subsystems currently siloed).
- **Required Changes:** Build cross-domain handoff pipeline in `src/societytwin/knowledge_graph/cascades.py` linking YÖK OD matrix (`yok_2021_ankara_od_flows.csv`) + placement outputs $\rightarrow$ Ankara student cohort weights $\rightarrow$ EGO corridor ridership.
- **Dependencies:** Tasks E3, I3.
- **Estimated Difficulty:** High (`2 weeks`).
- **Expected Result:** End-to-end multi-sector policy demonstration connecting national higher-education policy to municipal transport and housing impacts.
- **Validation Criteria:** Student inflow totals match YÖK Atlas inter-provincial OD conservation identities; paired CRN shock propagates deterministically across both domains with full uncertainty intervals.
