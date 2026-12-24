import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import CandidatesV2Page from "@/app/candidates-v2/page";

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

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(""),
}));

const MOCK_STATUS = {
  available: true,
  reasons: [],
  evidence_root: "tuik_province_data/osym/evidence",
  evidence_files: [
    { evidence_id: "entrant_age_sex", filename: "yok_entrant_age_gender_2025_2026.csv", present: true, verified: true, required: true },
    { evidence_id: "scores", filename: "osym_cumulative_score_distributions_2019_2026.csv", present: true, verified: true, required: true },
  ],
  guide_path: "tuik_province_data/osym/ankara_kilavuz_preplacement_2019_2026.csv",
  default_snapshot_id: "snap_ankara_2026",
  snapshots: [
    {
      snapshot_id: "snap_ankara_2026",
      source_filename: "ankara_validated_2026_osym.csv",
      imported_at: "2026-09-01T00:00:00Z",
      verification_status: "verified",
    },
  ],
  method_b_llm: { available: true, reasons: [] },
  method_b_qlora: {
    available: true,
    adapters: ["university-choice-v1"],
    reasons: [],
  },
  presets: {
    academic: ["correlated", "independent"],
    economic: ["reference", "low_resource", "high_resource"],
    intelligence: ["reference", "high_response", "low_response", "unconditional"],
    method_a: ["stabilized", "reference", "stabilized_gap", "missing_low"],
    scenario: ["baseline", "tuition_increase", "grant", "budget_cut_only", "budget_cut_response"],
  },
  disclosure: "Development checkpoint pipeline.",
};

const MOCK_CAND_ROW = {
  candidate_id: "cand-v2-0001",
  demographics: {
    age: 19,
    age_source_bin: "19",
    sex: "female",
    home_province: "06",
    educational_background: "new_graduate",
    applicant_status: null,
  },
  academic: {
    availability: { TYT: "available", SAY: "available", EA: "unavailable", SOZ: "unavailable", DIL: "unavailable" },
    results: [
      {
        score_type: "SAY",
        raw_score_type: "SAY",
        score: 412.5,
        score_kind: "placement_score",
        estimated_rank_lower_bound: 45000,
        estimated_rank_upper_bound: 52000,
        cohort_rank: 4,
      },
    ],
    diploma_eligible: null,
  },
  circumstances: {
    household_resource_category: "middle",
    annual_education_budget: 185000,
    currency: "TRY",
    need_aid_grant: null,
  },
  behavior: {
    financial_response_sensitivity: 0.48,
    relocation_flexibility: 0.55,
    subject_flexibility: 0.62,
    admission_uncertainty_tolerance: 0.51,
  },
  priorities: {
    interests: ["engineering", "technology"],
    interest_affinities: { engineering: 1, technology: 0.6 },
    weights: { subject_fit: 0.4, affordability: 0.3, location: 0.1, selectivity: 0.15, language: 0.05 },
    complete: true,
  },
  method_a: {
    status: "generated",
    choice_count: 1,
    choices: [
      {
        position: 1,
        program_code: "1001001",
        program_name: "Computer Engineering",
        university_name: "ANKARA UNIVERSITY",
        university_type: "DEVLET",
        score_type: "SAY",
        subject: "engineering",
        tuition: 0,
        utility: 0.781,
        coverage: 0.9,
        utility_lower: 0.74,
        utility_upper: 0.84,
        restriction_status: "no_identified_special_restriction",
      },
    ],
    diagnostics: ["modeled compatibility, not formal eligibility"],
  },
  method_b: {
    status: "generated",
    method: "method-b-local-qlora-iterative",
    choice_count: 1,
    choices: [
      {
        position: 1,
        program_code: "1001001",
        program_name: "Computer Engineering",
        university_name: "ANKARA UNIVERSITY",
        university_type: "DEVLET",
        score_type: "SAY",
        subject: "engineering",
        tuition: 0,
      },
    ],
    diagnostics: ["iterative local QLoRA choice scoring; no generated rationale"],
  },
  compatibility: {
    approved: false,
    critical: ["unknown diploma eligibility", "unknown need-based aid"],
  },
};

const MOCK_RUN = {
  run_id: "cv2_test_1",
  cohort_id: "intelligence-v2-abc",
  size: 200,
  seed: 42,
  created_at: "2026-12-01T00:00:00Z",
  request: {},
  manifest: { runtime_seconds: 0.34 },
  summary: {
    cohort: {
      size: 200,
      age_known_count: 200,
      age_mean: 19.4,
      sex_counts: { female: 102, male: 98 },
      top_provinces: [{ province_code: "06", count: 200 }],
      distinct_provinces: 1,
      education_counts: { new_graduate: 120 },
      evidence: [
        {
          key: "age_sex",
          attribute: "age_and_sex",
          classification: "statistical_transfer",
          kind: "distribution",
          source: "yok_entrant_age_gender_2025_2026.csv",
          reference_period: "2025-2026",
          method: "multinomial_draw",
          validation_status: "technical_only",
          assumptions: ["transfer prior"],
        },
      ],
      experimental_assumptions: [],
      missing_evidence: [],
    },
    method_a: {
      method_version: "method-a-v1.0",
      stabilized: true,
      scenario: { scenario_ref: "tuition-increase", tuition_change_pct: 20 },
      candidate_count: 200,
      program_count: 1814,
      generated: 194,
      submitted_empty: 2,
      no_feasible_alternatives: 4,
      failed: 0,
      mean_length: 14.5,
      median_length: 16,
      top_interval_robust: 112,
      mean_first_tuition_known: 48000,
      mean_retained_weighted_coverage: 0.86,
      first_choice_subject: { engineering: 82 },
      first_choice_university: { "ANKARA UNIVERSITY": 60 },
      first_choice_scholarship: { Burslu: 95 },
      feature_coverage: { programs: 1814, known_tuition: 1620 },
      examples: [],
    },
    baseline_comparison: {
      baseline_generated: 198,
      policy_generated: 194,
      generated_delta: -4,
      baseline_no_feasible: 0,
      policy_no_feasible: 4,
      no_feasible_delta: 4,
      baseline_mean_length: 15.2,
      policy_mean_length: 14.5,
      mean_length_delta: -0.7,
      baseline_mean_first_tuition: 45000,
      policy_mean_first_tuition: 48000,
      pair_agreement: { first_choice_agreement: 0.88, mean_top5_overlap: 0.82, mean_jaccard: 0.79 },
    },
    method_b: {
      transport: "local_qlora_iterative",
      model: "qlora/university-choice-v1",
      actual_model_calls: 240,
      requested: 10,
      completed: 10,
      failed: 0,
      shortlist_size: 30,
      shortlist_retention: {
        full_first_retained: 0.25,
        full_top3_retained: 0.3,
        full_top5_retained: 0.35,
      },
      method_a_vs_method_b: {
        first_choice_agreement: 0.4,
        mean_top5_overlap: 0.32,
        mean_jaccard: 0.24,
      },
    },
    compatibility: {
      strict_ready_count: 0,
      non_strict_projected_count: 200,
      approved_count: 0,
      critical_reason_counts: {
        "unknown diploma eligibility": 200,
        "unknown need-based aid": 200,
      },
      limitations: ["structural compatibility is not placement authorization"],
    },
  },
  diagnostics: { demographics: {}, academic: { pairwise: {}, score_types: {} }, economic: {}, intelligence: {} },
  candidates_preview: [MOCK_CAND_ROW],
  candidates_total: 200,
};

describe("CandidatesV2Page", () => {
  beforeEach(() => {
    v2Mock.mockReset();
    v2Mock.mockImplementation(async (path: string, opts?: { method?: string }) => {
      if (path === "/capabilities") {
        return {
          backends: { stub: { available: true, reasons: [] }, matraix_fake: { available: true, reasons: [] }, matraix_live: { available: true, reasons: [] } },
          provider_key_present: { openai: true },
        };
      }
      if (path === "/candidates-v2/status") return MOCK_STATUS;
      if (path === "/candidates-v2/runs" && opts?.method === "POST") return MOCK_RUN;
      if (path === "/candidates-v2/runs") return { items: [], total: 0 };
      if (path === `/candidates-v2/runs/${MOCK_RUN.run_id}/candidates`) {
        return { run_id: MOCK_RUN.run_id, total: 1, all_total: 200, offset: 0, limit: 25, items: [MOCK_CAND_ROW] };
      }
      return {};
    });
  });

  it("runs staged v2 pipeline, switches tabs, and inspects Method A/B candidate choices", async () => {
    render(<CandidatesV2Page />);

    await waitFor(() => {
      expect(screen.getByText(/Evidence Verified/i)).toBeInTheDocument();
    });

    await userEvent.click(screen.getByLabelText(/Enable/i));
    await userEvent.selectOptions(screen.getByLabelText(/Method B execution/i), "qlora");
    await waitFor(() => {
      expect(screen.getByLabelText(/Trained adapter/i)).toHaveValue("university-choice-v1");
    });
    await userEvent.selectOptions(screen.getByLabelText(/Economic scenario/i), "tuition_increase");
    await userEvent.click(screen.getByRole("button", { name: /Run Candidate v2 Pipeline/i }));

    await waitFor(() => {
      const runCall = v2Mock.mock.calls.find((call) => call[0] === "/candidates-v2/runs" && call[1]?.method === "POST");
      expect(runCall?.[1]?.body.method_b_mode).toBe("qlora");
      expect(runCall?.[1]?.body.method_b_model).toBe("qlora/university-choice-v1");
    });

    await waitFor(() => {
      expect(screen.getByText(/Cohort intelligence-v2-abc/i)).toBeInTheDocument();
    });

    expect(screen.getByText(/Method B Transport/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: /Overview & Method A/i }));
    expect(screen.getByText(/Counterfactual Scenario vs Baseline Delta/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: /Evidence & Compatibility/i }));
    expect(screen.getByText(/statistical_transfer/i)).toBeInTheDocument();
    expect(screen.getByText(/unknown diploma eligibility/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: /Candidate Explorer/i }));
    await waitFor(() => {
      expect(screen.getByLabelText(/Selected v2 candidate inspector/i)).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/Selected v2 candidate inspector/i)).toHaveTextContent("Computer Engineering");
    expect(screen.getByLabelText(/Selected v2 candidate inspector/i)).toHaveTextContent("method-b-local-qlora-iterative");
  });
});
