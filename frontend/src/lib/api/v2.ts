import { ApiError, toApiError } from "./client";

export { ApiError, toApiError };

/**
 * Typed client for /api/v2 (the national pipeline). Requests go to the page's own origin; Next forwards
 * them to the local API. The types mirror societytwin.national.service; null always means "unknown".
 */

type Query = Record<string, string | number | boolean | string[] | null | undefined>;

function qs(query?: Query): string {
  if (!query) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => params.append(key, v));
    else params.set(key, String(value));
  }
  const s = params.toString();
  return s ? `?${s}` : "";
}

export async function v2<T>(path: string, opts: { query?: Query; body?: unknown; method?: "GET" | "POST"; signal?: AbortSignal } = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v2${path}${qs(opts.query)}`, {
      method: opts.method ?? (opts.body !== undefined ? "POST" : "GET"),
      headers: opts.body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    });
  } catch (err) {
    throw toApiError(err);
  }
  const text = await response.text();
  let data: unknown;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      if (!response.ok) {
        const clean = text.trim();
        const msg = clean === "Internal Server Error"
          ? "Backend request failed or timed out (HTTP 500). Check the local API server logs."
          : clean.slice(0, 200) || `Request failed (${response.status})`;
        throw new ApiError(response.status, `http_${response.status}`, msg);
      }
      throw new ApiError(response.status, "invalid_json", "The server returned a non-JSON response.");
    }
  }
  if (!response.ok) {
    const env = (data ?? {}) as { error?: { code?: string; message?: string; details?: unknown; request_id?: string } };
    throw new ApiError(response.status, env.error?.code ?? `http_${response.status}`, env.error?.message ?? `Request failed (${response.status})`,
      env.error?.details, env.error?.request_id);
  }
  return data as T;
}

// ---------------------------------------------------------------- shared
export type Scope = {
  label: string; scope_code: string; requested_provinces: string[] | "all"; provinces_with_records: string[];
  province_count: number; province_reference_count: number; excluded_count: number;
};
export type Weights = { sum: number; mean: number; min: number; max: number; cv: number; kish_design_effect: number; definition: string };
export type PopulationListItem = {
  population_id: string; generated_at: string; reference_year: number; seed: number; synthetic_size: number; scope: Scope;
  represented_population: number; generator_version: string; weights: Weights; timings: { generation_seconds: number } | null;
  label: string; controls_fingerprint: string;
  /** How marital status and education were fitted (absent on very old API responses). */
  calibration?: PopulationCalibration;
};
export type PopulationCalibration = {
  mode: "national_age_seeds" | "ankara_marital_transfer" | "flat_seed"; calibrated: boolean; calibration_year: number | null;
  seed_sha256: string | null; label: string; warning?: string;
};
export type AgeSeedStatus = {
  status: "available" | "missing" | "disabled" | "invalid" | "integrity_warning"; calibrated_generation: boolean; message: string;
  calibration_year?: number; seed_sha256?: string; seed_version?: string;
};
export type PopulationList = { items: PopulationListItem[]; default_population_id: string | null };

export type FieldEvidence = {
  evidence: string; table_id?: string; source_year?: number; geo_level?: string; source_ids?: string[]; method?: string;
  method_text?: string; conditioning?: string[]; unobserved_joint_with?: string[]; limitations?: string[]; reason?: string;
  universe_min_age?: number | null; universe_note?: string; structural_zeros?: boolean;
};
export type Profile = { profile_id: string; province_code: string; province_name: string; reference_year: number;
  fields: Record<string, FieldEvidence>; source_years: Record<string, number> };

export type PopulationDetail = PopulationListItem & {
  excluded_provinces: { province_code: string; province_name: string; reason: string }[];
  allocation: { method: string; rule: string; min_records_per_province: number;
    provinces: { province_code: string; province_name: string; records: number; population: number; root_year?: number;
      collapsed_cells?: { cell: string[]; population: number; into: string[] | null }[] }[] };
  calibration: { province_code: string; calibrated: boolean; converged: boolean; iterations: number; max_relative_error: number;
    margins: string[]; unreachable_cells: unknown[]; weight_ratio_min: number; weight_ratio_max: number }[];
  profiles: Record<string, Profile>;
  dependency_model: { nodes: { id: string; kind: string; evidence?: string; options?: { table_id: string; method: string }[] }[];
    edges: { from: string; to: string; basis: string }[]; not_modelled: Record<string, string>; methods: Record<string, string> };
  constraint_rules: { rule_id: string; kind: string; fields: string[]; description: string; justification: string }[];
  fields_not_modelled: Record<string, string>; source_versions: { controls_fingerprint: string; sources: Source[] };
  content_sha256: string; config: Record<string, unknown>; files: Record<string, { sha256: string; bytes: number }>;
};

export type Category = { value: string; label: string; records: number; weighted: number; weighted_share: number | null; record_share: number | null };
export type Distribution = { field: string; records: number; weighted_total: number; categories: Category[]; available: boolean; note: string | null };
export type ProvinceCount = { province_code: string; province_name: string; records: number; weighted: number };
export type PyramidRow = { age_group: string; male_weighted: number; female_weighted: number; male_records: number; female_records: number };
export type Summary = {
  population_id: string; filters: Record<string, unknown>; records: number; total_records: number; represented_population: number;
  reference_year: number; provinces: ProvinceCount[]; distributions: Distribution[]; pyramid: PyramidRow[]; scope: Scope;
  source_years: { province_code: string; province_name: string; reference_year: number; source_years: Record<string, number> }[];
  weighting: string; label: string;
};

export type RecordRow = Record<string, string | number | boolean | null> & { synthetic_id: string; province_code: string; province_name: string;
  age: number; age_group: string; sex: string; population_weight: number };
export type RecordsPage = { items: RecordRow[]; total_matching: number; offset: number; limit: number; sort: string; direction: string };

export type PersonaAttribute = { field: string; label: string; value: string | number | null; display: string;
  status: "visible" | "hidden" | "unavailable" | "not_applicable"; reason: string | null; evidence: FieldEvidence };
export type Persona = {
  persona_id: string; kind_label: string; template_version: string; synthetic_id: string; population_id: string;
  province_code: string; province_name: string; attributes: PersonaAttribute[]; model_visible: Record<string, string>;
  hidden: { field: string; reason: string }[]; model_visible_fields: string[]; persona_card: string; persona_card_sha256: string;
  eligibility: { adult: boolean; age: number; rule: string }; limitations: string[];
  provenance: { population_id: string; synthetic_id: string; provenance_profile: string; generator_version: string; generation_seed: number;
    reference_year: number; source_years: Record<string, number>; source_ids: string[] };
  population_weight: number;
};
export type MasterPersonaLayer = "core" | "behavior" | "overlay" | "context";
export type MasterPersonaAttribute = {
  field: string; label: string; layer: MasterPersonaLayer; group: string; dtype: string; unit: string | null;
  value: string | number | boolean | null; display: string;
  status: "available" | "hidden" | "unavailable" | "not_applicable"; reason: string | null;
  domains: string[];
  evidence: { evidence: string; dataset?: string; source_year?: number | null; geo_level?: string };
};
export type MasterPersonaHighlights = {
  district_or_settlement: string; ses_tier: string; income_quintile: string; household: string;
  occupation_or_role: string; primary_commute: string; car_ownership: string; life_satisfaction: string;
};
export type MasterPersonaProfile = {
  schema_version: string; synthetic_id: string; province_code: string; province_name: string; district_name: string | null;
  total_parameters: number; populated_parameters: number;
  layer_counts: Record<MasterPersonaLayer, number>;
  layer_titles: Record<MasterPersonaLayer, string>;
  domain_labels: Record<string, string>;
  tuik_package_loaded: boolean;
  values: Record<string, string | number | boolean | null>;
  attributes: MasterPersonaAttribute[];
  layers: Record<MasterPersonaLayer, MasterPersonaAttribute[]>;
  expenditure_shares: {
    food: number; housing_and_energy: number; transport: number; restaurant_and_hotel: number;
    clothing: number; communication: number; recreation_and_other: number;
  };
  highlights: MasterPersonaHighlights;
  domain_cards: Record<string, string>;
};
export type MasterPersonaSchemaCatalog = {
  schema_version: string; total_parameters: number;
  layer_counts: Record<MasterPersonaLayer, number>;
  layer_titles: Record<MasterPersonaLayer, string>;
  domain_labels: Record<string, string>;
  domain_parameter_counts: Record<string, number>;
  parameters: {
    field: string; label: string; layer: MasterPersonaLayer; group: string; dtype: string;
    unit: string | null; default_evidence: string; dataset: string; domains: string[];
  }[];
};
export type LinkedHouseholdMember = {
  synthetic_id: string; age: number; age_group: string; sex: string; marital_status: string;
  household_role: string; labour_status: string; student_status: string;
};
export type LinkedHousehold = {
  household_id: string; province_code: string; province_name: string; district_name: string | null;
  household_type: string; household_size: number; adult_count: number; minor_count: number;
  shared_dwelling_tenure: string; shared_dwelling_rooms: string;
  shared_heating_system: string; shared_heating_fuel: string; shared_car_ownership: boolean;
  pooled_monthly_income_try: number; oecd_equivalence_scale: number; equivalised_monthly_income_try: number;
  members: LinkedHouseholdMember[];
};
export type RecordDetail = {
  record: RecordRow; persona: Persona; master_persona?: MasterPersonaProfile;
  linked_household?: LinkedHousehold | null; profile: Profile; evidence_levels: Record<string, string>; label: string;
};

export type ProvinceCoverage = {
  province_code: string; province_name: string; nuts3_code: string; nuts2_code: string; nuts1_code: string; nuts1_name: string;
  iso_3166_2: string; has_population_controls: boolean; control_tables: string[]; context_indicators: number; records: number;
  represented_population: number | null;
};
export type Geography = { classification: string; provinces: ProvinceCoverage[]; controls_status: string;
  provinces_with_population_controls: number; province_count: number };

export type AnkaraDistrictItem = {
  district_name: string; lat: number; lon: number; svg_x: number; svg_y: number;
  zone: "metropolitan_core" | "suburban_corridor" | "outer_rural";
  total_population: number; urban_share_pct: number; ses_average_score: number;
  ses_upper_ab_pct: number; ses_middle_c_pct: number; ses_lower_de_pct: number;
  transit_corridors: string[]; synthetic_records: number; represented_population: number;
};
export type AnkaraDistrictsAtlas = {
  schema_version: string; province_code: string; province_name: string; reference_year: number;
  district_count: number; total_official_population: number; ses_min: number; ses_max: number;
  districts: AnkaraDistrictItem[];
};

export type EnvironmentPoint = { period: string; year: number | null; value: number | null; value_status: string; observation_type: string };
export type EnvironmentIndicator = { indicator_id: string; label: string; label_tr: string | null; unit: string; value: number | null;
  value_status: string; source_year: number | null; source_period?: string | null; multi_year_period?: boolean; years_from_reference: number | null;
  geo_level: string; source_id: string; source_ref: string; history: EnvironmentPoint[]; projections?: EnvironmentPoint[]; note: string | null };
export type EnvironmentProjection = { indicator_id: string; label: string; label_tr: string | null; unit: string; source_id: string; theme: string;
  points: EnvironmentPoint[]; note: string };
export type Environment = {
  province: { province_code: string; province_name: string; nuts3_code: string }; reference_year: number;
  domains: Record<string, EnvironmentIndicator[]>; empty_domains: string[]; indicator_count: number; projections?: EnvironmentProjection[];
  structurally_unavailable_datasets: { source_id: string; title: string | null; theme: string | null; coverage: string; value_status: string; note: string }[];
  population_controls: { table_id: string; attribute: string | null; title: string; available: boolean; source_year: number | null; geo_level: string | null }[];
  notes: string[]; empty: boolean;
};

export type Filters = {
  province_codes?: string[]; age_min?: number; age_max?: number; age_groups?: string[]; sexes?: string[]; marital_statuses?: string[];
  education_levels?: string[]; labour_statuses?: string[]; household_size_classes?: string[]; household_types?: string[];
  urbanicities?: string[]; district_names?: string[]; ses_tiers?: string[]; income_quintiles?: string[];
  dwelling_tenures?: string[]; car_ownerships?: string[]; primary_commute_modes?: string[]; student_statuses?: string[];
  adult_only?: boolean;
};

export type CohortSampleSummary = { sample_id: string; config: SampleConfig; selected: number; created_at: string };
export type SampleConfig = { size: number; method: "simple_random" | "weighted" | "stratified"; seed: number; strata_field: string | null };
export type Cohort = {
  cohort_id: string; name: string; description: string | null; population_id: string; population_content_sha256: string;
  filters: Filters; definition_hash: string; created_at: string; status: string; status_detail: string;
  eligible_records: number | null; eligible_weighted_population: number | null; minors: number | null; samples: CohortSampleSummary[];
};
export type CohortPreview = { population_id: string; filters: Filters; eligible_records: number; eligible_weighted_population: number;
  minors: number; provinces: ProvinceCount[]; distributions: Distribution[]; note: string };
export type Sample = {
  sample_id: string; cohort_id: string; population_id: string; config: SampleConfig; config_hash: string; eligible_records: number;
  eligible_weighted_population: number; selected: number; strata: { stratum: string; eligible: number; weighted: number; allocated: number; drawn: number }[] | null;
  sum_analysis_weights: number; algorithm_version: string; members_sha256: string; created_at: string; weight_note: string;
  members: { synthetic_id: string; inclusion_probability: number; population_weight: number; analysis_weight: number }[];
};
export type SamplePersona = { persona_id: string; synthetic_id: string; province_code: string; province_name: string;
  model_visible: Record<string, string>; eligibility: Persona["eligibility"]; persona_card_sha256: string;
  attributes: Record<string, string>; master_highlights?: MasterPersonaHighlights;
  master_populated_parameters?: number; master_total_parameters?: number;
  inclusion_probability: number; analysis_weight: number };
export type SamplePersonas = { sample_id: string; population_id: string; total: number; offset: number; limit: number; items: SamplePersona[]; template_version: string;
  master_schema?: { schema_version: string; total_parameters: number; layer_counts: Record<MasterPersonaLayer, number>; domain_parameter_counts: Record<string, number> } };

export type ExperimentDefinition = {
  title: string;
  scenario: { title: string; description: string; parameters: { name: string; label: string; value: number | string; unit: string | null }[];
    hypothetical: boolean; source_note?: string | null; version?: string };
  task: { instruction: string; response_type?: string; options: { id: string; label: string }[]; allow_other_text: boolean;
    ask_rationale: boolean; adult_only: boolean; version?: string };
  environment: { province_code: string | null; context_indicators: string[] };
  cohort: { cohort_id: string; sample_size: number; sampling_method: string; seed: number; strata_field?: string | null };
  model: {
    backend: "stub" | "matraix" | "native_async" | "local_qlora";
    transport: "fake" | "live";
    model?: string | null;
    temperature: number;
    seed?: number | null;
    max_output_tokens?: number;
    temperature_scale?: number | null;
  };
  execution: {
    repetitions: number;
    max_attempts: number;
    max_calls: number;
    max_cost_usd?: number | null;
    paraphrase_variants?: number;
  };
  persona?: {
    visible_fields?: string[] | null;
    include_socioeconomic?: boolean;
    include_budget_ledger?: boolean;
    master_domain?: "transit_mobility" | "housing_energy" | "economy_consumption" | "digital_economy" | "public_services_wellbeing" | "education_career" | "full_84" | null;
    field_selection?: {
      schema_version?: "persona-field-selection-1";
      allowlist: string[];
      required?: string[];
      optional?: string[];
      max_attributes?: number;
      missingness?: "omit" | "error";
      sidecar_root?: string | null;
      sidecar_id?: string | null;
    } | null;
  };
  scenario_ref?: {
    scenario_id: string;
    scenario_version: string;
    question_id: string;
    question_type?: string;
    province_codes?: string[] | null;
    minimum_age?: number | null;
    maximum_age?: number | null;
    required_attributes?: string[];
    unenforced_filters?: string[];
  } | null;
};
export type Blocker = { code: string; message: string };
export type Plan = {
  plan_hash: string; experiment_id: string; definition_hash: string; population_id: string; cohort_id: string; sample_id: string;
  eligible_records: number; eligible_weighted_population: number; selected_records: number; active_personas: number; minors_in_sample: number;
  calls: { planned: number; maximum_with_retries: number; cap: number; provider_calls_expected: number };
  tokens: { input_estimate_per_repetition: number; method: string; max_output_tokens_per_call: number };
  cost: { estimate_usd: number | null; basis: string; cap_usd: number | null };
  backend: { backend: string; transport: string; model: string | null; temperature: number; seed: number | null };
  personas: { persona_id: string; synthetic_id: string; province_code: string; age_group: string; sex: string; adult: boolean;
    model_visible_fields: string[]; analysis_weight: number }[];
  example_prompt: { synthetic_id: string; system: string; user: string } | null;
  persona_template_version: string; prompt_template_version: string; visible_fields_policy: string[];
  blockers: Blocker[]; warnings: string[]; executable: boolean; created_at: string;
};
export type RunView = {
  run_id: string; experiment_id: string; plan_hash: string; kind: "execute" | "replay"; replay_of: string | null; state: string;
  created_at: string; started_at: string | null; finished_at: string | null; error_code: string | null; error_message: string | null;
  backend: string | null; backend_label: string | null; personas: number | null; valid_responses: number | null; final_responses: number | null;
  calls_attempted: number | null; provider_calls: number | null;
  usage: { input_tokens: number | null; output_tokens: number | null; cost_usd: number | null; latency_ms_mean: number | null } | null;
  status_counts: Record<string, number> | null; title?: string | null;
};
export type Experiment = { experiment_id: string; definition: ExperimentDefinition; definition_hash: string; created_at: string;
  plans: Pick<Plan, "plan_hash" | "created_at" | "blockers" | "warnings" | "calls" | "active_personas">[]; runs: RunView[] };
export type ExperimentListItem = { experiment_id: string; title: string; created_at: string; backend: string; transport: string;
  model: string | null; cohort_id: string; sample_size: number; latest_run: RunView | null; run_count: number };
export type RunDetail = {
  run: RunView; title: string; definition: ExperimentDefinition; cohort: Cohort | null;
  plan: Pick<Plan, "plan_hash" | "active_personas" | "eligible_records" | "eligible_weighted_population" | "calls" | "cost" | "warnings"
    | "population_id" | "sample_id" | "visible_fields_policy" | "persona_template_version" | "prompt_template_version">;
  manifest: Record<string, unknown> & { code_version?: { commit: string | null; ref: string | null; note: string };
    population?: { population_id: string; content_sha256: string; seed: number; generator_version: string; reference_year: number; synthetic_size: number };
    reference_years?: { population: number; source_years: Record<string, Record<string, number>> } } | null;
  is_stub: boolean; is_placeholder: boolean; label: string;
};
export type ThreeEnginePairwiseStats = {
  tvd: number | null;
  jsd: number | null;
  agreement_rate: number | null;
};
export type ThreeEngineComparison = {
  n_respondents: number;
  primary_engine: string;
  distributions: Record<string, Record<string, number>>;
  pairwise: Record<string, ThreeEnginePairwiseStats>;
  divergence_alert: boolean;
  jsd_alert_threshold: number;
  note: string;
};
export type OptionShare = {
  option_id: string;
  responses: number;
  weighted_share: number | null;
  unweighted_share: number | null;
  ci95: [number, number] | null;
  ci_effective_n?: number;
  rao_wu_ci95?: [number, number] | null;
  rao_wu_se?: number | null;
  variance_shares?: Record<string, number> | null;
};
export type DistributionOut = {
  responses: number;
  personas: number;
  effective_n: number;
  confidence_flag?: string;
  ci_method?: string;
  options: OptionShare[];
};
export type Aggregate = {
  overall: DistributionOut; status_counts: Record<string, number>; valid_responses: number; final_responses: number; inference_note: string;
  weighting: string; options: { id: string; label: string }[]; is_stub: boolean; is_placeholder: boolean;
  three_engine_comparison?: ThreeEngineComparison | null;
  by: Record<string, { min_group_personas: number; comparisons: string[];
    groups: ({ value: string; personas: number; suppressed: true; confidence_flag?: string; reason: string } | ({ value: string; personas: number; suppressed: false } & DistributionOut))[] }>;
};
export type ResponseRow = { request_key: string; persona_id: string; synthetic_id: string; province_code: string; sample_index: number; attempt: number;
  status: string; choice: string | null; other_text: string | null; rationale: string | null; raw_response: string | null; error: string | null;
  latency_ms: number | null; input_tokens: number | null; output_tokens: number | null; cost_usd: number | null; provider_call: boolean;
  from_cache: boolean; prompt_source: string; created_at: string; is_final: boolean };
export type ResponsesPage = { run_id: string; total: number; offset: number; limit: number; items: ResponseRow[] };

export type CellFit = { cell: string[]; source_count: number; synthetic_weighted_count: number; synthetic_records: number; source_share: number | null;
  synthetic_share: number | null; record_share: number | null; absolute_error: number; relative_error: number | null; pp_error: number | null;
  record_pp_error: number | null; record_z: number | null };
export type TableFit = {
  table_id: string; attribute: string | null; cells?: CellFit[]; cell_count?: number; calibrated?: boolean;
  summary?: { max_relative_error: number | null; max_abs_pp_error_weighted: number; max_abs_pp_error_records: number; tvd_weighted: number;
    tvd_records: number; jsd_weighted: number | null; srmse_weighted: number | null; max_abs_record_z: number; record_z_threshold: number };
  weighted_status?: string; record_status?: string; status?: string; detail?: string; evidence?: string;
  source?: { geo_level: string; geo_code: string; year: number; source_ids: string[]; universe_min_age: number; universe_note: string };
  source_to_population_scale?: number; source_to_population_scale_by_sex?: Record<string, number> | null; records_without_value?: number; provinces?: string[]; note?: string;
  notes?: string[]; calibration_note?: string; provinces_not_calibrated?: string[];
};
export type ProvinceCalibration = { province_code: string; calibrated: boolean; margins: string[]; weight_ratio_bounds?: [number, number];
  margins_not_calibrated?: { margin: string; records: number; converged?: boolean; reason: string }[] };
export type DependencyJointCheck = {
  check_id: string;
  name: string;
  dimensions: string[];
  category: string;
  status: string;
  scope: string;
  scope_label: string;
  reason: string;
  reference_dataset_id?: string | null;
  reference_title?: string | null;
  evaluated_records: number;
  overall_tvd_records?: number | null;
  overall_tvd_weighted?: number | null;
  max_abs_z?: number | null;
  structural_zero_violations?: string[];
  notes?: string[];
};
export type DependencyValidation = {
  report_schema_version: string;
  validator_version: string;
  geography_code: string;
  overall_status: string;
  status_counts: Record<string, number>;
  summary_reason: string;
  supported_joint_checks: DependencyJointCheck[];
  unverified_relationships: DependencyJointCheck[];
  documented_discrepancies: DataQualityFlag[];
};

/** A documented statistical discrepancy or data-quality issue (never silently fixed). */
export type DataQualityFlag = {
  flag_id: string;
  severity: "high" | "medium" | "info";
  issue_type: string;
  summary: string;
  observed_values?: Record<string, number | string>;
  root_causes: string[];
  handling_policy: string;
};
export type ValidationReport = {
  method_version: string; population_id: string; statement: string; tolerances: Record<string, number>; tolerance_justification: Record<string, string>;
  national: { scope: string; province_count: number; province_reference_count: number; tables: TableFit[]; note?: string | null };
  calibration?: ProvinceCalibration[];
  provinces: { province_code: string; province_name: string; records: number; tables: TableFit[]; fields_without_source: { field: string; reason: string }[];
    cross_source_checks: { name: string; year: number; root_table: number; context: number; difference: number; passed: boolean; detail: string }[] }[];
  constraints: { rule_id: string; kind: string; description: string; checked: number; violations: number; examples: { synthetic_id: string; detail: string }[] }[];
  constraint_violations: number; weights: Weights; not_validated: string[];
  dependency_validation?: DependencyValidation;
};

export type Discrepancy = { dataset: string | null; field: string; claimed: unknown; actual: unknown; note: string };
export type Source = {
  source_id: string; publisher: string; title_en: string | null; title_tr: string | null; dataset_identifier: string | null; theme?: string | null;
  url: string | null; publication_date: string | null; retrieval_date: string | null; reference_years: number[]; geographic_level: string;
  province_coverage: string[]; variables: string[]; variable_count?: number; units: string[]; transformations: string[]; limitations: string[];
  status: string; processed_file?: { path: string; sha256: string; bytes: number } | null; raw_files?: { path: string; sha256: string }[];
  value_status_counts?: Record<string, number>; rows?: number;
  // TÜİK package datasets only
  domain?: string; source_tables?: string[]; reference_periods?: string[]; catalog_reference_years?: string | null; missing_provinces?: string[];
  blank_values?: number; multi_year_rows?: number; multi_year_periods?: Record<string, number>; projection_rows?: number; absent_province_rows?: number;
  observation_type?: string; accounting?: { read: number; control_cells: number; context_observations: number; rejected: number; duplicates_agreeing: number };
  mapping?: { use: "controls" | "context"; tables: string[]; reason: string | null }; discrepancies?: Discrepancy[];
  wide_files?: { file: string; sha256: string; cells_compared: number; mismatches: number; wide_only_values: number; long_only_keys: number }[];
};
export type TableCheck = { name: string; passed: boolean; detail: string; sex?: string; year?: number; summary?: boolean; checked?: number;
  failed?: number; years_passed?: number[]; years_failed?: number[]; relative_gap_range?: [number, number] };
export type ControlTable = { table_id: string; kind: string; title: string; unit: string; universe_min_age: number; universe_note: string;
  source_ids: string[]; transformations: string[]; checks: TableCheck[];
  limitations: string[]; province_coverage: number; provinces: string[]; years: number[]; rows: number };
export type PackageAudit = {
  adapter: "tuik_long_format_package"; package_dir: string; mapping_file: string;
  files: { total: number; long_format: number; wide: number; metadata: string[]; documentation: string[] };
  counts: { datasets: number; indicators: number; long_rows: number; datasets_with_full_coverage: number; not_province_level_datasets: number;
    rejected_rows: number; blank_values: number; multi_year_rows: number; projection_rows: number; control_cells: number; context_observations: number;
    duplicate_keys_conflicting: number; variable_metadata_indicators: number; province_coverage_distribution: Record<string, number> };
  documentation_claims: { source: string | null; claims: Record<string, number | null>; note: string };
  wide_files: { verified: number; cells_compared: number; mismatches: number; unmatched_files: string[] };
  discrepancies: Discrepancy[];
  not_province_level: { title_en: string | null; title_tr: string | null; theme: string | null; geographic_level: string | null; reason: string | null; url: string | null }[];
};
export type CrossSourceAudit = { adapter: "cross_source"; checks: { check: string; detail?: string; passed?: boolean; cells?: number; indicator?: string;
  package_indicator?: string; geo_code?: string; period?: string; legacy?: number; package?: number }[] };
export type ControlsStatus = { status: "built" | "not_built" | "invalid"; detail?: string; built_at?: string; fingerprint?: string;
  tables?: ControlTable[]; sources?: Source[]; inputs?: { path: string; role: string; sha256: string; bytes: number }[]; warnings?: string[];
  context_indicators?: number; context_observations?: number; context_domains?: Record<string, number>; multi_year_observations?: number;
  projection_observations?: number; audits?: (PackageAudit | CrossSourceAudit)[]; package_dir_present: boolean; builder_version: string };
export type OptionalModules = {
  marital_strategy: { configured: boolean; registry_version?: string; enabled: boolean; strategy?: string | null; seed_present: boolean };
  resident_enrichment: { configured: boolean; registry_version?: string; enabled: boolean; attributes: string[]; sources_present: Record<string, boolean> };
  households: { configured: boolean; size_enabled: boolean; type_size_enabled: boolean; linkage_supported: boolean; linkage_evidence_present: boolean; sources_present: Record<string, boolean> };
  k1_k7_validation: { district_csv_present: boolean; built_reference_package_present: boolean; joint_dependency_checks_active: boolean; note: string };
};
export type DataSources = { controls: ControlsStatus; root_manifest: { path: string; status: string; datasets: unknown[]; note: string; error: string | null };
  package: { directory: string; present: boolean; files?: number; mapping_file: string; mapping_present: boolean };
  optional_modules?: OptionalModules };

export type Overview = {
  controls: { status: string; built_at: string | null; tables: string[] }; populations: PopulationListItem[]; default_population_id: string | null;
  provinces_with_population_controls: number; province_count: number; saved_cohorts: number; experiments: number;
  personas_used_in_completed_runs: number; latest_run: (RunView & { title: string | null }) | null;
};
export type Capabilities = {
  backends: Record<
    "stub" | "matraix_fake" | "matraix_live" | "native_async_fake" | "native_async_live" | "calibrated_logit" | "local_qlora",
    { available: boolean; reasons: string[]; note?: string; adapters?: string[] }
  >;
  university_llm?: { available: boolean; reasons: string[] };
  provider_key_present: Record<string, boolean>; model_provider_configured?: Record<string, boolean>;
  max_agents_per_run: number; price_table_configured: boolean; generator_version: string;
  age_seeds?: AgeSeedStatus; max_calls_per_run?: number; max_cost_usd_per_run?: number | null;
  constraint_rules: PopulationDetail["constraint_rules"]; dependency_model: PopulationDetail["dependency_model"];
  tolerances: Record<string, number>; tolerance_justification: Record<string, string>;
  vocabularies: Record<string, { attribute: string; note: string; categories: { code: string; label_en: string; label_tr: string | null }[] }>;
  evidence_levels: Record<string, string>; persona_fields: { all: string[]; default_visible: string[] }; groupable: string[];
};

export type ScenarioListItem = {
  scenario_id: string;
  version: string;
  name: string;
  description: string;
  category: string;
  type: string;
  location: { province_code: string; province_name: string };
  questions_count: number;
  questions: { id: string; text: string; type?: "single_choice" | "multiple_choice" | "free_text" | string }[];
};
export type ScenarioList = { items: ScenarioListItem[] };

export type CreateScenarioPayload = {
  scenario_id: string;
  version?: string;
  name: string;
  description: string;
  location: { province_code: string; province_name: string; nuts2_code?: string | null };
  metadata?: { hypothetical?: boolean; source_note?: string | null; author?: string | null; reference_year?: number | null };
  policy: {
    category: string;
    type: string;
    parameters: {
      baseline_fare?: number | null;
      new_fare?: number | null;
      increase_percentage?: number | null;
      currency?: string;
      fare_category?: string | null;
      effective_date?: string | null;
      subsidized_exemptions_note?: string | null;
      policy_summary?: string | null;
      custom_details?: Record<string, unknown>;
    };
  };
  target_population?: {
    minimum_age?: number | null;
    maximum_age?: number | null;
    province_codes?: string[] | null;
    sexes?: string[] | null;
    marital_statuses?: string[] | null;
    education_levels?: string[] | null;
    adult_only?: boolean;
    required_attributes?: string[];
  };
  questions: {
    id: string;
    text: string;
    type?: "single_choice" | "multiple_choice" | "free_text";
    options: { id: string; label: string }[];
    min_length?: number | null;
    max_length?: number | null;
    allow_other?: boolean;
    ask_rationale?: boolean;
  }[];
};

export type ScenarioPromptRequest = {
  prompt: string;
  model?: string | null;
  save?: boolean;
};

export type CompiledScenarioResponse = CreateScenarioPayload;

export type ResultTextSummary = {
  title: string;
  headline: string;
  key_findings: string[];
  summary_markdown: string;
  representative_quotes: {
    synthetic_id: string;
    province_code: string;
    choice?: string;
    quote: string;
    rationale?: string | null;
  }[];
  is_free_text: boolean;
  total_responses: number;
  valid_responses: number;
  generated_by?: string;
};

// ---------------------------------------------------------------- university placement & policy
export type UniversityInterventionPayload = {
  tuition_change_pct?: number | null;
  aid_budget_change_pct?: number | null;
  capacity_change_pct?: number | null;
  capacity_rounding?: "floor" | "nearest" | "largest_remainder";
  installment_count?: number | null;
  installment_upfront_share?: number | null;
  affordability_filter_mode?: "none" | "hard_exclude" | "utility_rerank";
  attendance_min_pct?: number | null;
  grading_difficulty_shift?: number | null;
  semester_count?: number;
  replications?: number;
  rank_threshold_overrides?: Record<string, number>;
  apply_prior_placement_obp_penalty?: boolean;
  osym_verified?: boolean;
};

export type PlacementProgram = {
  program_id: string;
  university_id: string;
  university_name: string;
  university_type: "state" | "foundation" | "kktc" | "other";
  province_code: string | null;
  department_name: string;
  degree_level: "associate" | "bachelor";
  score_type: "TYT" | "SAY" | "EA" | "SÖZ" | "DİL";
  baraj_group?: string | null;
  capacity: number;
  tuition_annual: number;
  scholarship_pct: number;
  university_rank?: number | null;
  prestige_score?: number | null;
  status: string;
};

export type PlacementProgramsCatalog = {
  osym_verified: boolean;
  rule_fidelity: string;
  disclaimer: string;
  score_types: string[];
  rank_thresholds: Record<string, number>;
  programs: PlacementProgram[];
};

export type PlacementProgramDelta = {
  program_id: string;
  baseline_capacity: number;
  policy_capacity: number;
  capacity_delta: number;
  baseline_filled: number;
  policy_filled: number;
  filled_delta: number;
  baseline_cutoff_score: number | null;
  policy_cutoff_score: number | null;
  cutoff_score_delta: number | null;
  first_choice_delta: number;
};

export type PlacementTransitionBreakdown = {
  total_candidates: number;
  same_program: number;
  improved_preference: number;
  worsened_preference: number;
  newly_placed: number;
  displaced_to_unplaced: number;
  remained_unplaced: number;
  eligibility_changed: number;
};

export type PlacementComparisonReport = {
  baseline_result_sha256: string;
  policy_result_sha256: string;
  candidates_sha256: string;
  osym_verified: boolean;
  rule_fidelity: string;
  disclaimer: string;
  metric_deltas: Record<string, { baseline: number | null; policy: number | null; delta: number | null }>;
  transitions: PlacementTransitionBreakdown;
  program_deltas: PlacementProgramDelta[];
};

export type PlacementRunResponse = {
  run_id: string;
  scenario_id: string | null;
  population_id: string | null;
  osym_verified: boolean;
  rule_fidelity?: string;
  disclaimer?: string;
  result_sha256: string;
  created_at: string;
  summary: {
    title: string;
    headline: string;
    key_findings: string[];
    summary_markdown: string;
    osym_verified: boolean;
    rule_fidelity: string;
    disclaimer: string;
  };
  result?: {
    placement_result: {
      manifest: Record<string, unknown>;
      aggregate_metrics: Record<string, number | Record<string, number> | null>;
      program_outcomes: {
        program_id: string;
        university_name: string;
        department_name: string;
        score_type: string;
        effective_capacity: number;
        filled: number;
        cutoff_score: number | null;
        first_choice_count: number;
      }[];
    };
    comparison: PlacementComparisonReport | null;
    handoff: { student_count: number; source_result_sha256: string };
    demographic_source: string;
    admitted_count: number;
    catalog?: Record<string, unknown>;
    catalog_meta?: Record<string, unknown>;
    quota_scale_factor?: number;
    unrepresented_open_programs?: number;
    seat_allocation_method?: string;
    cohort_cdf_exam_year?: number | null;
  };
};

export type UniversityTrajectoryPoint = {
  semester: number;
  mean_active_students: number;
  p05_active_students: number;
  p95_active_students: number;
  mean_paused_stop_out: number;
  mean_transferred: number;
  mean_withdrawn_dropout: number;
  mean_graduated: number;
  mean_retention_rate: number;
  mean_gpa: number;
  mean_waitlisted: number;
  mean_net_tuition_revenue: number;
  mean_aid_disbursed: number;
};

export type UniversityRunResponse = {
  run_id: string;
  scenario_id: string | null;
  placement_run_id: string | null;
  osym_verified: boolean;
  coefficients_calibrated: boolean;
  disclaimer?: string;
  result_sha256: string;
  created_at: string;
  summary: {
    title: string;
    headline: string;
    key_findings: string[];
    summary_markdown: string;
    osym_verified: boolean;
    coefficients_calibrated: boolean;
    disclaimer: string;
  };
  result?: {
    manifest: Record<string, unknown>;
    semester_snapshots: {
      semester: number;
      active_students: number;
      paused_stop_out_students: number;
      transferred_students: number;
      withdrawn_dropout_students: number;
      graduated_students: number;
      mean_gpa: number;
      total_waitlisted_requests: number;
      total_net_tuition_revenue: number;
      course_pass_rate?: number | null;
    }[];
    final_summary: Record<string, number>;
  };
  comparison?: {
    replications: number;
    osym_verified: boolean;
    coefficients_calibrated: boolean;
    disclaimer: string;
    policy_effects: Record<string, {
      baseline_mean: number;
      policy_mean: number;
      mean: number;
      std: number;
      p05: number;
      p50: number;
      p95: number;
    }>;
    baseline_trajectory: UniversityTrajectoryPoint[];
    policy_trajectory: UniversityTrajectoryPoint[];
  } | null;
};

export type UniversitySweepResponse = {
  placement_run_id: string | null;
  cohort_size: number;
  semester_count: number;
  replications: number;
  osym_verified: boolean;
  coefficients_calibrated: boolean;
  disclaimer: string;
  rows: {
    tuition_change_pct: number;
    aid_budget_change_pct: number;
    mean_retention_rate: number;
    retention_delta_vs_zero: number;
    mean_withdrawn_dropout: number;
    mean_paused_stop_out: number;
    mean_net_tuition_revenue: number;
    mean_aid_disbursed: number;
  }[];
};

export type UniversityRegistryStatus = {
  available: boolean;
  db_path: string;
  schema_version: number | null;
  snapshots: {
    snapshot_id: string;
    source_filename: string;
    imported_at: string;
    verification_status: string;
    counts: { universities: number; programs: number; open_quality_issues: number };
    admission_years: number[];
  }[];
  note: string;
};

export type UniversityIntent =
  | "application_demand"
  | "ranking_sensitivity"
  | "cutoff_impact"
  | "placement_fill"
  | "affordability_equity"
  | "scholarship_aid"
  | "quota_capacity"
  | "revenue_tradeoff"
  | "retention_impact"
  | "competitor_flow"
  | "multi_scenario_compare"
  | "composite";

export type ElasticityPreset = "low" | "medium" | "high";
export type QuerySimulationMode = "placement" | "retention" | "both";

export type UniversityPolicyLevers = {
  target_university_ids?: string[];
  target_program_ids?: string[];
  target_department_names?: string[];
  capacity_change_pct?: number;
  tuition_change_pct?: number;
  aid_budget_change_pct?: number;
  ranking_change_pct?: number | null;
  ranking_rank_delta?: number | null;
  scholarship_tier_mix?: Record<string, number> | null;
  installment_count?: number;
  attendance_min_pct?: number;
  grading_difficulty_shift?: number;
  semester_count?: number;
  replications?: number;
  closed_programs?: string[];
  opened_programs?: Record<string, unknown>[];
  rank_threshold_overrides?: Record<string, number>;
  max_rank_override?: number | null;
  apply_prior_placement_obp_penalty?: boolean | null;
};

export type UniversityQueryAssumption = {
  key: string;
  label: string;
  value: unknown;
  source: "user" | "default" | "inferred";
  editable: boolean;
  unit?: string | null;
  description?: string | null;
};

export type UniversityQueryVariantSpec = {
  variant_id: string;
  label: string;
  intervention: UniversityPolicyLevers;
  is_baseline: boolean;
};

export type UniversityUnresolvedEntity = {
  mention: string;
  entity_type: "university" | "department" | "program" | "lever";
  reason: string;
  candidates: { university_id?: string; university_name?: string; university_type?: string }[];
};

export type UniversityQuerySpec = {
  original_prompt: string;
  language: "en" | "tr" | "mixed";
  intent: UniversityIntent;
  focus_university_id: string | null;
  focus_university_name: string | null;
  focus_program_ids: string[];
  focus_department_names: string[];
  snapshot_id: string | null;
  admission_year: number | null;
  levers: UniversityPolicyLevers;
  comparison_variants: UniversityQueryVariantSpec[];
  sweep_tuition_pcts: number[];
  metrics_requested: string[];
  subgroup_dimensions_requested: string[];
  simulation_mode: QuerySimulationMode;
  cohort_size: number;
  seed: number;
  assumptions: UniversityQueryAssumption[];
  disclaimers: string[];
  confidence: number;
  unresolved_entities: UniversityUnresolvedEntity[];
  out_of_scope_reasons: string[];
};

export type PreferenceModelConfig = {
  enabled: boolean;
  elasticity_preset: ElasticityPreset;
  beta_rank: number;
  beta_cost_by_income: Record<string, number>;
  beta_home: number;
  beta_fit: number;
  outside_option_threshold: number;
  top_k_definition: number;
  coefficients_calibrated: boolean;
  calibration_note: string;
};

export type SnapshotUniversityItem = {
  university_id: string;
  university_key: string;
  university_name: string;
  university_type: string;
  university_type_raw?: string | null;
  city?: string | null;
  province_code?: string | null;
  program_count: number;
};

export type UniversityExecutionMode = "crn" | "llm" | "local_qlora";

export type UniversityQueryPlanResponse = {
  plan_hash: string;
  query_spec: UniversityQuerySpec;
  preference_config: PreferenceModelConfig;
  elasticity_presets: Record<ElasticityPreset, PreferenceModelConfig>;
  execution_mode?: UniversityExecutionMode;
  model?: string | null;
  llm_sample_size?: number;
  compiler_source?: string;
  catalog: {
    catalog_source: string;
    snapshot_id: string | null;
    admission_year: number | null;
    temporal_mode?: string | null;
    as_of_year?: number | null;
    strict_temporal?: boolean | null;
    rank_cutoff_year?: number | null;
    tuition_cutoff_year?: number | null;
    future_leakage_prevented?: boolean | null;
    total_programs: number;
    targeted_programs: number;
    rivals_fixed: boolean;
    universities: { university_id: string; university_name: string; university_type: string }[];
  };
  population_id: string | null;
  osym_verified: boolean;
  coefficients_calibrated: boolean;
  blockers: { code: string; message: string }[];
  warnings: string[];
  executable: boolean;
  disclaimers: string[];
};

export type UniversityQueryStatisticsSection = {
  id: string;
  title: string;
  type: "tiles" | "table" | "bar_series" | "line_series" | "comparison_set" | "flow_summary" | "agent_panel" | "text_note";
  data: Record<string, unknown>;
  unit?: string | null;
  caveat?: string | null;
};

export type UniversityQuerySummary = {
  title: string;
  headline: string;
  direct_answer: string;
  key_findings: string[];
  summary_markdown: string;
  detailed_statistics: UniversityQueryStatisticsSection[];
  assumptions: UniversityQueryAssumption[];
  caveats: string[];
  generated_by: string;
};

export type UniversityQueryRunResponse = {
  run_id: string;
  prompt: string;
  intent: UniversityIntent;
  snapshot_id: string | null;
  focus_university_id: string | null;
  focus_university_name?: string | null;
  osym_verified: boolean;
  coefficients_calibrated: boolean;
  result_sha256: string;
  created_at: string;
  query_spec: UniversityQuerySpec;
  summary: UniversityQuerySummary;
  detailed_statistics: UniversityQueryStatisticsSection[];
  result: Record<string, unknown>;
  manifest: Record<string, unknown>;
};

export type UniversityQueryRunListItem = {
  run_id: string;
  prompt: string;
  intent: UniversityIntent;
  snapshot_id: string | null;
  focus_university_id: string | null;
  focus_university_name?: string | null;
  osym_verified: boolean;
  coefficients_calibrated: boolean;
  headline: string;
  direct_answer: string;
  created_at: string;
};

export type CandidateV2EvidenceFile = {
  evidence_id: string;
  filename: string;
  present: boolean;
  verified: boolean;
  eol?: string;
  required: boolean;
};

export type CandidateV2Status = {
  available: boolean;
  reasons: string[];
  evidence_root: string | null;
  evidence_files: CandidateV2EvidenceFile[];
  guide_path: string | null;
  default_snapshot_id: string | null;
  snapshots: {
    snapshot_id: string;
    source_filename: string;
    imported_at: string;
    verification_status: string;
  }[];
  method_b_llm: { available: boolean; reasons: string[] };
  method_b_qlora?: { available: boolean; reasons: string[]; adapters?: string[] };
  presets: {
    academic: string[];
    economic: string[];
    intelligence: string[];
    method_a: string[];
    scenario: string[];
  };
  disclosure: string;
};

export type CandidateV2RunListItem = {
  run_id: string;
  cohort_id: string;
  size: number;
  seed: number;
  scenario_preset?: string | null;
  academic_preset?: string | null;
  economic_preset?: string | null;
  intelligence_preset?: string | null;
  method_a_preset?: string | null;
  run_method_b: boolean;
  method_b_mode?: string | null;
  generated_count?: number | null;
  mean_list_length?: number | null;
  created_at: string;
};

export type CandidateV2ChoiceItem = {
  position: number;
  program_code: string;
  program_name: string;
  university_name: string | null;
  university_type: string | null;
  score_type: string | null;
  subject: string | null;
  tuition: number | null;
  utility?: number | null;
  coverage?: number | null;
  utility_lower?: number | null;
  utility_upper?: number | null;
  restriction_status?: string | null;
};

export type CandidateV2Record = {
  candidate_id: string;
  demographics: {
    age: number | null;
    age_source_bin: string | null;
    sex: string | null;
    home_province: string | null;
    educational_background: string | null;
    applicant_status: string | null;
  };
  academic: {
    availability: Record<string, string>;
    results: {
      score_type: string;
      raw_score_type: string;
      score: number | null;
      score_kind: string;
      estimated_rank_lower_bound: number | null;
      estimated_rank_upper_bound: number | null;
      cohort_rank: number | null;
    }[];
    diploma_eligible: boolean | null;
  };
  circumstances: {
    household_resource_category: string | null;
    annual_education_budget: number | null;
    currency: string;
    need_aid_grant: number | null;
  };
  behavior: {
    financial_response_sensitivity: number | null;
    relocation_flexibility: number | null;
    subject_flexibility: number | null;
    admission_uncertainty_tolerance: number | null;
  } | null;
  priorities: {
    interests: string[];
    interest_affinities: Record<string, number>;
    weights: Record<string, number>;
    complete: boolean;
  } | null;
  method_a: {
    status: string;
    choice_count: number;
    choices: CandidateV2ChoiceItem[];
    diagnostics: string[];
  };
  method_b: {
    status: string;
    method: string;
    choice_count: number;
    choices: CandidateV2ChoiceItem[];
    diagnostics: string[];
    meta?: Record<string, unknown> | null;
  } | null;
  compatibility: {
    approved: boolean;
    critical: string[];
  };
};

export type CandidateV2RunResponse = {
  run_id: string;
  cohort_id: string;
  size: number;
  seed: number;
  created_at: string;
  request: Record<string, unknown>;
  manifest: Record<string, unknown>;
  summary: {
    cohort: {
      size: number;
      age_known_count: number;
      age_mean: number | null;
      sex_counts: Record<string, number>;
      top_provinces: { province_code: string; count: number }[];
      distinct_provinces: number;
      education_counts: Record<string, number>;
      evidence: {
        key: string;
        attribute: string;
        classification: string;
        kind: string;
        source: string | null;
        reference_period: string | null;
        method: string | null;
        validation_status: string;
        assumptions: string[];
      }[];
      experimental_assumptions: string[];
      missing_evidence: string[];
    };
    method_a: {
      method_version: string;
      stabilized: boolean;
      scenario: Record<string, unknown>;
      candidate_count: number;
      program_count: number;
      generated: number;
      submitted_empty: number;
      no_feasible_alternatives: number;
      failed: number;
      mean_length: number | null;
      median_length: number | null;
      top_interval_robust: number;
      mean_first_tuition_known: number | null;
      mean_retained_weighted_coverage: number | null;
      first_choice_subject: Record<string, number>;
      first_choice_university: Record<string, number>;
      first_choice_scholarship: Record<string, number>;
      feature_coverage: Record<string, number>;
      examples: Record<string, unknown>[];
    };
    baseline_comparison: {
      baseline_generated: number;
      policy_generated: number;
      generated_delta: number;
      baseline_no_feasible: number;
      policy_no_feasible: number;
      no_feasible_delta: number;
      baseline_mean_length: number | null;
      policy_mean_length: number | null;
      mean_length_delta: number | null;
      baseline_mean_first_tuition: number | null;
      policy_mean_first_tuition: number | null;
      pair_agreement: Record<string, unknown>;
    } | null;
    method_b: {
      transport: string;
      model: string | null;
      actual_model_calls: number;
      requested: number;
      completed: number;
      failed: number;
      shortlist_size: number;
      usage?: { input_tokens: number; output_tokens: number; total_tokens: number };
      elapsed_seconds?: number;
      shortlist_retention: Record<string, unknown>;
      method_a_vs_method_b: Record<string, unknown>;
    } | null;
    compatibility: {
      strict_ready_count: number;
      non_strict_projected_count: number;
      approved_count: number;
      critical_reason_counts: Record<string, number>;
      limitations: string[];
    };
  };
  diagnostics: Record<string, unknown>;
  candidates_preview: CandidateV2Record[];
  candidates_total: number;
};

export type CandidateV2CandidatesPage = {
  run_id: string;
  total: number;
  all_total: number;
  offset: number;
  limit: number;
  items: CandidateV2Record[];
};

// ---------------------------------------------------------------- Phase 2 & 4 calibration, backtesting & gates
export type HeldoutValidationReport = {
  population_id: string | null;
  base_reference_year: number;
  evaluation_year: number;
  evaluation_mode: "cross_year_heldout" | "uncalibrated_margins_heldout" | string;
  heldout_table_count: number;
  summary: {
    mean_tvd_weighted: number | null;
    mean_jsd_weighted: number | null;
    mean_srmse_weighted: number | null;
  };
  national_tables: (TableFit & {
    attribute?: string;
    provinces?: string[];
    heldout_mode?: string;
  })[];
  provinces: {
    scope: string;
    province_code: string;
    province_name: string;
    records: number;
    tables: (TableFit & { heldout_reason?: string })[];
  }[];
};

export type DemographicForecastProvinceRow = {
  province_code: string;
  base_total: number;
  actual_total: number;
  predicted_total: number;
  ci_lower: number;
  ci_upper: number;
  covered: boolean;
  mape_pct: number;
  tuik_official_projection: number | null;
  tuik_official_mape_pct: number | null;
};

export type DemographicBacktestResponse = {
  temporal_protocol: {
    train_target_years: number[];
    train_end_year: number;
    calibration_year: number;
    test_year: number;
    test_as_of_year: number;
    future_leakage_prevented: boolean;
  };
  cqr_calibrator: Record<string, unknown>;
  test_metrics: {
    n_provinces: number;
    picp: number;
    nominal_coverage: number;
    coverage_gap: number;
    mpiw_persons: number;
    mpiw_relative_pct: number;
    mae_persons: number;
    mape_pct: number;
    tuik_official_mape_pct: number | null;
    mean_pinball_loss: number;
    pinball_losses: { q_low: number; q_med: number; q_high: number };
    growth_rate_coverage: Record<string, number>;
    mean_age_sex_tvd: number | null;
    mean_age_sex_jsd: number | null;
  };
  province_forecasts: DemographicForecastProvinceRow[];
};

export type UniversityCalibrateResponse = {
  snapshot_id: string;
  model_identity?: {
    preference_mode: string;
    preference_origin: string;
  };
  calibrated_config: PreferenceModelConfig;
  parameter_estimates: Record<string, number>;
  parameter_se: Record<string, number>;
  parameter_se_metadata?: {
    method: string;
    is_asymptotic_frequentist_se: boolean;
    disclosure: string;
  } | null;
  smm_diagnostics: {
    snapshot_id: string;
    train_years: number[];
    initial_loss: number;
    final_loss: number;
    loss_reduction_pct: number;
    n_evaluations: number;
    train_year_summaries: {
      year: number;
      matched_programs: number;
      fill_mae: number | null;
      log_rank_mae: number | null;
    }[];
  };
};

export type ConformalDiagnosticSummary = {
  n_eval: number;
  nominal_coverage: number;
  picp: number;
  mpiw: number;
  coverage_gap: number;
};

export type UniversityBacktestResponse = {
  snapshot_id: string;
  candidate_source?: string;
  candidate_v2_run_id?: string | null;
  candidate_v2_method?: "method_a" | "method_b" | null;
  model_identity?: {
    preference_mode: "regenerate_preference_model" | "fixed_list" | string;
    preference_lists_regenerated: boolean;
    test_submitted_preferences_sha256?: string | null;
    test_consumed_preferences_sha256?: string | null;
    eb_prior_pseudo_seats_tau?: number;
    eb_prior_weight_at_1_seat?: number;
  };
  temporal_protocol: {
    train_years: number[];
    fill_conformal_calibration_year: number;
    fill_hurdle_calibration_years?: number[] | null;
    fill_hurdle_disjoint_only?: boolean | null;
    rank_conformal_calibration_year: number | null;
    rank_conformal_reused_train_residuals?: boolean;
    test_year: number;
    test_as_of_year: number;
    strict_temporal: boolean;
    future_leakage_prevented: boolean;
  };
  preference_model: PreferenceModelConfig;
  smm_calibration: UniversityCalibrateResponse["smm_diagnostics"] | null;
  parameter_se: Record<string, number> | null;
  parameter_se_metadata?: UniversityCalibrateResponse["parameter_se_metadata"];
  test_metrics: {
    matched_programs: number;
    ranked_programs: number;
    placed_candidates?: number;
    unplaced_rate?: number;
    fill_rate: {
      mae: number | null;
      raw_simulated_mae?: number | null;
      rmse: number | null;
      pearson_r: number | null;
      conformal: ConformalDiagnosticSummary | null;
    };
    cutoff_rank: {
      log10_mae: number | null;
      log10_rmse: number | null;
      spearman_r: number | null;
      conformal: (ConformalDiagnosticSummary & {
        rank_unit_mpiw?: number;
        rank_unit_median_width?: number;
        reused_train_residuals?: boolean;
      }) | null;
    };
    common_frame_comparison?: {
      common_prior_fill_program_count: number;
      prior_year_persistence_fill_mae: number | null;
      uncalibrated_eb_fill_mae: number | null;
      calibrated_eb_fill_mae: number | null;
      uncalibrated_raw_simulated_fill_mae: number | null;
      calibrated_raw_simulated_fill_mae: number | null;
      paired_ranked_program_count: number;
      uncalibrated_paired_log10_rank_mae: number | null;
      calibrated_paired_log10_rank_mae: number | null;
    };
    naive_baselines?: {
      prior_year_persistence: {
        source_year: number;
        matched_programs: number;
        fill_rate_mae: number | null;
        log10_rank_mae: number | null;
      };
      uncalibrated_medium_preset: {
        fill_rate_mae: number | null;
        log10_rank_mae: number | null;
        loss: number;
      };
    };
    beats_baselines?: {
      beats_or_ties_uncalibrated_fill_mae: boolean | null;
      beats_or_ties_uncalibrated_loss: boolean;
      beats_persistence_fill_mae: boolean | null;
    };
  };
  program_forecasts_total?: number;
  program_forecasts_returned?: number;
  program_forecasts_truncated?: boolean;
  program_forecasts: {
    program_id: string;
    university_id?: string | null;
    university_name?: string | null;
    score_type: string;
    effective_capacity: number;
    predicted_fill_rate: number;
    actual_fill_rate: number;
    fill_rate_interval: { lower: number; upper: number; covered: boolean } | null;
    predicted_national_rank: number | null;
    actual_success_rank: number | null;
    rank_interval: { lower_rank: number; upper_rank: number; covered: boolean | null } | null;
  }[];
  university_summary?: {
    university_name: string;
    university_id: string | null;
    program_count: number;
    mean_predicted_fill_rate: number;
    mean_actual_fill_rate: number;
    fill_rate_mae: number;
    conformal_picp: number | null;
  }[];
  not_evaluable_metrics?: {
    metric_id: string;
    status: string;
    reason: string;
  }[];
};

export type CandidateV2PlacementBenchmarkResponse = {
  schema_version: string;
  model_fingerprint: {
    candidate_v2_run_id: string;
    snapshot_id: string | null;
    ruleset_id: string;
    osym_verified: boolean;
    seeds: number[];
    cohort_size: number;
    total_run_cohort_size?: number;
    program_count: number;
    common_total_seats?: number;
    catalog_source: string | null;
    preference_mode?: string;
    method_b_transport?: string;
    method_b_is_live_llm?: boolean;
  };
  coverage_audit?: {
    comparison_scope: string;
    full_cohort_comparison_valid: boolean;
    total_cohort_size: number;
    method_a_available_count: number;
    method_b_available_count: number;
    paired_evaluated_count: number;
    excluded_candidate_count: number;
    method_b_transport: string;
    method_b_is_live_llm: boolean;
  };
  method_a: Record<string, { mean: number; std: number }>;
  method_b: Record<string, { mean: number; std: number }>;
  method_b_minus_a_deltas: Record<string, number>;
  not_evaluable_metrics: {
    metric_id: string;
    status: string;
    reason: string;
  }[];
};

export async function benchmarkCandidateV2Placement(body: {
  candidate_v2_run_id: string;
  snapshot_id?: string | null;
  admission_year?: number | null;
  seeds?: number[];
  comparison_scope?: "declared_paired_subset" | "require_full_coverage";
  ruleset_preset?: "hypothetical_v1" | "osym_2026_draft" | null;
  university_keys?: string[] | null;
  scale_quotas_to_cohort?: boolean | null;
}): Promise<CandidateV2PlacementBenchmarkResponse> {
  return v2<CandidateV2PlacementBenchmarkResponse>("/university/candidate-v2-benchmark", {
    method: "POST",
    body,
  });
}

export type BehavioralGateCheckResult = {
  gate_id: string;
  title: string;
  status: "PASS" | "FAIL" | "NOT_APPLICABLE";
  passed: boolean;
  metrics: Record<string, unknown>;
  thresholds: Record<string, unknown>;
  reasons: string[];
};

export type BehavioralGatesResponse = {
  schema_version: string;
  overall_passed: boolean;
  release_decision: "APPROVED" | "BLOCKED";
  passed_gates: number;
  failed_gates: number;
  not_applicable_gates: number;
  gates: BehavioralGateCheckResult[];
  summary_notes: string[];
};

export type UniversityRetentionConformalMetric = {
  metric: string;
  calibrator: {
    method: string;
    alpha: number;
    nominal_coverage: number;
    q_hat: number;
    n_calib: number;
  };
  diagnostics: {
    n_eval: number;
    nominal_coverage: number;
    picp: number;
    mpiw: number;
    coverage_gap: number;
  };
  mae: number;
  rmse: number;
};

export type UniversityRetentionCalibrateResponse = {
  snapshot_id: string | null;
  coefficients_calibrated: boolean;
  empirical_panel_grounded: boolean;
  calibration_basis: "empirical_panel" | "synthetic_reference_benchmark";
  calibrated_weights: Record<string, unknown>;
  parameter_estimates: Record<string, number>;
  parameter_se: Record<string, number>;
  parameter_uncertainty_ci: {
    point: number;
    mean: number;
    std: number;
    ci_lower: number;
    ci_upper: number;
    alpha: number;
    n_draws: number;
  };
  smm_diagnostics: {
    optimizer: string;
    initial_loss: number;
    final_loss: number;
    loss_reduction_pct: number;
    n_evaluations: number;
    train_cohorts: number;
    semester_count: number;
  };
};

export type UniversityRetentionBacktestResponse = {
  snapshot_id: string | null;
  coefficients_calibrated: boolean;
  empirical_panel_grounded: boolean;
  calibration_basis: "empirical_panel" | "synthetic_reference_benchmark";
  disclosure: string;
  split_sizes: {
    train_cohorts: number;
    calib_cohorts: number;
    test_cohorts: number;
    calib_observations: number;
    test_observations: number;
    semester_count: number;
    cohort_size: number;
  };
  calibrated_weights: Record<string, unknown>;
  calibration_summary: {
    parameter_estimates: Record<string, number>;
    parameter_se: Record<string, number>;
    parameter_uncertainty_ci: Record<string, number>;
    smm_diagnostics: UniversityRetentionCalibrateResponse["smm_diagnostics"];
  };
  conformal: Record<"retention_rate" | "dropout_rate" | "stop_out_rate" | "mean_gpa", UniversityRetentionConformalMetric>;
};

export type ProspectiveForecastRecord = {
  record_id: string;
  created_at: string;
  domain: string;
  as_of_year: number;
  target_year: number;
  model_id: string;
  model_version: string;
  hypothesis: string;
  code_commit: string | null;
  metrics: Array<{
    metric_name: string;
    entity_id: string;
    point: number;
    lower: number | null;
    upper: number | null;
    alpha: number;
  }>;
  commitment_sha256: string;
  integrity_verified: boolean;
  status: "registered" | "scored";
  scored_at: string | null;
  scoring: {
    actuals_source: string;
    matched_metrics: number;
    mae: number;
    rmse: number;
    picp: number | null;
    mpiw: number | null;
  } | null;
};

export type ProspectiveForecastListResponse = {
  items: ProspectiveForecastRecord[];
  total: number;
  registered_count: number;
  scored_count: number;
  integrity_verified_all: boolean;
};

export type ProjectScorecardPillar = {
  title: string;
  status: string;
  score: number;
  metrics: Record<string, unknown>;
  gaps: string[];
};

export type ProjectConfidenceScorecardResponse = {
  schema_version: string;
  generated_at: string;
  overall_confidence_tier: "PROTOTYPE_STRUCTURAL" | "PARTIAL_CALIBRATED" | "CALIBRATED_EMPIRICAL";
  structural_integrity_score: number;
  empirical_external_validation_score: number;
  overall_readiness_score: number;
  behavioral_ground_truth_status: string;
  honest_disclosure: string;
  pillars: Record<string, ProjectScorecardPillar>;
  blocking_criteria_for_empirical_tier: string[];
};

export type LabCohortProfile = {
  cohort_id: string;
  label: string;
  cohort_type: string;
  n_personas: number;
  unique_personas: number;
  datasets: string[];
  source_populations: string[];
  licenses: string[];
  turkish_representative_claim: boolean;
  provenance_disclosure: string;
  attribute_coverage: Record<
    string,
    {
      available_count: number;
      missing_count: number;
      coverage_rate: number;
      statuses: Record<string, number>;
    }
  >;
};

export type LabAgentInfo = {
  agent_id: string;
  agent_type: string;
  model_name: string;
  model_version: string;
  prompt_version: string | null;
  capabilities: Record<string, unknown>;
  health: {
    available: boolean;
    detail?: string;
    [k: string]: unknown;
  };
};

export type LabScenarioSpec = {
  scenario_id: string;
  version: string;
  domain: string;
  title: string;
  description: string;
  question: string;
  option_ids: string[];
  required_attributes: string[];
  hypothetical: boolean;
};

export type LabExperimentSummary = {
  experiment_id: string;
  run_id: string;
  created_at: string;
  spec_sha256: string;
  scenario_id: string;
  cohorts_evaluated: string[];
  agents_evaluated: string[];
  n_predictions: number;
};

export type LabOverviewResponse = {
  cohorts: LabCohortProfile[];
  agents: LabAgentInfo[];
  scenarios: LabScenarioSpec[];
  recent_experiments: LabExperimentSummary[];
};

export type LabExperimentResult = {
  schema_version: string;
  experiment_id: string;
  run_id: string;
  created_at: string;
  spec_sha256: string;
  scenario: LabScenarioSpec;
  cohorts: Record<string, LabCohortProfile>;
  agents: LabAgentInfo[];
  paired_rows: Array<{
    persona_id: string;
    cohort_id: string;
    cohort_type: string;
    demographics: Record<string, unknown>;
    missing_attributes_count: number;
    predictions_by_agent: Record<
      string,
      {
        status: string;
        choice: string | null;
        abstained: boolean;
        eligible: boolean;
        probabilities: Record<string, number> | null;
        latency_ms: number | null;
      }
    >;
  }>;
  comparison: {
    schema_version: string;
    cohorts_evaluated: string[];
    agents_evaluated: string[];
    by_cohort: Record<
      string,
      {
        n_personas: number;
        per_agent: Record<
          string,
          {
            n_total: number;
            n_answered_non_abstain: number;
            n_abstained: number;
            n_ineligible: number;
            n_provider_unavailable: number;
            eligible_rate: number;
            abstention_rate: number;
            distribution: Record<string, number>;
            counts: Record<string, number>;
            mean_latency_ms: number | null;
          }
        >;
        pairwise_comparisons: Array<{
          agent_a: string;
          agent_b: string;
          n_paired: number;
          agreement_rate: number | null;
          cohens_kappa: number | null;
          abstention_disagreement_count: number;
          distribution_tvd: number;
          distribution_jsd: number;
        }>;
      }
    >;
    cross_cohort_sensitivity: Record<
      string,
      Array<{
        cohort_a: string;
        cohort_b: string;
        tvd: number;
        jsd: number;
        abstention_rate_diff_pp: number;
        eligible_rate_diff_pp: number;
      }>
    >;
    model_independence: {
      shared_backbone_groups: Record<string, string[]>;
      correlated_agents_detected: boolean;
      note: string;
    };
    scientific_guardrails: {
      agreement_is_not_ground_truth: boolean;
      cohorts_kept_separate: boolean;
      note: string;
    };
  };
};


