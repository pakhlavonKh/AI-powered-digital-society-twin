import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AccuracyBenchmarks, type AccuracyReport } from "@/components/national/AccuracyBenchmarks";
import { Discrepancies } from "@/components/national/Discrepancies";

const agg = (mean: number) => ({ mean, min: mean, max: mean, n: 3 });
const role = (m: number, e: number) => ({
  marital_tvd: agg(m), marital_jsd: agg(0.01), marital_mae_pp: agg(1), marital_overlap: agg(0.98), cramers_v_female: agg(0.5),
  cramers_v_male: agg(0.5), education_tvd: agg(e), education_tvd_level_adjusted: agg(0.02), education_wasserstein: agg(0.07),
  impossible_personas: agg(0), implausible_share_0_1pct: agg(0.0001), first_marriage_r_female: agg(0.42),
  first_marriage_bias_female: agg(0.1), first_marriage_r_male: agg(0.47), first_marriage_bias_male: agg(1.7), schooling_r_female: agg(0.95),
});
const spread = (mean: number) => ({ mean, "split_p2.5": mean - 0.01, "split_p97.5": mean + 0.01 });
const method = (tvd: number) => ({ mean_tvd: spread(tvd), mean_mae_pp: spread(4.5), mean_jsd: spread(0.006), mean_overlap: spread(0.93),
  first_category_pearson: spread(0.4), skill_vs_reference: spread(0.02), national_tvd: spread(0.017) });

const report: AccuracyReport = {
  status: "available", generated_at: "2026-12-04T19:30:21Z",
  configuration: { sizes: [10000, 100000], seeds: [1, 2, 3], n_splits: 50, hybrid_sizes: [1000] },
  evidence_vocabulary: { measured: "m" }, data_roles: { final_evaluation: ["Eurostat 2025"] }, targets: { marital_tvd: 0.05, education_tvd: 0.05, impossible_personas: 0 },
  metric_definitions: { tvd: "Total variation distance" },
  population: {
    before_flat_seed: { age_seed: null, by_size: { "100000": { seeds: 3, dev_2024: role(0.31, 0.2), final_2025: role(0.3125, 0.205) } },
      reference_cramers_v: { female: { reference: 0.536, synthetic: 0.02 } }, example_marital_cells: [
        { sex: "female", band: "15-19", reference: { married: 0.02 }, synthetic: { married: 0.6 }, tvd: 0.7 }] },
    after_age_seeds: { age_seed: { calibration_year: 2023, dataset: "demo_pjanmarsta", seed_sha256: "x" },
      by_size: { "100000": { seeds: 3, dev_2024: role(0.016, 0.076), final_2025: role(0.0109, 0.0586) } },
      example_marital_cells: [{ sex: "female", band: "15-19", reference: { married: 0.02 }, synthetic: { married: 0.019 }, tvd: 0.01 }] },
  },
  survey_final: { after_age_seeds: { summary: { M0_uniform: method(0.28), M1s_national_by_sex: method(0.073), M2_demographic: method(0.068) },
    paired: { M2_demographic: { point: -0.007, ci95: [-0.013, -0.001], n_clusters: 41 } },
    conformal: { coverage_mean: 0.956, "coverage_split_p2.5": 0.87, "coverage_split_p97.5": 1, mean_width_pp: 31.9, nominal: 0.95 }, n_splits: 50, reference: "M1s_national_by_sex" } },
  survey_development: {},
  hybrid: { evidence_labels: {}, results: { "1000": { personas: 1000, splits: 10, summary: { M2_demographic: { tvd: spread(0.0665) },
    "stub_placeholder|hybrid_plus_M2": { tvd: spread(0.071), mae_pp: spread(4.7), coverage: spread(1) } },
    bootstrap_interval_check_split0: { coverage_first_option: 0.1, mean_width_first_option_pp: 1.2 } } } },
  unavailable: [{ item: "AI (LLM) persona survey accuracy", reason: "No approved real-model run." }],
};

afterEach(() => vi.unstubAllGlobals());

function serve(body: unknown) {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))));
}

describe("accuracy benchmarks", () => {
  it("shows before/after population accuracy, baselines and evidence labels without an overall accuracy %", async () => {
    serve(report);
    render(<AccuracyBenchmarks />);
    expect(await screen.findByText(/Population accuracy against held-out official data/)).toBeInTheDocument();
    expect(screen.getAllByText("0.313 (all seeds)").length).toBeGreaterThan(0);
    expect(screen.getAllByText("0.011 (all seeds)").length).toBeGreaterThan(0);
    expect(screen.getAllByText("0.01% (all seeds)").length).toBeGreaterThan(0);
    expect(screen.getByText(/no single overall accuracy percentage/i)).toBeInTheDocument();
    expect(screen.getByText("M2 demographic model (ridge)")).toBeInTheDocument();
    expect(screen.getByText(/measured coverage of real held-out values 95.6%/)).toBeInTheDocument();
    expect(screen.getByText(/No AI results here/)).toBeInTheDocument();
    expect(screen.getByText("Stub backend (hash, not a model)")).toBeInTheDocument();
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Hypothetical simulation").length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toMatch(/overall accuracy:? \d/i);
  });

  it("explains how to generate the report when none exists", async () => {
    serve({ status: "unavailable", reason: "No accuracy report has been generated on this machine." });
    render(<AccuracyBenchmarks />);
    expect(await screen.findByText(/No accuracy report has been generated/)).toBeInTheDocument();
  });
});

describe("documented discrepancies", () => {
  it("renders each data-quality flag instead of [object Object]", () => {
    render(<Discrepancies flags={[{ flag_id: "D1_ANKARA_HH_VS_RESIDENT_POP_2025", severity: "high", issue_type: "denominator_inconsistency",
      summary: "Household population does not reconcile to residents.", root_causes: ["institutions"], handling_policy: "document_do_not_force" }]} />);
    expect(screen.getByText(/Documented source discrepancies \(1\)/)).toBeInTheDocument();
    expect(screen.getByText("D1_ANKARA_HH_VS_RESIDENT_POP_2025")).toBeInTheDocument();
    expect(screen.getByText(/denominator inconsistency · handling: document do not force/)).toBeInTheDocument();
    expect(document.body.textContent).not.toContain("[object Object]");
  });
});

describe("calibration visibility", async () => {
  const { CalibrationBadge, CalibrationWarning } = await import("@/components/national/Calibration");
  it("marks calibrated, uncalibrated and unknown populations distinctly", () => {
    const { rerender } = render(<CalibrationBadge calibration={{ mode: "national_age_seeds", calibrated: true, calibration_year: 2023, seed_sha256: "abc", label: "Age-calibrated (national 2023 age seed)" }} />);
    expect(screen.getByText("Age-calibrated (national 2023 age seed)")).toBeInTheDocument();
    rerender(<CalibrationBadge calibration={{ mode: "flat_seed", calibrated: false, calibration_year: null, seed_sha256: null, label: "Not age-calibrated (former generator)", warning: "w" }} />);
    expect(screen.getByText("Not age-calibrated (former generator)")).toBeInTheDocument();
    rerender(<CalibrationBadge />);
    expect(screen.getByText("Calibration unknown")).toBeInTheDocument();
  });
  it("warns only for uncalibrated populations", () => {
    const { container, rerender } = render(<CalibrationWarning calibration={{ mode: "national_age_seeds", calibrated: true, calibration_year: 2023, seed_sha256: null, label: "x" }} />);
    expect(container.textContent).toBe("");
    rerender(<CalibrationWarning calibration={{ mode: "flat_seed", calibrated: false, calibration_year: null, seed_sha256: null, label: "x", warning: "independent of age" }} />);
    expect(screen.getByText(/Not age-calibrated/)).toBeInTheDocument();
  });
});
