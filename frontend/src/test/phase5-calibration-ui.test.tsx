import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const v2Mock = vi.fn();

vi.mock("@/lib/api/v2", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/v2")>("@/lib/api/v2");
  return { ...actual, v2: v2Mock };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
  usePathname: () => "/validation",
  useParams: () => ({ id: "run-rw-1" }),
}));

vi.mock("@/lib/population", () => ({
  usePopulation: () => ({
    items: [],
    populationId: "pop-tr-2025",
    population: { population_id: "pop-tr-2025", label: "Türkiye 2025 (10k)" },
    missingId: null,
    usingDefault: false,
    loading: false,
    error: null,
    select: vi.fn(),
    reload: vi.fn(),
  }),
  useLinkPop: () => null,
  withPop: (p: string) => p,
}));

vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  BarChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Bar: () => <div />,
  LineChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Line: () => <div />,
  CartesianGrid: () => <div />,
  XAxis: () => <div />,
  YAxis: () => <div />,
  Tooltip: () => <div />,
  ReferenceLine: () => <div />,
}));

const { default: ValidationPage } = await import("@/app/validation/page");
const { default: RunPage } = await import("@/app/results/[id]/page");
const { default: UniversityPage } = await import("@/app/university/page");
const { ShareBars } = await import("@/components/national/charts");

describe("Phase 5 Calibration, Uncertainty & Gates Frontend UI", () => {
  beforeEach(() => {
    v2Mock.mockReset();
  });

  it("renders ValidationPage tabs for Held-Out Validation, Demographic CQR Backtest, and Behavioral Gates", async () => {
    v2Mock.mockImplementation(async (path: string, opts?: { method?: string; body?: Record<string, unknown> }) => {
      if (path === "/controls") {
        return { status: "built", package_dir_present: true, builder_version: "controls-builder-2.0" };
      }
      if (path === "/capabilities") {
        return { vocabularies: {}, evidence_levels: {}, persona_fields: { all: [], default_visible: [] }, groupable: [] };
      }
      if (path === "/populations/pop-tr-2025/validation") {
        return {
          method_version: "k3-v1",
          population_id: "pop-tr-2025",
          statement: "Source fit check.",
          tolerances: { weighted_tvd: 0.00001 },
          tolerance_justification: { weighted_tvd: "exact raking" },
          national: { scope: "national", province_count: 81, province_reference_count: 81, tables: [] },
          provinces: [],
          constraints: [],
          constraint_violations: 0,
          weights: { sum: 86092168, mean: 8609, min: 100, max: 50000, cv: 0.42, kish_design_effect: 1.18, definition: "weight" },
          not_validated: [],
        };
      }
      if (path === "/populations/pop-tr-2025/heldout-validation") {
        return {
          population_id: "pop-tr-2025",
          base_reference_year: 2025,
          evaluation_year: 2025,
          evaluation_mode: "uncalibrated_margins_heldout",
          heldout_table_count: 1,
          summary: { mean_tvd_weighted: 0.0124, mean_jsd_weighted: 0.00045, mean_srmse_weighted: 0.031 },
          national_tables: [
            {
              table_id: "education_sex",
              attribute: "education_level",
              provinces: ["06", "34"],
              summary: { tvd_weighted: 0.0124, tvd_records: 0.02, jsd_weighted: 0.00045, srmse_weighted: 0.031, max_abs_pp_error_weighted: 1.2, max_abs_pp_error_records: 1.8, max_relative_error: 0.05, max_abs_record_z: 1.1, record_z_threshold: 3.0 },
            },
          ],
          provinces: [],
        };
      }
      if (path === "/forecasting/demographics/backtest" && opts?.method === "POST") {
        return {
          temporal_protocol: { train_target_years: [2020, 2021, 2022, 2023], train_end_year: 2023, calibration_year: 2024, test_year: 2025, test_as_of_year: 2024, future_leakage_prevented: true },
          cqr_calibrator: {},
          test_metrics: {
            n_provinces: 81, picp: 0.9259, nominal_coverage: 0.90, coverage_gap: 0.0259, mpiw_persons: 38200, mpiw_relative_pct: 3.12,
            mae_persons: 7400, mape_pct: 0.679, tuik_official_mape_pct: 1.052, mean_pinball_loss: 0.0021,
            pinball_losses: { q_low: 0.0018, q_med: 0.0026, q_high: 0.0019 }, growth_rate_coverage: {}, mean_age_sex_tvd: 0.0118, mean_age_sex_jsd: 0.0003,
          },
          province_forecasts: [
            { province_code: "06", base_total: 5864049, actual_total: 5910320, predicted_total: 5905000, ci_lower: 5850000, ci_upper: 5960000, covered: true, mape_pct: 0.09, tuik_official_projection: 5920000, tuik_official_mape_pct: 0.16 },
          ],
        };
      }
      if (path === "/validation/behavioral-gates" && opts?.method === "POST") {
        return {
          schema_version: "phase4_behavioral_gates.v1",
          overall_passed: true,
          release_decision: "APPROVED",
          passed_gates: 6,
          failed_gates: 0,
          not_applicable_gates: 0,
          gates: [
            { gate_id: "attribute_adherence", title: "Attribute Adherence", status: "PASS", passed: true, metrics: { law4736_adherence_rate: 1.0 }, thresholds: {}, reasons: [] },
          ],
          summary_notes: ["All applicable Phase 4 behavioral, bias-ablation, and calibration gates passed."],
        };
      }
      if (path.startsWith("/validation/project-scorecard")) {
        return {
          schema_version: "project-scorecard-v1",
          generated_at: "2026-12-03T19:00:00Z",
          overall_confidence_tier: "PARTIAL_CALIBRATED",
          structural_integrity_score: 0.96,
          empirical_external_validation_score: 0.35,
          overall_readiness_score: 0.655,
          behavioral_ground_truth_status: "UNAVAILABLE",
          honest_disclosure: "Human survey validation remains UNAVAILABLE.",
          pillars: {
            data_grounding: { title: "Official TÜİK & ÖSYM Data Grounding", status: "STRONG", score: 1.0, metrics: {}, gaps: [] },
            survey_behavioral: { title: "Human Survey & Behavioral Ground Truth", status: "UNAVAILABLE_EMPIRICAL_GROUND_TRUTH", score: 0.25, metrics: {}, gaps: ["No human wave benchmark"] },
          },
          blocking_criteria_for_empirical_tier: ["Ingest human survey ground truth"],
        };
      }
      if (path === "/validation/preregister" && opts?.method === "POST") {
        return {
          record_id: "prereg_abc123",
          created_at: "2026-12-03T19:00:00Z",
          domain: "demographics",
          as_of_year: 2025,
          target_year: 2026,
          model_id: "cohort_component_conformal_v1",
          model_version: "1.0",
          hypothesis: "Ex-ante",
          code_commit: null,
          metrics: [{ metric_name: "national_total_population", entity_id: "national", point: 86500000, lower: 86100000, upper: 86900000, alpha: 0.1 }],
          commitment_sha256: "f".repeat(64),
          integrity_verified: true,
          status: "registered",
          scored_at: null,
          scoring: null,
        };
      }
      if (path === "/validation/preregister") {
        return { items: [], total: 0, registered_count: 0, scored_count: 0, integrity_verified_all: true };
      }
      return {};
    });

    render(<ValidationPage />);
    await waitFor(() => expect(screen.getByText(/Constraint violations/i)).toBeInTheDocument());

    await userEvent.click(screen.getByRole("tab", { name: /Held-Out Validation/i }));
    await waitFor(() => expect(screen.getAllByText("0.0124").length).toBeGreaterThanOrEqual(1));
    expect(screen.getByText("education_sex")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: /2024 → 2025 Demographic Backtest/i }));
    await userEvent.selectOptions(screen.getByLabelText(/Quantile regressor backend/i), "lightgbm");
    await userEvent.click(screen.getByRole("button", { name: /Run 2024 → 2025 Demographic Backtest/i }));
    await waitFor(() => expect(screen.getByText("92.6%")).toBeInTheDocument());
    expect(screen.getByText(/0\.679%/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: /Behavioral & Calibration Gates/i }));
    await userEvent.click(screen.getByRole("button", { name: /Evaluate All 6 Validation Gates/i }));
    await waitFor(() => expect(screen.getAllByText("APPROVED").length).toBeGreaterThanOrEqual(1));

    await userEvent.click(screen.getByRole("tab", { name: /Project Scorecard & Pre-Registration/i }));
    await waitFor(() => expect(screen.getAllByText("PARTIAL_CALIBRATED").length).toBeGreaterThanOrEqual(1));
    await userEvent.click(screen.getByRole("button", { name: /Register SHA-256 Forecast/i }));
    await waitFor(() => expect(screen.getByText("prereg_abc123")).toBeInTheDocument());
  });

  it("renders Rao-Wu CIs in ShareBars and 3-Engine Consistency Comparison + Gate Check in RunPage", async () => {
    render(
      <ShareBars
        options={[{ option_id: "keep", responses: 40, weighted_share: 0.65, unweighted_share: 0.6, ci95: [0.5, 0.78], rao_wu_ci95: [0.48, 0.81] }]}
        labels={{ keep: "Keep transit" }}
        caption="Shares"
      />,
    );
    expect(screen.getByText(/RW95 48%–81%/)).toBeInTheDocument();

    v2Mock.mockImplementation(async (path: string, opts?: { method?: string }) => {
      if (path === "/capabilities") return { vocabularies: {}, evidence_levels: {}, persona_fields: { all: [], default_visible: [] }, groupable: [] };
      if (path === "/runs/run-rw-1") {
        return {
          run: { run_id: "run-rw-1", experiment_id: "exp-1", plan_hash: "a".repeat(64), kind: "execute", replay_of: null, state: "completed", created_at: "2026-12-03", started_at: null, finished_at: null, error_code: null, error_message: null, backend: "native_async", backend_label: "Native Async Router", personas: 20, valid_responses: 20, final_responses: 20, calls_attempted: 20, provider_calls: 0, usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, latency_ms_mean: 5 }, status_counts: { ok: 20 } },
          title: "Fare Shock",
          definition: {
            title: "Fare Shock",
            scenario: { title: "Fare", description: "Desc", parameters: [], hypothetical: true },
            task: { instruction: "Choice?", response_type: "single_choice", options: [{ id: "maintain_usage", label: "Maintain" }, { id: "reduce_optional_trips", label: "Reduce" }], allow_other_text: false, ask_rationale: true, adult_only: true },
            environment: { province_code: "06", context_indicators: [] },
            cohort: { cohort_id: "c1", sample_size: 20, sampling_method: "weighted", seed: 7 },
            model: { backend: "native_async", transport: "fake", model: null, temperature: 0 },
            execution: { repetitions: 1, max_attempts: 1, max_calls: 20 },
          },
          cohort: null,
          plan: { plan_hash: "a".repeat(64), active_personas: 20, eligible_records: 20, eligible_weighted_population: 500000, calls: { planned: 20, maximum_with_retries: 20, cap: 20, provider_calls_expected: 0 }, cost: { estimate_usd: 0, basis: "free", cap_usd: null }, warnings: [], population_id: "pop-tr-2025", sample_id: "s1", visible_fields_policy: [], persona_template_version: "1", prompt_template_version: "1" },
          manifest: {},
          is_stub: false,
          is_placeholder: false,
          label: "synthetic",
        };
      }
      if (path === "/runs/run-rw-1/aggregate") {
        return {
          overall: {
            responses: 20, personas: 20, effective_n: 18.5, confidence_flag: "OK",
            options: [{ option_id: "maintain_usage", responses: 12, weighted_share: 0.6, unweighted_share: 0.6, ci95: [0.38, 0.78], rao_wu_ci95: [0.35, 0.80] }],
          },
          status_counts: { ok: 20 },
          valid_responses: 20,
          final_responses: 20,
          inference_note: "Weighted.",
          weighting: "Weights sum to pop.",
          options: [{ id: "maintain_usage", label: "Maintain" }],
          is_stub: false,
          is_placeholder: false,
          three_engine_comparison: {
            n_respondents: 20,
            primary_engine: "native_async",
            distributions: {
              native_async: { maintain_usage: 0.6, reduce_optional_trips: 0.4 },
              rule_based: { maintain_usage: 0.55, reduce_optional_trips: 0.45 },
              logit_baseline: { maintain_usage: 0.58, reduce_optional_trips: 0.42 },
            },
            pairwise: { native_async_vs_rule: { tvd: 0.05, jsd: 0.0025, agreement_rate: 0.85 } },
            divergence_alert: false,
            jsd_alert_threshold: 0.2,
            note: "Aligned.",
          },
          by: {},
        };
      }
      if (path === "/validation/behavioral-gates" && opts?.method === "POST") {
        return { schema_version: "phase4_behavioral_gates.v1", overall_passed: true, release_decision: "APPROVED", passed_gates: 1, failed_gates: 0, not_applicable_gates: 5, gates: [], summary_notes: ["Baseline gate passed."] };
      }
      return { items: [], total: 0, summary_markdown: "# OK", headline: "Headline", key_findings: [] };
    });

    render(<RunPage />);
    await waitFor(() => expect(screen.getByText(/3-Engine Consistency Comparison/i)).toBeInTheDocument());
    expect(screen.queryByText("Cost")).not.toBeInTheDocument();
    expect(screen.getByText("Aligned within JSD threshold")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Check Baseline Gate/i }));
    await waitFor(() => expect(screen.getByText(/Baseline Gate Decision: APPROVED/)).toBeInTheDocument());
  });

  it("wires University Tab 3 Ex-Ante Calibration & 2024->2025 Backtest + as_of_year Query controls", async () => {
    v2Mock.mockImplementation(async (path: string, opts?: { method?: string }) => {
      if (path === "/placement/programs") {
        return { osym_verified: false, rule_fidelity: "hypothetical", disclaimer: "Demo.", score_types: ["SAY"], rank_thresholds: {}, programs: [] };
      }
      if (path === "/university-registry/status") {
        return { available: true, db_path: "univ.sqlite3", schema_version: "1", snapshots: [{ snapshot_id: "snap-ank", source_filename: "ankara.csv", imported_at: "2026-01-01", counts: { universities: 20, programs: 120 } }], note: "" };
      }
      if (path === "/university-registry/snapshots/snap-ank/universities") return { snapshot_id: "snap-ank", items: [] };
      if (path === "/university/calibrate" && opts?.method === "POST") {
        return {
          snapshot_id: "snap-ank",
          calibrated_config: { enabled: true, elasticity_preset: "medium", beta_rank: 2.5, beta_cost_by_income: { low: 2.0 }, beta_home: 0.7, beta_fit: 0.9, outside_option_threshold: 1.1, top_k_definition: 3, coefficients_calibrated: true, calibration_note: "SMM" },
          parameter_estimates: { beta_rank: 2.5, beta_home: 0.7 },
          parameter_se: { beta_rank: 0.12, beta_home: 0.08 },
          smm_diagnostics: { snapshot_id: "snap-ank", train_years: [2019, 2023], initial_loss: 0.4, final_loss: 0.35, loss_reduction_pct: 12.5, n_evaluations: 18, train_year_summaries: [] },
        };
      }
      if (path === "/university/backtest" && opts?.method === "POST") {
        return {
          snapshot_id: "snap-ank",
          temporal_protocol: { train_years: [2019, 2023], fill_conformal_calibration_year: 2024, rank_conformal_calibration_year: 2024, test_year: 2025, test_as_of_year: 2024, strict_temporal: true, future_leakage_prevented: true },
          preference_model: { enabled: true, elasticity_preset: "medium", beta_rank: 2.5, beta_cost_by_income: {}, beta_home: 0.7, beta_fit: 0.9, outside_option_threshold: 1.1, top_k_definition: 3, coefficients_calibrated: true, calibration_note: "SMM" },
          smm_calibration: null,
          parameter_se: null,
          test_metrics: {
            matched_programs: 45, ranked_programs: 42,
            fill_rate: { mae: 0.04, rmse: 0.06, pearson_r: 0.89, conformal: { n_eval: 45, nominal_coverage: 0.9, picp: 0.911, mpiw: 0.12, coverage_gap: 0.011 } },
            cutoff_rank: { log10_mae: 0.18, log10_rmse: 0.24, spearman_r: 0.93, conformal: { n_eval: 42, nominal_coverage: 0.9, picp: 0.905, mpiw: 0.55, coverage_gap: 0.005 } },
          },
          program_forecasts: [{ program_id: "P1", score_type: "SAY", effective_capacity: 50, predicted_fill_rate: 0.98, actual_fill_rate: 1.0, fill_rate_interval: { lower: 0.9, upper: 1.0, covered: true }, predicted_national_rank: 12000, actual_success_rank: 13500, rank_interval: { lower_rank: 8000, upper_rank: 18000, covered: true } }],
        };
      }
      if (path === "/university/retention/backtest" && opts?.method === "POST") {
        return {
          snapshot_id: "snap-ank",
          coefficients_calibrated: true,
          empirical_panel_grounded: false,
          calibration_basis: "synthetic_reference_benchmark",
          disclosure: "SYNTHETIC REFERENCE RETENTION BACKTEST",
          split_sizes: { train_cohorts: 3, calib_cohorts: 5, test_cohorts: 4, calib_observations: 15, test_observations: 12, semester_count: 3, cohort_size: 60 },
          calibrated_weights: {},
          calibration_summary: {
            parameter_estimates: {},
            parameter_se: {},
            parameter_uncertainty_ci: {},
            smm_diagnostics: { optimizer: "Powell", initial_loss: 0.009, final_loss: 0.002, loss_reduction_pct: 77.8, n_evaluations: 40, train_cohorts: 3, semester_count: 3 },
          },
          conformal: {
            retention_rate: { metric: "retention_rate", calibrator: { method: "split_conformal", alpha: 0.1, nominal_coverage: 0.9, q_hat: 0.03, n_calib: 15 }, diagnostics: { n_eval: 12, nominal_coverage: 0.9, picp: 0.917, mpiw: 0.06, coverage_gap: 0.017 }, mae: 0.015, rmse: 0.02 },
            dropout_rate: { metric: "dropout_rate", calibrator: { method: "split_conformal", alpha: 0.1, nominal_coverage: 0.9, q_hat: 0.02, n_calib: 15 }, diagnostics: { n_eval: 12, nominal_coverage: 0.9, picp: 0.917, mpiw: 0.04, coverage_gap: 0.017 }, mae: 0.01, rmse: 0.015 },
            stop_out_rate: { metric: "stop_out_rate", calibrator: { method: "split_conformal", alpha: 0.1, nominal_coverage: 0.9, q_hat: 0.02, n_calib: 15 }, diagnostics: { n_eval: 12, nominal_coverage: 0.9, picp: 0.917, mpiw: 0.04, coverage_gap: 0.017 }, mae: 0.01, rmse: 0.014 },
            mean_gpa: { metric: "mean_gpa", calibrator: { method: "split_conformal", alpha: 0.1, nominal_coverage: 0.9, q_hat: 0.08, n_calib: 15 }, diagnostics: { n_eval: 12, nominal_coverage: 0.9, picp: 0.917, mpiw: 0.16, coverage_gap: 0.017 }, mae: 0.04, rmse: 0.05 },
          },
        };
      }
      if (path === "/university/query/plan" && opts?.method === "POST") {
        return {
          plan_hash: "ph1",
          query_spec: { original_prompt: "Test", language: "en", intent: "application_demand", focus_university_id: null, focus_university_name: null, focus_program_ids: [], focus_department_names: [], snapshot_id: "snap-ank", admission_year: 2025, levers: {}, comparison_variants: [], sweep_tuition_pcts: [], metrics_requested: [], subgroup_dimensions_requested: [], simulation_mode: "placement", cohort_size: 200, seed: 42, assumptions: [], disclaimers: [], confidence: 0.9, unresolved_entities: [], out_of_scope_reasons: [] },
          preference_config: { enabled: true, elasticity_preset: "medium", beta_rank: 2.2, beta_cost_by_income: {}, beta_home: 0.6, beta_fit: 0.8, outside_option_threshold: 1.2, top_k_definition: 3, coefficients_calibrated: false, calibration_note: "" },
          elasticity_presets: {},
          catalog: { catalog_source: "sqlite_snapshot", snapshot_id: "snap-ank", admission_year: 2025, temporal_mode: "ex_ante", as_of_year: 2024, future_leakage_prevented: true, total_programs: 120, targeted_programs: 10, rivals_fixed: true, universities: [] },
          population_id: null, osym_verified: true, coefficients_calibrated: false, blockers: [], warnings: [], executable: true, disclaimers: [],
        };
      }
      return { items: [], total: 0 };
    });

    render(<UniversityPage />);
    await waitFor(() => expect(screen.getByLabelText(/As-of cutoff year/i)).toBeInTheDocument());

    await userEvent.type(screen.getByLabelText(/As-of cutoff year/i), "2024");
    await userEvent.click(screen.getByLabelText(/Strict ex-ante mode/i));
    await userEvent.click(screen.getByRole("button", { name: /Compile Query Plan/i }));
    await waitFor(() => expect(screen.getByText(/ex_ante \(as_of: 2024\)/)).toBeInTheDocument());

    await userEvent.click(screen.getByRole("button", { name: /Customize Parameters/i }));
    await userEvent.click(screen.getByRole("tab", { name: /3\. Ex-Ante Calibration/i }));

    await userEvent.click(screen.getByRole("button", { name: /1\. Calibrate SMM Parameters/i }));
    await waitFor(() => expect(screen.getByText(/Reduced by 12\.50%/)).toBeInTheDocument());

    await userEvent.click(screen.getByRole("button", { name: /2\. Run 2024 → 2025 Conformal Backtest/i }));
    await waitFor(() => expect(screen.getByText("future_leakage_prevented: true")).toBeInTheDocument());
    expect(screen.getByText("91.1%")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /3\. Retention SMM & Conformal Backtest/i }));
    await waitFor(() => expect(screen.getByText(/Multi-Semester Retention SMM/i)).toBeInTheDocument());
    expect(screen.getByText("basis: synthetic_reference_benchmark")).toBeInTheDocument();
  });

  it("renders Multi-Model Lab (MatrAIx x TR) tab on ValidationPage and runs a paired experiment", async () => {
    v2Mock.mockImplementation(async (path: string, opts?: { method?: string }) => {
      if (path === "/capabilities") {
        return { vocabularies: {}, evidence_levels: {}, persona_fields: { all: [], default_visible: [] }, groupable: [] };
      }
      if (path === "/populations/pop-tr-2025/validation") {
        return {
          method_version: "k3-v1",
          population_id: "pop-tr-2025",
          statement: "Source fit check.",
          tolerances: { weighted_tvd: 0.00001 },
          tolerance_justification: { weighted_tvd: "exact" },
          national: { scope: "national", province_count: 81, province_reference_count: 81, tables: [] },
          provinces: [],
          constraints: [],
          constraint_violations: 0,
          weights: { sum: 86092168, mean: 8609, min: 100, max: 50000, cv: 0.42, kish_design_effect: 1.18, definition: "weight" },
          not_validated: [],
        };
      }
      if (path === "/lab/overview") {
        return {
          cohorts: [
            {
              cohort_id: "tr_synthetic_ankara_v1",
              label: "TR_SYNTHETIC",
              cohort_type: "TR_SYNTHETIC",
              n_personas: 12,
              unique_personas: 12,
              datasets: ["societytwin_tuik_synthetic_population"],
              source_populations: ["Synthetic Türkiye"],
              licenses: ["CC-BY"],
              turkish_representative_claim: false,
              provenance_disclosure: "Synthetic marginals only.",
              attribute_coverage: {
                car_ownership: { available_count: 11, missing_count: 1, coverage_rate: 0.9167, statuses: { inferred: 11, unavailable: 1 } },
                household_income_try: { available_count: 11, missing_count: 1, coverage_rate: 0.9167, statuses: { inferred: 11, unavailable: 1 } },
                age_group: { available_count: 12, missing_count: 0, coverage_rate: 1.0, statuses: { synthetic: 12 } },
              },
            },
            {
              cohort_id: "matraix_reference_v1",
              label: "MATRAIX_REFERENCE",
              cohort_type: "MATRAIX_REFERENCE",
              n_personas: 8,
              unique_personas: 8,
              datasets: ["matraix_persona_reference"],
              source_populations: ["MatrAIx external"],
              licenses: ["External"],
              turkish_representative_claim: false,
              provenance_disclosure: "External MatrAIx reference.",
              attribute_coverage: {
                car_ownership: { available_count: 0, missing_count: 8, coverage_rate: 0.0, statuses: { unavailable: 8 } },
                household_income_try: { available_count: 0, missing_count: 8, coverage_rate: 0.0, statuses: { unavailable: 8 } },
                age_group: { available_count: 8, missing_count: 0, coverage_rate: 1.0, statuses: { inferred: 8 } },
              },
            },
          ],
          agents: [
            { agent_id: "rule_v1", agent_type: "rule_based", model_name: "societytwin-micro-rule", model_version: "1.0", prompt_version: null, capabilities: { supports_probabilities: false, supports_abstention: true }, health: { available: true } },
            { agent_id: "logit_v1", agent_type: "logit_elasticity", model_name: "societytwin-elasticity-logit", model_version: "1.0", prompt_version: null, capabilities: { supports_probabilities: true, supports_abstention: true }, health: { available: true } },
          ],
          scenarios: [
            { scenario_id: "ankara_transit_fare_hike_20pct", version: "1.0", domain: "transit_fare_policy", title: "Fare +20%", description: "Desc", question: "Q?", option_ids: ["maintain_usage", "ABSTAIN"], required_attributes: ["age"], hypothetical: true },
          ],
          recent_experiments: [],
        };
      }
      if (path === "/lab/experiments" && opts?.method === "POST") {
        return {
          schema_version: "multi-model-lab-experiment-v1",
          experiment_id: "mlab_ui_123",
          run_id: "mrun_ui_123",
          created_at: "2026-12-04T19:00:00Z",
          spec_sha256: "abcdef1234567890",
          scenario: { scenario_id: "ankara_transit_fare_hike_20pct", version: "1.0", domain: "transit_fare_policy", title: "Fare +20%", description: "Desc", question: "Q?", option_ids: ["maintain_usage", "ABSTAIN"], required_attributes: ["age"], hypothetical: true },
          cohorts: {},
          agents: [],
          paired_rows: [],
          comparison: {
            schema_version: "paired-comparison-v1",
            cohorts_evaluated: ["TR_SYNTHETIC", "MATRAIX_REFERENCE"],
            agents_evaluated: ["rule_v1", "logit_v1"],
            by_cohort: {
              TR_SYNTHETIC: {
                n_personas: 8,
                per_agent: {
                  rule_v1: { n_total: 8, n_answered_non_abstain: 7, n_abstained: 1, n_ineligible: 0, n_provider_unavailable: 0, eligible_rate: 1.0, abstention_rate: 0.125, distribution: { maintain_usage: 0.5 }, counts: { maintain_usage: 4, ABSTAIN: 1 }, mean_latency_ms: 0.1 },
                },
                pairwise_comparisons: [
                  { agent_a: "logit_v1", agent_b: "rule_v1", n_paired: 8, agreement_rate: 0.875, cohens_kappa: 0.812, abstention_disagreement_count: 0, distribution_tvd: 0.112, distribution_jsd: 0.0234 },
                ],
              },
            },
            cross_cohort_sensitivity: {
              logit_v1: [{ cohort_a: "MATRAIX_REFERENCE", cohort_b: "TR_SYNTHETIC", tvd: 0.625, jsd: 0.412, abstention_rate_diff_pp: 75.0, eligible_rate_diff_pp: 0.0 }],
            },
            model_independence: { shared_backbone_groups: {}, correlated_agents_detected: false, note: "Distinct." },
            scientific_guardrails: { agreement_is_not_ground_truth: true, cohorts_kept_separate: true, note: "Research check." },
          },
        };
      }
      return { items: [], total: 0 };
    });

    render(<ValidationPage />);
    await waitFor(() => expect(screen.getByRole("tab", { name: /Multi-Model Lab/i })).toBeInTheDocument());
    await userEvent.click(screen.getByRole("tab", { name: /Multi-Model Lab/i }));
    await waitFor(() => expect(screen.getByText(/Canonical Persona Cohorts/i)).toBeInTheDocument());
    expect(screen.getByText("Synthetic marginals only.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Run Paired Experiment/i }));
    await waitFor(() => expect(screen.getByText(/mlab_ui_123/)).toBeInTheDocument());
    expect(screen.getByText("0.812")).toBeInTheDocument();
    expect(screen.getByText("75.0 pp")).toBeInTheDocument();
  });
});
