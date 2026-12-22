# Ankara Candidate V2 survey integration • Step 2

## Scope and interface

This opt-in Python stage gives Candidate V2 a second path from economic profiles to individual priorities. Existing callers, services and defaults are unchanged. The original path remains enrich_intelligence. To enable the survey, pass an economic CohortV2 and the ordered V1 donor records to the following interface.

```python
from societytwin.candidates.survey_v2 import SurveyConfig, enrich_survey

unchanged, empty = enrich_survey(economic)
survey, answers = enrich_survey(
    economic, donors, SurveyConfig(seed=20261222, scenario="independent"),
    donor_manifest=pilot_manifest,
)
```

Pass survey directly to method_a_engine.run with the usual programs, scenario and MethodConfig. Preserve answers and the manifest alongside the returned cohort. For a subset pass respondent_ids in the intended order and keep the full economic input for donor lookup and quartiles. Input and donor ordering are part of reproducibility. Omit donor_manifest only for synthetic fixtures drawn from the same frame. For external exports, verify source identity before reuse. Candidate IDs are local to cohorts.

The single survey module reuses CandidateV2, CohortV2, Priorities, Behavior, EvidenceRef and the existing factor and subject lists. PilotAnswer validates only the V1 donor contract. restore_baseline joins the partial export by ID, checks the economic digest when supplied, rejects extra fields, and keeps source_economic_cohort_id and evidence_classification in manifest lineage. The source cohort remains untouched. A new derived cohort ID identifies the input, ordered respondents, donor content and scenario.

## Method and provenance

* Preparation supplies seed 42, the sample of 100 IDs, stage configs and exported economic profiles. The validation script regenerates demographics, academics, economics and the original intelligence arm with the checked-out engine. It checks the pinned evidence hashes after allowing LF normalization in temporary copies. Ankara origin means home province 06. Age and sex transfers, MEB and ÖSYM controls, score availability assumptions and experimental household and TRY budget models keep their original provenance. No surveyed budget or measured individual behavior is implied.
* Synthetic Survey V1 supplies 100 archived ChatGPT responses. These are LLM-generated donor blocks. The new synthetic responses are deterministic resamples. The persona ID comes from matraix_ranked_runtime.persona_document. Its ranked-choice worker targets program rankings, so this replay never invokes the worker or a model provider. Human records cannot enter as a supported donor origin. No paid calls.
* Evidence-Constrained V2 supplies the broad-field distribution attributed to Tengilimoğlu et al. (2026), Figure 3, 1,367 candidates, DOI 10.63556/ankad.v10i2.452. The package's rounded percentages are calibration constraints. A seeded shuffle assigns fields independently of demographics. Largest remainders handle other sizes. Independent is the reference because it adds no budget link. Mixed and conditional select a donor from the recipient's budget quartile with probability 0.5 and 1 respectively. Exclude self in every arm. Missing budgets block conditioning and empty pools fail explicitly.
* Q1 allocates 100 points by fives to subject fit, affordability, location, selectivity and language. Divide by 100. Q2 permits up to three ranked fields. The broad category determines the primary, with an assumed equal-probability draw for social sciences versus humanities. Secondary interests come from the donor. Rank affinities 1, 0.6 and 0.3 are assumptions. The residual 19% remain unresolved. Q3 captures the preferred province if suitable options exist. Q4 captures teaching language. Keep undecided, no preference and unsupported language detail in raw answers while mapping unknowns to null. No preference requires zero corresponding weight.
* Q5 asks about affordability after a 30% budget cut. Q6 asks willingness to relocate for a better equally affordable program. Q7 asks willingness to choose a related field instead of waiting a year. Q8 asks willingness to include a risky ambitious choice with safer options. Divide ordinal ratings 0–4 by four. They are experimental proxies. Missing required answers and invalid scales fail validation.
* The placement integration package informs catalog stabilization and Method A settings. This experiment uses the full stabilized 2026 catalog, excludes specialist restrictions and uses Method A's default missing-value policy. It does not reproduce the placement package's quota-filtered catalog. The train/test pilot, external survey comparison and Ankara historical package inform evaluation boundaries only. No outcome file, reserved historical test labels, fitted predictor or human data were used. The 2026 cross-section must not be transferred backward for forecasting.

## Paired results

All three arms passed the 100-person pilot before the 1,000-person run. The pilot is a subset of the same frame and uses the same donor bank. Repeated generation matched for every arm. All 3,000 full-arm answer records matched the shared fields of their archived V2 counterparts. Every candidate ID, demographic field including home province, academic record and economic circumstance matched its paired original exactly within each run. All weight vectors changed from the intelligence baseline.

| N | Arm | Mean Q1 percentages in factor order above | Lists | Distinct first programs | Changed first vs original |
|---:|---|---|---:|---:|---:|
|100|Original|20.50 / 26.08 / 21.38 / 15.95 / 16.09|98|26|0|
|100|Independent|33.50 / 23.10 / 17.45 / 16.80 / 9.15|98|32|93|
|100|Mixed|33.20 / 22.80 / 18.30 / 16.15 / 9.55|98|29|92|
|100|Conditional|32.75 / 23.65 / 17.15 / 16.60 / 9.85|98|30|91|
|1000|Original|20.95 / 25.35 / 21.25 / 16.49 / 15.97|987|33|0|
|1000|Independent|33.54 / 22.73 / 16.64 / 16.86 / 10.24|987|47|910|
|1000|Mixed|33.55 / 22.95 / 16.58 / 16.70 / 10.23|987|50|906|
|1000|Conditional|33.49 / 23.38 / 16.55 / 16.66 / 9.93|987|53|901|

First-choice changes include all IDs with absent lists represented by null. Every arm hit engineering 16%, health 14%, social/humanities 10%, natural sciences 9%, education 10%, law 13%, arts 9% and unspecified 19%. This measures constraint compliance and ranking sensitivity. The broad study groups do not recover narrower fields or individual joint preferences. Donor reuse precludes treating rows or scenarios as independent human observations. Human preference validation remains open.

Example from the full independent arm, candidate-00000001, age 19, home 06. Donor candidate-00000827 supplied points [35,40,20,5,0], preferred province 06, no language preference and ratings [4,0,2,1]. The resulting fields are law, arts and humanities. Behavior is [1,0,0.5,0.25] in question order. The external example JSON includes the complete synthetic record, answer and evidence manifest.

## Replay and verification

From the worktree root, set PYTHONPATH to src. With the existing Python environment run the following, using the directory containing the seven extracted package folders and a new output path.

```text
python scripts/validate_ankara_survey.py EXTRACTED_ROOT NEW_OUTPUT_DIRECTORY
```

The script reads the original package filenames and verifies V1 raw TSV and economic manifest hashes. It compares the regenerated and exported profiles excluding cohort IDs and the partial export's omitted intelligence evidence references. Floating-point tolerance is 1e-12 only for this cross-environment check. In this run 236 academic profiles differed by at most 5.12e-13 and 16 baseline priority vectors by at most 5.56e-17. The archived economic ID economic-v2-ac0cfd2ec249e421c182 and regenerated economic-v2-9f0d9eba387b0467fdce remain distinct. Both sizes produced byte-identical result summaries across archive and regenerated runs.

## Placement handoff still required

Persist the derived cohort manifest, raw response sidecar and method-specific PreferenceLists under the same run identity. Bind the snapshot, decision cycle and catalog policy through national/university_service.py and candidates/compatibility_v2.py. Verify unresolved interests, missing tuition and absent lists, then compare paired cohorts under common scaled quotas. Keep the existing allocation engine unchanged. No service, UI selector, live survey provider, placement allocation or historical prediction pipeline was added.

## Tests and repository state

Python 3.12.10 and pytest 9.2.0 in the existing audit environment ran tests/candidates, tests/national/test_candidates_v2_api.py, tests/university/test_candidate_v2_placement_and_leakage.py and tests/test_scenarios/test_placement*.py. Final result was 104 passed, 8 skipped, 0 failures, 0 errors. Four academic, two demographic and one economic fixture checks lacked provisioned inputs. One Method B runtime test lacked a configured upstream checkout. The separate regeneration runner exercised the pinned aggregate inputs. The 15 new tests cover opt-in behavior, repeatability, constraints, donor selection, identity, invalid inputs, missingness, provenance, baseline joining, Method A and network-free execution.

Step 1 full Python baseline was 1,073 passed, 76 skipped, 5 failed and 1 setup error. No new failures appeared in this focused scope. The earlier training dependency, shell import and transient filesystem issues were outside this run. Frontend and browser suites were not rerun. Their Step 1 failures remain unresolved.

HEAD 71865f902e921f60e40fdc6f420031db6b065bfc. All four files are new. No existing tracked file was edited. Git status -sb at handoff follows.

```text
## feature/ankara-candidate-train-test-validation
?? docs/ankara_survey_step2.md
?? scripts/validate_ankara_survey.py
?? src/societytwin/candidates/survey_v2.py
?? tests/candidates/test_survey_v2.py
```
