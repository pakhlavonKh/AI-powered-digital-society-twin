import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import UniversityPage from "@/app/university/page";

const { v2Mock } = vi.hoisted(() => ({
  v2Mock: vi.fn(),
}));

vi.mock("@/lib/api/v2", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/v2")>("@/lib/api/v2");
  return {
    ...actual,
    v2: v2Mock,
  };
});

vi.mock("@/lib/population", () => ({
  usePopulation: () => ({
    population: { population_id: "pop_tuik_1", label: "TÜİK Sample 2025" },
  }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
}));

vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div data-testid="recharts-container">{children}</div>,
  BarChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Bar: () => <div />,
  LineChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Line: () => <div />,
  CartesianGrid: () => <div />,
  XAxis: () => <div />,
  YAxis: () => <div />,
  Tooltip: () => <div />,
}));

const BASE_CATALOG = {
  osym_verified: false,
  rule_fidelity: "hypothetical_simplified",
  disclaimer: "SIMPLIFIED HYPOTHETICAL RULES: test disclaimer.",
  score_types: ["SAY", "EA"],
  rank_thresholds: { engineering: 300000 },
  programs: [
    {
      program_id: "P_FND_CS_FEE",
      university_id: "UNI_FND_A",
      university_name: "Anatolia Foundation University",
      university_type: "foundation",
      province_code: "34",
      department_name: "Computer Engineering",
      degree_level: "bachelor",
      score_type: "SAY",
      baraj_group: "engineering",
      capacity: 40,
      tuition_annual: 320000,
      scholarship_pct: 0,
      university_rank: 45,
      prestige_score: 0.72,
      status: "active",
    },
    {
      program_id: "P_STATE_CS",
      university_id: "UNI_STATE_B",
      university_name: "Marmara Technical (State)",
      university_type: "state",
      province_code: "34",
      department_name: "Computer Engineering",
      degree_level: "bachelor",
      score_type: "SAY",
      baraj_group: "engineering",
      capacity: 60,
      tuition_annual: 0,
      scholarship_pct: 100,
      university_rank: 35,
      prestige_score: 0.80,
      status: "active",
    },
  ],
};

describe("UniversityPage Prompt-Driven Query Studio", () => {
  beforeEach(() => {
    v2Mock.mockReset();
  });

  it("compiles, edits assumptions, runs tuition +30% query, and renders executive answer + generic stats", async () => {
    const planPayload = {
      plan_hash: "planhash1234",
      query_spec: {
        original_prompt: "How many students would apply to this uni if tuition increased by 30%?",
        language: "en",
        intent: "application_demand",
        focus_university_id: "UNI_FND_A",
        focus_university_name: "Anatolia Foundation University",
        focus_program_ids: [],
        focus_department_names: [],
        snapshot_id: null,
        admission_year: 2025,
        levers: {
          target_university_ids: ["UNI_FND_A"],
          tuition_change_pct: 30,
          capacity_change_pct: 0,
          aid_budget_change_pct: 0,
        },
        comparison_variants: [],
        sweep_tuition_pcts: [],
        metrics_requested: ["listed_anywhere", "listed_top_k", "first_choice", "placed"],
        subgroup_dimensions_requested: ["income_band", "scholarship_tier"],
        simulation_mode: "placement",
        cohort_size: 200,
        seed: 42,
        assumptions: [
          { key: "tuition_change_pct", label: "Target tuition change", value: 30, source: "user", editable: true, unit: "%" },
          { key: "rivals_fixed", label: "Rival universities fixed", value: true, source: "default", editable: false },
        ],
        disclaimers: ["osym_verified=false", "coefficients_calibrated=false"],
        confidence: 0.88,
        unresolved_entities: [],
        out_of_scope_reasons: [],
      },
      preference_config: {
        enabled: true,
        elasticity_preset: "medium",
        beta_rank: 2.2,
        beta_cost_by_income: { low: 2.2, middle: 1.25, high: 0.55 },
        beta_home: 0.65,
        beta_fit: 0.85,
        outside_option_threshold: 1.2,
        top_k_definition: 3,
        coefficients_calibrated: false,
        calibration_note: "Synthetic uncalibrated",
      },
      elasticity_presets: {},
      catalog: {
        catalog_source: "standalone_demo_catalog",
        snapshot_id: null,
        admission_year: 2025,
        total_programs: 2,
        targeted_programs: 1,
        rivals_fixed: true,
        universities: [
          { university_id: "UNI_FND_A", university_name: "Anatolia Foundation University", university_type: "foundation" },
          { university_id: "UNI_STATE_B", university_name: "Marmara Technical (State)", university_type: "state" },
        ],
      },
      population_id: null,
      osym_verified: false,
      coefficients_calibrated: false,
      blockers: [],
      warnings: [],
      executable: true,
      disclaimers: [],
    };

    const runPayload = {
      run_id: "uquery_test_1",
      prompt: "How many students would apply to this uni if tuition increased by 30%?",
      intent: "application_demand",
      snapshot_id: null,
      focus_university_id: "UNI_FND_A",
      focus_university_name: "Anatolia Foundation University",
      osym_verified: false,
      coefficients_calibrated: false,
      result_sha256: "c".repeat(64),
      created_at: "2026-11-24T12:00:00Z",
      query_spec: {
        ...planPayload.query_spec,
        levers: { ...planPayload.query_spec.levers, tuition_change_pct: 40 },
      },
      summary: {
        title: "University Simulation: Anatolia Foundation University",
        headline: "Estimated applicants to Anatolia Foundation University (listed anywhere): 118 -> 79 (-39 / -33.1%) (about 68 to 94 across Low/Medium/High sensitivities, central 79).",
        direct_answer: "Defining 'apply' as listing Anatolia Foundation University anywhere in the preference list, applications move 118 -> 79.",
        key_findings: ["Low-income applications fell sharply while rivals stayed fixed."],
        summary_markdown: "# Report\nEstimated applicants: 118 -> 79",
        assumptions: planPayload.query_spec.assumptions,
        caveats: [
          "Uncalibrated behavioral elasticities (coefficients_calibrated=false).",
          "Rivals stay fixed: rival universities do not respond.",
        ],
        generated_by: "deterministic",
        detailed_statistics: [
          {
            id: "headline_kpis",
            title: "Key Simulation Outcomes",
            type: "tiles",
            data: {
              items: [
                { label: "Applicants (listed anywhere)", value: "79", sub: "Baseline 118 (-39)" },
                { label: "1st-choice applicants", value: "21", sub: "Baseline 34 (-13)" },
              ],
            },
          },
          {
            id: "applicants_by_income",
            title: "Applicants by Household Income Band (Baseline vs. Policy)",
            type: "bar_series",
            data: {
              value_label: "Applicants",
              series: [
                { key: "baseline_listed", label: "Baseline", slot: "series-1" },
                { key: "policy_listed", label: "Policy", slot: "series-2" },
              ],
              rows: [
                { category: "low", label: "Low", values: { baseline_listed: 36, policy_listed: 16 } },
                { category: "high", label: "High", values: { baseline_listed: 34, policy_listed: 31 } },
              ],
            },
          },
          {
            id: "applicant_migration",
            title: "Applicant Migration & Competitor Flow",
            type: "flow_summary",
            data: {
              stayed_at_target: 62,
              shifted_within_target: 8,
              shifted_to_rival_uni: 29,
              dropped_out_of_applying: 19,
              newly_attracted: 0,
              top_rival_destinations: [{ university_id: "UNI_STATE_B", university_name: "Marmara Technical (State)", count: 29 }],
            },
          },
        ],
      },
      detailed_statistics: [],
      result: {},
      manifest: { rivals_fixed: true, osym_verified: false, coefficients_calibrated: false },
    };
    runPayload.detailed_statistics = runPayload.summary.detailed_statistics as never[];

    v2Mock.mockImplementation(async (path: string) => {
      if (path === "/placement/programs") return BASE_CATALOG;
      if (path === "/university/query/plan") return planPayload;
      if (path === "/university/query/runs") return runPayload;
      if (path === "/university-registry/status") {
        return { available: false, db_path: "", schema_version: null, snapshots: [], note: "none" };
      }
      return { items: [], total: 0 };
    });

    render(<UniversityPage />);

    await waitFor(() => {
      expect(screen.getByRole("option", { name: /Anatolia Foundation University/i })).toBeInTheDocument();
    });

    await userEvent.selectOptions(screen.getByLabelText("Execution engine:"), "llm");
    expect(screen.queryByLabelText("University live model identifier")).not.toBeInTheDocument();
    const modelSelect = screen.getByLabelText("Model:");
    await userEvent.selectOptions(modelSelect, "__custom__");
    expect(screen.getByLabelText("University live model identifier")).toBeInTheDocument();
    await userEvent.selectOptions(modelSelect, "gemini/gemini-2.5-flash");
    expect(screen.queryByLabelText("University live model identifier")).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Execution engine:"), "crn");

    await userEvent.click(screen.getByRole("button", { name: /Compile Query Plan/i }));

    await waitFor(() => {
      expect(screen.getByText(/Compiled Plan: application_demand/i)).toBeInTheDocument();
    });

    // Edit tuition assumption from 30 to 40 before running
    const tuitionEdit = screen.getByLabelText(/Tuition change \(%\)/i);
    await userEvent.clear(tuitionEdit);
    await userEvent.type(tuitionEdit, "40");

    await userEvent.click(screen.getByRole("button", { name: /Run Counterfactual Simulation/i }));

    await waitFor(() => {
      expect(screen.getByText(/Question-Specific Executive Summary/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Defining 'apply' as listing Anatolia Foundation University/i)).toBeInTheDocument();
    expect(screen.getByText(/Applicants by Household Income Band/i)).toBeInTheDocument();
    const rivalItem = screen.getByText(/29 shifted applicants/i).closest("li");
    expect(rivalItem).toHaveTextContent("Marmara Technical (State): 29 shifted applicants");

    const runCall = v2Mock.mock.calls.find((c) => c[0] === "/university/query/runs" && c[1]?.method === "POST");
    expect(runCall).toBeTruthy();
    expect(runCall![1].body.query_spec.levers.tuition_change_pct).toBe(40);
  });

  it("renders comparison_set variants table for ranking higher/lower questions and handles unresolved blockers", async () => {
    const blockedPlan = {
      plan_hash: "blocked123",
      query_spec: {
        original_prompt: "What happens if Bilkent ranking changes?",
        language: "en",
        intent: "ranking_sensitivity",
        focus_university_id: null,
        focus_university_name: null,
        focus_program_ids: [],
        focus_department_names: [],
        snapshot_id: null,
        admission_year: 2025,
        levers: {},
        comparison_variants: [],
        sweep_tuition_pcts: [],
        metrics_requested: [],
        subgroup_dimensions_requested: [],
        simulation_mode: "placement",
        cohort_size: 200,
        seed: 42,
        assumptions: [],
        disclaimers: [],
        confidence: 0.4,
        unresolved_entities: [
          {
            mention: "Bilkent",
            entity_type: "university",
            reason: "University 'Bilkent' was not found in active catalog.",
            candidates: [{ university_id: "UNI_FND_A", university_name: "Anatolia Foundation University" }],
          },
        ],
        out_of_scope_reasons: [],
      },
      preference_config: {
        enabled: true,
        elasticity_preset: "medium",
        beta_rank: 2.2,
        beta_cost_by_income: { low: 2.2, middle: 1.25, high: 0.55 },
        beta_home: 0.65,
        beta_fit: 0.85,
        outside_option_threshold: 1.2,
        top_k_definition: 3,
        coefficients_calibrated: false,
        calibration_note: "",
      },
      elasticity_presets: {},
      catalog: {
        catalog_source: "standalone_demo_catalog",
        snapshot_id: null,
        admission_year: 2025,
        total_programs: 2,
        targeted_programs: 2,
        rivals_fixed: true,
        universities: [],
      },
      population_id: null,
      osym_verified: false,
      coefficients_calibrated: false,
      blockers: [{ code: "unresolved_university", message: "University 'Bilkent' was not found in active catalog." }],
      warnings: [],
      executable: false,
      disclaimers: [],
    };

    const rankingRun = {
      run_id: "uquery_rank_1",
      prompt: "How would applications and cutoffs change if this uni's ranking got higher or lower?",
      intent: "ranking_sensitivity",
      snapshot_id: null,
      focus_university_id: "UNI_FND_A",
      focus_university_name: "Anatolia Foundation University",
      osym_verified: false,
      coefficients_calibrated: false,
      result_sha256: "d".repeat(64),
      created_at: "2026-11-24T12:05:00Z",
      query_spec: {
        ...blockedPlan.query_spec,
        original_prompt: "How would applications and cutoffs change if this uni's ranking got higher or lower?",
        focus_university_id: "UNI_FND_A",
        focus_university_name: "Anatolia Foundation University",
        unresolved_entities: [],
      },
      summary: {
        title: "University Simulation: Anatolia Foundation University",
        headline: "Exogenous ranking sensitivity: Lower (-20%): 84 | Baseline (0%): 110 | Higher (+20%): 138.",
        direct_answer: "Higher ranking increases listed applications and cutoffs; lower ranking decreases them.",
        key_findings: [],
        summary_markdown: "# Ranking sensitivity",
        assumptions: [],
        caveats: ["Uncalibrated elasticities.", "Rivals stay fixed."],
        generated_by: "deterministic",
        detailed_statistics: [
          {
            id: "variant_comparison",
            title: "Scenario Variant Comparison",
            type: "comparison_set",
            data: {
              variants: [
                { variant_id: "lower", label: "Lower Ranking (-20%)", is_baseline: false, listed_anywhere: 84, listed_anywhere_delta: -26, listed_top_k: 45, first_choice: 15, placed: 28, filled: 28, capacity: 40, mean_cutoff_score: 365.4, target_net_revenue: 8960000 },
                { variant_id: "baseline", label: "Baseline (0%)", is_baseline: true, listed_anywhere: 110, listed_anywhere_delta: 0, listed_top_k: 61, first_choice: 24, placed: 35, filled: 35, capacity: 40, mean_cutoff_score: 382.1, target_net_revenue: 11200000 },
                { variant_id: "higher", label: "Higher Ranking (+20%)", is_baseline: false, listed_anywhere: 138, listed_anywhere_delta: 28, listed_top_k: 82, first_choice: 34, placed: 40, filled: 40, capacity: 40, mean_cutoff_score: 401.8, target_net_revenue: 12800000 },
              ],
            },
          },
        ],
      },
      detailed_statistics: [],
      result: {},
      manifest: {},
    };
    rankingRun.detailed_statistics = rankingRun.summary.detailed_statistics as never[];

    v2Mock.mockImplementation(async (path: string) => {
      if (path === "/placement/programs") return BASE_CATALOG;
      if (path === "/university/query/plan") return blockedPlan;
      if (path === "/university/query/runs/uquery_rank_1") return rankingRun;
      if (path === "/university/query/runs") {
        return {
          items: [
            {
              run_id: "uquery_rank_1",
              prompt: rankingRun.prompt,
              intent: "ranking_sensitivity",
              snapshot_id: null,
              focus_university_id: "UNI_FND_A",
              focus_university_name: "Anatolia Foundation University",
              osym_verified: false,
              coefficients_calibrated: false,
              headline: rankingRun.summary.headline,
              direct_answer: rankingRun.summary.direct_answer,
              created_at: "2026-11-24T12:05:00Z",
            },
          ],
          total: 1,
        };
      }
      return { items: [], total: 0 };
    });

    render(<UniversityPage />);

    await waitFor(() => {
      expect(screen.getByText(/Recent University Question Runs/i)).toBeInTheDocument();
    });

    // Compile a query that returns an unresolved entity blocker
    await userEvent.click(screen.getByRole("button", { name: /Compile Query Plan/i }));
    await waitFor(() => {
      expect(screen.getByText(/Blocked — clarification needed before running/i)).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /Run Counterfactual Simulation/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Use Anatolia Foundation University/i })).toBeInTheDocument();

    // Load saved ranking comparison run from history
    await userEvent.click(screen.getByRole("button", { name: /Inspect/i }));
    await waitFor(() => {
      expect(screen.getByText(/Scenario Variant Comparison/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Lower Ranking \(-20%\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Higher Ranking \(\+20%\)/i)).toBeInTheDocument();
    expect(screen.getByText("401.80")).toBeInTheDocument();
  });

  it("loads SQLite snapshot universities and admission years when a snapshot is chosen", async () => {
    v2Mock.mockImplementation(async (path: string) => {
      if (path === "/placement/programs") return BASE_CATALOG;
      if (path === "/university-registry/status") {
        return {
          available: true,
          db_path: "university.sqlite3",
          schema_version: 4,
          snapshots: [
            {
              snapshot_id: "snap_2025",
              source_filename: "yok_atlas_2025.xlsx",
              imported_at: "2026-11-24T10:00:00Z",
              verification_status: "imported_unverified",
              counts: { universities: 2, programs: 10, open_quality_issues: 0 },
              admission_years: [2024, 2025],
            },
          ],
          note: "ok",
        };
      }
      if (path === "/university-registry/snapshots/snap_2025/universities") {
        return {
          snapshot_id: "snap_2025",
          items: [
            {
              university_id: "UNI_SQL_1",
              university_key: "ankara_uni",
              university_name: "Ankara State SQLite Uni",
              university_type: "state",
              program_count: 5,
            },
          ],
        };
      }
      return { items: [], total: 0 };
    });

    render(<UniversityPage />);

    // Auto-selects the newest imported SQLite snapshot as soon as registry status loads
    await waitFor(() => {
      expect(screen.getByRole("option", { name: /Ankara State SQLite Uni/i })).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/University catalog/i)).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /SQLite: yok_atlas_2025\.xlsx/i })).toBeInTheDocument();
    await userEvent.click(screen.getByText(/Advanced query options/i));
    expect(screen.getByLabelText(/University catalog/i)).toHaveValue("snap_2025");
    expect(screen.getByLabelText(/Admission year/i)).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "2025" })).toBeInTheDocument();
  });

  it("auto-defaults cohort size to 2500 on large SQLite snapshots and restores 200 for Demo", async () => {
    v2Mock.mockImplementation(async (path: string) => {
      if (path === "/placement/programs") return BASE_CATALOG;
      if (path === "/university-registry/status") {
        return {
          available: true,
          db_path: "university.sqlite3",
          schema_version: 1,
          snapshots: [
            {
              snapshot_id: "snap_ankara_2026",
              source_filename: "ankara_validated_2026_osym.csv",
              imported_at: "2026-11-24T18:00:00Z",
              verification_status: "verified",
              counts: { universities: 22, programs: 1814, open_quality_issues: 0 },
              admission_years: [2026],
            },
          ],
          note: "ok",
        };
      }
      if (path === "/university-registry/snapshots/snap_ankara_2026/universities") {
        return {
          snapshot_id: "snap_ankara_2026",
          items: [
            {
              university_id: "UNI_BASKENT",
              university_key: "baskent",
              university_name: "Başkent Üniversitesi",
              university_type: "Vakıf",
              program_count: 90,
            },
          ],
        };
      }
      return { items: [], total: 0 };
    });

    render(<UniversityPage />);

    await waitFor(() => {
      expect(screen.getByRole("option", { name: /Başkent Üniversitesi/i })).toBeInTheDocument();
    });
    await userEvent.click(screen.getByText(/Advanced query options/i));
    expect(screen.getByLabelText(/Query cohort size/i)).toHaveValue(2500);

    await userEvent.selectOptions(screen.getByLabelText(/University catalog/i), "");
    expect(screen.getByLabelText(/Query cohort size/i)).toHaveValue(200);
  });

  it("syncs the Target University dropdown when Compile Query Plan resolves another university", async () => {
    v2Mock.mockImplementation(async (path: string) => {
      if (path === "/placement/programs") return BASE_CATALOG;
      if (path === "/university-registry/status") {
        return { available: false, db_path: "none", schema_version: null, snapshots: [], note: "none" };
      }
      if (path === "/university/query/plan") {
        return {
          plan_hash: "plan_sync_1",
          query_spec: {
            original_prompt: "How many apply to Marmara Technical if quotas rise 10%?",
            language: "en",
            intent: "quota_capacity",
            focus_university_id: "UNI_STATE_B",
            focus_university_name: "Marmara Technical (State)",
            focus_program_ids: [],
            focus_department_names: [],
            snapshot_id: null,
            admission_year: 2025,
            levers: { target_university_ids: ["UNI_STATE_B"], capacity_change_pct: 10 },
            comparison_variants: [],
            sweep_tuition_pcts: [],
            metrics_requested: ["listed_anywhere"],
            subgroup_dimensions_requested: ["income_band"],
            simulation_mode: "placement",
            cohort_size: 200,
            seed: 42,
            assumptions: [],
            disclaimers: [],
            confidence: 0.9,
            unresolved_entities: [],
            out_of_scope_reasons: [],
          },
          preference_config: {
            enabled: true,
            elasticity_preset: "medium",
            beta_rank: 1.0,
            beta_cost_by_income: { low: 1.45, middle: 0.72, high: 0.42 },
            beta_home: 0.5,
            beta_fit: 0.7,
            outside_option_threshold: 0.72,
            top_k_definition: 3,
            coefficients_calibrated: false,
            calibration_note: "Synthetic",
          },
          elasticity_presets: ["low", "medium", "high"],
          catalog: {
            catalog_source: "standalone_demo_catalog",
            snapshot_id: null,
            admission_year: 2025,
            total_programs: 2,
            targeted_programs: 1,
            rivals_fixed: true,
            universities: [],
          },
          population_id: null,
          osym_verified: false,
          coefficients_calibrated: false,
          blockers: [],
          warnings: [],
          executable: true,
          disclaimers: [],
        };
      }
      return { items: [], total: 0 };
    });

    render(<UniversityPage />);
    await waitFor(() => {
      expect(screen.getByLabelText(/Target university/i)).toHaveValue("UNI_FND_A");
    });

    await userEvent.clear(screen.getByLabelText("Policy question"));
    await userEvent.type(screen.getByLabelText("Policy question"), "How many apply to Marmara Technical if quotas rise 10%?");
    await userEvent.click(screen.getByRole("button", { name: "Compile Query Plan" }));

    await waitFor(() => {
      expect(screen.getByLabelText(/Target university/i)).toHaveValue("UNI_STATE_B");
    });
  });

  it("supports switching to Live LLM mode, sending llm options, and rendering agent_panel results", async () => {
    const llmPlanPayload = {
      plan_hash: "plan_llm_1",
      query_spec: {
        original_prompt: "How many students would apply to this uni if tuition increased by 30%?",
        language: "en",
        intent: "application_demand",
        focus_university_id: "UNI_FND_A",
        focus_university_name: "Anatolia Foundation University",
        focus_program_ids: [],
        focus_department_names: [],
        snapshot_id: null,
        admission_year: 2025,
        levers: { target_university_ids: ["UNI_FND_A"], tuition_change_pct: 30 },
        comparison_variants: [],
        sweep_tuition_pcts: [],
        metrics_requested: ["listed_anywhere"],
        subgroup_dimensions_requested: ["income_band"],
        simulation_mode: "placement",
        cohort_size: 200,
        seed: 42,
        assumptions: [],
        disclaimers: [],
        confidence: 0.9,
        unresolved_entities: [],
        out_of_scope_reasons: [],
      },
      preference_config: {
        enabled: true,
        elasticity_preset: "medium",
        beta_rank: 1.0,
        beta_cost_by_income: { low: 1.45, middle: 0.72, high: 0.42 },
        beta_home: 0.5,
        beta_fit: 0.7,
        outside_option_threshold: 0.72,
        top_k_definition: 3,
        coefficients_calibrated: false,
        calibration_note: "Synthetic",
      },
      elasticity_presets: ["low", "medium", "high"],
      execution_mode: "llm",
      model: "openai/gpt-4o-mini",
      llm_sample_size: 10,
      compiler_source: "llm",
      catalog: {
        catalog_source: "standalone_demo_catalog",
        snapshot_id: null,
        admission_year: 2025,
        total_programs: 2,
        targeted_programs: 1,
        rivals_fixed: true,
        universities: [],
      },
      population_id: null,
      osym_verified: false,
      coefficients_calibrated: false,
      blockers: [],
      warnings: [],
      executable: true,
      disclaimers: [],
    };

    const llmRunPayload = {
      run_id: "uquery_llm_1",
      prompt: llmPlanPayload.query_spec.original_prompt,
      intent: "application_demand",
      snapshot_id: null,
      focus_university_id: "UNI_FND_A",
      focus_university_name: "Anatolia Foundation University",
      osym_verified: false,
      coefficients_calibrated: false,
      result_sha256: "deadbeef_llm",
      created_at: "2026-04-12T00:00:00Z",
      query_spec: llmPlanPayload.query_spec,
      summary: {
        title: "University Simulation: Anatolia Foundation University",
        headline: "Live LLM panel and CRN simulation completed",
        direct_answer: "30% tuition hike reduces target support.",
        key_findings: ["AI panel evaluated 10 sampled applicants."],
        summary_markdown: "# LLM Summary",
        assumptions: [],
        caveats: [],
        generated_by: "llm_grounded",
        detailed_statistics: [
          {
            id: "llm_applicant_panel",
            title: "AI Applicant Panel Decisions & Rationales",
            type: "agent_panel",
            data: {
              mode: "placement",
              provider: "openai",
              model: "openai/gpt-4o-mini",
              sample_size: 10,
              completed_agents: 10,
              failed_agents: 0,
              allowed_actions: ["list_target_as_option", "prefer_rival_university"],
              baseline_counts: { list_target_as_option: 8, prefer_rival_university: 2 },
              policy_counts: { list_target_as_option: 3, prefer_rival_university: 7 },
              target_support_baseline: 8,
              target_support_policy: 3,
              target_support_delta: -5,
              switched_away_count: 5,
              newly_attracted_count: 0,
              usage: { input_tokens: 1200, output_tokens: 450, total_tokens: 1650, elapsed_seconds: 1.4 },
              agents: [
                {
                  candidate_id: "cand_001",
                  province_code: "06",
                  income_band: "low",
                  primary_score_type: "SAY",
                  primary_score: 410.5,
                  baseline_action: "list_target_as_option",
                  policy_action: "prefer_rival_university",
                  chosen_program: "Computer Engineering",
                  rationale: "30% higher tuition exceeds my family budget.",
                  error: null,
                },
              ],
            },
            unit: "agents",
            caveat: "Exploratory synthetic panel rationales.",
          },
        ],
      },
      detailed_statistics: [] as never[],
      result: {},
      manifest: {
        execution_mode: "llm",
        model: "openai/gpt-4o-mini",
        llm_sample_size: 10,
        rivals_fixed: true,
        osym_verified: false,
        coefficients_calibrated: false,
      },
    };
    llmRunPayload.detailed_statistics = llmRunPayload.summary.detailed_statistics as never[];

    v2Mock.mockImplementation(async (path: string) => {
      if (path === "/capabilities") {
        return {
          backends: {
            stub: { available: true, reasons: [] },
            matraix_fake: { available: true, reasons: [] },
            matraix_live: { available: true, reasons: [] },
            local_qlora: {
              available: true,
              reasons: [],
              adapters: ["university-choice-v1"],
            },
          },
          university_llm: { available: true, reasons: [] },
          provider_key_present: { openai: true, anthropic: false, gemini: false },
        };
      }
      if (path === "/placement/programs") return BASE_CATALOG;
      if (path === "/university/query/plan") return llmPlanPayload;
      if (path === "/university/query/runs") return llmRunPayload;
      if (path === "/university-registry/status") {
        return { available: false, db_path: "", schema_version: null, snapshots: [], note: "none" };
      }
      return { items: [], total: 0 };
    });

    render(<UniversityPage />);
    await waitFor(() => {
      expect(screen.getByRole("option", { name: /Live LLM \+ AI Applicant Panel/i })).not.toBeDisabled();
    });

    await userEvent.selectOptions(screen.getByLabelText(/Execution engine:/i), "llm");
    await waitFor(() => {
      expect(screen.getByLabelText(/AI sample:/i)).toBeInTheDocument();
    });
    await userEvent.selectOptions(screen.getByLabelText(/AI sample:/i), "10");

    await userEvent.click(screen.getByRole("button", { name: /Compile Query Plan/i }));
    await waitFor(() => {
      expect(screen.getByText(/Engine: Live LLM \(openai\/gpt-4o-mini\)/i)).toBeInTheDocument();
    });

    await userEvent.click(screen.getByRole("button", { name: /Run Counterfactual Simulation/i }));
    await waitFor(() => {
      expect(screen.getByText(/AI Applicant Panel Decisions & Rationales/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/30% higher tuition exceeds my family budget\./i)).toBeInTheDocument();

    const planCall = v2Mock.mock.calls.find((c) => c[0] === "/university/query/plan" && c[1]?.method === "POST");
    expect(planCall![1].body.execution_mode).toBe("llm");
    expect(planCall![1].body.model).toBe("openai/gpt-4o-mini");
    expect(planCall![1].body.llm_sample_size).toBe(10);

    const runCall = v2Mock.mock.calls.find((c) => c[0] === "/university/query/runs" && c[1]?.method === "POST");
    expect(runCall![1].body.execution_mode).toBe("llm");
    expect(runCall![1].body.model).toBe("openai/gpt-4o-mini");
    expect(runCall![1].body.llm_sample_size).toBe(10);

    await userEvent.selectOptions(screen.getByLabelText(/Execution engine:/i), "local_qlora");
    await waitFor(() => {
      expect(screen.getByLabelText(/Trained adapter/i)).toHaveValue("university-choice-v1");
    });
    await userEvent.click(screen.getByRole("button", { name: /Compile Query Plan/i }));
    await userEvent.click(screen.getByRole("button", { name: /Run Counterfactual Simulation/i }));

    await waitFor(() => {
      const planCalls = v2Mock.mock.calls.filter((call) => call[0] === "/university/query/plan" && call[1]?.method === "POST");
      const runCalls = v2Mock.mock.calls.filter((call) => call[0] === "/university/query/runs" && call[1]?.method === "POST");
      expect(planCalls[1]?.[1]?.body.execution_mode).toBe("local_qlora");
      expect(planCalls[1]?.[1]?.body.model).toBe("qlora/university-choice-v1");
      expect(runCalls[1]?.[1]?.body.execution_mode).toBe("local_qlora");
      expect(runCalls[1]?.[1]?.body.model).toBe("qlora/university-choice-v1");
    });
  });
});
