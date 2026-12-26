# SocietyTwin: Full System Flow, Experiments, Training, and Confidence

**Repository snapshot reviewed:** 2026-12-23  
**Purpose:** explain the implemented system end to end, distinguish the parallel research tracks, summarize what has been trained and tested, and state exactly what each reported confidence or validation number means.

> **Bottom line:** SocietyTwin is a research workbench, not one end-to-end predictor. It combines a TÜİK-grounded synthetic resident population, an experimental synthetic university-applicant pipeline, deterministic placement and student-retention simulators, survey/scenario response backends, and a local QLoRA model research track. Some statistical margins and simulator parameters have been fitted or calibrated, and a local Qwen adapter has been fine-tuned. That does **not** establish accurate individual human behavior or a reliable nationwide forecast. Every result must be interpreted in the context of its evidence, target, year, model, and validation sample.

## 1. The system at a glance

```text
Official aggregate data and source metadata
    ├── TÜİK controls ──> national synthetic residents ──> validation
    │                                            └──> sampled cohort ──> persona
    │                                                                   └──> scenario/task
    │                                                                        └──> backend
    │                                                                             ├── stub/fake
    │                                                                             ├── statistical logit
    │                                                                             ├── local QLoRA
    │                                                                             ├── native hosted/local LLM
    │                                                                             ├── MatrAIx
    │                                                                             └── replay
    │                                                                                  └──> validated answers
    │                                                                                       └──> weighted analysis
    └── ÖSYM/YÖK/MEB evidence ──> experimental synthetic applicants
                                      └──> preference lists (Method A/B)
                                           └──> eligibility and seat allocation
                                                └──> placement results
                                                     └──> optional semester simulation
```

The same word “agent” can refer to different things in the repository. A resident or candidate record is synthetic data; a persona is a selected view of a record; an AI agent is a persona temporarily submitted to an LLM. University placement and retention are also “simulations,” but can run entirely through equations and rules without an LLM.

| System area | What it answers | Status / boundary |
|---|---|---|
| National population | “Can a synthetic record set reproduce selected official aggregate controls?” | Implemented; source-fit does not prove behavior or every joint distribution. |
| Survey/policy experiment | “What choices do these configured synthetic personas produce under this scenario and backend?” | Implemented with multiple backends; real-behavior validity is not established by synthetic responses. |
| Candidate V2 | “What synthetic applicant profiles and preference lists follow from these evidence transfers and assumptions?” | Experimental; useful for controlled sensitivity tests, not a representative applicant panel. |
| University placement | “Who gets a seat under this cohort, submitted preferences, catalog, and ruleset?” | Deterministic allocation is implemented; the configured rules/catalog are not a complete verified reproduction of ÖSYM. |
| University semester simulation | “How do simulated students respond over semesters under these utility parameters and accounting rules?” | Implemented as a separate model; parameters/equations need real-panel validation for predictive claims. |
| QLoRA model | “Can a locally fine-tuned model predict labelled choices on specified held-out prompt/domain samples?” | Training and benchmarks exist; the best out-of-template candidate is not promoted, and external validity is limited. |

The older [system mechanics report](system-mechanics-and-confidence-report.md) predates the QLoRA, SMM, and uncertainty work described here. This report supersedes its statements that no model has been trained and that only simple Wilson intervals exist.

## 2. Data and national synthetic residents

### 2.1 Sources and controls

The national population path reads normalized control tables built from official TÜİK aggregate statistics. The principal control dimensions are province × age band × sex (root), and province × sex margins for marital status, education, and settlement type. Province context indicators are kept as context, not silently assigned as individual attributes. Missing, suppressed, structurally unavailable, unknown, and true zero values are distinct.

The standard pipeline is:

1. **Load and audit sources.** Verify metadata, schemas, identifiers, reference periods, duplicates, checksums, and row accounting. The province package is local/ignored rather than a committed dataset; data availability depends on the local setup.
2. **Normalize controls.** Map source categories to SocietyTwin’s canonical categories and retain provenance and the source year/universe.
3. **Allocate synthetic records.** Use Hamilton/largest-remainder rounding to allocate a requested build size to control cells without changing the total record count.
4. **Fill attributes.** Use dependency-aware sampling and iterative proportional fitting (IPF) where the data provides compatible margins but not a full joint table. Education also uses age-eligibility structural zeros. Where fine-grained evidence is absent, assumptions or unknown values remain explicit.
5. **Weight records.** Rake population weights to supported control margins, subject to configured bounds.
6. **Validate and save.** Check hard constraints, source-fit, and provenance; write the population plus a manifest. Deterministic SHA-256-based random streams keyed by seed and attribute support reproducible builds.

The population can be large while each experiment remains bounded: a 100,000-record build does not mean 100,000 model calls. Cohort sampling offers seeded simple random, probability-proportional-to-size, and stratified methods. Persona construction decides which attributes are model-visible; it does not turn unavailable attributes into facts.

### 2.2 What population validation proves

Source-fit metrics include differences between generated and source distributions (for example TVD, JSD, SRMSE, maximum percentage-point error, and cell-level checks), plus hard-constraint and accounting checks. The reported national 100K build reproduces the selected 2025 population controls for all 81 provinces, with zero constraint violations and record shares within sampling tolerance.

This is a **construction check against the controls used to build the records**. It is not independent proof of:

- unsupplied higher-order relationships (for example the joint distribution of age, education, and marital status);
- attributes with no supported person-level source, such as individual income or employment status;
- representativeness of an applicant cohort;
- behavioral realism or an AI response’s accuracy.

Age calibration improved selected margins using a 2023 Eurostat age seed and a 2025 evaluation: the documented marital-status TVD moved from 0.3125 to 0.0109 and education TVD from 0.2051 to 0.0586 at N=100,000. These gains support those evaluated marginals, not every joint relationship or individual record.

See [national pipeline](national-pipeline.md), [statistical accuracy and validation](statistical-accuracy-and-validation.md), and the [empirical integration report](empirical-integration-and-calibration-report.md).

## 3. Candidate generation and university simulation

### 3.1 Candidate V2 is a separate, explicitly experimental pipeline

Candidate V2 models synthetic applicants, not a random sample of all residents. Its staged pipeline preserves manifests, input fingerprints, assumptions, and unknowns:

1. **Demographics (`demographics_v2`).** Transfers age/sex from YÖK new-entrant counts, province origin from MEB graduate counts, and selected education/status marginals from ÖSYM evidence. These are different source populations and are sampled independently; they do not establish an applicant-level joint distribution or mobility intention.
2. **Academic (`academic_v2`).** Converts adjacent national ÖSYM cumulative score thresholds into interval masses for TYT, SAY, EA, SÖZ, and DİL. It samples score-type availability using configured probabilities and maps a multivariate normal through a Gaussian copula/Cholesky factor and normal CDF to the empirical marginal interval. Within-bin scores are uniform by assumption. Unobserved tails, actual attendance, diploma/OBP distributions, exact official ranks, and empirical cross-score dependence remain unknown. The candidate configuration’s correlations and availability rates are experimental.
3. **Economic (`economic_v2`).** Adds an experimental low/middle/high resource category and annual TRY budget; configurations can use a uniform range or CPI-adjusted EUROSTUDENT VII priors. Category and budget are independent in the reference implementation and are not observed individual income. Household support, housing, and many costs stay unknown.
4. **Intelligence (`intelligence_v2`).** Creates four independent Beta(2,2)-like behavioral traits (median of three uniform draws), three randomly selected subject interests, and five priority weights via a logistic-normal draw followed by softmax. Conditional mode links some priorities to modeled budget/flexibility; the coefficients are configured assumptions, not estimated preferences.
5. **Optional survey transfer (`survey_v2`).** Can replace the default priorities with mapped answers from a bank of 100 archived **synthetic ChatGPT donor** records. The donor responses are resampled with candidate IDs and configured budget-band conditioning; they are not fresh model calls or human survey responses. Broad-field percentages are treated as constraints from an external study, not individual preference ground truth.
6. **Preference list (Method A).** Computes program utility from candidate priority weights and features such as subject affinity, affordability, home province, selectivity proxy, and language. Unknown features follow a declared missing-value policy; hard budget/compatibility filters and list-length/outside-option thresholds are applied. A deterministic tie policy ranks the remaining programs. It is sensitive to missing data and mapping assumptions.
7. **Method B.** Builds a candidate-specific, subject-balanced shortlist and prompt for ranking. The offline implementation returns a deterministic placeholder; an external MatrAIx runtime path exists. The Local QLoRA mode now ranks up to 24 shortlist programs by repeatedly scoring a finite choice among the remaining programs. It does not generate rationales, and the ordering is experimental and uncalibrated for applicant preferences.

Candidate V2 records and placement records have a compatibility adapter. The documented 1,000-row round-trip transferred 987/987 academic score/rank maps and 1,000/1,000 budgets; 209 of 860 scaled seats were filled in that integration check. These figures verify interface/data flow for that run, not applicant realism. The candidate design and assumptions are documented in [candidate population V2](candidate-population-v2.md) and its later [validation reports](ankara_candidate_validation_final_report.md).

### 3.2 Placement simulator: from list to assigned seat

The registry stores official program/catalog values where available; synthetic candidates, scores, preferences, and simulated outcomes are not official ÖSYM records. The common placement path:

1. selects a registry snapshot/year and synthetic cohort;
2. constructs or accepts preference lists;
3. audits each candidate-program pair for score type, modeled eligibility, known affordability, and program availability;
4. applies quota adjustments or overrides and, in some workbench flows, scales reported quotas to the small synthetic cohort;
5. runs candidate-proposing deferred acceptance (Gale–Shapley): each unplaced candidate proposes down their ranked list; each program holds the best candidates up to its seat capacity and rejects weaker proposals; rejected candidates continue;
6. checks capacity conservation, unique assignment, eligibility, and stability under the configured ordering; and
7. stores candidate-level assignments, capacity summaries, warnings, hashes, seeds, and scenario provenance for comparison.

The ranking order uses quantized score and configured tie-break rules. Current code supports special quota buckets in some rulesets, but general-only configurations are also used in experiments. The algorithm can be internally correct and stable while the ruleset remains a simplified hypothetical model. Official equivalence requires verified year-specific quotas, eligibility categories, special tracks, overflow, tie rules, dated catalogs, and individual preference data. National 2025/2026 records are local-only with reuse permission not confirmed; see [university dataset runbook](university-national-dataset.md) and [university validation](university-validation.md).

**Method A and the placement engine answer different questions:** Method A makes a ranked list from modeled utility; deferred acceptance allocates seats from that supplied list. A change in placement may come from preference assumptions, eligibility, quotas, tie-breaking, or the candidate pool; the final assignment alone cannot tell which assumption is empirically correct.

### 3.3 Multi-semester University Simulation

The separate semester simulator takes synthetic student records, courses, a ruleset, utility weights, and an intervention. It builds a strictly feasible action set—full/reduced enrollment, transfer, pause/stop-out, or withdrawal—then calculates utility from net cost, expected credits/GPA, time to degree, and personal factors. A numerically stabilized softmax converts utilities into action probabilities; seeded random draws select actions. The semester loop applies financial ledgers, course-seat/waitlist rules, attendance/stress and grading updates, GPA, progression, stop-out, dropout, transfer, and graduation.

The softmax probabilities are **model probabilities conditional on the configured utility weights and inputs**, not observed student probabilities unless those parameters are supported and externally calibrated. SMM calibration and parameter-uncertainty/conformal tools now exist for placement and retention tracks, but the measured targets and backtests are limited; they do not make every UI run empirically predictive. See [retention calibration](../src/scenarios/university/calibration.py), [placement calibration](../src/scenarios/placement/calibration.py), and the reports below.

### 3.4 Placement preference utility

The legacy behavioral preference model uses:

```text
utility(candidate, program) =
    beta_rank × prestige/rank feature
  - beta_cost(income band) × net tuition / cost scale
  + beta_home × same-province indicator
  + beta_fit × score/program fit
  + department-affinity term
  + evidence-based major-appeal term, when available
  + deterministic taste shock
```

Programs can be dropped for score mismatch, known unaffordability, unavailable program status, or utility below an outside-option threshold. Common Random Numbers (CRN) reuse the same candidate-program random taste shock across baseline and policy arms, reducing Monte Carlo noise in paired comparisons. Some coefficients are now fit by a bounded Simulated Method of Moments (SMM) procedure against historical fill/cutoff moments; others can remain preset/unidentifiable (especially cost when historical tuition is missing). Report calibration status with the specific run, not as a blanket guarantee.

## 4. How an experiment produces its answer

### 4.1 Request construction and answer validation

For a national experiment, the system builds a reviewed definition from scenario, task, answer options/schema, cohort, persona policy, model parameters, execution limits, and seed. It filters and samples the synthetic build; constructs a persona card and, where enabled, adds published contextual statistics. The prompt separates the persona/system message from the task/user message. The user message contains the hypothetical scenario, its parameters, the question, allowed options, and a requested JSON shape.

The selected backend returns either an answer or a structured error. SocietyTwin validates the response as JSON against the task schema and allowed option IDs; it does not infer a choice from arbitrary malformed prose. Valid/invalid status, model/provider, response metadata, attempts, token usage, estimated cost, cache status, and probability metadata are stored. Calls are bounded by reviewed call/token/cost controls. Cached replay reproduces the stored response; rerunning a live model is not guaranteed to be identical.

### 4.2 Backends (not interchangeable)

| Backend | What generates the answer | Interpretation |
|---|---|---|
| `stub` / MatrAIx `fake` / native fake | Deterministic hash-selected or fixture response | Pipeline test only; not AI inference and not behavioral evidence. |
| `calibrated_logit` | Rule anchor plus a multinomial-logit choice distribution using features and scenario shock | Deterministic statistical/mechanistic model; probabilities depend on its features and coefficients. |
| `local_qlora` | Loads a local adapter and scores allowed answer tokens using Prefix-Trie logits | Fine-tuned language model; supports structured single-choice tasks, not free-text tasks in this backend. |
| `native_async_live` | Hosted API or configured vLLM/Ollama endpoint; requests JSON and may collect option-token log-probabilities | Zero-shot or externally served model answer; model-version, prompt, and provider matter. |
| MatrAIx live | Isolated external MatrAIx PersonaJsonSurvey runtime and configured provider | Historical/optional integration; not the same as the native router or QLoRA path. |
| `replay` | Prior cached response | Exact reproduction of the recorded response, not a new inference. |

The New Experiment form keeps the execution choice to three workflows: **LLM** (hosted or local endpoint), **Local QLoRA**, and a **Deterministic Pipeline** (no AI). LLM runs use the native async router; local endpoints can use vLLM, Ollama, or another OpenAI-compatible server. Configure `SOCIETYTWIN_ENABLE_LIVE_EXECUTION=true` and the matching endpoint in the API server's environment: `VLLM_BASE_URL` (commonly `http://localhost:8000/v1`), `OLLAMA_BASE_URL` (commonly `http://localhost:11434/v1`), or `OPENAI_BASE_URL` for an OpenAI-compatible server. Restart the API server, then choose a model ID such as `vllm/<served-model>`, `ollama/<model-tag>`, or `openai/<served-model>`. The endpoint must be reachable from the API process (use the host/container network address rather than `localhost` when the API runs in a container); OpenAI-compatible endpoints also require a non-empty `OPENAI_API_KEY` setting.

Local QLoRA appears when the API reports a discovered adapter, lets the user choose among those adapters, and submits its `qlora/<adapter>` identifier. The University Query Studio offers the same adapter selection for baseline/policy applicant action scoring; its query compiler, placement calculations, and narrative remain deterministic. Candidate V2 Method B uses repeated finite-choice scoring to form a ranked shortlist. Neither simulation mode generates QLoRA rationales, and neither changes the deterministic placement allocator. The API checks adapter discovery and runtime dependencies before execution.

For closed-choice tasks, local QLoRA and native router paths can produce a probability for each allowed option. The selected choice is either the highest-probability option or a seed-controlled draw from the probability vector, depending on sampling temperature/settings. A live hosted model may not expose complete option probabilities; if so, a single JSON choice is not a calibrated distribution.

### 4.3 Aggregation

Only valid responses enter the main estimates. Each response is weighted by the synthetic record’s population weight divided by its sample inclusion probability, then adjusted for repetitions. The result is a weighted distribution for the eligible **synthetic** population under that cohort, prompt, and backend. It is not automatically a Turkish public-opinion estimate.

When probabilities are present, results can report expected probability shares as well as realized-choice shares. The analysis can also use Ridge-MRP post-stratification to supported demographic cells. The optional bootstrap can resample personas and incorporate model-draw and prompt-paraphrase replicates when those replicates were actually supplied. Never assume a variance component exists merely because the output schema supports it.

## 5. What was trained or calibrated?

### 5.1 Actual language-model fine-tuning

There are real QLoRA training and evaluation implementations in [`src/societytwin/training/`](../src/societytwin/training/), and local adapter files are present under the ignored `data/results/societytwin_local/gpu_benchmarks/` directory. Therefore the old blanket statement “no model has been trained” is no longer accurate.

The most clearly reported out-of-template run trained a separate **Qwen/Qwen3-4B** adapter:

- 960-record mixed TÜİK + WVS corpus; 768 training and 192 internal-validation records under the documented split;
- 4-bit NF4 quantized base model, LoRA rank 16 / alpha 32, maximum sequence length 768, 3 epochs;
- documented training loss 1.4847, about 2,744 seconds training time, and 6,151 MB peak VRAM;
- training objective combines assistant-response SFT with answer-option cross-entropy, subgroup KL matching, and Brier-based probability loss; abstention examples receive extra weight;
- a separate 240-example unseen `bullet_policy_brief_v3` corpus was divided into 120 calibration and 120 held-out evaluation examples, with zero exact-prompt and zero prompt-skeleton overlap against training.

The held-out results in the report are 86.67% accuracy (95% Wilson CI 79.44%–91.62%), 80.33% balanced accuracy, 0.7846 macro-F1, and after temperature calibration on the disjoint calibration half: NLL 0.4142, Brier 0.2080, ECE 0.0464. Before calibration, raw-adapter accuracy was also 86.67%; calibration improved probability metrics, not classification accuracy. Bootstrap ECE CI was 0.0331–0.1073, which crosses the stated 0.08 point gate.

The checked-in evaluation JSON has `train_loss: 0`, `train_elapsed_sec: 0`, and `option_supervised_count: 0` because it is an **evaluation artifact** and those fields were not populated by that evaluation invocation. Do not interpret those zeros as evidence that no training occurred: the adapter weights exist, and the training run is described separately in the [empirical integration report §2.8](empirical-integration-and-calibration-report.md#28-qwen3-4b-empirical-v2-zero-overlap-out-of-template-retrain-2026-12-22).

Other reported training includes Qwen2.5-1.5B empirical adapters (`v4`, `v5`) and smaller/mid-size experiments. Their reported comparisons show improvements on selected tasks but also show unresolved calibration failures and domain tradeoffs. The WVS and EBRD records are research microdata/aggregate-derived labels; synthetic transit, university, and abstention tasks include configured or marginal targets. Fine-tuning on such a corpus teaches the model to reproduce those labels and rules; it does not establish that the generated answers match individual Turkish residents.

### 5.2 Training status and runtime default are different

The Qwen3-4B out-of-template adapter is a **candidate, not a promoted model**. Its evaluation is one prompt family, N=120 held-out examples, with only 30 examples per domain; life satisfaction remains at majority-class accuracy (0.60, balanced accuracy 0.333, macro-F1 0.25). Its temperature was fit per domain/schema for the benchmark, while the general runtime uses one scalar temperature. The documentation explicitly asks for a second unseen prompt family and runtime calibration work before promotion.

The local adapter resolver scans a priority list. In the inspected local state directory, both `qwen3_4b_empirical_v1` and `qwen3_4b_empirical_v2_oot` exist, and the resolver lists v1 first; the presence of the v2 benchmark therefore does not mean that ordinary `local_qlora` requests automatically use the v2 candidate. Explicit model/adapter selection and deployment configuration should be recorded with each run.

### 5.3 Other kinds of calibration

- **Population calibration:** IPF/raking and Eurostat age seeds fit synthetic distributions to published aggregate margins.
- **Placement calibration:** bounded SMM search fits selected preference parameters to historical program-level moments; empirical Bayes smoothing is used in forecasting/calibration contexts.
- **Retention calibration:** SMM-like parameter fitting can target cohort-semester moments; whether targets are observed or synthetic-reference matters.
- **Probability calibration:** temperature scaling adjusts option logits against a designated calibration set; ECE/Brier/NLL then assess probabilities on separate evaluation data.
- **Conformal calibration:** uses held-out residuals to widen prediction intervals to a nominal coverage level under exchangeability assumptions.

These are distinct. Training model weights, calibrating probabilities, fitting simulator coefficients, and matching population marginals are not the same operation.

## 6. Major experiments and what they establish

| Experiment | Design and reported result | What it supports / does not support |
|---|---|---|
| **Historical Ankara MatrAIx A/B** | 1,000-record Ankara synthetic population, seed 42; two fixed personas; live GPT-4o, temperature 0; 2 calls; 9/9 survey answers differed; reported cost $0.01428. | Demonstrates end-to-end wiring and that persona prompts can produce different answers. N=2, fixed personas, generic product-feedback task; no population accuracy or causal claim. See [historical experiment report](../experiments/matraix_simulation/EXPERIMENT_RESULTS.md). |
| **National population source-fit / age seed** | National 100K build against TÜİK controls; age seed from 2023 data evaluated on 2025; marital TVD 0.3125→0.0109 and education TVD 0.2051→0.0586. | Supports source-fit for selected margins. Does not verify unobserved joints or behavior. |
| **Candidate V2 synthetic survey arms** | Same 1,000 candidates paired across original, independent, mixed, conditional donor-budget arms; 100 archived synthetic ChatGPT donor records; 987 nonempty lists each. First choices changed for 901–910 of 987 versus original. | Measures sensitivity to donor answers and assumptions; donors are not independent respondents, and all arms are model-generated/synthetic. |
| **Candidate V2 placement comparison** | Same 1,000 candidates, four preference arms, 860 simulated seats; placed: 343 original, 366 independent, 372 mixed, 369 conditional; 465–478 assignment changes. | Verifies paired deterministic scenario execution under the configured hypothetical rules. Net gains conceal many reassignments; no arm is selected as real-world behavior. |
| **Historical program placement-count prediction** | 4,969 matched program-years from 2019/20/21/23; previously examined 2024 holdout, 1,531 programs. Lag fill-rate baseline MAE 0.7858; quota 0.9334; pooled 1.5389; ridge 1.5526. Expanded campus frame raises lag MAE to 1.0731. | Descriptive historical aggregate prediction for one holdout year and a registry-conditioned sample. Not validation of the integrated synthetic-candidate simulator or individual preference. |
| **Walk-forward university SMM/conformal run** | Ankara snapshot, train 2022–23, calibrate 2024, test 2025; cohort 240/800, nominal 90% intervals. At 240: fill PICP 0.8958 in the later disjoint-calibration report, rank PICP 0.9051. At 800: documented fill PICP 0.9161 and rank PICP 0.8996 in the strict `2024→2025` remediation run. | Encouraging coverage on the tested frame; sample/year and exchangeability limits remain. Different report iterations have different calibration setups; always cite the run/version. |
| **Qwen3-4B OOT QLoRA** | 120 held-out examples in an unseen template family; adapter accuracy 0.8667, raw ECE 0.0837; after disjoint-set temperature calibration ECE 0.0464 (bootstrap CI extends to 0.1073). | Measured performance on this benchmark only. Not a representative behavioral test; one domain remains weak; not promoted for general use. |
| **Qwen2.5-1.5B empirical v5** | 120 OOT examples; 0.875 accuracy, ECE 0.0857, 4/5 applicable gates; calibration bounds failed; future EBRD wave remained weak. | Useful transfer/calibration experiment, but it explicitly remains blocked. |
| **Behavioral/gate probes** | Controlled persona edits test attribute adherence, missing-field abstention, paraphrase sensitivity, and irrelevant-attribute invariance; binary gates compare measured values with fixed thresholds. | Tests known behaviors and regression properties. It is not proof of broad real-world accuracy. |

The detailed datasets, metric definitions, excluded observations, versions, and regression results are in [Ankara candidate validation](ankara_candidate_validation_final_report.md), [empirical integration/calibration](empirical-integration-and-calibration-report.md), and the two-persona [MatrAIx report](../experiments/matraix_simulation/EXPERIMENT_RESULTS.md). Other policy scenario YAMLs (transport fares, energy subsidies, quota/tuition scenarios) define experiments; a scenario file or successful run is not by itself empirical validation.

## 7. Confidence levels: exact meanings

There is **no single “confidence level” for SocietyTwin**. The word is used for different quantities:

| Reported quantity | Meaning | Important limitation |
|---|---|---|
| **Epistemic tier `LOW` / `MEDIUM`** | Evidence/ground-truth classification attached to a scenario or query. Example: an uncalibrated Ankara policy shock is LOW; a query tied to TÜİK/ÖSYM/WVS evidence may be MEDIUM. | A label from the evidence policy, not a statistical probability that the answer is correct. |
| **Option probability / calibrated confidence** | Softmax-normalized option logits. Local QLoRA uses Prefix-Trie token logits and a temperature; native routing can derive option probabilities from token log-probabilities; the logit backend returns its own model probabilities. | Calibrated only to the extent that the temperature/model was calibrated on relevant held-out data. The local runtime’s scalar temperature may not match the benchmark’s domain-specific temperatures. |
| **LLM-authored `confidence` field** | Numeric value supplied in response JSON, if present and accepted by the parser. | Self-report alone is not calibration. Most prompts do not request it; do not treat arbitrary model-authored values as measured uncertainty. |
| **National result `ci95` (Wilson)** | Approximate 95% interval around a weighted response share using Kish effective sample size; repeated answers are clustered at persona level. | Covers persona sampling under its approximation, not omitted variables, prompt bias, model misspecification, or real-world transport. |
| **Rao–Wu bootstrap interval and variance shares** | Bootstrap interval can include sampling and supplied model-draw/paraphrase replicates; output decomposes those supplied sources. | If only one answer/model/prompt is supplied, corresponding uncertainty cannot be estimated. A supported field can be absent or effectively zero. |
| **MRP post-stratified share** | Ridge-based demographic-cell prediction reweighted to the synthetic population frame; reports a point estimate and shift. | MRP changes the estimate; it does not certify truth. Model and frame errors remain. |
| **QLoRA benchmark confidence intervals** | Wilson interval for accuracy and bootstrap intervals for ECE/Brier/NLL across benchmark examples. | Reflect benchmark sampling only, not the validity of labels, respondents, prompts, domain selection, or future model behavior. |
| **Placement/retention conformal interval** | Prediction interval calibrated to a nominal coverage target (for example 90%) on held-out historical residuals. | Coverage is marginal under exchangeability. A small or reused calibration set, time drift, registry selection, or nonexchangeable years weaken the guarantee. |
| **`LOW_CONFIDENCE` subgroup flag** | A reporting/suppression rule based on small effective/persona sample; national results flag fewer than 15 personas/effective n as low, and very small groups can be suppressed. | A threshold, not a computed probability that the conclusion is wrong. |
| **Preference utility interval/bounds** | Lower/upper score from known vs missing feature values under a specified missing-data policy. | Sensitivity bounds over missing features, not a confidence interval from repeated samples. |
| **Natural-language parser confidence** | Rule-based score for how clearly a query was compiled into structured fields. | Parsing certainty only; says nothing about simulation-result accuracy. |

The implementation’s survey results explicitly state that intervals are for persona sampling and that results describe the synthetic experiment, not real behavior. A nominal “95%” interval does not mean “95% probability that the answer is true”; it means a procedure with a stated repeated-sampling interpretation, subject to its assumptions.

## 8. How to decide whether an answer is precise enough

“Precise” must first be tied to a target. For a weighted survey share, precision is interval width. For a categorical model, inspect held-out accuracy and proper scoring/calibration. For an admissions forecast, inspect forecast error and interval coverage by year/program. For source-fit, inspect discrepancies from specified source controls. These cannot be collapsed into one score.

For a defensible accuracy claim:

1. **Define the estimand and population.** Specify whether the target is synthetic-cohort output, real Turkish survey responses, applicants, all-origin program placements, or enrolled students. Keep those denominators separate.
2. **Freeze the time boundary.** Record decision date, as-of year, data vintage, catalog snapshot, model checkpoint, and prompt. Exclude target-year outcomes and future records from features, preprocessing, calibration, or tuning.
3. **Use independent ground truth.** Obtain consented/authorized, representative human responses or truly held-out outcomes. Do not use synthetic donor labels as if they were human labels. Keep official aggregate totals distinct from individual-level validation.
4. **Compare baselines.** For surveys compare a statistical baseline, rule baseline, and logit/model; for placement compare quota and lag baselines; for population generation test held-out cross-tabs, not only the margins used in construction.
5. **Run paired, repeated evaluations.** Use identical cohorts, policies, and CRN seeds where appropriate. Vary cohort seeds and prompt paraphrases. Separate sampling variation from model, parameter, and prompt variation.
6. **Report uncertainty and subgroup performance.** Use interval width and empirical coverage for estimates; accuracy plus balanced accuracy, macro-F1, Brier, NLL, and ECE for categorical probabilities; report denominators and subgroup intervals. Do not hide small or weak domains inside a pooled average.
7. **Pre-register decisions and keep a locked test.** Tune on training/development data only. Calibrate on a separate calibration set. Score once on an untouched test set and publish failed gates as well as passed gates.
8. **Audit assumptions and sensitivity.** Vary missing-data policies, utility weights, candidate-generation assumptions, capacity scaling, and model choice. Large output shifts mean the answer is assumption-sensitive even if deterministic.
9. **Check coverage over time.** Revisit calibration after a new year, survey wave, policy regime, provider model, prompt family, or data source.

The current evidence shows useful engineering reliability, reproducible synthetic runs, source-fit for selected population margins, and promising task-specific QLoRA results. It does **not** yet show a nationally representative, independently validated prediction of real people’s choices or a fully verified ÖSYM placement forecast.

## 9. Practical interpretation

- Trust source-fit numbers for the exact published margins and years they test—not as proof of individual realism.
- Treat synthetic candidate preferences and simulator probabilities as consequences of explicit assumptions unless calibrated on independent behavior data.
- Treat each LLM answer as a model-conditioned response, not a survey respondent.
- Treat QLoRA benchmark accuracy and temperature-scaled probabilities as task-specific; the reported held-out sample is small and the strongest candidate is not the selected production default.
- For University Sim, distinguish registry facts from synthetic applicants, simulated placements, hypothetical capacities, and semester-model outcomes on every chart/export.
- A reproducible run can be wrong in a reproducible way. Reproducibility, internal consistency, calibration, and external validity are separate quality dimensions.

### Main source documents

- [Project README](../README.md)
- [National pipeline](national-pipeline.md)
- [University Simulation UI](university-simulation-ui.md) and [national ÖSYM registry runbook](university-national-dataset.md)
- [Candidate population V2](candidate-population-v2.md), [Ankara survey integration](ankara_survey_step2.md), and [Ankara placement experiment](ankara_placement_step3.md)
- [Ankara historical validation](ankara_historical_step4.md) and [candidate validation final report](ankara_candidate_validation_final_report.md)
- [Empirical integration and calibration report](empirical-integration-and-calibration-report.md)
- [Experiment system](experiment-system.md), [ethics and limitations](ethics-and-limitations.md), and the [MatrAIx two-persona result](../experiments/matraix_simulation/EXPERIMENT_RESULTS.md)
