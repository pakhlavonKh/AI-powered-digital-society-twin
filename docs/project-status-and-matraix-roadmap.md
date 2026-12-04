# SocietyTwin Engineering Report: Completed Architecture, Verified Scores, Confidence Assessment, and Roadmap to MatrAIx-Grade Behavioral Simulation

- **Branch:** `feature/calibration-confidence-validation`
- **Date:** 2026-12-04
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
| **Overall Confidence Tier** | `PARTIAL_CALIBRATED` | **`0.685`** | Hard-capped below `CALIBRATED_EMPIRICAL` (`0.5 × Structural + 0.5 × Empirical`) until human survey & transcript panels exist |
| **Structural Integrity Score** | Validated | **`1.000`** | Deterministic accounting, invariants, Conformal math, SHA-256 ledger integrity, and fail-closed gates |
| **Empirical External Validation** | Partial | **`0.370`** | Official `41`-dataset TÜİK + `2` ÖSYM snapshots + `2` live provider runs; unscored `2026` pre-registrations add `0.00` |
| **Pillar 1 — TÜİK & ÖSYM Data Grounding** | `STRONG` | **`1.000`** | On-disk `41` TÜİK datasets (`458,058` rows, `670` indicators, `0` errors) + `2` ÖSYM SQLite snapshots |
| **Pillar 2 — Demographic Synthesis & Validation** | `VALIDATED_MARGINALS` | **`1.000`** | 81-province 2025 population (`pop-TR-2025-n10000-s42-b43eeb02`, `0` constraint violations across 4 tables) |
| **Pillar 3 — University Placement & Retention** | `PARTIAL_STRUCTURAL` | **`0.900`** | Gale–Shapley + Special sub-quotas + SMM + Conformal ready; `osym_verified=False`, synthetic candidate preferences/transcripts |
| **Pillar 4 — Survey & Behavioral (GPU LLM)** | `UNAVAILABLE_EMPIRICAL_GROUND_TRUTH` (`BLOCKED`) | **`0.400`** | `0.25` arch + `0.05` RTX 5060 bench (`BLOCKED`: Gate 4 all-44 `Brier=0.2769 > 0.25`) + `0.10` live runs (`2` live; `10` zero-call `matraix` placeholders excluded); `0.50` reserved for human truth |
| **Pillar 5 — Gates & Pre-Registration** | `READY_AWAITING_RELEASE` | **`0.700`** | `0.45` gates + `0.25` SHA-256 ledger (`5` ex-ante `2026` commitments: 2 ML + 3 naive baselines, `0` scored yet) + `0.00` scored |

- **Documented Scorecard Formula (`scoring_formula` exposed via API):**
  - `overall_readiness_score = 0.5 * structural_integrity_score + 0.5 * empirical_external_validation_score`
  - **Structural weights:** Data Grounding `0.28`, Demographic Marginals `0.22`, Placement DA/SMM Arch `0.20`, Survey Uncertainty/Gates Arch `0.15`, SHA-256 Pre-Reg Integrity `0.15`.
  - **Empirical weights:** Official TÜİK/ÖSYM Snapshots `0.25`, Verified ÖSYM + SMM (`0.20`), Human Transcript/Stated-Choice Panels (`0.25`), Live Provider Survey Runs (`0.20`, requiring `provider_calls > 0` / live transport), Post-Release Scored Pre-Registrations (`0.10`; unscored commitments earn `0.00`).

> **Academic Interpretation:** SocietyTwin separates verified **Structural Integrity (`1.000`)** from incomplete **Empirical External Validation (`0.370`)**, capping readiness at `PARTIAL_CALIBRATED` (`0.685`). Step 1 statistical hardening exposed two critical empirical boundaries that were previously overstated: (1) evaluated across **all 44 held-out items**, the Option-Logit QLoRA adapter reaches `81.82%` accuracy on synthetic-generator labels (`life_satisfaction` `7/12 = 58.33%`) yet fails Gate 4 (`Brier = 0.2769 > 0.25`, `release_decision = BLOCKED`); (2) in single-year `2025` province forecasting, naive `Cohort-Component Only` (`0.4538%` MAPE), `PrevGrowth` (`0.5559%`), and `LOCF` (`0.6699%`) outperform both ML residual models (`0.6794%` / `0.8052%`). Sections 5–7 detail how out-of-template evaluation, paired MatrAIx/TR experiments, and external human survey ingestion address these gaps.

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

### 3.2 Demographic Forecasting Backtest (`n = 81` Provinces: 2025 Single Origin & 2021–2025 Rolling Origins)

#### A. Held-Out `2025` Single-Origin Comparison (`2016–2023 Train → 2024 Calib → 2025 Test`, `alpha = 0.10`)

| Model / Baseline | MAE (Persons) | RMSE (Persons) | MAPE (%) | WAPE (%) | 90% PICP | MPIW (Rel. %) |
|---|---:|---:|---:|---:|---:|---:|
| **Cohort-Component Only (no ML residual)** | `3,519.4` | `8,132.9` | **`0.4538%`** | `0.3311%` | — | — |
| **Previous-Year Growth Persistence (`PrevGrowth`)** | **`3,223.9`** | **`5,130.1`** | `0.5559%` | **`0.3033%`** | — | — |
| **Last Observation Carried Forward (`LOCF`)** | `7,026.5` | `13,169.2` | `0.6699%` | `0.6611%` | — | — |
| **Cohort-Component + Ridge CQR** | `4,892.9` | `7,722.6` | `0.6794%` | `0.4603%` | `1.000` (`81/81`) | `51,221.8` (`6.529%`) |
| **Cohort-Component + LightGBM CQR** | `4,382.8` | `6,812.3` | `0.8052%` | `0.4124%` | `1.000` (`81/81`) | `46,608.5` (`5.224%`) |

- **Critical Diagnostic & Disclosure:**
  1. On `2025` point error, **all three simple baselines outperform both ML CQR models on MAPE** (`beats_locf_mape = false`, `beats_cc_only_mape = false`), and `PrevGrowth` achieves lower MAE and WAPE than Ridge/LightGBM.
  2. `2025` empirical PICP (`100.0%` vs `90.0%` target) stems from **wide intervals (`5.22%–6.53%`, ~6–11× typical province MAPE)** calibrated on a single post-shock year (`2024`); single calibration years violate exchangeability on annual series.
  3. **Non-Equivalent Vintage Context:** The published TÜİK official regional projection has `1.0519%` MAPE on `2025`, but uses a fixed earlier projection vintage rather than updated `t - 1` (`2024`) provincial headcounts; it is reported as reference context, not an equal-information head-to-head comparison. (Both CQR backends share the deterministic Cohort-Component age×sex carry-forward shares, giving `mean_age_sex_tvd = 0.011791`, `mean_age_sex_jsd = 0.000222`.)

#### B. Multi-Origin Rolling Backtest (`2021–2025`, `n = 81` Provinces per Origin)

| Origin (`test_year`) | Ridge MAPE | LightGBM MAPE | LOCF MAPE | PrevGrowth MAPE | CC-Only MAPE | Ridge PICP (`MPIW rel`) | LightGBM PICP (`MPIW rel`) |
|---|---:|---:|---:|---:|---:|---|---|
| **2021** | `1.0738%` | `1.3099%` | `1.1952%` | `1.3240%` | `1.1981%` | `0.963` (`6.467%`) | `0.951` (`6.150%`) |
| **2022** | `0.7475%` | `0.7289%` | `0.9030%` | `0.8245%` | `0.6178%` | `0.926` (`5.707%`) | `0.951` (`6.235%`) |
| **2023** *(earthquake shock)* | `1.7282%` | `1.4360%` | `1.8154%` | `1.7499%` | `1.6716%` | **`0.840`** (`4.611%`) | **`0.840`** (`4.429%`) |
| **2024** *(rebound year)* | `1.1529%` | `1.0553%` | `1.0341%` | `2.3384%` | `2.3985%` | `0.963` (`6.468%`) | `0.988` (`6.371%`) |
| **2025** | `0.6794%` | `0.8052%` | `0.6699%` | `0.5559%` | `0.4538%` | `1.000` (`6.529%`) | `1.000` (`5.224%`) |
| **5-Origin Mean** | **`1.0764%`** | **`1.0671%`** | `1.1235%` | `1.3585%` | `1.2680%` | `0.9383` (`5.956%`) | `0.9457` (`5.682%`) |

- Across `5` origins, **Ridge beats LOCF in `3/5` years (`LightGBM`: `2/5`)** and both beat `Cohort-Component Only` in **`2/5` years** (mean `CC_only` and `PrevGrowth` are penalized by the `2024` post-earthquake demographic rebound). The `2023` earthquake shock dropped both CQR models below nominal `0.90` coverage to **`0.8395`**, confirming finite-sample exchangeability limits under structural breaks.

### 3.3 University Placement & Retention Calibration Benchmarks
- **Ex-Ante Placement (`2021–2023 Train → 2024 Calib → 2025 Test`, Ankara Snapshot, `cohort_size = 240`, `192` matched / `144` ranked programs):**
  - **Cutoff Rank Conformal PICP:** **`90.97%`** (target `90.0%`, `coverage_gap = +0.0097`), `log10_MAE = 0.7318`, `Spearman r = 0.2508`.
  - **Fill-Rate Backtest (compressed cohort `240`):** `MAE = 0.2323`, `PICP = 75.0%` — reflects structural quota compression at small sample size (`240` synthetic applicants across `192` programs) and absence of real applicant preference logs.
- **Multi-Semester Student Retention (`cohort_size = 50`, `3` semesters, Powell SMM + Split Conformal):**
  - **Powell SMM Loss Reduction:** `0.007635 → 0.000205` (**`97.32%` reduction** in `46` evaluations).
  - **Retention Rate (`test`):** **`MAE = 0.000217`**, **`PICP = 100.0%`**, `MPIW = 0.00345`.
  - **Discrete Rare-Event Rates (`n=50`):** `dropout_rate` (`MAE = 0.0083`, `PICP = 58.3%`), `stop_out_rate` (`MAE = 0.0050`, `PICP = 75.0%`) due to small-cohort discrete quantization.

### 3.4 RTX 5060 GPU Compute & Live 4-bit QLoRA Benchmark (`Qwen/Qwen2.5-1.5B-Instruct`)
Executed on local hardware (`NVIDIA GeForce RTX 5060 Laptop GPU`, Compute Capability `12.0`, `8.55 GB VRAM`, CUDA `12.8`, PyTorch `2.11.0+cu128`), latest report archived at [`data/results/societytwin_local/gpu_benchmarks/latest.json`](../data/results/societytwin_local/gpu_benchmarks/latest.json):

- **Hardware GEMM Speed (`4096 × 4096`, refreshed report):**
  - `float32`: **`5.41 TFLOPS`** (`25.392 ms`) · `float16`: **`20.71 TFLOPS`** (`6.636 ms`) · `bfloat16`: **`26.41 TFLOPS`** (`5.205 ms`)
- **Experiment A (Baseline SFT-only, `253` train / `27` val, `max_seq_len=512`):** Next-token JSON loss alone converged (`train_loss=0.139`) and lowered Subgroup KL (`0.9138 -> 0.7621`), **but left choice accuracy at `25.93%`, `abstention=0.0`, `ECE=0.1560`, and triggered `release_decision: BLOCKED`**.
- **Experiment B (Option-Logit Cross-Entropy + Subgroup KL + Contrastive Abstention, `352` train / `88` val, `max_seq_len=768`, `440/440` Prefix-Trie supervised, `gradient_checkpointing=True`, `paged_adamw_8bit`, 3 epochs):**
  - **Peak VRAM (re-eval report):** **`5,080.58 MB`** · **Train Time (saved adapter run):** `846.725s` · **Re-Evaluation Elapsed:** `53.646s` · **Held-Out Eval (`n=44` all domains, disjoint `n=44` calib split):**
  - **Template Overlap & Reference Baselines:** `train_unique_prompts = 352`, `val_unique_prompts = 88`, **`exact_prompt_overlap = 0`**, **`skeleton_overlap = 50 / 85` (`58.82%` of numeric-stripped validation skeletons match training templates)**. Uniform $K=4$ Brier = `0.7500` ($K=4$ NLL = `1.3863`), Uniform $K=3$ Brier = `0.6667`, held-out majority label share = `22.73%`.

| Evaluation Regime (`Qwen2.5-1.5B-Instruct`) | Accuracy ↑ *(95% CI)* | NLL ↓ *(95% CI)* | Brier ↓ *(95% CI)* | ECE ↓ *(95% CI)* | Subgroup KL ↓ | Gate 4 / Status |
|---|---:|---:|---:|---:|---:|---|
| **Base `Qwen2.5-1.5B` (4-bit zero-shot, `n=44`)** | `25.00%` *(Wilson `[14.57%, 39.44%]`)* | `1.4844` | `0.8362` | `0.2920` | `0.9780` | Uncalibrated (`0%` abstain) |
| **Option-Logit QLoRA (`n=44` all domains)** | **`81.82%`** *(Wilson `[68.04%, 90.49%]`; boot `[70.45%, 93.18%]`)* | `0.5266` *(`[0.3325, 0.7565]`)* | `0.2761` *(`[0.1519, 0.4171]`)* | `0.0611` *(`[0.0523, 0.1797]`)* | **`0.0199`** | `+56.82 pp` acc, KL `-98.0%` |
| **Temp-Scaled QLoRA (`T=1.2737`, ALL `n=44`)** | `81.82%` | `0.5319` | **`0.2769`** | `0.0609` | `0.0199` | **`BLOCKED`** (`Brier 0.2769 > 0.25`) |
| *Diagnostic Subset: Decision Domains (`n=32`, ex-life_sat)* | *`[78.12%, 100.0%]`* | *`[0.1519, 0.7057]`* | *`0.1772` (`[0.0316, 0.3694]`)* | *`0.0782` (`[0.0473, 0.1821]`)* | — | *Diagnostic only; does NOT govern Gate 4* |

- **Per-Domain Held-Out Breakdown (`n=10–12` each, Base -> Option-Logit QLoRA, Wilson 95% CIs):**
  - `abstention_safety` (`n=10`): Accuracy `0.0%` -> **`100.0%`** (CI `[72.25%, 100.0%]`), Brier `0.8897` -> **`0.0013`**, KL `1.2663` -> **`0.0124`** *(deterministic rule inside synthetic generator)*
  - `transit_fare_policy` (`n=12`): Accuracy `33.33%` -> **`91.67%`** (CI `[64.61%, 98.51%]`), Brier `0.7625` -> **`0.1678`**, KL `0.9592` -> **`0.0265`**
  - `university_preference` (`n=10`): Accuracy `30.00%` -> **`80.00%`** (CI `[49.02%, 94.33%]`), Brier `0.7405` -> **`0.3597`**, KL `0.9542` -> **`0.0259`**
  - `life_satisfaction` (`n=12`, TÜİK aggregates): Accuracy `33.33%` -> **`58.33%`** (CI `[31.95%, 80.67%]`), Brier `0.9451` -> **`0.5436`**, ECE `0.3782` -> **`0.0426`**, KL `0.7323` -> **`0.0146`** *(7/12 correct; drives overall Brier `> 0.25`)*
- **Phase 4 Automated Gate Audit on Latest QLoRA Adapter (`release_decision = BLOCKED`, `4/5` applicable passed, `1` failed):**
  - **PASS** `attribute_adherence` (`law4736_adherence_rate = 1.00`, `missing_field_abstention_rate = 1.00 >= 0.85`)
  - **PASS** `paraphrase_sensitivity` (`max_option_shift = 0.0320 <= 0.05`, `max_tvd = 0.0320 <= 0.05`)
  - **PASS** `district_bias_ablation` (`TVD = 0.0070 <= 0.05`, `JSD = 0.000098 <= 0.03`)
  - **FAIL** `calibration_bounds` (**`n_eval = 44`**, `ECE = 0.0609 <= 0.08`, **`Brier = 0.2769 > 0.2500`** — failed across full held-out set even though decision-domain subset is `0.1772`)
  - **PASS** `baseline_comparison` (`vs_rule_jsd = 0.1145`, `vs_logit_jsd = 0.1732 <= 0.20`)
  - *(Note: `conformal_coverage` = `NOT_APPLICABLE` on discrete categorical logits; Conformal PICP runs in demographic & university studios.)*

### 3.5 Automated Test & Linter Verification (After Final Edits)
- **Python Backend Suite:** **`1,055 passed`, `22 skipped`**, `1 failed` inside the Windows AppContainer sandbox (`tests/unit/test_phase5_provisioning_and_reproducibility.py::test_provisioning_shell_script_verifies_sha256_and_fails_loudly_on_mismatch` failed in sandbox due to `bash.exe` DLL init `3221225794`, while `test_openapi_snapshot_matches_frontend_client` passed against the updated schema); running that test file directly on the host (`BypassSandbox: true`) **passed (`3 passed in 9.68s`)**.
- **Frontend Suite:** `tsc --noEmit` **clean** + **`18 / 18` Vitest suites (`141 / 141` tests passed)**, including regenerated [`frontend/openapi.json`](../frontend/openapi.json) and [`frontend/src/lib/api/schema.d.ts`](../frontend/src/lib/api/schema.d.ts). *(Playwright browser E2E checks `30 / 30` passed at the Phase 5/6 milestone prior to Step 1 and were not re-run in this pass.)*
- **Linter:** `ruff check` **passed cleanly (`All checks passed!`)** across all Step 1–3 modified Python modules and test files (`population/canonical.py`, `agents/multi_model.py`, `evaluation/paired_comparison.py`, `experiments/multi_model_lab.py`, `api/v2.py`, `gates.py`, `scorecard.py`, `corpus.py`, `qlora_trainer.py`, `cqr.py`, and Step 3 / Phase 4 tests).

### 3.6 Step 2 Out-of-Template Generalization & Controlled Probe Experiments (`0%` Skeleton Overlap)
To eliminate the `58.82%` template-skeleton overlap measured in Experiment B, [`corpus.py`](../src/societytwin/training/corpus.py) now implements three distinct phrasing families (`structured_card_v1`, natural prose `narrative_vignette_v2`, and `bullet_policy_brief_v3`), plus balanced `(domain × template_family)` disjoint calibration splits (`n_calib = 120`, `n_heldout = 120`, `30` per domain) and `27` controlled persona pairs. Also fixed a fail-open bug in [`gates.py`](../src/societytwin/validation/gates.py) so low-confidence wrong answers (`confidence <= 0.45`) never masquerade as explicit `ABSTAIN`.

| Experiment (`Qwen2.5-1.5B-Instruct`) | Train / Unseen Eval Templates | Skeleton Overlap | Accuracy *(95% CI)* | Bal. Acc / Macro-F1 | Post-T Brier / ECE | Abstention (`n=24`) | Gate Decision |
|---|---|---|---|---|---|---:|---|
| **Base 4-bit (OOT `v2+v3`, `n=120`)** | Zero-shot on `v2+v3` | — | `15.00%` *(`[9.70%, 22.47%]`)* | `20.20%` / `0.1131` | `0.9111` / `0.3459` *(raw)* | `0.00%` | Uncalibrated |
| **Step 1 Adapter (`v1`-only → OOT `v2+v3`, `n=120`)** | `v1` (`440`) → `v2+v3` (`120` eval) | **`0 / 186` (`0.0%`)** | **`51.67%`** *(`[42.81%, 60.42%]`)* | `45.23%` / `0.4152` | `0.6558` / `0.1506` *(`T=1.395`)* | **`20.83%`** *(Gate 1 `FAIL`)* | **`BLOCKED` (`3/5` pass)** |
| **Base 4-bit (`v3`, `n=120`)** | Zero-shot on `v3` | — | `26.67%` *(`[19.57%, 35.21%]`)* | `30.99%` / `0.1721` | `0.8759` / `0.2960` *(raw)* | `0.00%` | Uncalibrated |
| **Experiment C (`v1+v2` → Unseen `v3`, `n=120`)** | `v1+v2` (`360`) → `v3` (`120` eval) | **`0 / 177` (`0.0%`)** | **`65.00%`** *(`[56.12%, 72.95%]`)* | `51.12%` / `0.4974` | **`0.4441`** / `0.1305` *(`T=0.587`)* | **`50.00%`** *(Gate 1 `FAIL`)* | **`BLOCKED` (`1/5` pass)** |

- **What Changed Between Single-Template (`v1`-only) and Multi-Template (`v1+v2`) Training (`0%` Overlap):**
  - On `v1`-only adapter ([`out_of_template_latest.json`](../data/results/societytwin_local/gpu_benchmarks/out_of_template_latest.json)): `transit_fare_policy` transferred cleanly (`73.33%`, `macro_f1 = 0.7186`) and `life_satisfaction` held `63.33%` (`KL = 0.0230`), whereas `university_preference` (`50.00%`) and especially `abstention_safety` (`20.00%`, CI `[9.51%, 37.31%]`, Law 4736 `83.3%`, **`19` low-confidence non-ABSTAIN errors**) collapsed on natural/bulleted phrasings (`bullet_policy_brief_v3 = 65.00%`, `narrative_vignette_v2 = 38.33%`).
  - On Experiment C (`v1+v2` trained for `666.8s`, evaluated on strictly unseen `v3` in [`cross_template_latest.json`](../data/results/societytwin_local/gpu_benchmarks/cross_template_latest.json)): `v3` overall accuracy matched `v1`-only on `v3` (`65.00%`, Wilson `[56.12%, 72.95%]` vs `[52.36%, 75.83%]`), while **NLL on `v3` dropped `1.0678 → 0.7815`**, **Brier on `v3` dropped `0.5823 → 0.4441`**, and compared against `v1`-only's combined OOT (`v2+v3`) results, **`university_preference` rose `50.00% → 73.33%`**, **`transit_fare_policy` hit `80.00%` (`Brier = 0.2302`)**, **Law 4736 adherence reached `100%`**, and **unseen abstention rose `20.83% → 50.00%` (`low_confidence_non_abstain_count = 0`)**.
  - On the **`27` Controlled Persona Probe Pairs** (`54` items): multi-template training doubled contrastive abstention pass rate **`33.33% → 66.67%`** (`100%` on both `v1` and `v2`, `0%` on unseen `v3` `"[not disclosed in record]"` syntax) and raised irrelevant-district invariance **`88.89% → 100.0%` (`max_abs_shift = 0.0087`)**, while directional `Law 4736` strict pair argmax remained `0.0%` and Experiment C failed `4/5` gates (`attribute_adherence` `0.50`, `paraphrase_sensitivity` `0.0558`, `calibration_bounds`, `baseline_comparison` `JSD = 0.3113`).

### 3.7 Step 3 Paired MatrAIx × TR Multi-Model Simulation Lab (`v2` Integration & Live RTX 5060 Run)
Implemented a normalized cohort & behavioral agent evaluation workbench linking [`canonical.py`](../src/societytwin/population/canonical.py), [`multi_model.py`](../src/societytwin/agents/multi_model.py), [`paired_comparison.py`](../src/societytwin/evaluation/paired_comparison.py), and [`multi_model_lab.py`](../src/societytwin/experiments/multi_model_lab.py), exposed under `/api/v2/lab/*` ([`v2.py`](../src/societytwin/api/v2.py)) and rendered in [`MultiModelLabPanel.tsx`](../frontend/src/components/national/MultiModelLabPanel.tsx) inside `/validation`:

- **Strict Cohort & Non-Imputation Architecture:** `CanonicalPersona` and `build_cohort_profile` keep `tr_synthetic_ankara_v1` (`TR_SYNTHETIC`, `n=12`: `11/12` enriched income/car covariates, `1/12` incomplete, `0%` `district_code` & `behavioral_traits`) strictly separated from `matraix_reference_v1` (`MATRAIX_REFERENCE`, `n=8`: `0.0%` `age`/`car_ownership`/`household_income_try`/`urbanicity`, `25.0%` (`2/8`) `province_code`/`province_name`), forbidding mixed cohorts and never hallucinating missing TR covariates.
- **Explicit Failure vs. Abstention Contract:** In the offline sandbox live run (`seed=42`, persisted in [`step3_live_summary.json`](../data/results/societytwin_local/multi_model_lab/step3_live_summary.json)), external `foundation_llm_v1` reported `status="error"` (`8/8`, `12/12`) and disabled `matraix_persona_runtime` reported `status="provider_unavailable"` (`8/8`, `12/12`) — both recorded `abstention_rate = 0.0` and `n_paired = 0` so runtime failures never corrupt abstention metrics.
- **Scenario 1 — `ankara_transit_fare_hike_20pct` (`mlab_9f3db88b8e86`, `RTX 5060`):**
  - On `TR_SYNTHETIC` (`n=12`), all four offline engines abstained on the `1/12` (`8.33%`) incomplete persona (`abstention_disagreement = 0`). Multi-template `qlora_cross_v1` (`T=0.5874`, `289.68 ms`) agreed **`91.67%` (`Cohen's kappa = 0.6364`, `TVD = 0.1043`, `JSD = 0.0275`)** with `logit_v1` (`0.065 ms`), whereas single-template `qlora_tr_v1` (`T=1.2737`, `522.20 ms`) diverged to `41.67%` vs `logit_v1` (`kappa = 0.2000`, `TVD = 0.6079`, `JSD = 0.3280`) and `rule_v1` vs `logit_v1` agreed `58.33%` (`kappa = 0.3103`).
  - On `MATRAIX_REFERENCE` (`n=8`), `logit_v1`, `qlora_cross_v1`, and `qlora_tr_v1` abstained `100.0%` (`kappa = 1.0`), while `rule_v1` triggered Law 4736 `maintain_usage` on `3/8` senior-age records (`62.5%` abstention, `kappa = 0.0` vs `logit_v1`).
- **Scenario 2 — `municipal_concession_eligibility_v1` (`mlab_85e6b46b85d5`, unseen scenario domain):**
  - On `TR_SYNTHETIC` (`n=12`), `rule_v1` and `logit_v1` agreed **`100.0%` (`kappa = 1.0`, `TVD = 0.1940`, `JSD = 0.0502`)** with `0%` abstention. Meanwhile `qlora_tr_v1` over-abstained **`100.0%` (`12/12`, `0.0%` agreement)** on the unseen domain, whereas `qlora_cross_v1` abstained `16.67%` (`2/12`) and agreed `66.67%` with `logit_v1` and `rule_v1` (`TVD = 0.2724`, `JSD = 0.1311`).
- **Type 2 Cross-Cohort Shift & Model Independence Audit:** Moving from `TR_SYNTHETIC` → `MATRAIX_REFERENCE` shifted abstention by **`+91.67 pp`** (`logit_v1`, `qlora_cross_v1`, `qlora_tr_v1`) on Scenario 1 (`rule_v1`: `+54.17 pp`) and **`+83.33 pp`** (`qlora_cross_v1`) / **`+25.00 pp`** (`logit_v1`) on Scenario 2 (`qlora_tr_v1`: `0.00 pp` due to `100%` baseline over-abstention). `model_independence` flagged shared backbones (`Qwen/Qwen2.5-1.5B-Instruct` for `{qlora_tr_v1, qlora_cross_v1}` and `openai/gpt-4o-mini` for `{foundation_llm_v1, matraix_persona_runtime}`) so prompt/adapter variants are never double-counted as independent model families, and all artifacts explicitly state `agreement_is_not_ground_truth = true`.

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

#### Stage C — Model Backbone & Hardware Sizing *(Only After Evaluation & Data Bottlenecks Are Resolved)*
| Environment | Recommended Model | Config | Expected Role |
|---|---|---|---|
| **Local Laptop (`RTX 5060 8 GB`)** | **`Qwen/Qwen2.5-3B-Instruct`** *(best fit in 8 GB)* | 4-bit NF4, `paged_adamw_8bit`, `gradient_checkpointing=True`, `batch=1, grad_accum=8`, `lora_r=32`, Option-KL custom loss | Evaluate capacity gain only once out-of-template and human-grounded eval splits can separate 1.5B vs 3B cleanly |
| **Cloud GPU (`A10G / L4 / RTX 4090 24 GB`, ~\$1–\$3/run)** | **`Qwen/Qwen2.5-7B-Instruct`** *(or Turkish-adapted **`Llama-3.1-8B-Instruct`**)* | 4-bit QLoRA + custom Option-KL + GRPO, `seq_len=1024`, `batch=4` | Scaled training on external survey microdata with local `vLLM` serving (`--enable-lora`, `--logprobs`) |

#### Stage D — Serving with Prediction-Powered Inference (PPI) + Mandatory Gate Approval
- Serve the trained adapter behind local **vLLM** or **Ollama** (`vllm_serving.json`), route via `NativeAsyncRouter`, and apply **PPI** whenever even a small empirical survey sample (`n = 50–200` real respondents) is available so any remaining LLM bias is mathematically corrected with valid confidence intervals.
- **Do not bypass gates:** Only promote the model to `"CALIBRATED_EMPIRICAL"` once **all 6 gates** in [`gates.py`](../src/societytwin/validation/gates.py) return **`APPROVED`** (`abstain >= 0.85`, `ECE <= 0.08`, `Brier <= 0.25`, `paraphrase_shift <= 0.05`, `district_ablation_tvd <= 0.05`, `PICP >= 1 - alpha`, `3-engine JSD <= 0.20`).

---

## 6. What Is Needed Next (Prioritized Backlog)

| Priority | Action Item | Concrete Goal / Status |
|---|---|---|
| **DONE (Step 1)** | Scientific rigor & scorecard audit (`scorecard.py`, `qlora_trainer.py`, `cqr.py`) | Gate 4 recomputed honestly on all 44 items (`BLOCKED`, Brier `0.2769`), Wilson/bootstrap 95% CIs + template overlap (`58.82%`) added, `2021–2025` rolling backtests + `LOCF`/`PrevGrowth`/`CC_only` baselines wired, `5` total `2026` pre-registrations (2 ML + 3 naive baselines) committed, unscored bonus removed (`scorecard = 0.685`). |
| **DONE (Step 2)** | Out-of-template corpus holdout & expanded evaluation (`corpus.py`, `qlora_trainer.py`, `gates.py`) | Built 3 non-overlapping phrasing families (`structured_card_v1`, `narrative_vignette_v2`, `bullet_policy_brief_v3`), `n=120` held-out + `n=120` disjoint OOT splits (`0%` skeleton overlap), `27` controlled probe pairs, balanced acc / macro-F1, and fixed Gate 1 `low_conf` abstention loophole; proved `v1`-only drops to `51.67%` (`20.8%` abstain) OOT and `v1+v2` improves Brier (`0.4441`) & unseen `v3` transfer (`65.00%`, `50.0%` abstain) while remaining `BLOCKED`. |
| **DONE (Step 3)** | Paired MatrAIx × TR Multi-Model Simulation Lab (`v2` integration) | Built `CanonicalPersona` (`canonical.py`), `BehavioralAgent` adapters (`multi_model.py`), pairwise/cross-cohort metrics (`paired_comparison.py`), reproducible runner (`multi_model_lab.py`), `/api/v2/lab/*` API, and `/validation` Multi-Model Lab UI; executed paired RTX 5060 runs (`mlab_9f3db88b8e86`, `mlab_85e6b46b85d5`) exposing unseen-domain over-abstention (`qlora_tr_v1` `100%` vs `qlora_cross_v1` `16.67%`), `91.67%` `qlora_cross_v1`–`logit_v1` transit agreement (`kappa = 0.6364`), and explicit backbone-correlation & non-ground-truth guardrails. |
| **NEXT (Step 4)** | External human survey & institutional transcript data | Ingest licensed **WVS Wave 7 / EVS / TÜİK Life Satisfaction microdata**, university transcript retention panels, and verified ÖSYM checksums (`osym_verified=True`), plus score `2026` pre-registrations after official release — required to unlock `CALIBRATED_EMPIRICAL`. |
| **DEFERRED (Step 5)** | Scale Option-Logit QLoRA to **`Qwen2.5-3B` / `7B`** | Only run after Steps 2–4 create an evaluation suite capable of distinguishing larger models without template memorization. |

---

## 7. How to Present This Project (Defensible Academic & Technical Claims)

### 7.1 Lead With Epistemic Honesty
SocietyTwin separates **structural integrity** (deterministic accounting, Gale–Shapley invariants, fail-closed validation gates, SHA-256 tamper evidence) from **empirical validity** (agreement with external human choices). The scorecard reports this split explicitly (**`1.000`** structural vs **`0.370`** empirical external) and holds readiness at **`PARTIAL_CALIBRATED` (`0.685`)** because external human survey microdata and student transcript panels remain `UNAVAILABLE`.

The behavioral experiment is a disciplined before-and-after rather than a hype claim:
- **Baseline SFT (`Experiment A`) was `BLOCKED`:** `25.93%` accuracy on `27` validation examples, `0%` abstention, `ECE = 0.1560`; temperature scaling mainly flattened probabilities rather than improving predictions.
- **Option-Logit QLoRA (`Experiment B`) improved benchmark accuracy on same-template generator labels (`81.82%` on `n=44`) yet failed zero-overlap out-of-template transfer (`Experiment C` also `BLOCKED`):** On `0%` skeleton overlap (`v2+v3`, `n=120`), the `v1`-only adapter dropped to `51.67%` accuracy and `20.83%` abstention; adding `v2` in training (`Experiment C → unseen v3`, `n=120`) lifted `university_preference` (`73.33%`), cut Brier (`0.5823 → 0.4441`), and hit `100%` irrelevant-attribute invariance while still leaving unseen missingness syntax at `50.0%` and gates `BLOCKED`.

### 7.2 What the Gate, Overlap & Out-of-Template Numbers Actually Show
- **All-44 Gate 4 Outcome:** Across all `44` held-out items, temperature-scaled ECE is `0.0609` (`<= 0.08`, within bootstrap noise `[0.0523, 0.1797]`) while **Brier is `0.2769` (`> 0.25`)**, so **`calibration_bounds` FAILS and `release_decision = BLOCKED` (`4/5` applicable gates passed)**. A diagnostic breakdown on the `32` decision-domain items yields `Brier = 0.1772` and `ECE = 0.0782`, driven lower by excluding `life_satisfaction` (`7/12 = 58.33%` correct, Brier `0.5436`), and does **not** override Gate 4.
- **What Step 2 Out-of-Template (`0%` Overlap) Exposed:** When evaluated on unseen wording families without verbatim `"CarOwnership=unavailable"` strings, `v1`-only `abstention_safety` fell from `100.0%` to **`20.83%`** (exposing a `gates.py` bug where low-confidence guesses previously counted as abstentions) and even two-family training (`v1+v2 → unseen v3`) reached only `50.0%` abstention (`BLOCKED`). High same-template abstention therefore measured template memorization, **not** human-grade semantic generalization.

### 7.3 Demographic Forecasting: Multi-Origin Reality vs. Single-Origin Promises
- On `2025` alone (`n=81` provinces), Ridge (`0.6794%` MAPE) and LightGBM (`0.8052%`) appear close to TÜİK's fixed-vintage regional projection (`1.0519%`), **but simple zero-tuning baselines — `Cohort-Component Only` (`0.4538%`), `PrevGrowth` (`0.5559%`), and `LOCF` (`0.6699%`) — beat both ML residual models on `2025` MAPE**. Because TÜİK's published projection used an earlier vintage without updated `2024` headcounts, it is context rather than an equal-information benchmark.
- Across `2021–2025` rolling origins, Ridge beats `LOCF` in `3/5` origins (`1.0764%` vs `1.1235%` mean MAPE) and LightGBM beats `LOCF` in `2/5` (`1.0671%` mean MAPE). Meanwhile `2025` `100.0%` PICP came from wide `5.22%–6.53%` intervals fit on a single anomalous `2024` calibration year, whereas during the `2023` earthquake shock both CQR models dropped to `0.8395` PICP. All five `2026` commitments (Ridge, LightGBM, LOCF, PrevGrowth, CC-Only) are pre-registered (`0` empirical bonus points until scored after official release).

### 7.4 Verified Engineering Claims Safe to Emphasize
- **TÜİK v2 Data Integrity:** `41` datasets rebuilt to `458,058` cells across `670` indicators with `0` rejected rows, `0` conflicting duplicate keys, and `0` wide mismatches.
- **Placement Architecture vs. Behavioral Fidelity:** Candidate-proposing Gale–Shapley Deferred Acceptance passes deterministic seat-conservation, individual-rationality, and no-justified-envy invariant proofs (`0` violations); at the same time, synthetic-preference rank correlation (`Spearman r = 0.2508` on `cohort=240`) shows allocation math is verified while student preference realism needs external survey data.
- **Retention & Uncertainty Engineering:** Powell SMM reduces simulator moment mismatch loss by `97.32%` on a `50`-student synthetic benchmark while rare discrete event intervals (`58.3%` dropout, `75.0%` stop-out PICP) are reported alongside `100%` aggregate retention PICP; `1,055` backend tests in sandbox (plus `3` host provisioning tests outside sandbox), `141` frontend Vitest unit tests, and `ruff` confirm regression safety.
- **Live 5-Minute Demo Flow:** Show (1) `Validation → Scorecard & Pre-Registration` (`0.685` score, `1.000` structural vs `0.370` empirical, exposed formula, `5` SHA-256 `2026` commitments including naive baselines), (2) `Behavioral Gates` (`BLOCKED` on both Baseline SFT and all-44 QLoRA `Brier = 0.2769`, highlighting why generator rules != human behavior), (3) `Multi-Model Lab (MatrAIx × TR)` (paired `Rule`/`Logit`/`QLoRA` disagreement, strict `TR_SYNTHETIC` vs `MATRAIX_REFERENCE` provenance separation, and shared-backbone correlation audit), (4) `Demographic Backtest` (rolling origins + `LOCF`/`PrevGrowth`/`CC_only` baselines + width/PICP tradeoff), and (5) `University Studio` (separation of DA invariants from preference-model uncertainty and 3-engine disagreement exploration).
