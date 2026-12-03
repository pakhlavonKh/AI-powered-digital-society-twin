/**
 * The /university/* API adapter against a mocked backend. All records are artificial (no ÖSYM data in tests).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiCohortId, createApiSource, mapAssignment } from "@/lib/university/apiSource";
import { institutionDisplayName, snapshotLabel } from "@/lib/university/labels";
import { runCompatibility } from "@/lib/university/metrics";
import { validateScenario } from "@/lib/university/scenario";
import type { RegistrySnapshot, ScenarioConfig } from "@/lib/university/types";

const SID = "sha256:" + "a".repeat(64);
const snapshot = {
  snapshot_id: SID, source_filename: "artificial.csv", file_sha256: "a".repeat(64), imported_at: "2026-12-01T00:00:00Z",
  importer_version: "osym-national-t4-csv-v1", source_description: "Artificial", source_reference: null, retrieved_at: null,
  verification_status: "unverified", notes: '{"reuse_permission": "pending: test"}', admission_years: [2025],
  counts: { universities: 2, programs: 3, open_quality_issues: 1, annual_admissions: 3, annual_tuition: 0, data_quality_issues: 1 },
};
const catalogue = {
  snapshot,
  universities: [
    { university_id: 1, university_key: "uni-a", name_original: "ÖRNEK TEKNİK ÜNİVERSİTESİ (ANKARA)", name_normalized: "x", official_university_code: "9001", university_type: "Devlet", city: "Ankara" },
    { university_id: 2, university_key: "uni-b", name_original: "TOBB DENEME VE ARAŞTIRMA ÜNİVERSİTESİ (ANKARA)", name_normalized: "y", official_university_code: "9002", university_type: "Vakıf", city: "Ankara" },
  ],
  programs: [
    { program_id: 1, university_id: 1, program_code: "900110001", name_original: "Bilgisayar Mühendisliği", faculty: "Mühendislik", degree_level: "Lisans", score_type: "SAY", scholarship_original: "Devlet (Katkı Payı Rejimi)", teaching_language: null, source_sheet: "p.csv", source_row: 2 },
    { program_id: 2, university_id: 1, program_code: "900110002", name_original: "Hukuk", faculty: "Hukuk", degree_level: "Lisans", score_type: "EA", scholarship_original: "Devlet (Katkı Payı Rejimi)", teaching_language: null, source_sheet: "p.csv", source_row: 3 },
    { program_id: 3, university_id: 2, program_code: "900210001", name_original: "İşletme", faculty: null, degree_level: "Lisans", score_type: "EA", scholarship_original: "%50 İndirimli", teaching_language: "İngilizce", source_sheet: "p.csv", source_row: 4 },
  ],
  admissions: [
    { admission_id: 1, program_id: 1, admission_year: 2025, quota: 100, placed_students: 100, success_rank: null, source_sheet: "t.csv", source_row: 2 },
    { admission_id: 2, program_id: 2, admission_year: 2025, quota: 60, placed_students: 61, success_rank: null, source_sheet: "t.csv", source_row: 3 },
    { admission_id: 3, program_id: 3, admission_year: 2025, quota: 40, placed_students: 12, success_rank: null, source_sheet: "t.csv", source_row: 4 },
  ],
  tuition: [],
  issues: [{ issue_id: 1, issue_key: "k", severity: "warning", issue_code: "placed_above_quota", message: "Placed 61 > 60", source_sheet: "t.csv", source_row: 3,
    source_column: "placed", raw_value: "61", program_id: 2, related_year: 2025, review_status: "open", resolution: null }],
};

const request = {
  cohort_size: 20, seed: 5, compare_baseline: false, snapshot_id: SID, admission_year: 2025, university_keys: null, scale_quotas_to_cohort: true,
  label: "Scenario C — Quotas −30%", preset: "quota_decrease",
  intervention: { capacity_change_pct: -30, capacity_rounding: "nearest", program_capacity_overrides: {} }, ruleset: { tie_break_policy: { tie_seed: 7 } },
};
const payload = {
  placement_result: {
    manifest: { engine_version: "placement-engine-1.0", rule_fidelity: "hypothetical_simplified", osym_verified: false, disclaimer: "Hypothetical rules.", invariants_passed: true, seed: 5 },
    candidate_outcomes: [
      { candidate_id: "CAND_00001", eligibility_status: "eligible", placement_status: "placed", assigned_program_id: "900110002", assigned_preference_rank: 2,
        unplaced_reason: null, exclusion_reasons: [], preference_evaluations: [
          { submitted_rank: 1, program_id: "900110001", status: "unavailable", reason_code: "SCORE_TYPE_MISMATCH", detail: "" },
          { submitted_rank: 2, program_id: "900110002", status: "eligible", reason_code: "ELIGIBLE", detail: "" },
          { submitted_rank: 3, program_id: "900210001", status: "eligible", reason_code: "ELIGIBLE", detail: "" }] },
      { candidate_id: "CAND_00002", eligibility_status: "eligible", placement_status: "unplaced", assigned_program_id: null, assigned_preference_rank: null,
        unplaced_reason: "CAPACITY_EXHAUSTED", exclusion_reasons: [], preference_evaluations: [
          { submitted_rank: 1, program_id: "900210001", status: "eligible", reason_code: "ELIGIBLE", detail: "" },
          { submitted_rank: 2, program_id: "900110002", status: "unavailable", reason_code: "BELOW_MIN_SCORE", detail: "" }] },
      { candidate_id: "CAND_00003", eligibility_status: "excluded", placement_status: "not_applicable", assigned_program_id: null, assigned_preference_rank: null,
        unplaced_reason: "CANDIDATE_EXCLUDED", exclusion_reasons: ["NO_DIPLOMA"], preference_evaluations: [] },
    ],
    program_outcomes: [
      { program_id: "900110001", initial_capacity: 5, effective_capacity: 4, filled: 0, status: "open" },
      { program_id: "900110002", initial_capacity: 3, effective_capacity: 2, filled: 1, status: "open" },
      { program_id: "900210001", initial_capacity: 2, effective_capacity: 1, filled: 0, status: "open" },
    ],
  },
  catalog: { admission_year: 2025, quota_scale_factor: 0.05, missing_quota_count: 0, missing_rank_count: 3, missing_tuition_count: 2 },
  cohort: {
    cohort_id: "cand_standalone_s5_n20", demographic_source: "standalone_test_fixture", seed: 5,
    field_provenance: { all_attributes: { note: "Synthetic standalone test fixture." } },
    candidates: [
      { candidate_id: "CAND_00001", age: 19, sex: "female", province_code: "06", province_name: "Ankara", scores: { TYT: 300.1, EA: 350.4 }, preferences: ["900110001", "900110002", "900210001"], max_affordable_tuition: 186150.06 },
      { candidate_id: "CAND_00002", age: 20, sex: "male", province_code: "34", province_name: "İstanbul", scores: { TYT: 250.2, EA: 260.7 }, preferences: ["900210001", "900110002"] },
      { candidate_id: "CAND_00003", age: 18, sex: "male", province_code: "35", province_name: "İzmir", scores: { TYT: 220.0, SAY: 230.0 }, preferences: [] },
    ],
  },
};
const runRow = { run_id: "uplace_1", request, created_at: "2026-12-02T00:00:00Z", osym_verified: false, result: payload };
const demoRow = { run_id: "uplace_demo", request: { cohort_size: 80, seed: 42, compare_baseline: true }, created_at: "2026-12-01T00:00:00Z", osym_verified: false };

let posted: unknown[] = [];
function mockBackend(runs: object[]) {
  posted = [];
  const reply = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    const path = decodeURIComponent(url.replace(/^\/api\/v2/, "").split("?")[0]);
    if (path === "/university-registry/status") return reply({ available: true, note: "1 snapshot", snapshots: [snapshot] });
    if (path === "/university-registry/snapshots") return reply({ available: true, items: [snapshot], total: 1 });
    if (path === `/university-registry/snapshots/${SID}/catalogue`) return reply(catalogue);
    if (path === "/placement/runs" && init?.method === "POST") {
      posted.push(JSON.parse(String(init.body)));
      return reply({ run_id: "uplace_new", created_at: "2026-12-03T00:00:00Z", osym_verified: false, result: payload }, 201);
    }
    if (path === "/placement/runs") return reply({ items: runs.map((r) => ({ ...r, result: undefined })), total: runs.length });
    if (path === "/placement/runs/uplace_1") return reply(runRow);
    return reply({ error: { code: "not_found", message: `No route ${path}` } }, 404);
  }));
}

beforeEach(() => mockBackend([runRow, demoRow]));
afterEach(() => vi.unstubAllGlobals());

describe("API source: registry", () => {
  it("maps snapshots and the catalogue as API data with every count", async () => {
    const s = createApiSource();
    const [snap] = await s.listSnapshots();
    expect(snap.origin).toBe("api");
    expect(snap.counts).toEqual({ universities: 2, programs: 3, annual_admissions: 3, annual_tuition: 0, data_quality_issues: 1 });
    const cat = await s.getCatalogue(SID);
    expect(cat.programs.every((p) => p.snapshot_id === SID)).toBe(true);
    expect(cat.universities[0].name_original).toBe("ÖRNEK TEKNİK ÜNİVERSİTESİ (ANKARA)"); // exact official text is kept
  });

  it("filters, pages and details programs from the registry", async () => {
    const s = createApiSource();
    const page = await s.queryPrograms({ snapshot_id: SID, year: 2025, score_types: ["EA"], scholarships: [], university_keys: [], university_types: [],
      teaching_languages: [], search: "", sort: "code", direction: "asc", offset: 0, limit: 10 });
    expect(page.items.map((r) => r.program.program_code)).toEqual(["900110002", "900210001"]);
    const detail = await s.getProgram(SID, "900110002");
    expect(detail.issues.map((i) => i.issue_code)).toEqual(["placed_above_quota"]);
    await expect(s.getProgram(SID, "000000000")).rejects.toMatchObject({ status: 404 });
  });

  it("reports the placement API as the execution mode and quota presets as supported", async () => {
    const caps = await createApiSource().capabilities();
    expect(caps.execution.mode).toBe("api");
    expect(caps.supported_presets).toEqual(["baseline", "quota_increase", "quota_decrease", "custom"]);
    expect(caps.limits.min_cohort_size).toBe(20);
  });
});

describe("API source: runs and candidates", () => {
  it("lists only registry runs, not demo-catalogue studio runs", async () => {
    const runs = await createApiSource().listRuns();
    expect(runs.map((r) => r.run_id)).toEqual(["uplace_1"]);
    expect(runs[0]).toMatchObject({ name: "Scenario C — Quotas −30%", preset: "quota_decrease", admission_year: 2025, cohort_size: 20, origin: "api" });
  });

  it("maps outcomes, eligibility and capacities without inventing reasons", async () => {
    const run = await createApiSource().getRun("uplace_1");
    expect(run.config).toMatchObject({ quota_adjustment_pct: -30, seed: 7, scale_quotas_to_cohort: true, included_university_keys: null });
    expect(run.config.cohort).toMatchObject({ seed: 5, size: 20, cohort_id: apiCohortId({ snapshot: SID, year: 2025, keys: null, seed: 5, size: 20 }) });
    const [a, b, c] = run.assignments;
    expect(a).toMatchObject({ status: "placed", program_code: "900110002", preference_position: 2 });
    expect(a.evaluated!.map((e) => e.outcome)).toEqual(["ineligible_score_type", "assigned", "not_reached"]);
    expect(b).toMatchObject({ status: "unplaced", reason_code: "CAPACITY_EXHAUSTED" });
    expect(b.evaluated!.map((e) => [e.outcome, e.reason_code])).toEqual([["full", null], ["ineligible_other", "BELOW_MIN_SCORE"]]);
    expect(c).toMatchObject({ status: "ineligible", program_code: null });
    // Scenario capacities come from the engine; the reported quota comes from the registry, never from scaled seats.
    expect(run.capacities.find((x) => x.program_code === "900110002")).toEqual({ program_code: "900110002", base_quota: 60, capacity: 2, placed: 1 });
    expect(run.findings.map((f) => f.code)).toEqual(expect.arrayContaining(["hypothetical_rules", "quotas_scaled_to_cohort", "missing_success_rank", "missing_tuition"]));
    expect(run.findings.find((f) => f.code === "missing_tuition")).toMatchObject({ severity: "warning", message: expect.stringMatching(/simulated at 0 TL/) });
  });

  it("exposes the run's synthetic cohort with scores labelled as non-official", async () => {
    const s = createApiSource();
    const run = await s.getRun("uplace_1");
    const page = await s.queryCandidates({ cohort_id: run.provenance.cohort_id, search: "", score_types: [], proxy_min: null, proxy_max: null, status: "placed",
      eligibility: null, provinces: [], run_id: run.run_id, sort: "id", direction: "asc", offset: 0, limit: 10 });
    expect(page.items.map((r) => r.candidate.candidate_id)).toEqual(["CAND_00001"]);
    const cand = page.items[0].candidate;
    expect(cand).toMatchObject({ score_type: "EA", home_location: "Ankara" });
    expect(cand.achievement).toMatchObject({ kind: "synthetic_placement_score", value: 350.4 });
    expect(cand.achievement!.scale).toMatch(/not an official YKS result/);
    expect(cand.annual_budget_try).toBe(186150);
    expect(page.manifest.score_label).toBe("Synthetic placement score");
    const detail = await s.getCandidate(run.provenance.cohort_id, "CAND_00002", run.run_id);
    expect(detail.preferences.map((p) => [p.position, p.program_id])).toEqual([[1, "900210001"], [2, "900110002"]]);
  });

  it("submits a registry run with the scenario's levers and refuses an identical duplicate", async () => {
    const s = createApiSource();
    const existing = await s.getRun("uplace_1");
    const dup = await s.submitScenario({ ...existing.config, name: "Same scenario, new name" });
    expect(dup.duplicate_of).toBe("uplace_1");
    expect(posted).toHaveLength(0);

    const config: ScenarioConfig = { ...existing.config, quota_adjustment_pct: 20, preset: "quota_increase", included_university_keys: ["uni-b", "uni-a"],
      program_quota_overrides: { "900110001": 3 } };
    const out = await s.submitScenario(config);
    expect(out.duplicate_of).toBeNull();
    expect(posted[0]).toEqual({
      cohort_size: 20, seed: 5, compare_baseline: false, snapshot_id: SID, admission_year: 2025, university_keys: ["uni-a", "uni-b"],
      scale_quotas_to_cohort: true, label: "Scenario C — Quotas −30%", preset: "quota_increase",
      intervention: { capacity_change_pct: 20, capacity_rounding: "nearest", program_capacity_overrides: { "900110001": 3 } },
      ruleset: { tie_break_policy: { tie_seed: 7 } },
    });
    expect(out.run.provenance.cohort_id).toBe(apiCohortId({ snapshot: SID, year: 2025, keys: ["uni-a", "uni-b"], seed: 5, size: 20 }));
  });

  it("surfaces backend validation errors instead of hiding them", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ error: { code: "unknown_university", message: "University keys not in snapshot" } }), { status: 422 }))));
    await expect(createApiSource().listRuns()).rejects.toMatchObject({ status: 422, code: "unknown_university" });
  });
});

describe("comparison guard and labels", () => {
  it("blocks comparing runs whose cohorts differ even with the same seed and size", async () => {
    const s = createApiSource();
    const a = await s.getRun("uplace_1");
    const b = { ...a, run_id: "uplace_2", provenance: { ...a.provenance, cohort_id: apiCohortId({ snapshot: SID, year: 2025, keys: ["uni-a"], seed: 5, size: 20 }) } };
    expect(runCompatibility(a, b).filter((f) => f.blocking).map((f) => f.code)).toEqual(["cohort_mismatch"]);
  });

  it("maps an excluded candidate to ineligible with the engine's reason", () => {
    const x = mapAssignment({ candidate_id: "c", eligibility_status: "cannot_evaluate", placement_status: "not_applicable", assigned_program_id: null,
      assigned_preference_rank: null, unplaced_reason: "CANNOT_EVALUATE", exclusion_reasons: [], preference_evaluations: [] });
    expect(x).toMatchObject({ status: "ineligible", reason_code: "CANNOT_EVALUATE", evaluated: null });
    expect(x.reason).toMatch(/could not be evaluated/);
  });

  it("shows all-caps official names in Turkish title case and keeps acronyms", () => {
    expect(institutionDisplayName("ORTA DOĞU TEKNİK ÜNİVERSİTESİ (ANKARA)")).toBe("Orta Doğu Teknik Üniversitesi (Ankara)");
    expect(institutionDisplayName("TOBB EKONOMİ VE TEKNOLOJİ ÜNİVERSİTESİ (ANKARA)")).toBe("TOBB Ekonomi ve Teknoloji Üniversitesi (Ankara)");
    expect(institutionDisplayName("DOĞU AKDENİZ ÜNİVERSİTESİ (KKTC-GAZİMAĞUSA)")).toBe("Doğu Akdeniz Üniversitesi (KKTC-Gazimağusa)");
    expect(institutionDisplayName("IŞIK ÜNİVERSİTESİ (İSTANBUL)")).toBe("Işık Üniversitesi (İstanbul)");
    expect(institutionDisplayName("Hacettepe Üniversitesi")).toBe("Hacettepe Üniversitesi");
  });

  it("labels snapshots by source instead of by hash", () => {
    const label = snapshotLabel({ ...snapshot, origin: "api", counts: { ...snapshot.counts, programs: 1234 } } as RegistrySnapshot);
    expect(label).toBe("ÖSYM 2025 Table 4 (national, local import) · 1,234 programs · 2025");
  });

  it("warns when seats would exceed candidates, so quota scenarios would show little effect", async () => {
    const s = createApiSource();
    const [cat, caps, run] = await Promise.all([s.getCatalogue(SID), s.capabilities(), s.getRun("uplace_1")]);
    const codes = (c: ScenarioConfig) => validateScenario(c, cat, caps).map((f) => f.code);
    // Scaled to the cohort: about 17 seats (86% of 20 candidates, at least one per open program) for 20 candidates.
    expect(codes(run.config)).not.toContain("seats_exceed_candidates");
    // Unscaled reported quotas (200 seats) for 20 candidates: everyone would be placed.
    expect(codes({ ...run.config, scale_quotas_to_cohort: false })).toContain("seats_exceed_candidates");
    // The fixture form never sets the flag, so the check does not apply there.
    expect(codes({ ...run.config, scale_quotas_to_cohort: undefined })).not.toContain("seats_exceed_candidates");
  });
});
