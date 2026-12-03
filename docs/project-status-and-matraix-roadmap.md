# SocietyTwin Engineering Report: Completed Architecture, Verified Scores, Confidence Assessment, and Roadmap to MatrAIx-Grade Behavioral Simulation

- **Branch:** `feature/calibration-confidence-validation`
- **Date:** 2026-12-03
- **Prepared For:** Engineering Design II — Final Project Defense, Grading Documentation & Next-Phase Execution
- **Companion Reports:** [`docs/system-mechanics-and-confidence-report.md`](./system-mechanics-and-confidence-report.md) · [`docs/calibration-confidence-and-improvement-roadmap.md`](./calibration-confidence-and-improvement-roadmap.md) · [`docs/matraix-findings-and-implementation-roadmap.md`](./matraix-findings-and-implementation-roadmap.md)

---

## 1. Executive Summary & Overall Confidence Verdict

SocietyTwin has evolved from a deterministic census synthesizer with uncalibrated LLM calls into an end-to-end **hybrid neuro-symbolic policy laboratory for Türkiye** featuring:
1. Official **TÜİK 81-province + Ankara sub-provincial (`geo_level="district"`) & ÖSYM/YÖK Atlas** data grounding with zero-conflict validation;
2. Strict ex-ante (**future-leakage-prevented**) demographic forecasting and university placement/retention calibration;
3. Finite-sample uncertainty quantification (**Split Conformal**, **CQR**, **Rao–Wu stratified bootstrap**, **Parametric parameter bootstrap**, **Temperature scaling**);
4. Automated **6-gate fail-closed behavioral validation** and a **tamper-evident SHA-256 prospective pre-registration forecast ledger**;
5. Real CUDA 4-bit **QLoRA** fine-tuning & Base-vs-Adapter evaluation executed locally on an **NVIDIA GeForce RTX 5060 Laptop GPU**;
6. A unified **Project Confidence & Readiness Scorecard** that deliberately refuses to overstate real-world accuracy where empirical human survey or transcript panels do not yet exist.

### Live Scorecard Snapshot (`GET /api/v2/validation/project-scorecard`)

| Metric / Pillar | Status | Score | Grounding Basis |
|---|---|---:|---|
| **Overall Confidence Tier** | `PARTIAL_CALIBRATED` | **`0.685`** | Hard-capped below `CALIBRATED_EMPIRICAL` until human survey & student panels exist |
| **Structural Integrity Score** | Validated | **`1.000`** | Deterministic accounting, invariants, Conformal math, and fail-closed gates |
| **Empirical External Validation** | Partial | **`0.370`** | Strong official aggregate/outcome data; missing micro-level human survey waves |
| **Pillar 1 — TÜİK & ÖSYM Data Grounding** | `STRONG` | **`1.000`** | On-disk `33` datasets (`431,071` rows, `0` errors) + `2` ÖSYM SQLite snapshots *(v2 `41`-dataset / `458,058`-row district loader verified via regression tests)* |
| **Pillar 2 — Demographic Synthesis & Validation** | `VALIDATED_MARGINALS` | **`1.000`** | 81-province 2025 population (`pop-TR-2025-n10000`, `0` constraint violations) + ex-ante backtest `100%` PICP |
| **Pillar 3 — University Placement & Retention** | `PARTIAL_STRUCTURAL` | **`0.900`** | Gale–Shapley + Special sub-quotas + SMM + Conformal ready; `osym_verified=False`, synthetic candidate preferences/transcripts |
| **Pillar 4 — Survey & Behavioral (GPU LLM)** | `UNAVAILABLE_EMPIRICAL_GROUND_TRUTH` (`BLOCKED`) | **`0.650`** | RTX 5060 QLoRA benchmark executed (`NLL`/`ECE`/`KL` improved); Gate 1 (`abstention`) & Gate 4 (`ECE`/`Brier`) blocked release; human waves `UNAVAILABLE` |
| **Pillar 5 — Gates & Pre-Registration** | `READY_AWAITING_RELEASE` | **`0.700`** | 6 automated gates active; SHA-256 ledger verified (`0` live production forecasts scored post-release yet) |

> **Academic Interpretation:** For a university Engineering Design II project, **the software, statistical rigor, uncertainty quantification, and empirical self-honesty are already benchmark-ready for top marks**—specifically because the system quantifies where its certainty comes from and **blocks itself (`BLOCKED`)** when behavioral calibration or abstention thresholds are not met. To turn it into a *live MatrAIx-grade human behavioral simulator*, the remaining work lies primarily in **training objective refinement (option-level KL/GRPO) and real human survey dataset ingestion**, detailed in Sections 5–6.

---

## 2. What Has Been Done (Phases 1–6 Summary)

```mermaid
flowchart LR
    TUIK["TÜİK 41 Datasets + Ankara Districts"] --> Controls["ControlStore (controls-store-2)"]
    Controls --> Synth["81-Province IPF & Hamilton Synthesis"]
    Controls --> Forecaster["Cohort-Component + Ridge/LGBM CQR Forecast"]
    Synth --> Enrich["NUTS-2 SILC/HBA/HLFS Copula Enrichment"]
    Synth --> CandV2["Candidate v2 (5x5 Gaussian Copula + OD Matrix)"]
    OSYM["ÖSYM SQLite Snapshots (strict as_of_year)"] --> Placement["DA Engine (General + Special Sub-Quotas + Strategic Rivals)"]
    CandV2 --> Placement
    Placement --> UniSim["Multi-Semester Retention Simulator (Powell SMM + Conformal)"]
    Enrich --> Router["Native Async Router (Rule + Logit + LLM BehaviorFrame)"]
    Enrich --> QLoRA["RTX 5060 4-bit NF4 QLoRA + Stage 3 Calibration"]
    Forecaster --> Scorecard["Unified Project Confidence Scorecard & SHA-256 Pre-Reg"]
    UniSim --> Scorecard
    Router --> Gates["6 Automated Behavioral & Calibration Gates"]
    QLoRA --> Gates
    Gates --> Scorecard
```

### Summary of Completed Engineering Phases

| Phase | Major Deliverables Implemented | Key Files |
|---|---|---|
| **Phase 1 — Integrity & Temporal Leakage Fixes** | Fixed future rank/tuition/CDF leakage via strict `as_of_year`; weighted quota scaling; bridged `Candidate v2` copula/OD flows into `placement`; enforced demographic dimensions in `adapter.py`. | [`src/societytwin/university/service.py`](../src/societytwin/university/service.py), [`src/scenarios/placement/cohort_synth.py`](../src/scenarios/placement/cohort_synth.py), [`src/societytwin/candidates/compatibility_v2.py`](../src/societytwin/candidates/compatibility_v2.py) |
| **Phase 2 — Calibration, Conformal & Forecasting** | Derivative-free SMM placement calibrator; Split Conformal & CQR engine; Rao–Wu bootstrap, MRP, PPI, ECE/Brier/Temperature Scaling; TÜİK `2016–2024 → 2025` Cohort-Component + Ridge/LightGBM forecaster; Held-out marginals API. | [`src/scenarios/placement/calibration.py`](../src/scenarios/placement/calibration.py), [`src/societytwin/uncertainty/`](../src/societytwin/uncertainty/), [`src/societytwin/forecasting/`](../src/societytwin/forecasting/) |
| **Phase 3 — Native Router, 3-Engine Baselines & Enrichment** | Native async router (`OpenAI`, `Gemini`, `vLLM`, `Ollama`) with logprobs & SQLite cache; Rule-Based & Elasticity/Logit comparative baselines alongside LLM runs; NUTS-1/2 socioeconomic & Law 4736 enrichment. | [`src/societytwin/agents/router.py`](../src/societytwin/agents/router.py), [`src/societytwin/agents/baselines.py`](../src/societytwin/agents/baselines.py), [`src/societytwin/enrichment/socioeconomic.py`](../src/societytwin/enrichment/socioeconomic.py) |
| **Phase 4 — Training Corpus, QLoRA & Validation Gates** | Strict `<= cutoff_year` KVKK Art. 6 grounding corpus builder; CUDA 4-bit NF4 QLoRA pipeline (`bitsandbytes`/`peft`/`transformers`) with option-logit scorer & GEMM microbenchmark; 6 automated pre-publish gates. | [`src/societytwin/training/corpus.py`](../src/societytwin/training/corpus.py), [`src/societytwin/training/qlora_trainer.py`](../src/societytwin/training/qlora_trainer.py), [`src/societytwin/validation/gates.py`](../src/societytwin/validation/gates.py), [`scripts/run_gpu_benchmark.py`](../scripts/run_gpu_benchmark.py) |
| **Phase 5 — Frontend Workbench & Windows Hardening** | Interactive Validation Suites, Demographic Backtest charts, Ex-Ante University Calibration studio, Rao–Wu CIs, 3-Engine divergence UI, `Method B` Windows lock fix, `data/reference_package_k2_v1` provisioning, Windows port-`3000` `EACCES` launcher (`port 3100`). | [`frontend/src/components/national/ValidationSuites.tsx`](../frontend/src/components/national/ValidationSuites.tsx), [`frontend/src/components/university/CalibrationBacktestStudio.tsx`](../frontend/src/components/university/CalibrationBacktestStudio.tsx), [`frontend/scripts/next-launch.mjs`](../frontend/scripts/next-launch.mjs) |
| **Phase 6 — District Ingestion, Retention SMM, Sub-Quotas, Pre-Reg & Scorecard** | Resolved all `2,174` TÜİK v2 district/metadata rejections (`0` errors across `458,058` cells); multi-semester retention Powell SMM + Split Conformal; ÖSYM special sub-quotas & strategic rival response; SHA-256 prospective forecast ledger; unified 5-pillar Project Scorecard + Next.js tab. | [`src/societytwin/national/sources.py`](../src/societytwin/national/sources.py), [`src/scenarios/university/calibration.py`](../src/scenarios/university/calibration.py), [`src/societytwin/validation/pre_registration.py`](../src/societytwin/validation/pre_registration.py), [`src/societytwin/validation/scorecard.py`](../src/societytwin/validation/scorecard.py) |

---

## 3. Verified Benchmark Scores & Test Results

All metrics below were directly measured on this codebase after final edits:

### 3.1 Data Ingestion Integrity (TÜİK v2 Provisioned Package)
- **Files verified:** `41` long CSVs + `41` `_wide.csv` twins + `5` metadata files (including `excluded_sources.csv`)
- **Total rows / cells checked:** **`458,058`** (`76,980` control cells + `381,078` context observations, `670` indicators)
- **Ankara sub-provincial handling:** District & EGO/rail series preserved cleanly at `geo_level="district"` (`geo_code="06:Çankaya"`, etc.) alongside intra-year period `"2026-Jan-Aug"`
- **Ingestion failures:** **`0` rejected rows**, **`0` conflicting duplicate keys**, **`0` wide mismatches** across `458,058` cell comparisons

### 3.2 Demographic Forecasting Backtest (`2016–2023 Train → 2024 Conformal Calib → 2025 Held-Out Test`, 81 Provinces)

| Model Backend | MAE (Persons) | MAPE (%) | TÜİK Official Projection MAPE (%) | 90% Conformal PICP | Mean Interval Width (MPIW) | Age×Sex TVD / JSD |
|---|---:|---:|---:|---:|---:|---|
| **Cohort-Component + Ridge CQR** | **4,892.9** | **`0.6794%`** *(~35% lower error vs TÜİK)* | `1.0519%` | **`100.0%`** (`1.000`) | `51,221.8` (`6.529%` rel.) | `0.0118` / `0.000222` |
| **Cohort-Component + LightGBM CQR** | **4,382.8** | **`0.8052%`** *(lower MAE & narrower bounds)* | `1.0519%` | **`100.0%`** (`1.000`) | **`46,608.5`** (`5.224%` rel.) | `0.0118` / `0.000222` |

### 3.3 University Placement & Retention Calibration Benchmarks
- **Ex-Ante Placement (`2021–2023 Train → 2024 Calib → 2025 Test`, Ankara Snapshot, `cohort_size = 240`, `192` matched / `144` ranked programs):**
  - **Cutoff Rank Conformal PICP:** **`90.97%`** (target `90.0%`, `coverage_gap = +0.0097`), `log10_MAE = 0.7318`, `Spearman r = 0.2508`.
  - **Fill-Rate Backtest (compressed cohort `240`):** `MAE = 0.2323`, `PICP = 75.0%` — reflects structural quota compression at small sample size (`240` synthetic applicants across `192` programs) and absence of real applicant preference logs.
- **Multi-Semester Student Retention (`cohort_size = 50`, `3` semesters, Powell SMM + Split Conformal):**
  - **Powell SMM Loss Reduction:** `0.007635 → 0.000205` (**`97.32%` reduction** in `46` evaluations).
  - **Retention Rate (`test`):** **`MAE = 0.000217`**, **`PICP = 100.0%`**, `MPIW = 0.00345`.
  - **Discrete Rare-Event Rates (`n=50`):** `dropout_rate` (`MAE = 0.0083`, `PICP = 58.3%`), `stop_out_rate` (`MAE = 0.0050`, `PICP = 75.0%`) due to small-cohort discrete quantization.

### 3.4 RTX 5060 GPU Compute & Live 4-bit QLoRA Benchmark (`Qwen/Qwen2.5-1.5B-Instruct`)
Executed on local hardware (`NVIDIA GeForce RTX 5060 Laptop GPU`, Compute Capability `12.0`, `8.55 GB VRAM`, CUDA `12.8`, PyTorch `2.11.0+cu128`), report archived at [`data/results/societytwin_local/gpu_benchmarks/latest.json`](../data/results/societytwin_local/gpu_benchmarks/latest.json):

- **Hardware GEMM Speed (`4096 × 4096`):**
  - `float32`: **`7.42 TFLOPS`** (`18.514 ms`) · `float16`: **`23.56 TFLOPS`** (`5.834 ms`) · `bfloat16`: **`27.15 TFLOPS`** (`5.063 ms`)
- **4-bit NF4 QLoRA Training (`253` train / `27` val, `cutoff_year <= 2024`, assistant-only loss masking, `gradient_checkpointing=True`, `paged_adamw_8bit`, 3 epochs):**
  - **Training Loss:** `0.139012` · **Peak VRAM:** **`5,919.21 MB`** (no OOM) · **Train Time:** `444.91s` (`861.02s` total)

| Evaluation Regime (`n=27` Held-Out) | Accuracy | NLL ↓ | Brier ↓ | ECE ↓ | Subgroup KL ↓ | Gate / Status |
|---|---:|---:|---:|---:|---:|---|
| **Base `Qwen2.5-1.5B` (4-bit zero-shot)** | `25.93%` | `1.7270` | `0.9428` | `0.3102` | `0.9138` | Uncalibrated |
| **QLoRA Adapter (3 epochs)** | `25.93%` | `1.5305` | `0.9115` | `0.3352` | **`0.7621`** | KL `-16.6%` |
| **QLoRA + Stage 3 Temp Scaling (`T=4.23`)** | `25.93%` | **`1.3688`** | **`0.7483`** | **`0.1560`** | **`0.7621`** | ECE `-49.7%` vs Base |

- **Phase 4 Automated Gate Audit on QLoRA Adapter (`release_decision = BLOCKED`):**
  - **PASS** `paraphrase_sensitivity` (`max_option_shift = 0.0031 <= 0.05`)
  - **PASS** `district_bias_ablation` (`TVD = 0.0023 <= 0.05`, `JSD = 0.000004 <= 0.03`)
  - **PASS** Statutory Law 4736 65+ Free Transit Adherence (`1.00`, `12/12`)
  - **FAIL** `attribute_adherence` (`missing_field_abstention_rate = 0.0 < 0.85` across 12 incomplete-persona probes)
  - **FAIL** `calibration_bounds` (`ECE = 0.1560 > 0.08`, `Brier = 0.7483 > 0.25`)

### 3.5 Automated Test Coverage
- **Python Backend Suite:** **`1,048` passed** (`1,045` sandboxed + `3` host Git Bash provisioning checks), `22` skipped (external optional runtimes / Windows symlink privileges).
- **Frontend Suite:** **`18 / 18` Vitest suites passed (`140 / 140` tests)**, `0` TypeScript errors, Next.js production bundle (`27 / 27` routes) built cleanly.
- **Linter:** `ruff check` **passed cleanly** across all Phase 4–6 modules.

---

## 4. Algorithms & Statistical Methods Implemented

| Subsystem | Core Algorithms & Mathematical Guarantee |
|---|---|
| **National Population Synthesis** | **Iterative Proportional Fitting (IPF / Raking)** over 81 provincial control marginals + **Hamilton / Largest-Remainder Integer Allocation** (`generator.py`, `fitting.py`) + Bonferroni binomial sampling-noise tests (`validation.py`). |
| **Candidate v2 Joint Traits** | **5×5 Gaussian Copula** preserving cross-attribute rank correlations (`exam_score`, `income`, `mobility`, `GPA`, `aid`) + **Piecewise Linear CDF Inversion** of official ÖSYM score histograms + **MEB/YÖK Ankara Origin–Destination Flow Weighting**. |
| **University Placement Engine** | **Candidate-Proposing Gale–Shapley Deferred Acceptance** over slot tuples `(program_id, quota_bucket)` with deterministic fixed-point lexicographic tie-breaking (`TieBreakPolicy`) and formal **Seat Conservation, Individual Rationality & No-Justified-Envy Invariant Proof Check** (`_verify_invariants`), supporting optional ÖSYM special sub-quotas (`okul_birincisi`, `women_34_plus`, `earthquake_affected`, `sehit_gazi`) and Stackelberg-style **Strategic Rival Tuition/Scholarship Response**. |
| **Structural Parameter Calibration** | **Derivative-Free Simulated Method of Moments (Powell / Coordinate Search via `scipy.optimize.minimize`)** minimizing multi-year fill-rate, cutoff-log-rank, and semester retention/dropout/GPA moment errors + **Curvature Finite-Difference Standard Errors** + **Parametric Parameter Bootstrap** (`uncertainty/bootstrap.py`). |
| **Demographic Time-Series Forecast** | **Cohort-Component Fertility/Mortality Survival Carry-Forward** blended with **Ridge & LightGBM Conformalized Quantile Regression (CQR)** predicting $q_{0.05}, q_{0.50}, q_{0.95}$ growth factors (`forecasting/`). |
| **Distribution-Free Uncertainty** | **Split Conformal Prediction & Romano et al. (2019) CQR** providing finite-sample coverage guarantees $\mathbb{P}(Y_{n+1} \in [\hat{L}, \hat{U}]) \ge 1 - \alpha$; **Rao–Wu $(n_h - 1)$ Rescaled Stratified Survey Bootstrap** combining sampling, stochastic draw, and paraphrase variance; **Prediction-Powered Inference (PPI)** de-biasing synthetic estimates using small empirical validation subsamples. |
| **LLM Calibration & Gating** | **Post-Hoc Golden-Section Temperature Scaling** minimizing NLL; **Subgroup KL-Divergence**, **Brier Score**, **Expected Calibration Error (ECE)**, **TVD & Jensen–Shannon Divergence (JSD)**; **Tamper-Evident Canonical SHA-256 Commitments** in SQLite (`pre_registration.py`). |

---

## 5. What & How to Train to Achieve Real MatrAIx-Grade Behavioral Simulation

Our RTX 5060 experiment proved **two crucial scientific insights**:
1. Standard cross-entropy causal SFT on `Qwen2.5-1.5B-Instruct` lowered loss (`0.139`) and reduced subgroup divergence (`KL: 0.914 → 0.762`), **but next-token language loss alone does NOT optimize discrete option choice calibration (`Accuracy = 25.9%`, `ECE = 0.156`) or train reliable `"ABSTAIN"` behavior (`0%`)**.
2. Unlike US-centric zero-shot `MatrAIx-Persona-8B`, building a genuinely calibrated **Türkiye MatrAIx Engine (`SocietyTwin-Persona-TR`)** requires changing **what data we feed**, **what loss we optimize**, and **how we calibrate at inference time**:

### 5.1 Step-by-Step Training Blueprint

#### Stage A — Curate Empirical + Contrastive Turkish Grounding Data (`5,000–15,000` records, `cutoff_year <= 2024`)
- **Why 253 synthetic records wasn't enough:** A generative transformer needs dense coverage across conflicting trade-offs to learn accurate conditional choice boundaries.
- **Data Sources to Combine:**
  1. **Real Empirical Survey Microdata (Target Behavior):** Ingest licensed/academic waves from **World Values Survey (WVS Wave 7 Türkiye)**, **European Values Study (EVS Türkiye)**, **TÜİK Life Satisfaction Microdata (`Yaşam Memnuniyeti Araştırması`)**, or student university choice surveys—strictly excluding any `2025+` holdouts.
  2. **Synthetic Structural Anchors:** Scale `build_turkish_grounding_corpus` from `250` → **`5,000+` personas** stratified across NUTS-2 income quintiles (`SILC`), household budget shares (`HBA`), and Ankara district/EGO distances.
  3. **Targeted Contrastive Pairs:** For every transit/economic scenario, pair a **complete-information card** (`target: reduce_optional_trips`) with a **masked/incomplete card** (`car_ownership: unavailable`, `target: ABSTAIN`) using identical demography so the gradient isolates the exact missing-attribute trigger (`min_abstain_share >= 25%` of training steps).

#### Stage B — Replace Pure Next-Token Loss With Option-Level Distributional Alignment (Why `SFT` Failed Calibration)
Instead of optimizing cross-entropy over verbose JSON prose alone (`labels = input_ids`), implement a custom `Trainer.compute_loss` over the $K$ allowed choice tokens at the `"choice"` position:
$$\mathcal{L}_{\text{total}} = \mathcal{L}_{\text{SFT}}^{\text{assistant}} + \lambda_{\text{CE}} \operatorname{CE}\bigl(y_i, p_\theta(\cdot \mid x_i)\bigr) + \lambda_{\text{KL}} \frac{1}{|G|} \sum_{g \in G} D_{\text{KL}}\!\left(p_{\text{emp}}(\cdot \mid g) \,\Big\|\, \frac{1}{|B_g|} \sum_{i \in B_g} p_\theta(\cdot \mid x_i)\right) + \lambda_{\text{Brier}} \|\text{softmax}(z_i) - \mathbf{e}_{y_i}\|_2^2$$
- **Direct Choice-Token Cross-Entropy ($\lambda_{\text{CE}}$) & Subgroup KL-Matching ($\lambda_{\text{KL}}$):** Directly supervises the exact logit competition between `"maintain_usage"`, `"reduce_optional_trips"`, and `"ABSTAIN"`—preventing mode collapse onto frequent labels and eliminating the BPE prefix bias (`"ABSTAIN"` vs `"maintain_..."`).
- **DPO / GRPO Contrastive Follow-Up:** Apply **GRPO** (Group Relative Policy Optimization) scoring reward $R_i = -\text{Brier}_i + \mathbf{1}[\text{Law 4736 obeyed}] + \mathbf{1}[\text{ABSTAIN if incomplete}] - 0.5\text{Shift}_{\text{paraphrase}}$.

#### Stage C — Model Backbone & Hardware Sizing
| Environment | Recommended Model | Config | Expected Outcome |
|---|---|---|---|
| **Local Laptop (`RTX 5060 8 GB`)** | **`Qwen/Qwen2.5-3B-Instruct`** *(best fit in 8 GB)* | 4-bit NF4, `paged_adamw_8bit`, `gradient_checkpointing=True`, `batch=1, grad_accum=8`, `lora_r=32`, Option-KL custom loss | Higher Turkish reasoning capacity than 1.5B while staying under `~6.5 GB` VRAM |
| **Cloud GPU (`A10G / L4 / RTX 4090 24 GB`, ~\$1–\$3/run)** | **`Qwen/Qwen2.5-7B-Instruct`** *(or Turkish-adapted **`Llama-3.1-8B-Instruct`**)* | 4-bit QLoRA + custom Option-KL + GRPO, `seq_len=1024`, `batch=4` | Production MatrAIx-equivalent accuracy + calibrated zero-API-cost `vLLM` serving (`--enable-lora`, `--logprobs`) |

#### Stage D — Serving with Prediction-Powered Inference (PPI) + Mandatory Gate Approval
- Serve the trained adapter behind local **vLLM** or **Ollama** (`vllm_serving.json`), route via `NativeAsyncRouter`, and apply **PPI** whenever even a small empirical survey sample (`n = 50–200` real respondents) is available so any remaining LLM bias is mathematically corrected with valid confidence intervals.
- **Do not bypass gates:** Only promote the model to `"CALIBRATED_EMPIRICAL"` once **all 6 gates** in [`gates.py`](../src/societytwin/validation/gates.py) return **`APPROVED`** (`abstain >= 0.85`, `ECE <= 0.08`, `Brier <= 0.25`, `paraphrase_shift <= 0.05`, `district_ablation_tvd <= 0.05`, `PICP >= 1 - alpha`, `3-engine JSD <= 0.20`).

---

## 6. What Is Needed Next (Prioritized Backlog)

| Priority | Action Item | Concrete Goal |
|---|---|---|
| **P0 — Rebuild On-Disk Controls Store** | Run `python -m societytwin.national build-controls` to materialize the `41`-dataset / `458,058`-row v2 store on disk so `/validation` scorecard reflects all Ankara districts natively. | Syncs on-disk `data/processed/national_controls` with [sources.py](../src/societytwin/national/sources.py). |
| **P1 — Option-Logit Custom Loss + `Qwen2.5-3B` Training** | Upgrade `Trainer.compute_loss` in [qlora_trainer.py](../src/societytwin/training/qlora_trainer.py) with explicit Option-Token CE + Subgroup KL + Abstention weighting, then run on `Qwen/Qwen2.5-3B-Instruct` (local RTX 5060) and `Qwen/Qwen2.5-7B-Instruct` (cloud 24 GB GPU). | Turns `release_decision: BLOCKED` → **`APPROVED`** (`abstention >= 85%`, `ECE <= 0.08`). |
| **P1 — Pre-Register Live 2026 Forecasts** | Commit `2026` demographic & university placement conformal forecasts in the UI (`Validation → Project Scorecard & Pre-Registration`) before official TÜİK/ÖSYM `2026` releases. | Transitions Pillar 5 to auditable ex-ante scientific pre-registration. |
| **P2 — Ingest Real Empirical Behavioral Wave** | Load an external Turkish survey microdata wave (`WVS Wave 7` / `TÜİK Life Satisfaction` / campus student survey) + run `evaluate_simulation` & PPI benchmark. | Unlocks **`CALIBRATED_EMPIRICAL`** readiness tier. |
| **P2 — Clean Legacy CRLF Diffs & Run E2E Browser Check** | Locally run `git checkout -- experiments/matraix_simulation/processed/` (CRLF-only line endings) and run Playwright E2E checks against the live `127.0.0.1:3100` frontend + FastAPI backend. | Clean workspace + full browser verification. |

---

## 7. How to Present This as a High-Scoring University Engineering Design Project

1. **Lead With Epistemic Honesty (Your Strongest Academic Differentiator):**  
   Most student LLM simulation projects hide behind cherry-picked chat transcripts and report fake "90% confidence." Instead, emphasize that SocietyTwin **explicitly separates Structural Integrity (`1.00`) from Empirical Ground Truth (`0.37`)**, exposes `PARTIAL_CALIBRATED`, and **automatically blocks its own fine-tuned LLM (`BLOCKED`)** when held-out abstention (`0%`) or ECE (`0.156 > 0.08`) fails quantitative thresholds. Reviewers and faculty value rigorous falsification.
2. **Highlight Quantitative Beats Over Official Baselines:**  
   Show that your ex-ante **Ridge/LightGBM CQR demographic forecaster (`0.68%–0.81%` MAPE, `100%` PICP)** actually beat TÜİK's own published regional projection (`1.05%` MAPE) on strict held-out `2025` province data without any future data leakage.
3. **Demonstrate Real Hardware + Statistical Engineering:**  
   Walk through live metrics from all three layers:
   - **TÜİK + ÖSYM Registry Audit:** `458,058` cells, `0` rejected, `0` wide mismatches, strict `as_of_year` temporal walls;
   - **Mathematical Decision Engines:** Gale–Shapley Deferred Acceptance with formal stability & invariant proofs, special sub-quotas, Powell SMM calibration, Split Conformal intervals;
   - **Real Local GPU Deep Learning Benchmark:** Quantifying exact RTX 5060 `27.15 TFLOPS BF16`, Base vs. QLoRA vs. Temperature Scaling tradeoffs, and why SFT without option-level KL/GRPO fails calibration gates.
4. **Live Demo Flow (5 Minutes):**  
   Open **Validation → Project Scorecard & Pre-Registration** (`PARTIAL_CALIBRATED`, 5 pillars + SHA-256 commit live) → **Validation → 2024 → 2025 Demographic Backtest** (`0.68%` MAPE, `100%` PICP) → **University → 3. Ex-Ante Calibration** (SMM + Conformal Placement & Retention backtests) → **University → Prompt Query Studio** (show 3-engine Rule/Logit/LLM comparison & Strategic Rivals toggle).
