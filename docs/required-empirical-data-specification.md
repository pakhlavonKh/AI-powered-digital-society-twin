# SocietyTwin Empirical Data Acquisition & Readiness Specification (Step 4 Prerequisite Report)

- **Branch:** `feature/calibration-confidence-validation`
- **Date:** 2026-12-04
- **Companion Architecture & Status Report:** [`docs/project-status-and-matraix-roadmap.md`](./project-status-and-matraix-roadmap.md) · [`docs/benchmark_availability.md`](./benchmark_availability.md) · [`docs/sources.md`](./sources.md)

---

## 1. Executive Summary: Why Data Acquisition Is the Active Bottleneck

All software pipelines required for structural validity (`structural_integrity_score = 1.000`), QLoRA option-logit fine-tuning, CQR forecasting, Gale–Shapley placement verification, and Paired MatrAIx × TR Lab execution are implemented and passing verification.

However, the **Project Confidence Scorecard** ([`src/societytwin/validation/scorecard.py`](../src/societytwin/validation/scorecard.py#L252-L278)) intentionally caps the system at **`PARTIAL_CALIBRATED` (`overall_readiness_score = 0.685`)** because **`empirical_external_validation_score = 0.370`** and the required external human & official datasets are currently **`UNAVAILABLE`** on disk:

| Empirical Scorecard Component ([`scorecard.py`](../src/societytwin/validation/scorecard.py#L406-L412)) | Weight | Current Earned | Why Blocked Right Now | Exact External Data Needed to Unblock |
|---|---:|---:|---|---|
| `official_tuik_and_osym_snapshots` | `0.25` | **`0.25`** *(Met)* | — | Already present in [`data/raw/tuik_package/`](../data/raw/tuik_package/README.md) (`41` datasets) & [`data/processed/university/university.sqlite3`](../data/processed/university/osym-import-report.json). |
| `placement_smm_and_osym_verified` | `0.20` | **`0.12`** *(Partial)* | `any_osym_verified = False`; student preference data synthetic (`Spearman r = 0.2508`). | **Dataset D1:** Official **ÖSYM YKS Tercih Kılavuzu** ruleset manifest (`osym_verified=True`) + **Dataset D2:** Stated-choice applicant rank panel. |
| `human_student_transcript_and_stated_choice_panels` | `0.25` | **`0.00`** *(Blocked)* | Hard-coded `0.0` until real respondent/student files exist on disk. | **Dataset A/B:** Human microdata (**WVS Wave 7 Türkiye**, **EVS**, **TÜİK YMA**, or primary campus survey) + **Dataset C:** Institutional retention transcript panel. |
| `live_provider_survey_runs` | `0.20` | **`0.00–0.07`** | Needs completed live provider calls (`provider_calls > 0` / `transport="live"`) on non-trivial benchmark runs. | Configured API run (OpenAI/Gemini/vLLM) executed cleanly on held-out / empirical probes *(never substitutes for human truth)*. |
| `scored_preregistered_forecasts` | `0.10` | **`0.00`** *(Blocked)* | All `5` SHA-256 `2026` forecasts in [`preregistration.sqlite3`](../data/results/societytwin_local/preregistration.sqlite3) remain `"registered"`. | **Dataset E:** Official **2026 TÜİK ADNKS Province Population** CSV (published ~Feb `2027`) + **`2026` ÖSYM cutoffs**. |

> [!IMPORTANT]
> **Engineering Guardrail:** Writing ingestion code in Step 4 **does not change `0.685` or promote `tier` to `CALIBRATED_EMPIRICAL`**. Promotion is only allowed once **real external human/institutional files** are obtained legitimately by the team, placed on disk, ingested into `TR_EMPIRICAL`, and evaluated through all 6 failing-closed validation gates in [`gates.py`](../src/societytwin/validation/gates.py).

---

## 2. Prioritized Data Acquisition Checklist (Ordered by Feasibility Right Now)

### Priority 1 — Immediate Free Academic / Primary Collection *(Obtainable This Week)*

#### Dataset A1: World Values Survey (WVS) Wave 7 — Türkiye (2018) & Joint EVS/WVS (2017–2022)
- **What it solves:** Gives real individual-level Turkish human respondents (`TR_EMPIRICAL`, national sample `N ≈ 2,415` in WVS Wave 7 Türkiye) covering subjective well-being / life satisfaction, institutional trust, socioeconomic brackets, employment, education, region/urbanicity, and survey weights — enabling real **`life_satisfaction`** empirical grounding (`7/12 = 58.33%` was QLoRA's weakest synthetic domain in Step 1).
- **Exact Source:**
  - Portal: [`worldvaluessurvey.org`](https://www.worldvaluessurvey.org) → **Data and Documentation → Data Download → Wave 7 (2017–2022) → Turkey 2018** (CSV / Stata `.dta` / SPSS `.sav` + Turkey 2018 Codebook & Turkish Questionnaire).
  - Partner archive for European Values Study (EVS) & Joint EVS/WVS: **GESIS Data Archive** ([`gesis.org`](https://www.gesis.org), free academic registration).
- **Recommended Target Path:**
  - `data/raw/empirical/wvs_wave7_tr/WVS_Wave_7_Turkey_Csv.csv`
  - `data/raw/empirical/wvs_wave7_tr/codebook_and_questionnaire.pdf`
  - `data/raw/empirical/wvs_wave7_tr/source_manifest.yaml` *(fieldwork dates, weight column, license terms)*
- **Critical Non-Equivalence Caveat (Workstream G):** WVS 2018 reflects 2018 pre-pandemic national attitudes and general trust questions; **do not** present WVS institutional trust items as direct policy elasticity for a 2025/2026 Ankara bus fare hike. Use it strictly for `life_satisfaction` / attitudes benchmark + cross-wave empirical testing.

#### Dataset B: Primary Ethics-Approved Campus & Ankara Resident Policy Vignette Survey *(Best for Direct Thesis Demo)*
- **What it solves:** Neither WVS nor aggregate EGO tables measure how real Turkish university students and working-age commuters react to **Ankara public transit fare hikes**, **Law 4736 / student concession scenarios**, or **university tuition/preference trade-offs**. Even **`n = 150–300`** clean responses unlocks:
  1. Validated `TR_EMPIRICAL` evaluation in the [Multi-Model Lab](../src/societytwin/evaluation/paired_comparison.py) (`Rule` vs `Logit` vs `QLoRA` vs `Foundation LLM` vs **Real Humans**);
  2. Valid finite-sample **Prediction-Powered Inference (PPI)** de-biasing intervals combining synthetic LLM draws with the real respondents.
- **Exact Source:** Collected directly by the capstone team (Google Forms / Qualtrics / paper intake converted to UTF-8 CSV) under departmental/advisor ethics sign-off and KVKK anonymized opt-in consent.
- **Required Vignette Questions (1-to-1 Alignment With SocietyTwin Scenarios):**
  1. *Ankara Public Transit Scenario:* Standard fare +20% vignette (explicitly asking choice among `maintain_usage`, `reduce_optional_trips`, `switch_to_walk_or_bike`, `switch_to_private_car_or_taxi`, `ABSTAIN` / uncertain).
  2. *University Choice & Tuition Sensitivity Vignette:* Hypothetical `+30%` foundation-university tuition vs scholarship/public preference shift + rank-ordered factor importance (city, tuition/scholarship, cutoff prestige, commute).
  3. *Minimal Non-Identifying Covariates:* Only attributes listed in Section 3 (`age_group`, `sex`, `education_level`, `employment`, `province_name`, `income_band`, `car_ownership`, `concession_eligibility` such as `student_concession` or `65plus_free_law_4736`).
- **Recommended Target Path:**
  - `data/raw/empirical/campus_policy_survey_v1/responses_anonymized.csv`
  - `data/raw/empirical/campus_policy_survey_v1/questionnaire_tr_en.md`
  - `data/raw/empirical/campus_policy_survey_v1/consent_and_sampling_note.md`
- **Methodological Disclosure Required:** Explicitly label geographic scope (e.g., *Ankara campus convenience sample — NOT nationally representative of Türkiye*).

---

### Priority 2 — Institutional & Formal Microdata Requests *(2–6 Week Lead Time)*

#### Dataset A2: TÜİK Individual Microdata (`Mikro Veri` Request — Law No. 5429)
- **What it solves:** Provides high-coverage official Turkish respondent-level microdata for:
  1. **Yaşam Memnuniyeti Araştırması (YMA / Life Satisfaction Survey)** — official provincial/regional subjective well-being & public transit satisfaction ratings (`2003–2024`).
  2. **Hanehalkı Bütçe Araştırması (HBA / Household Budget Survey)** — actual household income quintiles, COICOP 07 transit expenditure shares, and private car ownership.
  3. **Hanehalkı İşgücü Araştırması (HİA / HLFS)** — joint age × sex × education × employment micro-records to upgrade NUTS-2 assumptions in national synthesis.
- **Exact Source:** [`tuik.gov.tr`](https://www.tuik.gov.tr) → **Veri Portalı / Mikro Veri Başvurusu** (requires university researcher petition + confidentiality commitment under Statistical Law No. 5429).
- **Recommended Target Path:** Keep in an access-controlled non-git-tracked folder (`data/raw/empirical/tuik_microdata/` — added to `.gitignore`), NEVER commit raw TÜİK microdata files to GitHub.

#### Dataset C: Institutional Anonymized Student Retention & Transcript Panel (`OBS` Export)
- **What it solves:** Unblocks empirical calibration of [`UtilityWeights`](../src/scenarios/university/models.py) inside the University Simulation Studio (dropout, stop-out, GPA progression, and tuition-aid impact across semesters, currently relying on `50`-student synthetic calibration targets).
- **Exact Source:** University Student Affairs / Registrar (`Öğrenci Bilgi Sistemi`) anonymized longitudinal export requested through faculty advisor.
- **Minimum Usable Size:** `>= 500` anonymized student-semester transitions across `>= 4` semesters (`semester_index`, `entry_score_band`, `program_cluster`, `scholarship_tier`, `tuition_band`, `semester_gpa_band`, `credits_attempted`, `outcome_status` in `{enrolled, graduated, stop_out, dropout}`).
- **Target Path:** `data/raw/empirical/university_retention_panel/retention_transitions_anonymized.csv` *(non-git-tracked)*.

#### Dataset D1 & D2: Official ÖSYM Kılavuz Verified Ruleset (`osym_verified = True`) + Applicant Stated-Preference Panel
- **What it solves:** Removes [`osym_verified = False`](../src/scenarios/schema.py#L149-L171) warnings and replaces synthetic rank correlation (`Spearman r = 0.2508`) with empirical applicant choice behavior:
  - **D1 (Ruleset Verification):** Audited encoding + SHA-256 checksum of official ÖSYM rules (score-type multipliers, OBP/prior-placement penalty coefficient `0.12 -> 0.06`, sub-quota overflow rules for `okul_birincisi`, `women_34_plus`, `earthquake_affected`, `sehit_gazi`, exact tie-break priority chain from `osym.gov.tr` *YKS Tercih Kılavuzu*).
  - **D2 (Preference Panel):** Ranked preference choices from real YKS candidates or high-school/dershane guidance survey records (`program_code_list`, `score_type`, `yks_rank`, `tuition_sensitivity`).
- **Target Path:** `data/raw/university/osym/osym_kilavuz_ruleset_verified.yaml` + `data/raw/empirical/yks_preference_panel/candidate_preferences_anonymized.csv`.

---

### Priority 3 — Scheduled External Releases *(Post-Publication Scoring Only)*

#### Dataset E: Official 2026 TÜİK ADNKS Province Population + 2026 ÖSYM Placement Outcomes
- **What it solves:** Scores all **`5` tamper-evident SHA-256 prospective `2026` forecasts** currently locked in [`preregistration.sqlite3`](../data/results/societytwin_local/preregistration.sqlite3) (`prereg_4aae8e44dd9e` LOCF, `prereg_ce49c54bcc99` PrevGrowth, `prereg_eb3e8fc4db3d` CC-Only, `prereg_d2dedbadd7e5` LightGBM CQR, `prereg_d86ed2128009` Ridge CQR), moving Pillar 5 (`scored_preregistered_forecasts = 0.10`) from `0.0` to scored.
- **Exact Timing & Format:**
  - TÜİK ADNKS 2026 provincial totals are published after year-end close (expected **Feb 2027**).
  - Exact matching format required by [`score_prospective_forecast`](../src/societytwin/validation/pre_registration.py#L233-L285): `81` rows matching `(metric_name="total_population", entity_id="01".."81")`.
- **Expected Schema:** `province_code,province_name,reference_year,total_population,source_url,release_date`

---

## 3. Canonical Schema Contract Every Human Microdata File Must Satisfy

To enter Step 4 cleanly via [`CanonicalPersona`](../src/societytwin/population/canonical.py#L36-L143) (`cohort_type="TR_EMPIRICAL"`), imported survey records must map explicitly without inventing unmeasured columns:

| Canonical Field Group | Accepted Exact Columns | Allowed Missing (`unavailable`)? | Required Provenance Notes |
|---|---|---|---|
| **Identifiers & Weights** | `respondent_id` *(pseudonymous hash, NOT TCKN/student ID)*, `analysis_weight` *(float `> 0`, default `1.0`)*, `stratum_id`, `fieldwork_year` | Missing `stratum_id` allowed; `respondent_id` & `fieldwork_year` **required** | Prevent respondent leakage across `train` / `calib` / `test`. |
| **Demographics** | `age` *(0–120)*, `age_group`, `sex`, `marital_status`, `education_level`, `region`, `province_code` *(`01`–`81`)*, `province_name`, `district_code` | **Yes** — leave blank/null; importer sets `AttributeStatus = "unavailable"` | Never silently impute missing `province_code` or `age`. |
| **Socioeconomics** | `employment`, `income_band`, `income_quintile` *(1–5)*, `household_income_try`, `household_type`, `urbanicity`, `car_ownership` *(bool)*, `concession_eligibility` | **Yes** — blank values trigger genuine missingness / `ABSTAIN` testing | Explicitly record TL reference year/month for income bands due to CPI inflation. |
| **Attitudes / Behavioral** | `price_sensitivity` *([0,1])*, `risk_aversion` *([0,1])*, `institutional_trust` *([0,1])*, `environmental_concern` *([0,1])* | **Yes** — must preserve original raw question code in `unmapped_fields` | Document exact rescaling formula from survey Likert scale to `[0, 1]`. |
| **Outcome Target** | `scenario_id`, `observed_or_stated_choice`, `evidence_type` *(`"survey_response"` vs `"observed_behavior"`)*, `raw_response_label` | Optional if record is marginal-only; **required** for behavioral benchmarking | Preserves explicit distinction between stated survey intention and physical action ([`benchmark_availability.md`](./benchmark_availability.md#L34-L42)). |

---

## 4. Strict KVKK, Ethics & Validation Hard-Blocks (Do Not Violate)

Before placing or ingesting any file into `data/raw/empirical/`, verify all five checks enforced across [`corpus.py`](../src/societytwin/training/corpus.py#L22-L38) and Workstream G (`Media Spec §10`):

1. **Zero Direct Identifiers:** Input CSVs **MUST NOT** contain names, `tc_kimlik_no`, student numbers, phone numbers (`+905...`), email addresses, IP addresses, or street addresses. (`corpus.py` automatically aborts with `KVKKComplianceError` if 11-digit TCKN patterns, emails, or TR phone numbers appear).
2. **Zero Special-Category Sensitive Attributes (KVKK Art. 6):** Strip or omit `political_opinion`, `religious_belief`, `ethnic_origin`, `sect`, `biometric_id`, `genetic_id`, and `health_diagnosis` (`_SPECIAL_CATEGORY_KEYS`) unless explicitly cleared by institutional ethics approval and strictly excluded from persona prompts.
3. **Strict Temporal Cutoff Separation (`cutoff_year`):** Keep pre-`2025` training/calibration respondents strictly isolated from held-out `2025/2026` test respondents (`TemporalLeakageError` if mixed).
4. **Access Control & Git Hygiene:** Any licensed TÜİK microdata, registrar transcripts, or raw individual survey extracts must remain **git-ignored** locally (never committed to GitHub or external API payloads without explicit consent).
5. **Preserve Missing-Value Codes:** Keep survey refusal / `"don't know"` / `"bilmiyorum"` / `-1`..`-5` codes explicitly as unmapped or `unavailable` — never collapse non-response into majority categories.

---

## 5. Practical Recommendation for Your Project Defense Right Now

If your goal is to reach a defensible **empirical validation milestone quickly without waiting months for TÜİK or `2026` year-end releases**:
1. **This Week — Download WVS Wave 7 Türkiye (2018) CSV** (`worldvaluessurvey.org`) + **Run a short Ethics-Cleared Campus Vignette Survey (`n >= 150` Ankara university students + staff)** answering the exact `ankara_transit_fare_hike_20pct` and `university_preference` questions.
2. **In Parallel — Encode Official ÖSYM YKS Kılavuz Rules (`osym_verified = True`)** using official ÖSYM guide documents you can verify line-by-line against `src/scenarios/placement/`.
3. Once either (1) or (2) is saved locally, Step 4's ingestion pipeline can immediately bind `TR_EMPIRICAL` respondents into the Multi-Model Lab, calibrate QLoRA / PPI on real Turkish human choices, and verify real-world error bars transparently in [the Status & Roadmap Report](./project-status-and-matraix-roadmap.md).
