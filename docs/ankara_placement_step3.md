# Ankara survey and placement • Step 3

## Finding

With 1,000 identical applicants, the survey variants changed 465–478 assignments relative to the original arm. Net placement rose by 23–29 people, masking substantial gains and losses for different individuals. Reassigning academic interests drove most first-choice movement. This is a deterministic simulation of stated synthetic preferences. It cannot establish better predictions, measured human satisfaction or a preferred survey scenario.

## Architecture and reproducibility

The new offline runner scripts/run_ankara_placement.py reuses Step 2's regenerate function, the checked-out demographic, academic, economic and intelligence stages, and the V1 ChatGPT synthetic donor archive. Only the original arm uses intelligence-stage attributes. The other arms use survey_v2.enrich_survey on the same economic frame. The runner checks all IDs, demographics, academic results and circumstances pairwise. The V2 field shares are source-fit constraints from the supplied 2026 Ankara study. Independent, mixed and conditional refer to donor budget conditioning probabilities 0, 0.5 and 1. None is an independent human sample.

src/societytwin/candidates/survey_placement.py builds ProgramOffering records from stabilized 2026 features, applies the existing university_service quota scaler once, runs Method A, calls the existing service serializer and serialized_v2_rows_to_placement_cohort, then calls scenarios.placement.engine.run_placement with preference_config=None. No allocator or provider changes. The existing API and UI do not automatically display these offline bundles.

Candidate and placement seed 42, survey seed 20261222, decision date 2026-07-01. Registry snapshot sha256:e0e6cbb3e91e4a9dce26dde346f1d8af518cc97f682f65bb13887e96ac96aada. Registry and normalized guide bytes are pinned in the script. In PowerShell from the worktree root, with the audit environment active, choose fresh directories for each execution.

```powershell
$env:PYTHONPATH = "$PWD\src"
$root = "$env:TEMP\DST71865audit"
python scripts/run_ankara_placement.py $root "$root\new-smoke" --smoke
python scripts/run_ankara_placement.py $root "$root\new-full"
python scripts/analyze_ankara_preferences.py $root "$root\new-full"
```

The runner refuses existing output directories. inputs.json holds raw and scaled capacities, features, source identity and hashes. Each scenario stores cohort.json, answers.json, preferences.json, bridge.json, config.json, placement.json and metrics.json. comparison.json summarizes the arms. sensitivity.json contains ranking diagnostics. Use the complete folder as one unit. The main and replay runs produced byte-identical inputs, cohorts, responses, lists, bridge records, configurations and engine results. The final metrics additionally distinguish lists with an eligible choice.

## Allocation and rule checks

The 100-person pilot ran first with 86 seats. Placed counts were 33 original, 36 independent, 36 mixed and 38 conditional. The production-sized comparison used the same 1,000 synthetic Ankara residents in every arm. Only Ankara campus programs with positive 2026 preplacement general quotas, known net tuition and no flagged unknown specialist applicability entered the scaling frame. The service's illustrative largest-remainder scaling reduced 1,704 programs to 804 with positive capacity, 900 unrepresented, 860 seats total. These are simulated capacities. Real student competition includes applicants from outside Ankara.

* Method A respects score availability, geography, hard budgets and annual ceilings, uses a 0.45 outside threshold, fills missing utility components with 0.5 and orders equal utilities by program code. Lists stop at 24. No over-budget submitted choices were found. Tuition is net of scholarships. The engine receives zero additional scholarship discount. Its separate intervention affordability filter is off. Living expenses and household liquidity are not independently validated.
* The allocator audits each submitted choice. Rank thresholds use the existing 2026 program-name inference for 229 open offerings. The service bridge preserves conservative national rank upper bounds for 987 profiles. It assumes diploma eligibility when unknown and zero unobserved aid. It forbids substituting raw scores here. The strict evidence path cannot certify those unknowns. This differs from the experimental ZIP's direct cohort bridge using cohort ranks and offerings without inferred threshold groups. The ZIP's 400/436/443/443 placements are therefore not equivalent controls. No retrospective threshold tuning was performed.
* Candidate-proposing deferred acceptance compares effective score at five decimal places, then raw score and OBP where available, then canonical ID under the default policy. Age and preference-rank tie advantages are off. Zero tie events were recorded in the four full runs. The fixture covers equal scores. General seats only, special quotas off, no universal TYT prerequisite for bachelor programs. This is the unverified hypothetical_yks_v1 ruleset. Full official guide conditions and inferred program categories remain unverified. Guide publication timing prevents a strict historical claim.
* The adapter compares every ordered program code to its source list. For each arm the independently computed list SHA-256 matched both engine hashes. Fixed-list mode was true and regeneration false. Hash prefixes in table order were dba4b69e6149, 76749ff1dcea, 409118f17992 and 09b34718a66b. Each output passed the engine's invariants, coverage, unique ID and capacity checks. Every assignment matched a submitted position, the required score type and an eligible audit entry. No candidate was placed twice.

## Full comparison

Every arm has 1,000 candidates, 987 structurally valid nonempty lists and 13 without preferences. Eligible means at least one submitted choice passed the engine audit. Placed, unplaced, first and top-three percentages use all 1,000 candidates. Mean position uses placed candidates only. Utilization divides placements by 860 seats. First and top-three use the originally submitted order, including preceding rejected choices.

| Arm | Eligible | Placed | Unplaced | First | Top three | Mean position | Utilization | Changed assignment |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Original |965|343 (34.3%)|657 (65.7%)|15 (1.5%)|42 (4.2%)|12.24|39.88%|0|
| Independent |916|366 (36.6%)|634 (63.4%)|27 (2.7%)|59 (5.9%)|11.55|42.56%|465|
| Mixed |915|372 (37.2%)|628 (62.8%)|26 (2.6%)|61 (6.1%)|11.64|43.26%|473|
| Conditional |916|369 (36.9%)|631 (63.1%)|22 (2.2%)|55 (5.5%)|11.57|42.91%|478|

| Arm | Newly placed | Lost placement | Switched program | No eligible choices | Capacity exhausted | Choices rejected by rank |
|---|---:|---:|---:|---:|---:|---:|
| Original |0|0|0|22|622|4529|
| Independent |128|105|232|71|550|6764|
| Mixed |135|106|232|72|543|6711|
| Conditional |136|110|232|71|547|6668|

Assignment changes include moves to and from unplaced. Rejections count choices, not people. Seats can stay vacant while a candidate exhausts all eligible choices on a short list. The allocator does not assign an unlisted alternative.

## Sensitivity

scripts/analyze_ankara_preferences.py runs single-block substitutions against the original priorities on the full Step 2 catalog. All counts below compare first choices within the same 987 nonempty lists unless explicitly marked. Effects overlap and cannot be summed.

| Arm | All changes | Interests only | Weights only | Province and language only | Interests plus weights | All changes on placement catalog |
|---|---:|---:|---:|---:|---:|---:|
| Independent |910|879|96|374|891|868|
| Mixed |906|878|94|367|888|862|
| Conditional |901|880|99|364|888|860|

The independent change rate was 910/987 or 92.20%. The survey replaces the original interest draw with randomly assigned broad groups and donor secondaries. It leaves 190 primary fields unresolved. Subject fit also receives higher average weight. Restoring baseline traits while keeping survey priorities changed zero first choices in this unshocked setting. Repeated rankings matched. Equal seeds remove run-to-run variation, though individual assignments still depend on the chosen seeded draw. Sensitivity across other seeds remains unmeasured.

Compatible candidate-program pairs stayed at 679,024 within the full catalog and 285,704 within the placement catalog. Eligibility inputs were paired. Which programs survive the top-24 cut does change. Switching catalog and missing-cost policy alone moved 644 original first choices and 663/665/681 survey first choices respectively across all IDs. This explains why the two stages should be compared within catalog. In the placement catalog 570 of 804 teaching languages and 132 subjects were unknown. Province is constant across those campuses.

Pearson correlation of annual budget with affordability weight was −0.380 original, −0.026 independent, −0.399 mixed and −0.793 conditional. Independent sampling nearly removes the original association and conditional resampling strengthens it by construction. The original relationship itself is modeled. Differences could reflect excessive reassignment of interests or budget conditioning. Human joint distributions are required to judge realism.

## Placement distributions

Counts are assigned people, using university names from the registry and the assigned program's mapped subject. Province 06 applies to the campus even where the institutional name mentions İstanbul. Unknown fields remain explicit. Foundation is the available private-sector proxy. Scholarships describe the assigned program fee category, not a separate aid award.

| University | Original | Independent | Mixed | Conditional |
|---|---:|---:|---:|---:|
| ANKARA HACI BAYRAM VELİ ÜNİVERSİTESİ | 32 | 33 | 36 | 34 |
| ANKARA MEDİPOL ÜNİVERSİTESİ | 3 | 9 | 11 | 12 |
| ANKARA MÜZİK VE GÜZEL SANATLAR ÜNİVERSİTESİ | 2 | 2 | 2 | 2 |
| ANKARA SOSYAL BİLİMLER ÜNİVERSİTESİ | 8 | 9 | 8 | 8 |
| ANKARA YILDIRIM BEYAZIT ÜNİVERSİTESİ | 36 | 39 | 39 | 39 |
| ANKARA ÜNİVERSİTESİ | 102 | 101 | 105 | 102 |
| GAZİ ÜNİVERSİTESİ (ANKARA) | 38 | 51 | 48 | 48 |
| HACETTEPE ÜNİVERSİTESİ (ANKARA) | 76 | 77 | 77 | 77 |
| ORTA DOĞU TEKNİK ÜNİVERSİTESİ (ANKARA) | 33 | 32 | 33 | 34 |
| OSTİM TEKNİK ÜNİVERSİTESİ (ANKARA) | 1 | 1 | 1 | 1 |
| SAĞLIK BİLİMLERİ ÜNİVERSİTESİ (İSTANBUL) | 8 | 8 | 8 | 8 |
| YÜKSEK İHTİSAS ÜNİVERSİTESİ (ANKARA) | 1 | 1 | 1 | 1 |
| İHSAN DOĞRAMACI BİLKENT ÜNİVERSİTESİ (ANKARA) | 3 | 3 | 3 | 3 |

| Field | Original | Independent | Mixed | Conditional |
|---|---:|---:|---:|---:|
| agriculture | 8 | 8 | 8 | 7 |
| arts | 11 | 11 | 11 | 11 |
| business | 36 | 39 | 42 | 40 |
| education | 23 | 27 | 26 | 25 |
| engineering | 20 | 29 | 31 | 31 |
| health | 44 | 53 | 54 | 54 |
| humanities | 44 | 41 | 39 | 39 |
| law | 4 | 5 | 6 | 5 |
| natural_sciences | 29 | 29 | 29 | 29 |
| social_sciences | 30 | 33 | 35 | 35 |
| technology | 24 | 22 | 22 | 23 |
| unknown | 70 | 69 | 69 | 70 |

| Sector | Original | Independent | Mixed | Conditional |
|---|---:|---:|---:|---:|
| foundation | 8 | 14 | 16 | 17 |
| state | 335 | 352 | 356 | 352 |

| Fee category | Original | Independent | Mixed | Conditional |
|---|---:|---:|---:|---:|
| %50 İndirimli | 1 | 1 | 1 | 1 |
| Burslu (%100) | 4 | 4 | 4 | 4 |
| Devlet (Ücretsiz) | 335 | 352 | 356 | 352 |
| Ücretli | 3 | 9 | 11 | 12 |

## Verification and limits

tests/candidates/test_survey_placement.py adds four integration tests covering actual Method A and engine calls, fixed list ordering, rank rejection, score availability, budgets, quota exhaustion, tied priority, no preferences, duplicate and foreign records, snapshot and cycle binding, persistence, scenario isolation and no overwrite. A sentinel test mutates historical rows and target counts without changing 2026 offerings. Only the preparation and V1 packages are read by the runner. No reserved historical labels were used. The sentinel checks quota isolation only. It cannot certify future datasets or prove a prospective forecast.

Focused pytest ran tests/candidates, tests/national/test_candidates_v2_api.py, tests/university/test_candidate_v2_placement_and_leakage.py and tests/test_scenarios/test_placement*.py. Result 108 passed, 8 skipped, no failures or errors. Four initial setup errors came from Windows denying the default pytest temporary directory. A new isolated basetemp resolved them. Step 2's same scope had 104 passed and the same eight skips (seven unavailable fixtures and one upstream MatrAIx runtime). Step 1's full Python baseline had 1,073 passes, five failures, 76 skips and one setup error. No new focused regression appeared. The broader training, provisioning, frontend and browser issues were outside this run.

Before Step 4, freeze prediction targets, allowed vintages, eligibility and missingness policies, pre-register split and metrics, and isolate label access from feature construction. Separate institution counts from Ankara-origin behavior. Account for unmatched and new programs, leakage from revised registry fields, repeated program codes and prior analyst exposure. Compare against quota and lag baselines without selecting a scenario on the holdout. Individual choice validation still requires independent human observations. No historical prediction pipeline or paid model call was introduced.

## Files and exact Git state

Worktree DST-Ankara at 71865f902e921f60e40fdc6f420031db6b065bfc. New Step 3 files are this report, both placement and sensitivity scripts, survey_placement.py and test_survey_placement.py. The other four untracked files are preserved from Step 2. No existing file edits, staging, commit, merge or push.

```text
## feature/ankara-candidate-train-test-validation
?? docs/ankara_placement_step3.md
?? docs/ankara_survey_step2.md
?? scripts/analyze_ankara_preferences.py
?? scripts/run_ankara_placement.py
?? scripts/validate_ankara_survey.py
?? src/societytwin/candidates/survey_placement.py
?? src/societytwin/candidates/survey_v2.py
?? tests/candidates/test_survey_placement.py
?? tests/candidates/test_survey_v2.py
```
