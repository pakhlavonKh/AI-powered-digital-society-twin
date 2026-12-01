# Candidate population v2: contract foundation

Status: contracts and loss-aware compatibility adapters only. No v2 cohort generator, behavioral model, statistical preference engine, persona agent, or production default is implemented. Candidate IDs are unique only within a cohort. Existing v1 CLI and placement generators remain unchanged legacy paths. `societytwin.candidates` owns the intended canonical profile; placement owns eligibility and allocation. The independent generators are not yet reconciled operationally.

```mermaid
flowchart LR
    C[Canonical candidate and cohort contracts] --> P[Versioned ranked preferences]
    E[Shared evidence references] --> C
    D[Decision context and program view] --> F[Future independent preference methods]
    C --> F
    F --> P
    P --> A[Loss-aware placement projection]
    C --> A
    A --> S[Existing placement contract]
```

Profiles distinguish demographics, per-cycle score records, economic circumstances, behavioral dimensions and priorities. Null means unknown, never zero or free. Score participation, exam and placement scores, observed/estimated national ranks and cohort ranks are distinct; the legacy proxy is not converted to an exam score. A complete priority vector must sum to one; incomplete and missing vectors are distinct. Contract validation recursively freezes mappings and sequences and defensively copies inputs. JSON serialization is supported; model_copy revalidates updates. Derived contexts are separate frozen records.

The manifest records version, seed, population scope, data/configuration references, missing evidence and assumptions. Shared EvidenceRef records distinguish observed, empirical marginal, transfer, proxy, experimental and unknown; source and target universes and relationship assumptions remain explicit. A synthetic individual is not an observed source person. These are metadata contracts, not a new evidence registry or evidence loader.

The placement projection makes no random draws. It retains canonical records externally, maps placement and raw scores for one cycle, converts SOZ/DIL labels for the existing API, and reports dropped information. It intentionally does not convert estimated, observed or cohort ranks into the placement rank field, which lacks equivalent rank semantics. The strict projection rejects unknown diploma eligibility, unknown aid, unsupported practical constraints, and unvalidated catalog/cohort context. Diagnostic strict=False projections carry critical limitations and are never marked approved. Even strict projections do not authorize placement. A caller must validate the preference envelope against the selected catalog before projection. Program codes are text and scoped by snapshot and decision cycle; cross-year code identity is not guaranteed. Failed or not-generated preference lists cannot be projected as decisions.

Evidence inputs for future milestones: `origin/data-turkey@de2692e:tuik_province_data/osym/evidence/` includes ÖSYM cumulative scores and applicant counts, MEB province cohorts, YÖK entrants and 2021 mobility; `origin/university-simulation@d97fbb3:data/raw/university/osym/` contains selected score and mobility CSVs and university data. Data rights, upstream source verification and reproducible acquisition remain to be established before importing additional artifacts. No bulk datasets, workbook or database are copied here.

Roadmap: 1 contract foundation; 2 evidence and demographics; 3 academics; 4 circumstances; 5 behavioral characteristics and priorities; 6 statistical preferences; 7 MatrAIx preferences; 8 validation and handoff. Milestone 3 must address overlapping score marginals and national/cohort rank distinction. Milestone 4 must avoid catalog-dependent budgets. Milestone 5 supplies persistent interests and priorities. Milestone 6 must address unknown tuition as zero, decision-time leakage, cutoff/prestige conflation, scalar/vector randomness and cache identity. Milestone 7 must implement candidate-specific persona projection and ranked output; current MatrAIx infrastructure does not do so.

The unmerged university-simulation utility model is deferred for milestone 6; importing it now would bring scenario/frontend integration and datasets beyond this milestone. Its scientific coefficients are experimental. Candidate and placement owners must agree the shared versioned handoff before changing the production path.


## Compatibility and migration

from_placement requires cohort, cycle and snapshot context; it preserves ordered preferences and scores. Empty legacy lists are not generated, not assumed decisions. Rank semantics must be supplied explicitly or ranks remain unclassified metadata. Legacy defaulted diploma/aid are not observations when fields were not explicitly supplied. Other provenance and fields remain in metadata; annual TRY is an adapter assumption. to_placement never generates candidates, requires validated cohort/catalog in strict mode, and reports unsupported fields. The approved flag remains false: structural compatibility is not placement authorization.

| Entry point | Current source and contract | Future source / migration |
| --- | --- | --- |
| Candidate v1 CLI | societytwin.candidates.generate; v1 dict and preferences | v1 adapter now; candidate-owned v2 generator milestones 2?5; preserve CLI format. |
| Placement synthesis | placement.cohort_synth builds CandidateCohort and CandidateRecord | reverse adapter now; candidate-owned generation milestones 2?5; preserve legacy calls. |
| University Studio | UI calls legacy university placement service and cohort | canonical cohort adapter milestone 8; preserve UI/API. |
| University query | unmerged university-simulation uses placement cohort and dynamic preference engine | canonical candidate source in milestones 6?8; preserve paired scenarios. |
| Offline placement CLI | loads CandidateCohort or constructs placement fixture | v2 validated envelope projection milestone 8; retain legacy input. |
| Scenario comparison | reuses legacy records and compares outcomes | same canonical cohort and method-specific envelopes milestones 6?8; preserve reproducibility. |

## Prompt 2 evidence input manifest

D means origin/data-turkey@de2692e:tuik_province_data/osym/evidence/; U means origin/university-simulation@d97fbb3:. All paths are Git objects locally accessible via the shared repository, not files checked out here. Hashes are SHA-256 of exact blob bytes. Confirm source rights and redistribution before copying. A future loader should accept a configured input root and manifest of fingerprints, never a machine-specific path; this document is a versioned input specification, not a loader.

| File and SHA-256 | Period and source universe | Intended use, transformation and limits |
| --- | --- | --- |
| D osym_national_applicants_2019_2026.csv; 1aefd21595d9661476fa3c796366d00e2496373e5ae3df44a2a42c6813a5482e | 2019?26 national applicants/test takers | Empirical aggregate totals; select year and metric; no individual participation or provincial counts. |
| D osym_cumulative_score_distributions_2019_2026.csv; da6fd10be34aac00c24b6df4132b5f666d45cf4d19817b4ab577727a6dcda42c | 2019?26 national score-calculated persons | Milestone 3 marginal scores; difference CDF bins after checking coverage/regime; no joint or exact rank. |
| D yok_entrant_age_gender_2025_2026.csv; 698e40915069f3b398865df5b97f888fe9d3a664d3945540f8af2151c470e2b6 | 2025?26 national entrants | Transfer prior for age/sex; choose degree/modality and reconcile counts; not all applicants. |
| D meb_province_hs_graduates_2024_2025.csv; 3f3d253f62b7fcb3f5f6c1df2a7d4c10aaafdb47df428bcb8201d044cb136dbc | 2024?25 province/sex/sector graduates | Transfer geographic pipeline; normalize categories; excludes repeat applicants. |
| D meb_province_12th_grade_cohorts_2025_2026.csv; 02cdf9ffacd46460226c74ae95f8ec86287ce5a7a1d592b05be5c658c9f1ad0f | 2025?26 province seniors | Transfer prior; separate formal/open school counts; not applicants. |
| D yok_2021_province_mobility_and_rank.csv; 15d2479242f2ea7005251c57a4d9d2e0550556ff678c0c49da964461c8f6744a | 2021 placed students by province | Old transfer prior, not mobility willingness or all applicants. |
| D yok_2021_ankara_od_flows.csv; db1a816140185d024584baaf9cc1bdea5d87c68496e9d22f1fb9adde8f8a3ab0 | 2021 selected Ankara placed flows | Partial transfer prior; no complete OD matrix. |
| U data/raw/university/osym/ankara_programs_2019_2026_validated.csv; 886e121e9cf1e7bdaa86b4e1337d18950b82c659bc0771b3031f6059f0a9c425 | 2019?26 program-year observations | Decision-time view; review code reuse and missing language, combine with admissible fees/cutoffs. |
| U data/processed/university/university.sqlite3; d953f326bc0dfd30954d1a2ab9c06f4cdd67ab43914f992f83f9d05df406848d | Two imported snapshots | Reference only; do not duplicate. Review provenance and temporal selection. |

Each transferred or sampled synthetic value needs its own evidence classification; joint relationships remain separate experimental assumptions. Source verification, data rights and missingness remain open. EvidenceRef supports attribute, distribution, relationship, behavioral parameter, model assumption and scenario response categories, with source/target universe and configuration and validation status.

## Acceptance status

Contract fixtures and adapters do not activate production generation. Decision-time catalog acquisition, empirical validation, applicant selection and production migration remain future work. Actual placement eligibility, allocation and provider calls remain outside this foundation.


## Prompt 2 implementation

The executable development path is societytwin.candidates.demographic_cli, separate from and not changing the v1 CLI. The canonical result has a manifest, configuration, candidates and diagnostics, with no scores, budgets, behavioral profiles, priorities or preferences. Its target is an experimental synthetic applicant cohort; it is not a representative sample. A national origin scope is distinct from the Ankara-focused, incomplete university catalog.

Evidence is supplied as flat CSV files under the required --evidence-root. The local audit provisioned selected Git blobs under ignored data/raw/candidate-v2; source hashes and metadata are in docs/candidate-v2-evidence-manifest.json. There is no network access or automatic data download in the loader. Check rights before redistributing these files. The loader verifies exact bytes against versioned source fingerprints and checks headers, selected statistical cells, totals, identifiers and requested years. A configuration can supply evidence_sources entries mapping a registered evidence ID to a root-relative CSV filename and lowercase SHA-256 fingerprint; future schema-compatible versions then require a configuration change rather than a generator algorithm change. New data versions still require source-universe and schema review. Schema validation is not source verification. Missing or mismatched files never silently become fallback data.

Implemented normalized loaders: selected Y?K joint age/sex; MEB graduate geography and 12th-grade formal cohorts; ?SYM national exam counts; graduation status and high-school type by explicit score-calculated, preference-application or placement denominator; and cumulative score thresholds. Retake and mobility CSVs are inventoried but are not normalized or used by the current generator. 2025 placement-status data is missing. Applicant status and school type remain unknown; graduation status is not first-time or repeat status.

Development configuration docs/candidate-demographic-development-v1.json explicitly permits transfer. It uses 2025?26 Y?K newly enrolled students in formal associate/bachelor programs for joint age/sex, 2024?25 MEB high-school graduates for home-province probabilities, and 2026 ?SYM placement preference applicants for graduation status. The three sources are sampled independently using separate named streams. Degree and modality totals are excluded; MEB province and sex totals are checked. These source universes do not establish the joint distribution of applicants. Open age bins under 16 and 65+ retain an unknown exact age and explicit source-bin label; no arbitrary within-bin age is invented. Origin can be restricted explicitly to province plate codes. Home origin is not destination or mobility willingness.

Namespaces: candidate-v2:demographic-age-sex:v1, candidate-v2:origin:v1 and candidate-v2:education-status:v1, using sha256-ctr-v1. Cohort identity depends on generator version, seed, size, configuration and used evidence fingerprints. Evidence-required mode refuses transfers; a missing-policy can preserve unknown values; experimental fallback is opt-in, versioned and recorded. No fallback replaces invalid fingerprints or invalid evidence. Technical diagnostics compare generated samples with configured priors, including absolute/relative deviation and binomial standard errors; they do not establish applicant representativeness.

~~~mermaid
flowchart LR
  I[Configured local evidence root] --> V[Fingerprint and schema checks]
  C[Explicit demographic configuration] --> V
  V --> P[Normalized joint age-sex and separate origin / status priors]
  P --> R[Versioned independent SHA-256 streams]
  R --> K[Canonical v2 cohort and provenance]
  K --> D[Target comparison and missingness diagnostics]
~~~

PowerShell, from the v2 worktree after provisioning the evidence root:

~~~powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src'
python -m societytwin.candidates.demographic_cli --config docs/candidate-demographic-development-v1.json --evidence-root data/raw/candidate-v2 --size 1000 --seed 42 --output data/processed/candidates/demo-1000.json
python -m societytwin.candidates.demographic_cli --config docs/candidate-demographic-development-v1.json --evidence-root data/raw/candidate-v2 --size 10000 --seed 42 --output data/processed/candidates/demo-10000.json
~~~

The CLI refuses to overwrite an existing output. Generated files remain ignored. ?SYM 2019?2026 score CSV contains raw-exam and OBP-adjusted placement cumulative thresholds for TYT, SAY, EA, S?Z and D?L, with pre/post-2022 regime labels. The score interface verifies year, measure, numeric thresholds, duplicates and monotonic nonmissing cumulative counts; blank cells stay unknown. The source contains overlapping score-type marginals, not individual joint scores or national rank pairs. No scores or ranks are generated in this milestone.


## Prompt 3: academic enrichment

The implemented academic_cli consumes a serialized canonical demographic cohort and produces an enriched cohort; candidate IDs and demographics are preserved, while a new cohort ID and source-cohort SHA-256 identify the academic build. The manifest retains the full source demographic manifest, source ID, academic configuration hash, academic seed, score/applicant source hashes, and experimental assumptions. Enrichment does not mutate its input. In this version source ordering matters; fixed input order, seed, size, configuration and evidence reproduce results. Candidate-local draws are prefix-stable for the same ordered cohort and seed, while cohort ranks and build IDs change with cohort size.

The 2026 target remains experimental synthetic applicants. The evidence universe is national candidates with calculated placement scores; using it for this demographic transfer cohort is an assumption. TYT, SAY, EA, S?Z and D?L cumulative score counts overlap and are never summed as disjoint people. 2021 gender/score, retake/score and education-status means are inventoried as pre-2022 context; they are not applied to candidates. Applicant and attendance counts are reported separately as context, not converted into individual participation probabilities.

For each score type, the selected OBP-adjusted placement-score CDF is sorted by threshold. Counts at adjacent thresholds are differenced; negative or missing cells and inconsistent regimes fail. Each resulting [lower, upper) interval is assigned its count divided by total observed interval count. The nonzero highest-threshold count is an excluded upper tail. Counts below the lowest threshold and exact distribution coverage are unknown: this is a conditional distribution, not a complete national score distribution. Within a selected interval, uniform sampling is an experimental assumption. Raw score, diploma grade, OBP contribution and observed official rank stay unknown.

Availability is independently generated per type using explicit experimental probabilities TYT .95, SAY .50, EA .55, S?Z .45 and D?L .08. It is a synthetic score-presence mechanism, not registration, attendance, formal rules or an empirically estimated co-occurrence pattern. All registration and attendance states remain unknown. Availability is generated using its own stream independently of latent achievement, so it does not deliberately select on score. Each available score is sampled by mapping a multivariate normal latent variable through the standard normal CDF and the corresponding conditional score inverse CDF. The supplied independent configuration uses identity correlation; the alternative uses .45 off-diagonal latent correlations. Matrices must be symmetric, finite, unit-diagonal and positive semidefinite. All correlations are experimental; nonlinear transformations and availability mean generated Pearson correlations need not equal latent values.

The rank bracket for a score in [L,U) is [count(score >= U)+1, count(score >= L)], labelled approximate threshold-based national standing for the same score measure and cycle. Threshold and tie semantics, incomplete tails and source selection limit interpretation; it is not an official rank. No point estimate or observed national rank is generated. Synthetic cohort ranks are separate competition ranks 1,1,3 computed independently by type and score measure; the diagnostic records each score-type denominator.

Random namespaces are candidate-v2:academic-availability:v1 and candidate-v2:academic-latent:v1, using sha256-ctr-v1. The inverse-CDF quantile determines both bin and within-bin position; there is no separate hidden score-bin stream. A 10,000-candidate 2026 correlated seed-42 build generated 9,496 TYT, 4,999 SAY, 5,464 EA, 4,485 S?Z and 847 D?L scores; 8,659 candidates had multiple scores. On the same candidates the SAY/EA generated Pearson correlation was 0.438 under latent .45 versus 0.008 under independence. This demonstrates sensitivity to an assumption, not real-world validation.

~~~mermaid
flowchart LR
 A[Immutable demographic cohort] --> B[Academic enrichment]
 E[2026 score thresholds and counts] --> V[Hash, year, measure and monotonic checks]
 V --> D[Conditional intervals and excluded-tail metadata]
 C[Experimental availability and correlation configuration] --> B
 D --> B
 B --> O[New cohort ID, preserved candidate IDs, lineage]
 B --> X[Score, availability, rank and correlation diagnostics]
~~~

PowerShell examples, with an already provisioned local evidence root and fresh output paths:

~~~powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src'
python -m societytwin.candidates.academic_cli --input data/processed/candidates/v2-demographics-v23-1000.json --config docs/candidate-academic-correlated-v1.json --evidence-root data/raw/candidate-v2 --seed 42 --output data/processed/candidates/academic-demo-1000.json
python -m societytwin.candidates.academic_cli --input data/processed/candidates/v2-demographics-v23-10000.json --config docs/candidate-academic-correlated-v1.json --evidence-root data/raw/candidate-v2 --seed 42 --output data/processed/candidates/academic-demo-10000.json
~~~

The CLI refuses to overwrite output. Independent reference mode uses docs/candidate-academic-independent-v1.json. Academic transfer and experimental availability, dependency, within-bin and tail assumptions must be retained when later adding finances in Prompt 4; no budget or choice behavior is implied by score generation.


## Prompt 4: experimental economic circumstances

The economic_cli enriches an existing academic cohort without regenerating a candidate. The source academic cohort ID and canonical content hash, full source manifest, configuration hash, seed and stream version are retained under the new economic cohort ID. Candidate IDs, demographics, scores, availability and ranks are preserved. No production workflow uses this enrichment.

The economic evidence inventory is docs/candidate-economic-evidence-manifest.json. We inspected pinned data-turkey aggregate SES, household structure, well-being, housing, Ankara district, scholarship and tuition files. The 2023 provincial SES score loader validated 81 province cells; its units are scores, not income. The upstream 2021 scholarship shares describe placed students; tuition describes programs. These sources do not supply a linked applicant income or student budget distribution. Source rights and independent source verification remain unresolved. Context data are not consumed by the experimental financial generator.

The reference economic-config-v1 draws independent categories low/middle/high with probabilities .30/.50/.20 and an independent uniform annual education budget from 40,000 to 300,000 TRY, labelled for 2026?2027. The categories are experimental labels, not official SES or income. The resource category does not determine the budget and there is no sex, province, age, academic score or catalog dependence. Household income, family and external support, housing, tuition ceiling and practical restrictions remain unknown. Low- and high-resource files change only the experimental budget interval; they are sensitivity assumptions, not confidence intervals.

Household income, candidate-accessible resources and the total annual education budget are separate optional fields. A known zero differs from null. Support inclusion is included, additional or unknown; no baseline external support or scholarship is invented. When explicitly additional support is given, both family and external amounts must be known before being added to the baseline budget; a separate need-aid grant requires reconciliation. If inclusion is unknown and a contribution is supplied, effective total resources remain unknown. Scenario grants are explicitly incremental, applied once after the budget change. Unknown baseline resources remain unknown even if a grant is provided.

The optional allowed_provinces tuple models explicit practical constraints, not willingness to relocate; null means unknown, and codes are validated. Accommodation remains unknown without explicit evidence. Neither same-province residence nor missing accommodation implies zero housing costs.

ProgramCosts wraps a supplied decision-time ProgramFeature: known tuition must be labelled full or net and have a publication date no later than the decision date. A net fee cannot receive another discount. Full tuition without an explicit discount leaves net tuition unknown. Annual costs require matching decision-cycle reference periods; currency conversion is not inferred. Known living/accommodation/transport costs require an observation date no later than the decision date. No database is modified.

Tuition feasibility compares known net tuition with a known tuition ceiling. Total affordability compares known unavoidable costs with the annual budget: a known subtotal above budget is unaffordable; otherwise any missing component yields unknown; only complete costs at or below budget yield known affordable. Unknown tuition is not zero, and a known subtotal is null when no cost component is known. The interface does not rank or filter choices.

EconomicScenario produces a separate immutable EconomicContext: percentage changes to budget, tuition and known other costs and an optional incremental grant do not mutate candidates or the input program. No behavioral sensitivity or priority weights are generated. Program costs and scenario values are supplied explicitly; the engine does not look up registry tuition. The independent random namespaces are candidate-v2:economic-category:v1 and candidate-v2:education-budget:v1. They use sha256-ctr-v1; a fixed source order, seed, config and source hash reproduce results. Changing cohort size changes the enriched build ID; candidate random draws are prefix-stable for unchanged ordered input, while source academic cohort ranks can themselves depend on size.

Seed-42 actual reference builds: the 1,000 cohort has mean annual budget 170,958.98 TRY and categories 314 low, 517 middle and 169 high; the 10,000 cohort has mean 171,392.88 TRY and categories 3,008 low, 4,953 middle and 2,039 high. The matched 1,000 low-resource sensitivity range 20,000?150,000 produces mean 85,479.49 TRY. These are experimental draws, not empirical inference.

With the first 1,000-build candidate's 98,142.02 TRY budget and an artificial program with 70,000 TRY net tuition but unknown other costs, total affordability is unknown. A 20% budget reduction and 20% tuition increase produce 78,513.62 TRY and 84,000 TRY respectively, so known tuition alone exceeds budget. An additional 10,000 TRY grant yields 88,513.62 TRY and the total returns to unknown because other costs are missing. Unknown program tuition remains unknown in every case. The baseline candidate remains unchanged.

~~~powershell
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src'
python -m societytwin.candidates.economic_cli --input data/processed/candidates/v2-academic-v12-correlated-1000.json --config docs/candidate-economic-reference-v1.json --seed 42 --output data/processed/candidates/economic-demo-1000.json
python -m societytwin.candidates.economic_cli --input data/processed/candidates/v2-academic-v12-correlated-10000.json --config docs/candidate-economic-reference-v1.json --seed 42 --output data/processed/candidates/economic-demo-10000.json
~~~

The CLI uses only its configured experimental model, so no economic evidence root is required for this mode; the separate context loader accepts an explicit root, relative filename and fingerprint. The CLI refuses to overwrite files. Prompt 5 must add behavioral and priority models separately; no claim about a candidate's response to an economic change follows from these constraints.


## Prompt 5: experimental decision profiles

The implementation adds persistent behavioral traits, subject interests and baseline priorities to the economic cohort, without generating university choices. These attributes are experimental and are not calibrated to applicant behavior. Earlier demographic or score evidence does not validate them. The inventory in `candidate-v2-evidence-manifest.json` includes 2021 Ankara origin-destination and province mobility aggregates. These provide contextual flows, not individual willingness to relocate, complete preference lists, priorities, personality, or responses to economic changes. Scholarship placement shares and placed-choice ranks likewise do not establish individual scholarship dependence or submitted lists. There is no directly measured applicant trait, interest, factor-weight or shock-response distribution in the inventoried sources.

```mermaid
flowchart LR
 D[Demographics] --> C[Canonical candidate]
 A[Academic] --> C
 E[Economic circumstances] --> C
 B[Behavior] --> C
 P[Interests and priorities] --> C
 C --> X[Shared decision input]
 S[Economic scenario] --> X
 X --> M1[Future method A]
 X --> M2[Future method B]
```

The four traits are financial response sensitivity, relocation flexibility, subject flexibility, and admission uncertainty tolerance. Each is independently Beta(2,2), generated as the middle of three uniform draws; this implies an experimental mean of 0.5. Their intended downstream roles are respectively adjustment to shock response, willingness to compromise on geography, treatment of alternative subjects, and application strategy under uncertainty. Only financial response is applied to scenarios here; no admission probability or university ranking is inferred. Random streams use SHA-256 counter mode, separate versioned namespaces for every trait, interest profile, and priority factor, keyed by seed and candidate ID. Geographic and language preferences are unknown rather than drawn. No demographic field controls these traits or interests.

Taxonomy `candidate-subjects-v1` uses agriculture, arts, business, education, engineering, health, humanities, law, natural_sciences, social_sciences, technology and other. Three subjects are selected uniformly without replacement, with illustrative affinities 1, 0.6 and 0.3. These are synthetic categories, not a program taxonomy crosswalk. Unknown mode returns no interests. Preferred province and language are explicitly unknown.

The five factors are subject_fit, affordability, location, selectivity and language. A softmax normalizes their logits. Each starts at zero with independent normal variation of standard deviation 0.5; conditional mode adds `max(0,min(1,1-budget/300000))` to affordability, `0.5*(1-relocation_flexibility)` to location, and `0.5*(1-subject_flexibility)` to subject fit. The annual TRY 300,000 reference is an assumption, not a catalog statistic. Missing budget omits that dependency rather than imputing a budget. Configuration can select unconditional priorities or unknown priorities and change coefficients. The household category is not used.

The shared decision input holds the immutable candidate, economic scenario, decision date, reference cycle, effective budget, effective priorities, configuration and provenance. Baseline practical constraints remain accessible on the candidate. It rejects program-specific cost changes, which belong in the existing program-specific economic context; no program utility, ranking, placement or LLM is executed. Additional family and external support follow the economic layer's included/additional/unknown rules; uncertain accounting produces an unknown effective budget. Scenario grants are incremental, annual, and currency/period checked.

In behavioral-response mode, for reconciled baseline funds B and effective funds E, shock is clipped to [-10,1] from `(B-E)/B`; the affordability weight is multiplied by `exp(response_coefficient * financial_response_sensitivity * shock)` and all weights are renormalized. The reference coefficient is 1. Resource increases decrease affordability weight under this assumption. Zero B with zero E means zero shock; zero B with positive E, unknown funds, or missing profile produces an explicit unavailable response. Circumstances-only mode changes resources without changing weights. These directions are model assumptions, not observed human responses.

Reference builds use seed 42; full machine-readable diagnostics are stored in ignored `data/processed/candidates/v2-intelligence-v1-diagnostics.json`. Both 1,000 and 10,000 builds reproduced exactly after rebuilding in memory, have complete priority and interest coverage, and unknown preferred province and language for all candidates. Trait means for the 1,000 build are 0.4999, 0.4996, 0.5016 and 0.5085; for 10,000 they are 0.5025, 0.5012, 0.5026 and 0.5014. Mean affordability weights are 0.2535 and 0.2522. Budget/affordability correlations are -0.380 and -0.402; relocation/location -0.154 and -0.178; subject flexibility/subject fit -0.201 and -0.199. These are simulated consequences, not empirical findings.

In matched 1,000-candidate demonstrations, mean affordability is 0.2535 at baseline, 0.2624 after a 10% cut, 0.2809 after a 30% cut, 0.3003 after a 50% cut, and 0.2363 after a 20% increase, with behavioral response. Circumstances-only remains 0.2535 throughout. At a 30% cut, the mean increase is 0.0087 among sensitivity below 0.25 and 0.0470 above 0.75. With coefficients 0.5 and 2 it is 0.0135 and 0.0568. Conditional and unconditional mean baseline affordability were 0.2535 and 0.2024 on the same candidate draws. The baseline remained unchanged. The scenario statistics were run before final cent-rounding alignment with the existing economic layer; displayed precision is unaffected. These alternatives are not confidence intervals.

Offline reproduction, in a configured environment with `src` on `PYTHONPATH`:

```powershell
python -m societytwin.candidates.intelligence_cli --input data/processed/candidates/v2-economic-v11-reference-1000.json --config docs/candidate-intelligence-reference-v1.json --seed 42 --output data/processed/candidates/NEW-OUTPUT.json
```

Use the 10,000 input for the larger build. The CLI refuses to overwrite existing files. A future method A and method B should receive the same `DecisionInput`; Prompt 6 must adapt global weights to individual weights, avoid income-band cost coefficients, use persistent subject affinities instead of regenerating them, avoid treating historical cutoff as prestige, and avoid catalog-dependent budget imputation. Program-to-taxonomy matching and complete preference generation remain future work.


## Prompt 6 work in progress: registry and prototype

Prompt 6 is incomplete. A read-only development copy of the pinned `d97fbb3` university database has SHA-256 `d953f326bc0dfd30954d1a2ab9c06f4cdd67ab43914f992f83f9d05df406848d`. Snapshot `sha256:63902253e38849bfb78234fae094f9d33fde31ade011680b31f9dd4a490e6320` contains 1,814 programs and 22 institutions. All 1,814 codes match the separately pinned `de2692e` pre-placement extract, SHA-256 `83aa00f32f485df03fa758e651651c4d0f18e5f35aa7f3d76805ee0655d4a490e6320`. The extract lists 1,882 2026 entries. The registry snapshot records September 2026 retrieval, after the modeled decision date. Guide publication timing is not independently verified. The prototype joins only matching code and score type, uses guide fields and prior-year guide rank, and leaves tuition and language unknown; it is not a verified decision-time catalog. University identity and program-name conflicts need review before use.

`method_a_v2.py` provides a preliminary Turkish-normalized keyword mapping. In the matching registry catalog, 887 programs have a single keyword category, 44 have ambiguous matches and 883 have no match. This mapping is not validated; the ignored `method-a-prototype-subject-audit.json` records every match for review. The prototype filters modeled score-type absence and explicit geographic restrictions, retains unknown score availability as uncertain, and sorts by weighted subject affinity with neutral placeholders for other features. This is infrastructure exploration, not the requested final utility or eligibility model. It does not yet integrate economic scenarios, program tuition, full compatibility, vectorized scaling, reproducible CLI exports or actual preference experiments. Do not use it for a production decision or regard it as Prompt 6 acceptance.

After Prompt 5's final monetary rounding, matched 1,000-candidate mean budgets for 0%, -10%, -30%, -50%, +20% changes were 170958.9765, 153863.0790, 119671.2834, 85479.4881 and 205150.7718 TRY. Behavioral-response mean affordability priorities were 0.25346864, 0.26240306, 0.28092733, 0.30027508 and 0.23628333; circumstances-only stayed at 0.25346864. These remain experimental model outputs.


## Prompt 6B: experimental statistical preferences

The prototype is extended by `method_a_engine.py` and `method_a_cli.py`. The main run uses the pinned 1,814-program Ankara snapshot as an experimental 2026-27 environment, with recorded September 2026 source retrieval and without claiming exact historical availability. Strict mode refuses to build because the pre-placement guide publication timing has not been independently verified. The old prototype's limited catalog view remains available for inspection; it is not a verified reconstruction. The imported registry is opened read-only and is not changed. Code, score type and normalized university name are reconciled with the guide; 12 identity conflicts are retained with their registry fees/language unknown. The guide supplies prior-cycle rank; final 2026 cutoffs are not used. Historical code reuse and exact historical source publication remain limitations.

The experimental catalog contains 1,768 known net fees, 572 known languages and 1,463 prior ranks. Net tuition is used directly, never discounted a second time; null tuition is not free. The subject keyword mapping `subject-keywords-v2` normalizes Turkish and removes parenthesized variants, leaving multi-category matches unresolved. Of 1,814 programs, 1,312 have a single match, 179 are ambiguous and 323 unmatched. This improves on the prior 887 single classifications; it is not validated, and the diagnostic export contains title-level audit rows.

The modeled compatibility rule excludes explicitly unavailable candidate score types, explicit province restrictions, and known net tuition exceeding modeled budget or an explicit compatible tuition ceiling. Unknown score availability and missing tuition are retained with uncertainty. Other special conditions, citizenship, living costs, actual participation and diploma eligibility are not resolved; do not use these lists as placement eligibility. The catalog may contain programs restricted to special applicant groups.

Individual normalized priority weights multiply five features: subject affinity from persistent interests; tuition attractiveness `max(0,1-net_fee/effective_budget)` (zero fee yields one); actual preferred-province match when known; prior-rank selectivity `clip(1-log(1+rank)/log(1+score_type_reference),0,1)`; and actual preferred-language match when known. Score-type rank references are experimental fixed constants, not denominators measured from applicants, reputation or admission probability. Missing values use the configurable 0.5 reference; the alternative 0.25 is a sensitivity assumption. The weighted known-feature coverage is reported. The utility is the sum of weighted values, rounded to 12 decimal places for stable ties, followed by textual program code tie-break. Budget changes and grants pass once through the existing decision context; targeted fees change only derived catalog values. Financial response affects effective priorities. Relocation and subject flexibility affect the baseline weights from Prompt 5 and are not applied twice. Admission-uncertainty strategy is deferred, not inferred from cutoff ranks. No taste noise is used. An experimental outside option excludes utilities below 0.45 and maximum list length is 24.

The 1,000-candidate run evaluated 1,814,000 pairs: 987 nonempty lists, 13 with no modeled feasible alternatives, mean length 23.683, median 24. The 10,000-candidate run evaluated 18,140,000 pairs: 9,937 nonempty, 63 no feasible alternatives, mean 23.8421, median 24. No generation failures were observed. Total CLI elapsed time was 2.86 and 25.40 seconds respectively; output sizes were 1,499,040 and 15,045,027 bytes. Peak memory was not measured. Rebuilding with reversed catalog and batch size 17 reproduced both sets of envelopes exactly; identities were preserved.

For 1,000 matched candidates, among the 987 with nonempty baseline and scenario lists, first choices changed for 0 under the 30% budget cut with unchanged priorities, 0 with behavioral response, 0 under a 20% foundation tuition increase, and 1 with a 50,000 TRY grant. Across all 1,000, any-list changes were 4, 6, 4 and 15 respectively. No candidates transitioned to/from empty. Top-five overlap among comparable nonempty lists was 99.98%, 99.98%, 99.98% and 99.90%. Mean affordability weight was 0.25347 baseline and circumstances-only, 0.28093 for behavioral response. These are simulated consequences, not causal estimates. Reducing the missing value from 0.5 to 0.25 changed first choice for 385 of 920 comparable nonempty cases, produced 67 transitions to empty, and gave 72.89% top-five overlap. The mean weighted feature coverage of retained baseline choices was 0.494, showing important missingness dependence.

The Method B boundary `shared_decision_input` projects the canonical candidate, derived resources and priorities, full catalog, scenario, catalog fingerprint, per-alternative modeled compatibility and rank intervals without Method A utility or shortlist. It is a development interface, not a validated placement or applicant-eligibility decision. The full catalog remains too large for an LLM prompt; later shortlisting requires independent coverage and exclusion-bias evaluation.

Reproduction in the existing environment (ensure `src` is on `PYTHONPATH` and numpy/pydantic are available):

```powershell
python -m societytwin.candidates.method_a_cli --input data/processed/candidates/v2-intelligence-v1-reference-1000.json --registry data/processed/university/method-a-university-simulation-d97fbb3.sqlite3 --guide data/raw/candidate-v2/ankara_kilavuz_preplacement_2019_2026.csv --snapshot sha256:63902253e38849bfb78234fae094f9d33fde31ade011680b31f9dd4a490e6320 --mode experimental --output data/processed/candidates/NEW-PREFERENCES.json --diagnostics data/processed/candidates/NEW-DIAGNOSTICS.json
```

For the larger cohort substitute the 10,000 input. Scenario and sensitivity configuration files under `docs/candidate-method-a-*-v1.json` can be provided using `--scenario` or `--config`; the CLI refuses existing output paths. Published features, candidate distributions, choices and behavioral response remain experimental with missing evidence and no validation against submitted preference lists.


## Prompt 6C stabilization and Prompt 7 scaffold

The original 6B configuration and exports remain unchanged. The separately configured 6C reference uses `candidate-method-a-stabilized-v1.json`: it excludes 64 explicitly identifiable specialist-track programs whose eligibility cannot be established for these candidates. The guide has uninterpreted condition codes on another 1,476 programs; 274 have no identified special restriction. Neither category is proof of formal eligibility. Citizenship and other restrictions are not invented. Restriction information and compatibility uncertainty are included in the shared projection. The original 6B policy remains `allow_uncertain`.

The targeted mapping pass uses normalized repeated titles, raising singly mapped programs from 1,312 to 1,508; 179 remain ambiguous and 127 unmatched. Earlier 6C files before `method-a6c-final-*` used outdated mapping diagnostic counts and an older catalog fingerprint; use the final baseline files for the corrected manifest. Individual program mapping and raw guide condition codes remain available for review.

The 1,000-candidate stabilized baseline generated 987 nonempty lists and 13 with no modeled feasible alternative, mean length 23.674. The 10,000 build generated 9,937 and 63, mean length 23.8307, with no failures. Both lists reproduced after catalog reversal and batch size 17. In the 1,000 build, 986 lists reach the maximum. An experimental relative utility-gap threshold 0.1 reduced this to 858 and mean length to 22.456; it is a sensitivity assumption, not observed applicant behavior.

There are 1,148 known zero-tuition programs, 620 known positive-tuition programs, and 46 unknown. Median positive tuition is 600,000 TRY. Every one of the 987 baseline first choices has known zero tuition; 672 belong to foundation and 315 to public universities. Zero tuition does not mean zero living or total cost. In the 1,814,000 candidate-program pairs, before compatibility filtering, a 30% budget cut changed the clipped affordability feature for 5,717 pairs and made those same pairs cross the modeled hard-budget boundary; a 50,000 TRY grant made 8,211 pairs newly affordable. Zero-fee first choices and a catalog with many zero-fee substitutes explain much of the muted ranking response. All programs are in Ankara, so destination variation is absent.

For matched stabilized scenarios, first-choice changes among 987 comparable nonempty lists were 0 for the 30% cut in each response mode, 0 for a 20% foundation tuition increase and 1 for the grant; any-list changes among 1,000 were respectively 5, 10, 5 and 17. No aggregate direction is imposed. The subject-gap alternative changes 128 lists relative to stabilized baseline.

Across all candidate-program pairs, missing feature fractions are 16.87% subject, 2.54% affordability, 100% location, 19.35% selectivity and 100% language. Their average missing priority weights per pair are 0.0353, 0.0064, 0.2125, 0.0319 and 0.1597. Every candidate has unknown preferred location and language; this is not the same as indifference. Utility lower and upper bounds and known-weight coverage now accompany selected-candidate explanations; these are deterministic missing-data bounds, not confidence intervals. None of the 987 first choices meets the strong sufficient non-overlapping-bounds condition. The known location and language gaps drive sensitivity to the arbitrary unknown-feature value.

The candidate financial response trait acts through the effective priority transformation; relocation and subject flexibility affect baseline priority generation and are not applied again as program features. Admission uncertainty tolerance is currently inactive. Strict historical mode remains unavailable without verified publication timing.

The Prompt 7 scaffold `method_b_v2.py` supplies a candidate-specific, subject-stratified deterministic shortlist independent of Method A rankings, a structured prompt, strict identity/code/position validation, and clearly labeled artificial offline responses. `method_b_cli.py` writes one result per candidate incrementally and does not call a provider. It is not connected to the existing MatrAIx PersonaJsonSurvey runtime; the existing batch runtime is survey-specific and accepts single-choice answers, so a genuine ranked-decision adapter, failure recovery/resume, prompt limits, matched-method comparisons and an authorized real-model pilot remain unfinished. Existing `matraix_runtime.py`, `matraix_batch.py`, `matraix_projection.py` and the scenario prompt renderer were inspected. Do not describe the stub as MatrAIx model output.

The Method B offline scaffold processed 100 candidates in 11.2 seconds and 1,000 in 153.94 seconds: 100 and 1,000 completed respectively, with no stub-processing failures and no model calls. Prompt sizes ranged from 6,976 to 55,138 characters in the larger run; these are not measured model tokens. The 1,000-record ignored JSONL is 1,197,348 bytes. Incremental writing and per-candidate exception records exist, but resume, retry, cancellation, safe replay, token-budget enforcement, full-catalog versus shortlist comparison, and actual MatrAIx runtime integration are not complete. These artificial lists demonstrate data plumbing only; no model or human behavior was simulated. A real-model pilot has not been executed or fully prepared.

The early `method-a6c-missingness-exposure.json` incorrectly counted all positive-tuition pairs as changed after a budget shock even when both feature values clipped to zero; use `method-a6c-financial-exposure-corrected.json` for the corrected 5,717 count. Both counts are before compatibility filtering.


## Prompt 7B: ranked persona-runtime boundary and matched shortlists

`matraix_ranked_runtime.py` and `matraix_ranked_worker.py` add an isolated subprocess boundary that loads the actual upstream MatrAIx persona YAML loader and system template. For an explicitly authorized actual-runtime request, the worker calls upstream `playground.model_client.build_json_client` once with the selected model and submits the structured candidate and program task. This reuses the upstream persona and provider primitives, not `PersonaJsonSurvey`, whose survey envelope is single-choice. The full canonical candidate and effective context remain in the task JSON; the upstream persona document itself is a minimal synthetic-applicant representation. The existing resident workflow is unchanged.

The sibling `MatrAIx-Persona-8B` checkout is present. The local upstream default is `anthropic/claude-haiku-4-5`, which is not evidence that a MatrAIx-Persona-8B model is configured or installed. No `MATRIX_PERSONA_MODEL` override or local `OPENAI_BASE_URL` was observed in the checked environment, and no tokenizer.json was found in the checkout. Model weights, an authorized endpoint, supported context window and pricing remain unverified. Zero actual inference calls were made. Do not label the upstream default as the MatrAIx-Persona-8B model.

The worker has distinct `offline` and `matraix` modes; actual inference requires an explicit model and authorization flag. The prompt character limit is a conservative operational guard, not a tokenizer-based context-window guarantee. A missing or empty shortlist produces no-feasible-alternatives rather than a model call. Parsed results are checked against candidate identity, shortlist codes, unique contiguous positions and the canonical preference envelope. Unknown guide conditions remain visible; no claim of official eligibility is made.

`method_b_store.py` stores raw response, raw hash, validated envelope and provenance in one atomically published per-candidate record. A run manifest and request identity include candidate, scenario, ordered program facts, prompt/persona/schema versions, model settings and runtime source fingerprints. Existing records are revalidated before replay; a mismatched manifest or request is refused. This is local replay, not independent model reproducibility. Failed candidates currently appear in CLI output and are retried on resume; durable structured failure records, bounded retries, concurrency controls and complete context-token accounting remain unfinished.

One offline 100-candidate batch initially completed 72 and recorded 28 worker-update failures while the worker interface was changing. After the interface fix, resume revalidated those 72 and completed the other 28 with no duplicate records; a subsequent replay revalidated all 100, no model calls. The results contain 97 artificial nonempty and three no-feasible alternatives. A new source-fingerprinted three-candidate offline batch and replay both succeeded. The preceding 100-candidate manifest predates the final source-fingerprint addition and is preserved as a historical artifact; replay under the newer manifest format intentionally refuses it.

The independent subject-stratified shortlist was evaluated for the first 100 existing candidates, with 97 nonempty full-catalog lists. Size 30 retained the full-catalog first choice for 11.34% and an average 7.43% of the top 24; size 60 retained 23.71% and 14.56%. A1 vs A2 first-choice agreement among 96 comparable nonempty lists was 11.46% and 23.96% respectively. This is shortlist information loss, not a comparison of human realism. For artificial offline fixtures only, A2 vs stub first-choice agreement was 1/96; those stub rankings are not model decisions.

The previously skipped upstream schema/loader/template test passed with `SOCIETYTWIN_TEST_PROJECTION_ROOT` pointing to the existing upstream checkout and `SOCIETYTWIN_TEST_PROJECTION_PYTHON` to the Digital Society Twin `.venv` interpreter. The `.venv-persona` child failed the same test because it lacks Jinja2; no dependencies were installed. Four other external-runtime tests remain skipped because their separate runtime configuration was not supplied.

Offline CLI example (the chosen run directory must not exist):

```powershell
$env:PYTHONPATH='src'
python -m societytwin.candidates.method_b_runtime_cli --mode offline --count 3 --input data/processed/candidates/v2-intelligence-v1-reference-1000.json --registry data/processed/university/method-a-university-simulation-d97fbb3.sqlite3 --guide data/raw/candidate-v2/ankara_kilavuz_preplacement_2019_2026.csv --snapshot sha256:63902253e38849bfb78234fae094f9d33fde31ade011680b31f9dd4a490e6320 --runtime-python 'C:/Users/Lenovo/Desktop/Digital Society Twin/.venv/Scripts/python.exe' --matraix-root 'C:/Users/Lenovo/Desktop/MatrAIx-Persona-8B' --run-dir data/processed/candidates/NEW-RUN
```

Use the same arguments with `--mode replay --resume` to validate saved records. An actual pilot additionally needs `--mode matraix`, explicit `--model`, `--authorize-inference`, confirmed access and resources. The adapter has not been verified with an actual model, and no inference is authorized by the offline demonstration. Method B technical acceptance remains incomplete until actual task/provider integration, runtime recovery, token limits and the remaining safeguards are verified.
