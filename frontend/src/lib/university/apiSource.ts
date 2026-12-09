/**
 * API implementation of UniversityDataSource: the /university/* explorer over the real backend.
 *
 * - Registry: /api/v2/university-registry/* (the imported SQLite registry: official ÖSYM/workbook records).
 *   The whole snapshot is loaded once (`/catalogue`) and filtered, sorted and paged in the browser with the same
 *   query code as the fixture, so both sources behave identically.
 * - Simulation: /api/v2/placement/runs on a registry snapshot (the SocietyTwin placement engine, hypothetical
 *   simplified rules, never ÖSYM-verified). Only runs made on a registry snapshot are listed here; Placement Studio
 *   runs on the built-in demo catalogue stay in /university.
 * - Candidates: the synthetic applicant cohort each run generated (scenarios.placement.cohort_synth), persisted with
 *   the run. Candidate scores are synthetic placement scores, never official YKS results.
 *
 * `createPendingApiSource` remains for sources that implement only part of the interface (the local preview).
 */
import { ApiError } from "../api/client";
import { v2 } from "../api/v2";
import { candidateDetail, candidateRows, queryCandidateRows } from "./candidates";
import { queryProgramRows } from "./programs";
import { scenarioFingerprint } from "./scenario";
import type { SubmitResult, UniversityDataSource } from "./source";
import type {
  Assignment,
  Candidate,
  Cohort,
  CohortManifest,
  Finding,
  PreferenceOutcome,
  PresetId,
  ProgramCapacity,
  RegistryCatalogue,
  RegistrySnapshot,
  RunListItem,
  ScenarioConfig,
  SimulationRun,
  UniversityCapabilities,
} from "./types";
import { canonicalJson, fnv1a } from "./util";

// ---------------------------------------------------------------- pending placeholder (partial sources)

const DETAIL = "This data source does not provide this part of the explorer.";

function pending(what: string): Promise<never> {
  return Promise.reject(new ApiError(501, "pending_backend_integration", `${what}: not available from this data source.`, { reasons: [DETAIL] }));
}

export function createPendingApiSource(): UniversityDataSource {
  const caps: UniversityCapabilities = {
    origin: "api",
    registry: { available: false, detail: DETAIL },
    candidates: { available: false, detail: DETAIL },
    execution: { mode: "unavailable", detail: DETAIL },
    supported_presets: [],
    unsupported_presets: [],
    limits: { max_cohort_size: 0, quota_adjustment_pct: [-90, 200] },
  };
  return {
    id: "api-pending",
    origin: "api",
    capabilities: () => Promise.resolve(caps),
    listSnapshots: () => pending("Registry snapshots"),
    getCatalogue: () => pending("Registry catalogue"),
    queryPrograms: () => pending("Program registry"),
    getProgram: () => pending("Program details"),
    listCohorts: () => pending("Candidate cohorts"),
    getCohort: () => pending("Candidate cohort"),
    queryCandidates: () => pending("Synthetic candidates"),
    getCandidate: () => pending("Candidate details"),
    listRuns: () => pending("Simulation runs"),
    getRun: () => pending("Simulation run"),
    submitScenario: () => pending("Scenario execution"),
  };
}

// ---------------------------------------------------------------- backend shapes (societytwin.university.service, national.university_service)

type ApiSnapshot = Omit<RegistrySnapshot, "origin" | "counts"> & {
  counts: { universities: number; programs: number; open_quality_issues: number; annual_admissions: number; annual_tuition: number; data_quality_issues: number };
};
type ApiStatus = { available: boolean; note: string; snapshots: ApiSnapshot[] };
type WithoutSnapshot<T> = Omit<T, "snapshot_id">;
type ApiCatalogue = {
  snapshot: ApiSnapshot;
  universities: WithoutSnapshot<RegistryCatalogue["universities"][number]>[];
  programs: WithoutSnapshot<RegistryCatalogue["programs"][number]>[];
  admissions: WithoutSnapshot<RegistryCatalogue["admissions"][number]>[];
  tuition: WithoutSnapshot<RegistryCatalogue["tuition"][number]>[];
  issues: WithoutSnapshot<RegistryCatalogue["issues"][number]>[];
};

export type PlacementRequest = {
  cohort_size: number;
  seed: number;
  compare_baseline: boolean;
  snapshot_id?: string | null;
  admission_year?: number | null;
  university_keys?: string[] | null;
  scale_quotas_to_cohort?: boolean;
  label?: string | null;
  preset?: string | null;
  intervention?: { capacity_change_pct?: number | null; capacity_rounding?: string; program_capacity_overrides?: Record<string, number> } | null;
  ruleset?: { tie_break_policy?: { tie_seed?: number } } | null;
};

type ChoiceEvaluation = { submitted_rank: number; program_id: string; status: "eligible" | "unavailable"; reason_code: string; detail: string };
type CandidateOutcome = {
  candidate_id: string;
  eligibility_status: "eligible" | "excluded" | "cannot_evaluate";
  placement_status: "placed" | "unplaced" | "not_applicable";
  assigned_program_id: string | null;
  assigned_preference_rank: number | null;
  unplaced_reason: string | null;
  exclusion_reasons: string[];
  preference_evaluations: ChoiceEvaluation[];
};
type ProgramOutcome = { program_id: string; initial_capacity: number; effective_capacity: number; filled: number; status: string };
type CohortCandidate = {
  candidate_id: string; age: number | null; sex: string | null; province_code: string | null; province_name: string | null;
  scores: Record<string, number | null>; preferences: string[];
  /** Synthetic yearly tuition ceiling drawn by the cohort generator (TRY); absent on runs stored before it was persisted. */
  max_affordable_tuition?: number | null;
};
type RunPayload = {
  placement_result: {
    manifest: { engine_version: string; rule_fidelity: string; osym_verified: boolean; disclaimer: string; invariants_passed: boolean; seed: number | null };
    candidate_outcomes: CandidateOutcome[];
    program_outcomes: ProgramOutcome[];
  };
  catalog?: { admission_year?: number | null; quota_scale_factor?: number; missing_quota_count?: number; missing_rank_count?: number;
    missing_tuition_count?: number; programs_loaded?: number; programs_after_university_filter?: number; verification_status?: string };
  cohort?: { cohort_id: string; demographic_source: string; seed: number | null; field_provenance: Record<string, Record<string, unknown>>; candidates: CohortCandidate[] };
};
type ApiRunRow = { run_id: string; request: PlacementRequest; created_at: string; osym_verified: boolean; result?: RunPayload };

// ---------------------------------------------------------------- mapping

export const API_COHORT_GENERATOR = "placement-cohort-synth";
const SCORE_LABEL = "Synthetic placement score";
const SCORE_SCALE = "synthetic, 100–560 scale; not an official YKS result";
const MAX_API_COHORT = 5000;
const MIN_API_COHORT = 20;
const TIE_SEED_DEFAULT = 42;

const REASONS: Record<string, string> = {
  CAPACITY_EXHAUSTED: "Every eligible preference filled with higher-ranked candidates.",
  NO_ELIGIBLE_CHOICES: "No listed preference was eligible (score type, closed program or other rule).",
  NO_PREFERENCES: "The candidate listed no preferences.",
  CANDIDATE_EXCLUDED: "Excluded by an eligibility rule before placement.",
  CANNOT_EVALUATE: "Required attributes were missing, so eligibility could not be evaluated.",
};

const PRESETS: PresetId[] = ["baseline", "quota_increase", "quota_decrease", "scholarship_change", "preference_change", "custom"];

/** Cohorts are deterministic in snapshot, year, institution set, seed and size (preferences depend on which programs are open). */
export function apiCohortId(c: { snapshot: string; year: number; keys: string[] | null; seed: number; size: number }): string {
  const scope = fnv1a(canonicalJson({ snapshot: c.snapshot, year: c.year, keys: c.keys === null ? null : [...c.keys].sort() }));
  return `pc-s${c.seed}-n${c.size}-${scope}`;
}

function mapSnapshot(s: ApiSnapshot): RegistrySnapshot {
  return {
    snapshot_id: s.snapshot_id, source_filename: s.source_filename, file_sha256: s.file_sha256, imported_at: s.imported_at,
    importer_version: s.importer_version, source_description: s.source_description, source_reference: s.source_reference,
    retrieved_at: s.retrieved_at, verification_status: s.verification_status, notes: s.notes, origin: "api", admission_years: s.admission_years,
    counts: { universities: s.counts.universities, programs: s.counts.programs, annual_admissions: s.counts.annual_admissions,
      annual_tuition: s.counts.annual_tuition, data_quality_issues: s.counts.data_quality_issues },
  };
}

function mapCatalogue(c: ApiCatalogue): RegistryCatalogue {
  const sid = c.snapshot.snapshot_id;
  const tag = <T extends object>(rows: T[]) => rows.map((r) => ({ ...r, snapshot_id: sid }));
  return { snapshot: mapSnapshot(c.snapshot), universities: tag(c.universities), programs: tag(c.programs), admissions: tag(c.admissions),
    tuition: tag(c.tuition), issues: tag(c.issues) };
}

export function configFromRequest(runId: string, req: PlacementRequest, fallbackYear: number | null): ScenarioConfig | null {
  const year = req.admission_year ?? fallbackYear;
  if (!req.snapshot_id || year === null || year === undefined) return null;
  const keys = req.university_keys ?? null;
  return {
    name: req.label?.trim() || `Placement run ${runId}`,
    preset: PRESETS.includes(req.preset as PresetId) ? (req.preset as PresetId) : "custom",
    admission_year: year,
    registry_snapshot_id: req.snapshot_id,
    cohort: { cohort_id: apiCohortId({ snapshot: req.snapshot_id, year, keys, seed: req.seed, size: req.cohort_size }),
      generator_version: API_COHORT_GENERATOR, seed: req.seed, size: req.cohort_size },
    seed: req.ruleset?.tie_break_policy?.tie_seed ?? TIE_SEED_DEFAULT,
    quota_adjustment_pct: req.intervention?.capacity_change_pct ?? 0,
    program_quota_overrides: { ...(req.intervention?.program_capacity_overrides ?? {}) },
    included_university_keys: keys,
    scale_quotas_to_cohort: req.scale_quotas_to_cohort ?? false,
  };
}

export function requestFromConfig(c: ScenarioConfig): PlacementRequest {
  return {
    cohort_size: c.cohort.size, seed: c.cohort.seed, compare_baseline: false,
    snapshot_id: c.registry_snapshot_id, admission_year: c.admission_year,
    university_keys: c.included_university_keys === null ? null : [...c.included_university_keys].sort(),
    scale_quotas_to_cohort: c.scale_quotas_to_cohort ?? false,
    label: c.name.trim(), preset: c.preset,
    intervention: { capacity_change_pct: c.quota_adjustment_pct, capacity_rounding: "nearest", program_capacity_overrides: { ...c.program_quota_overrides } },
    ruleset: { tie_break_policy: { tie_seed: c.seed } },
  };
}

function outcomeFor(ev: ChoiceEvaluation, o: CandidateOutcome): PreferenceOutcome {
  if (ev.status === "unavailable") {
    if (ev.reason_code === "SCORE_TYPE_MISMATCH") return "ineligible_score_type";
    if (ev.reason_code === "UNKNOWN_PROGRAM") return "invalid_reference";
    if (ev.reason_code === "PROGRAM_CLOSED" || ev.reason_code === "ZERO_CAPACITY") return "program_closed";
    return "ineligible_other";
  }
  if (o.placement_status === "placed" && o.assigned_preference_rank !== null) {
    if (ev.submitted_rank === o.assigned_preference_rank) return "assigned";
    return ev.submitted_rank < o.assigned_preference_rank ? "full" : "not_reached";
  }
  return "full";
}

export function mapAssignment(o: CandidateOutcome): Assignment {
  const status = o.placement_status === "placed" ? "placed" : o.placement_status === "unplaced" ? "unplaced" : "ineligible";
  const code = o.unplaced_reason ?? (status === "ineligible" ? o.exclusion_reasons[0] ?? null : null);
  return {
    candidate_id: o.candidate_id, status,
    program_code: status === "placed" ? o.assigned_program_id : null,
    preference_position: status === "placed" ? o.assigned_preference_rank : null,
    reason_code: code,
    reason: code ? REASONS[code] ?? (o.exclusion_reasons.length ? o.exclusion_reasons.join("; ") : code) : null,
    evaluated: o.preference_evaluations.length
      ? [...o.preference_evaluations].sort((a, b) => a.submitted_rank - b.submitted_rank).map((ev) => ({
        position: ev.submitted_rank, program_code: ev.program_id, outcome: outcomeFor(ev, o), reason_code: ev.status === "unavailable" ? ev.reason_code : null }))
      : null,
  };
}

function runFindings(row: ApiRunRow, payload: RunPayload, config: ScenarioConfig): Finding[] {
  const out: Finding[] = [];
  const m = payload.placement_result.manifest;
  const cat = payload.catalog ?? {};
  const f = (code: string, severity: Finding["severity"], message: string): Finding => ({ code, severity, origin: "simulation", blocking: false, message, record: `Run ${row.run_id}` });
  out.push(f("hypothetical_rules", "info", `${m.disclaimer} Rule fidelity: ${m.rule_fidelity}; ÖSYM-verified: ${m.osym_verified ? "yes" : "no"}.`));
  if (!m.invariants_passed) out.push(f("engine_invariants_failed", "error", "The placement engine reported failed internal invariants for this run."));
  if (cat.quota_scale_factor !== undefined && cat.quota_scale_factor !== 1) {
    out.push(f("quotas_scaled_to_cohort", "info",
      `Reported quotas were scaled by ×${cat.quota_scale_factor} to the ${config.cohort.size.toLocaleString("en-GB")}-candidate synthetic cohort (each open program keeps at least one seat) before the scenario adjustment. Capacities in this run are scenario seats, not ÖSYM quotas.`));
  }
  if (cat.missing_quota_count) out.push(f("missing_quota", "warning", `${cat.missing_quota_count} program(s) have no ${config.admission_year} quota and were not allocatable.`));
  if (cat.missing_rank_count) {
    out.push(f("missing_success_rank", "info", `${cat.missing_rank_count} program(s) in this snapshot have no published success rank, so the synthetic preference model treats their prestige as neutral.`));
  }
  if (cat.missing_tuition_count) {
    out.push(f("missing_tuition", "warning", `${cat.missing_tuition_count} paid or discounted program(s) in this snapshot have no tuition in the registry and are simulated at 0 TL, so the synthetic affordability limit does not restrict them.`));
  }
  return out;
}

function mapCohort(config: ScenarioConfig, payload: RunPayload): Cohort {
  const c = payload.cohort;
  if (!c) throw new ApiError(409, "cohort_not_persisted", "This run was created before candidate cohorts were stored with runs; run the scenario again to inspect candidates.");
  const candidates: Candidate[] = [];
  const preferences: Cohort["preferences"] = [];
  for (const x of c.candidates) {
    const field = Object.keys(x.scores).find((k) => k !== "TYT" && x.scores[k] !== null) ?? null;
    const value = field ? x.scores[field] : null;
    candidates.push({
      candidate_id: x.candidate_id, age: x.age ?? 0, home_location: x.province_name ?? x.province_code, score_type: field,
      achievement: value === null || value === undefined ? null : { kind: "synthetic_placement_score", value, scale: SCORE_SCALE },
      educational_interests: null,
      annual_budget_try: typeof x.max_affordable_tuition === "number" ? Math.round(x.max_affordable_tuition) : null,
    });
    x.preferences.forEach((code, i) => preferences.push({ candidate_id: x.candidate_id, program_id: code, position: i + 1 }));
  }
  const note = (c.field_provenance.all_attributes?.note as string | undefined) ?? "Synthetic applicants generated for the placement simulation.";
  return {
    manifest: {
      cohort_id: config.cohort.cohort_id, generator_version: API_COHORT_GENERATOR, stream_version: c.demographic_source,
      configuration: { size: config.cohort.size, seed: config.cohort.seed },
      data_versions: { registry_snapshot: config.registry_snapshot_id, admission_year: String(config.admission_year) },
      evidence: { attributes: note },
      assumptions: {
        scores: "Synthetic TYT and field scores drawn by the generator; not official YKS results or ranks.",
        preferences: "Synthetic ranked preferences over the programs open in this scenario's registry snapshot, year and institutions.",
      },
      preference_source: "scenarios.placement preference model (synthetic)",
      registry_snapshot: config.registry_snapshot_id, origin: "api", score_label: SCORE_LABEL, score_scale: SCORE_SCALE,
    },
    candidates, preferences,
  };
}

function cohortManifestFromConfig(config: ScenarioConfig): CohortManifest {
  return {
    cohort_id: config.cohort.cohort_id, generator_version: API_COHORT_GENERATOR, stream_version: "standalone_test_fixture",
    configuration: { size: config.cohort.size, seed: config.cohort.seed },
    data_versions: { registry_snapshot: config.registry_snapshot_id, admission_year: String(config.admission_year) },
    evidence: {}, assumptions: {}, preference_source: "scenarios.placement preference model (synthetic)",
    registry_snapshot: config.registry_snapshot_id, origin: "api", score_label: SCORE_LABEL, score_scale: SCORE_SCALE,
  };
}

// ---------------------------------------------------------------- the source

export function createApiSource(): UniversityDataSource {
  const catalogues = new Map<string, Promise<RegistryCatalogue>>();
  const runs = new Map<string, Promise<{ run: SimulationRun; cohort: Cohort | null }>>();

  const once = <T,>(cache: Map<string, Promise<T>>, key: string, load: () => Promise<T>): Promise<T> => {
    if (!cache.has(key)) cache.set(key, load().catch((e) => { cache.delete(key); throw e; }));
    return cache.get(key)!;
  };
  // Requests are shared between callers, so one caller's abort must not cancel another's: no signal is passed down.
  const catalogue = (id: string) => once(catalogues, id, () =>
    v2<ApiCatalogue>(`/university-registry/snapshots/${encodeURIComponent(id)}/catalogue`).then(mapCatalogue));

  const toRun = (row: ApiRunRow): { run: SimulationRun; cohort: Cohort | null } => {
    const payload = row.result!;
    const config = configFromRequest(row.run_id, row.request, payload.catalog?.admission_year ?? null);
    if (!config) throw new ApiError(404, "not_a_registry_run", `Run ${row.run_id} used the demo catalogue; open it in the Placement Studio (/university).`);
    const assignments = payload.placement_result.candidate_outcomes.map(mapAssignment);
    const capacities: ProgramCapacity[] = payload.placement_result.program_outcomes.map((p) => ({
      program_code: p.program_id, base_quota: null, capacity: p.effective_capacity, placed: p.filled,
    }));
    const run: SimulationRun = {
      run_id: row.run_id, status: "completed", origin: "api", kind: "api", config, assignments, capacities,
      findings: runFindings(row, payload, config), error: null,
      provenance: {
        engine: "societytwin-placement-engine", engine_version: payload.placement_result.manifest.engine_version, simulation_seed: config.seed,
        registry_snapshot_id: config.registry_snapshot_id, cohort_id: config.cohort.cohort_id, cohort_generator_version: API_COHORT_GENERATOR,
        cohort_seed: config.cohort.seed, cohort_size: config.cohort.size, config_hash: scenarioFingerprint(config), created_at: row.created_at,
      },
    };
    return { run, cohort: payload.cohort ? mapCohort(config, payload) : null };
  };

  /** Reported quotas for the run's year come from the registry, so scaled scenario capacities are never shown as ÖSYM quotas. */
  const withBaseQuotas = async (entry: { run: SimulationRun; cohort: Cohort | null }) => {
    const cat = await catalogue(entry.run.config.registry_snapshot_id);
    const byId = new Map(cat.programs.map((p) => [p.program_id, p.program_code]));
    const quota = new Map(cat.admissions.filter((a) => a.admission_year === entry.run.config.admission_year).map((a) => [byId.get(a.program_id)!, a.quota]));
    entry.run.capacities = entry.run.capacities.map((c) => ({ ...c, base_quota: quota.get(c.program_code) ?? null }));
    return entry;
  };
  const loadRun = (id: string) => once(runs, id, () =>
    v2<ApiRunRow>(`/placement/runs/${encodeURIComponent(id)}`).then((row) => withBaseQuotas(toRun(row))));

  const listRows = async (signal?: AbortSignal) => {
    const out = await v2<{ items: ApiRunRow[] }>("/placement/runs", { signal });
    return out.items.filter((r) => r.request.snapshot_id && r.request.admission_year);
  };
  const cohortFor = async (cohortId: string) => {
    for (const row of await listRows()) {
      const config = configFromRequest(row.run_id, row.request, null);
      if (config?.cohort.cohort_id === cohortId) {
        const { cohort } = await loadRun(row.run_id);
        if (cohort) return cohort;
      }
    }
    throw new ApiError(404, "not_found", `Cohort ${cohortId} was not found. Cohorts are generated by their first simulation run.`);
  };

  let caps: Promise<UniversityCapabilities> | null = null;
  return {
    id: "api",
    origin: "api",
    capabilities: () => {
      caps ??= v2<ApiStatus>("/university-registry/status").then((s): UniversityCapabilities => ({
        origin: "api",
        registry: { available: s.available, detail: s.available ? `Imported SQLite registry: ${s.note}` : s.note },
        candidates: { available: true, detail: "Synthetic applicants generated by each placement run (scenarios.placement.cohort_synth). Not real students; scores are not YKS results." },
        execution: { mode: "api", detail: "SocietyTwin placement engine through /api/v2/placement/runs (hypothetical simplified rules; not ÖSYM-verified)." },
        supported_presets: ["baseline", "quota_increase", "quota_decrease", "custom"],
        unsupported_presets: [
          { preset: "scholarship_change", reason: "scholarship and aid levers run in the Placement Studio (/university); this form covers quota scenarios" },
          { preset: "preference_change", reason: "preference-model presets run in the Placement Studio's prompt simulations (/university)" },
        ],
        limits: { max_cohort_size: MAX_API_COHORT, min_cohort_size: MIN_API_COHORT, quota_adjustment_pct: [-90, 200] },
      })).catch((e) => { caps = null; throw e; });
      return caps;
    },
    listSnapshots: (signal) => v2<{ items: ApiSnapshot[] }>("/university-registry/snapshots", { signal }).then((r) => r.items.map(mapSnapshot)),
    getCatalogue: (id) => catalogue(id),
    queryPrograms: (q) => catalogue(q.snapshot_id).then((c) => queryProgramRows(c, q)),
    getProgram: (id, code) => catalogue(id).then((c) => {
      const program = c.programs.find((p) => p.program_code === code);
      if (!program) throw new ApiError(404, "not_found", `Program ${code} was not found in snapshot ${id}.`);
      const university = c.universities.find((u) => u.university_id === program.university_id);
      if (!university) throw new ApiError(409, "missing_university", `Program ${code} references no known university.`);
      return {
        snapshot: c.snapshot, program, university,
        admissions: c.admissions.filter((a) => a.program_id === program.program_id).sort((a, b) => a.admission_year - b.admission_year),
        tuition: c.tuition.filter((t) => t.program_id === program.program_id).sort((a, b) => a.academic_year_start - b.academic_year_start),
        issues: c.issues.filter((i) => i.program_id === program.program_id),
      };
    }),
    listCohorts: async (signal) => {
      const seen = new Map<string, CohortManifest>();
      for (const row of await listRows(signal)) {
        const config = configFromRequest(row.run_id, row.request, null);
        if (config && !seen.has(config.cohort.cohort_id)) seen.set(config.cohort.cohort_id, cohortManifestFromConfig(config));
      }
      if (seen.size === 0) {
        // No run yet: describe the generator's default so Scenario Setup can start; the cohort is created by the first run.
        seen.set("pending", { cohort_id: "Generated by the first run", generator_version: API_COHORT_GENERATOR, stream_version: "standalone_test_fixture",
          configuration: { size: 1000, seed: 42 }, data_versions: {}, evidence: {}, assumptions: {}, preference_source: "scenarios.placement preference model (synthetic)",
          registry_snapshot: null, origin: "api", score_label: SCORE_LABEL, score_scale: SCORE_SCALE });
      }
      return [...seen.values()];
    },
    getCohort: (id) => cohortFor(id),
    queryCandidates: async (q) => {
      const run = q.run_id ? (await loadRun(q.run_id)).run : null;
      const cohort = run ? (await loadRun(run.run_id)).cohort : await cohortFor(q.cohort_id);
      if (!cohort) throw new ApiError(409, "cohort_not_persisted", "This run has no stored candidate cohort; run the scenario again to inspect candidates.");
      if (run && run.provenance.cohort_id !== q.cohort_id) {
        throw new ApiError(409, "cohort_mismatch", `Run ${run.run_id} used cohort ${run.provenance.cohort_id}, not ${q.cohort_id}.`);
      }
      return queryCandidateRows(candidateRows(cohort, await catalogue(cohort.manifest.registry_snapshot!), run), q, cohort);
    },
    getCandidate: async (cohortId, candidateId, runId) => {
      const entry = runId ? await loadRun(runId) : null;
      const cohort = entry?.cohort && entry.run.provenance.cohort_id === cohortId ? entry.cohort : await cohortFor(cohortId);
      const run = entry && entry.run.provenance.cohort_id === cohortId ? entry.run : null;
      const detail = candidateDetail(cohort, await catalogue(cohort.manifest.registry_snapshot!), run, candidateId);
      if (!detail) throw new ApiError(404, "not_found", `Candidate ${candidateId} is not in cohort ${cohortId}.`);
      return detail;
    },
    listRuns: async (signal) => (await listRows(signal)).map((row): RunListItem => {
      const c = configFromRequest(row.run_id, row.request, null)!;
      return { run_id: row.run_id, status: "completed", origin: "api", kind: "api", name: c.name, preset: c.preset, admission_year: c.admission_year,
        cohort_id: c.cohort.cohort_id, cohort_size: c.cohort.size, created_at: row.created_at };
    }),
    getRun: (id) => loadRun(id).then((e) => e.run),
    submitScenario: async (config): Promise<SubmitResult> => {
      const normalized: ScenarioConfig = { ...config, cohort: { ...config.cohort, generator_version: API_COHORT_GENERATOR,
        cohort_id: apiCohortId({ snapshot: config.registry_snapshot_id, year: config.admission_year, keys: config.included_university_keys, seed: config.cohort.seed, size: config.cohort.size }) } };
      const fingerprint = scenarioFingerprint(normalized);
      for (const row of await listRows()) {
        const existing = configFromRequest(row.run_id, row.request, null);
        if (existing && scenarioFingerprint(existing) === fingerprint) return { run: (await loadRun(row.run_id)).run, duplicate_of: row.run_id };
      }
      const request = requestFromConfig(normalized);
      const created = await v2<Omit<ApiRunRow, "request"> & { result: RunPayload }>("/placement/runs", { body: request });
      const entry = withBaseQuotas(toRun({ ...created, request }));
      runs.set(created.run_id, entry);
      return { run: (await entry).run, duplicate_of: null };
    },
  };
}
