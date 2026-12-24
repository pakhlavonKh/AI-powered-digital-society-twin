"""Workbench service bridge for Milestone 1 placement & Milestone 2 university simulations.

Provides persisted `/api/v2/placement/*` and `/api/v2/university/*` operations backed by SQLite
Migration 3 (`university_placement_runs`, `university_policy_runs`) while always enforcing explicit
hypothetical/uncalibrated disclosures (`osym_verified=False`, `coefficients_calibrated=False`).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from scenarios.adapter import get_scenario, placement_result_to_student_cohort
from scenarios.placement.cohort_synth import (
    build_standalone_demo_programs,
    build_standalone_test_cohort,
    build_tuik_anchored_candidates,
)
from scenarios.placement.comparison import ComparisonMismatchError, compare_placement_scenarios
from scenarios.placement.engine import run_placement
from scenarios.placement.models import PlacementResult, PlacementRuleset, ProgramOffering, catalog_fee_scale
from scenarios.placement.preference_model import compute_elasticity_sensitivity_range
from scenarios.schema import ScenarioConfig, UniversityPolicyIntervention
from scenarios.summary import (
    summarize_placement_comparison,
    summarize_placement_result,
    summarize_university_comparison,
    summarize_university_query,
    summarize_university_result,
)
from scenarios.university.cohort import (
    build_synthetic_university_cohort,
    build_target_university_m2_cohort,
    student_cohort_from_placement_handoff,
)
from scenarios.university.experiments import (
    run_replicated_university_experiment,
    run_tuition_sensitivity_sweep,
)
from scenarios.university.models import UniversityRuleset, UtilityWeights
from scenarios.university.semester_engine import run_university_simulation
from scenarios.university_analytics import compute_target_university_analytics
from scenarios.university_compiler import compile_university_query_with_source
from scenarios.university_llm import (
    check_university_llm_availability,
    run_llm_applicant_panel,
    run_local_qlora_applicant_panel,
)
from scenarios.university_query import (
    ElasticityPreset,
    PreferenceModelConfig,
    UniversityQuerySpec,
    preset_preference_config,
)
from societytwin.national.runner import resolve_local_qlora_spec
from societytwin.common import canonical_hash, new_id, utc_now
from societytwin.errors import conflict, invalid, not_found, unavailable
from societytwin.national.fitting import largest_remainder
from societytwin.national.rng import MAX_SEED
from societytwin.university.service import (
    list_snapshot_universities,
    load_programs_from_sqlite_snapshot,
)

if TYPE_CHECKING:
    from societytwin.national.service import NationalService


class PlacementRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario_id: str | None = Field(default=None, max_length=128)
    snapshot_id: str | None = Field(default=None, max_length=128)
    admission_year: int | None = Field(default=None, ge=1990, le=2100)
    as_of_year: int | None = Field(default=None, ge=1990, le=2100)
    strict_temporal: bool = False
    use_ankara_od_flows: bool = False
    population_id: str | None = Field(default=None, max_length=160)
    candidate_v2_run_id: str | None = Field(default=None, max_length=128)
    candidate_v2_method: Literal["method_a", "method_b"] = "method_a"
    subset_policy: Literal["require_complete", "declared_paired_subset"] = "require_complete"
    strict_v2_diploma: bool = False
    preference_mode: Literal["fixed_list", "regenerate_preference_model"] | None = None
    preference_config: PreferenceModelConfig | None = None
    cohort_size: int = Field(default=200, ge=20, le=5000)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    compare_baseline: bool = True
    intervention: UniversityPolicyIntervention | None = None
    ruleset: PlacementRuleset | None = None
    ruleset_preset: Literal["hypothetical_v1", "osym_2026_draft"] | None = None
    university_keys: list[str] | None = Field(default=None, max_length=500)
    scale_quotas_to_cohort: bool | None = None
    label: str | None = Field(default=None, max_length=120)
    preset: str | None = Field(default=None, pattern=r"^[a-z][a-z_]{1,39}$")


class PlacementCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline_run_id: str = Field(min_length=1, max_length=128)
    policy_run_id: str = Field(min_length=1, max_length=128)


class UniversityRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario_id: str | None = Field(default=None, max_length=128)
    placement_run_id: str | None = Field(default=None, max_length=128)
    cohort_size: int = Field(default=200, ge=20, le=2000)
    semester_count: int | None = Field(default=None, ge=1, le=8)
    replications: int | None = Field(default=None, ge=1, le=100)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    compare_baseline: bool = True
    intervention: UniversityPolicyIntervention | None = None
    ruleset: UniversityRuleset | None = None
    weights: UtilityWeights | None = None


class UniversitySweepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    placement_run_id: str | None = Field(default=None, max_length=128)
    cohort_size: int = Field(default=160, ge=20, le=2000)
    semester_count: int = Field(default=4, ge=1, le=8)
    replications: int = Field(default=5, ge=1, le=50)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    tuition_pcts: list[float] = Field(default_factory=lambda: [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0], min_length=2, max_length=15)
    aid_budget_pct: float | None = Field(default=None, ge=-100.0, le=500.0)


class UniversityCalibrateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str = Field(min_length=1, max_length=128)
    train_years: list[int] = Field(default_factory=lambda: [2019, 2020, 2022, 2023], min_length=1, max_length=15)
    cohort_size: int = Field(default=240, ge=20, le=5000)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    population_id: str | None = Field(default=None, max_length=160)
    candidate_v2_run_id: str | None = Field(default=None, max_length=128)
    candidate_v2_method: Literal["method_a", "method_b"] = "method_a"
    allow_cross_year_cohort_transfer: bool = False
    use_ankara_od_flows: bool = True
    max_evals: int = Field(default=36, ge=5, le=300)


class UniversityBacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str = Field(min_length=1, max_length=128)
    train_years: list[int] | None = Field(default=None, max_length=15)
    calibration_year: int = Field(default=2024, ge=1990, le=2100)
    test_year: int = Field(default=2025, ge=1990, le=2100)
    cohort_size: int = Field(default=240, ge=20, le=5000)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    alpha: float = Field(default=0.10, gt=0.0, lt=1.0)
    population_id: str | None = Field(default=None, max_length=160)
    candidate_v2_run_id: str | None = Field(default=None, max_length=128)
    candidate_v2_method: Literal["method_a", "method_b"] = "method_a"
    preference_mode: Literal["fixed_list", "regenerate_preference_model"] = "regenerate_preference_model"
    allow_cross_year_cohort_transfer: bool = False
    forecast_offset: int = Field(default=0, ge=0)
    forecast_limit: int | None = Field(default=None, ge=1, le=5000)
    use_ankara_od_flows: bool = True
    calibrate_if_missing: bool = True
    max_evals: int = Field(default=32, ge=5, le=300)
    preference_config: PreferenceModelConfig | None = None


class CandidateV2BenchmarkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_v2_run_id: str = Field(min_length=1, max_length=128)
    snapshot_id: str | None = Field(default=None, max_length=128)
    admission_year: int | None = Field(default=None, ge=1990, le=2100)
    seeds: list[int] = Field(default_factory=lambda: [42, 43, 44], min_length=1, max_length=20)
    comparison_scope: Literal["declared_paired_subset", "require_full_coverage"] = "declared_paired_subset"
    ruleset_preset: Literal["hypothetical_v1", "osym_2026_draft"] | None = None
    university_keys: list[str] | None = Field(default=None, max_length=500)
    scale_quotas_to_cohort: bool | None = None


class DemographicForecastBacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    train_end_year: int = Field(default=2023, ge=1990, le=2100)
    calibration_year: int = Field(default=2024, ge=1990, le=2100)
    test_year: int = Field(default=2025, ge=1990, le=2100)
    alpha: float = Field(default=0.10, gt=0.0, lt=1.0)
    ridge_alpha: float = Field(default=8.0, ge=0.0, le=1000.0)
    model_backend: Literal["ridge", "lightgbm"] = "ridge"


class BehavioralGatesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adherence_records: list[dict[str, Any]] | None = None
    paraphrase_distributions: list[dict[str, float] | list[float]] | None = None
    baseline_distribution: dict[str, float] | list[float] | None = None
    ablated_distribution: dict[str, float] | list[float] | None = None
    option_ids: list[str] | None = None
    predicted_probs: list[list[float]] | None = None
    target_indices: list[int] | None = None
    empirical_option_probs: list[list[float]] | None = None
    calibrated_declared: bool = True
    conformal_y_true: list[float] | None = None
    conformal_lower: list[float] | None = None
    conformal_upper: list[float] | None = None
    conformal_alpha: float = Field(default=0.10, gt=0.0, lt=1.0)
    three_engine_comparison: dict[str, Any] | None = None
    baseline_members: list[dict[str, Any]] | None = None
    baseline_primary_choices: list[str] | None = None
    tariff_change_pct: float | None = None
    require_all_gates: bool = True
    min_law4736_adherence: float = Field(default=0.90, ge=0.0, le=1.0)
    min_missing_field_abstention: float = Field(default=0.85, ge=0.0, le=1.0)
    max_paraphrase_shift: float = Field(default=0.05, ge=0.0, le=1.0)
    max_paraphrase_tvd: float = Field(default=0.05, ge=0.0, le=1.0)
    max_district_ablation_tvd: float = Field(default=0.05, ge=0.0, le=1.0)
    max_district_ablation_jsd: float = Field(default=0.03, ge=0.0, le=1.0)
    max_ece: float = Field(default=0.08, ge=0.0, le=1.0)
    max_brier: float = Field(default=0.25, ge=0.0, le=2.0)
    conformal_tolerance: float = Field(default=0.0, ge=0.0, le=0.5)
    max_baseline_jsd: float = Field(default=0.20, ge=0.0, le=1.0)
    require_calibrated_declaration: bool = True


class UniversityRetentionCalibrateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str | None = Field(default=None, max_length=128)
    cohort_size: int = Field(default=60, ge=20, le=1000)
    semester_count: int = Field(default=3, ge=1, le=8)
    max_evals: int = Field(default=60, ge=10, le=250)
    alpha: float = Field(default=0.10, gt=0.0, lt=1.0)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    observed_targets: list[dict[str, Any]] | None = None


class UniversityRetentionBacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str | None = Field(default=None, max_length=128)
    cohort_size: int = Field(default=60, ge=20, le=1000)
    semester_count: int = Field(default=3, ge=1, le=8)
    max_evals: int = Field(default=50, ge=10, le=250)
    alpha: float = Field(default=0.10, gt=0.0, lt=1.0)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    observed_targets: list[dict[str, Any]] | None = None


class ProspectiveForecastMetricInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric_name: str = Field(min_length=1, max_length=128)
    entity_id: str = Field(default="national", min_length=1, max_length=128)
    point: float
    lower: float | None = None
    upper: float | None = None
    alpha: float = Field(default=0.10, gt=0.0, lt=1.0)


class ProspectiveForecastRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain: Literal["demographics", "university_placement", "university_retention", "survey", "custom"] = "demographics"
    as_of_year: int = Field(ge=1990, le=2100)
    target_year: int = Field(ge=1990, le=2100)
    model_id: str = Field(min_length=1, max_length=128)
    model_version: str = Field(default="1.0", min_length=1, max_length=64)
    hypothesis: str = Field(default="", max_length=2000)
    metrics: list[ProspectiveForecastMetricInput] = Field(min_length=1, max_length=500)


class ProspectiveForecastScoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actuals: list[dict[str, Any]] | dict[str, float]
    actuals_source: str = Field(default="official_release", min_length=1, max_length=200)


class UniversityQueryPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=3, max_length=4000)
    context_university_id: str | None = Field(default=None, max_length=128)
    snapshot_id: str | None = Field(default=None, max_length=128)
    admission_year: int | None = Field(default=None, ge=1990, le=2100)
    as_of_year: int | None = Field(default=None, ge=1990, le=2100)
    strict_temporal: bool = False
    use_ankara_od_flows: bool = False
    population_id: str | None = Field(default=None, max_length=160)
    candidate_v2_run_id: str | None = Field(default=None, max_length=128)
    candidate_v2_method: Literal["method_a", "method_b"] = "method_a"
    subset_policy: Literal["require_complete", "declared_paired_subset"] = "require_complete"
    strict_v2_diploma: bool = False
    preference_mode: Literal["fixed_list", "regenerate_preference_model"] | None = None
    preference_config: PreferenceModelConfig | None = None
    cohort_size: int = Field(default=200, ge=20, le=5000)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    elasticity_preset: ElasticityPreset = "medium"
    execution_mode: Literal["crn", "llm", "local_qlora"] = "crn"
    llm_sample_size: int = Field(default=15, ge=5, le=50)
    model: str | None = Field(default=None, max_length=128)


class UniversityQueryRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=3, max_length=4000)
    query_spec: UniversityQuerySpec | None = None
    context_university_id: str | None = Field(default=None, max_length=128)
    snapshot_id: str | None = Field(default=None, max_length=128)
    admission_year: int | None = Field(default=None, ge=1990, le=2100)
    as_of_year: int | None = Field(default=None, ge=1990, le=2100)
    strict_temporal: bool = False
    use_ankara_od_flows: bool = False
    population_id: str | None = Field(default=None, max_length=160)
    candidate_v2_run_id: str | None = Field(default=None, max_length=128)
    candidate_v2_method: Literal["method_a", "method_b"] = "method_a"
    subset_policy: Literal["require_complete", "declared_paired_subset"] = "require_complete"
    strict_v2_diploma: bool = False
    preference_mode: Literal["fixed_list", "regenerate_preference_model"] | None = None
    preference_config: PreferenceModelConfig | None = None
    cohort_size: int = Field(default=200, ge=20, le=5000)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    elasticity_preset: ElasticityPreset = "medium"
    preference_config: PreferenceModelConfig | None = None
    execution_mode: Literal["crn", "llm", "local_qlora"] = "crn"
    llm_sample_size: int = Field(default=15, ge=5, le=50)
    model: str | None = Field(default=None, max_length=128)


def resolve_university_catalog(
    service: NationalService,
    snapshot_id: str | None = None,
    admission_year: int | None = None,
    *,
    as_of_year: int | None = None,
    strict_temporal: bool = False,
) -> tuple[list[ProgramOffering], dict[str, Any]]:
    """Load ProgramOffering catalog from a SQLite snapshot if given, else the built-in demo catalog."""
    if snapshot_id:
        return load_programs_from_sqlite_snapshot(
            service.resolve_university_db_path(snapshot_id),
            snapshot_id,
            admission_year=admission_year,
            as_of_year=as_of_year,
            strict_temporal=strict_temporal,
        )
    programs = build_standalone_demo_programs()
    target_year = admission_year or 2025
    if as_of_year is not None and as_of_year > target_year:
        raise invalid(
            "invalid_temporal_cutoff",
            f"as_of_year ({as_of_year}) cannot exceed admission_year ({target_year}).",
        )
    ex_ante = bool(strict_temporal or (as_of_year is not None and as_of_year < target_year))
    effective_as_of = as_of_year if as_of_year is not None else ((target_year - 1) if ex_ante else target_year)
    return programs, {
        "catalog_source": "standalone_demo_catalog",
        "snapshot_id": None,
        "admission_year": target_year,
        "temporal_mode": "ex_ante" if ex_ante else "ex_post_snapshot",
        "as_of_year": effective_as_of,
        "strict_temporal": strict_temporal,
        "rank_cutoff_year": min(effective_as_of, target_year - 1) if ex_ante else effective_as_of,
        "tuition_cutoff_year": as_of_year if as_of_year is not None else target_year,
        "future_leakage_prevented": ex_ante,
        "programs_loaded": len(programs),
    }


def plan_university_query_workbench(service: NationalService, req: UniversityQueryPlanRequest) -> dict[str, Any]:
    """Compile a natural-language university query and return a zero-cost reviewable plan."""
    programs, catalog_meta = resolve_university_catalog(
        service,
        snapshot_id=req.snapshot_id,
        admission_year=req.admission_year,
        as_of_year=req.as_of_year,
        strict_temporal=req.strict_temporal,
    )
    llm_ok, llm_reason = (
        check_university_llm_availability(
            live_execution_enabled=bool(service.settings.live_execution_enabled),
            model=req.model,
        )
        if req.execution_mode == "llm"
        else (False, None)
    )
    qlora_spec: tuple[Path | None, str, float, str | None] | None = None
    if req.execution_mode == "local_qlora":
        qlora_spec = resolve_local_qlora_spec(Path(service.settings.state_dir), req.model)
    local_qlora_model = req.model or (
        f"qlora/{qlora_spec[0].parent.name}" if qlora_spec and qlora_spec[0] else None
    )
    query_spec, compiler_source = compile_university_query_with_source(
        req.prompt,
        catalog=programs,
        context_university_id=req.context_university_id,
        snapshot_id=req.snapshot_id,
        admission_year=catalog_meta.get("admission_year"),
        cohort_size=req.cohort_size,
        seed=req.seed,
        model=req.model,
        force_heuristic=(req.execution_mode != "llm" or not llm_ok),
        force_llm=(req.execution_mode == "llm" and llm_ok),
    )
    pref_cfg = preset_preference_config(req.elasticity_preset)
    ruleset = PlacementRuleset()

    targeted = [
        p
        for p in programs
        if (
            not query_spec.levers.target_university_ids
            and not query_spec.levers.target_program_ids
            and not query_spec.levers.target_department_names
        )
        or (
            (not query_spec.levers.target_university_ids or p.university_id in query_spec.levers.target_university_ids)
            and (not query_spec.levers.target_program_ids or p.program_id in query_spec.levers.target_program_ids)
            and (
                not query_spec.levers.target_department_names
                or any(d.lower() in p.department_name.lower() for d in query_spec.levers.target_department_names)
            )
        )
    ]

    blockers: list[dict[str, str]] = []
    warnings: list[str] = []
    if query_spec.unresolved_entities:
        for ue in query_spec.unresolved_entities:
            blockers.append({"code": f"unresolved_{ue.entity_type}", "message": ue.reason})
    if query_spec.out_of_scope_reasons:
        for reason in query_spec.out_of_scope_reasons:
            blockers.append({"code": "out_of_scope_query", "message": reason})
    if not targeted:
        blockers.append({"code": "no_matching_programs", "message": "No catalog programs match the target university/department filter."})
    cv2_cohort = None
    if req.candidate_v2_run_id:
        try:
            cv2_cohort = _resolve_candidate_v2_cohort(
                service,
                req.candidate_v2_run_id,
                method=req.candidate_v2_method,
            )
        except Exception as exc:  # noqa: BLE001
            blockers.append({"code": "invalid_candidate_v2_run", "message": getattr(exc, "message", str(exc))})
    elif req.population_id:
        try:
            service._load(req.population_id)
        except Exception as exc:  # noqa: BLE001
            blockers.append({"code": "invalid_population", "message": str(exc)})
    if not pref_cfg.coefficients_calibrated:
        warnings.append(
            "Demand elasticities are uncalibrated synthetic assumptions (coefficients_calibrated=false); "
            "execution runs Low / Medium / High elasticity presets and reports a range."
        )
    if targeted and all(p.published_net_tuition_before_aid() <= 0.0 for p in targeted) and (
        query_spec.levers.tuition_change_pct or query_spec.levers.aid_budget_change_pct
    ):
        warnings.append(
            "All targeted programs currently have 0 TL annual tuition (state or 100% scholarship); "
            "percentage tuition scaling leaves net tuition at 0 TL."
        )
    if req.execution_mode == "llm" and not llm_ok:
        blockers.append(
            {
                "code": "university_llm_unavailable",
                "message": llm_reason or "Live LLM execution is unavailable in this environment.",
            }
        )
    if req.execution_mode == "local_qlora" and qlora_spec and qlora_spec[3]:
        blockers.append(
            {
                "code": "university_qlora_unavailable",
                "message": qlora_spec[3],
            }
        )
    if req.execution_mode == "llm" and llm_ok:
        warnings.append(
            f"Live LLM mode ({req.model or 'openai/gpt-4o-mini'}): evaluates a stratified sample of {req.llm_sample_size} synthetic applicants "
            "individually and synthesizes a number-grounded narrative over exact CRN placement statistics."
        )
    if req.execution_mode == "local_qlora" and qlora_spec and not qlora_spec[3]:
        warnings.append(
            f"Local QLoRA discrete-choice mode ({local_qlora_model or 'configured adapter'}): "
            f"scores baseline/policy actions for {req.llm_sample_size} synthetic applicants. "
            "The query compiler and narrative remain deterministic; no rationale is generated."
        )
    eff_preview_size = len(cv2_cohort.candidates) if cv2_cohort is not None else req.cohort_size
    _, preview_scale, preview_scale_stats = _scale_quotas_with_stats(
        programs,
        eff_preview_size,
        overrides=query_spec.levers.program_capacity_overrides,
        priority_program_ids={p.program_id for p in targeted},
    )
    if preview_scale_stats["unrepresented_open_programs"] > 0:
        min_full_cohort = int(preview_scale_stats["raw_open_programs"] / 0.86) + 1
        warnings.append(
            f"Sample cohort_size={eff_preview_size} allocates {preview_scale_stats['target_total']} proportional seats across "
            f"{preview_scale_stats['raw_open_programs']} open programs; {preview_scale_stats['unrepresented_open_programs']} smaller "
            f"rival programs are temporarily closed to preserve applicant-to-seat competition (use cohort_size >= {min_full_cohort} to represent all programs)."
        )
    if not ruleset.osym_verified:
        warnings.append(ruleset.disclosure_banner())

    universities = sorted(
        {
            (p.university_id, p.university_name, p.university_type)
            for p in programs
        }
    )
    eff_model = (
        (req.model or "openai/gpt-4o-mini")
        if req.execution_mode == "llm"
        else local_qlora_model if req.execution_mode == "local_qlora" else None
    )
    plan_payload = {
        "query_spec": query_spec.model_dump(mode="json"),
        "preference_config": pref_cfg.model_dump(mode="json"),
        "population_id": req.population_id,
        "candidate_v2_run_id": req.candidate_v2_run_id,
        "candidate_v2_method": req.candidate_v2_method if req.candidate_v2_run_id else None,
        "catalog_meta": catalog_meta,
        "execution_mode": req.execution_mode,
        "model": eff_model,
        "llm_sample_size": req.llm_sample_size,
    }
    return {
        "plan_hash": canonical_hash(plan_payload),
        "query_spec": query_spec.model_dump(mode="json"),
        "preference_config": pref_cfg.model_dump(mode="json"),
        "elasticity_presets": ["low", "medium", "high"],
        "execution_mode": req.execution_mode,
        "model": eff_model,
        "llm_sample_size": req.llm_sample_size,
        "compiler_source": compiler_source,
        "catalog": {
            **catalog_meta,
            "total_programs": len(programs),
            "targeted_programs": len(targeted),
            "quota_scale_factor": preview_scale,
            "unrepresented_open_programs": preview_scale_stats["unrepresented_open_programs"],
            "seat_allocation_method": preview_scale_stats["seat_allocation_method"],
            "rivals_fixed": bool(
                query_spec.levers.target_university_ids
                or query_spec.levers.target_program_ids
                or query_spec.levers.target_department_names
            ),
            "universities": [
                {"university_id": uid, "university_name": uname, "university_type": utype}
                for uid, uname, utype in universities
            ],
        },
        "population_id": req.population_id,
        "candidate_source": "candidate_v2" if req.candidate_v2_run_id else ("tuik_population" if req.population_id else "standalone_test_fixture"),
        "candidate_v2_run_id": req.candidate_v2_run_id,
        "candidate_v2_method": req.candidate_v2_method if req.candidate_v2_run_id else None,
        "osym_verified": ruleset.osym_verified,
        "coefficients_calibrated": pref_cfg.coefficients_calibrated,
        "blockers": blockers,
        "warnings": warnings,
        "executable": len(blockers) == 0,
        "disclaimers": query_spec.disclaimers,
    }


def _sync_edited_query_spec(
    spec: UniversityQuerySpec,
    programs: list[ProgramOffering],
    req: UniversityQueryRunRequest,
) -> UniversityQuerySpec:
    """Keep target university scoping and cohort parameters consistent if user edited the plan."""
    levers = spec.levers
    # Respect the university already resolved/set in the compiled query_spec; fall back to request context only if missing.
    focus_uid = spec.focus_university_id or req.context_university_id
    focus_uname = spec.focus_university_name
    if focus_uid:
        uni_names = {p.university_id: p.university_name for p in programs}
        if focus_uid in uni_names:
            focus_uname = uni_names[focus_uid]
        if not levers.target_university_ids:
            levers = levers.model_copy(update={"target_university_ids": [focus_uid]})

    synced_variants = []
    for v in spec.comparison_variants:
        v_int = v.intervention
        if focus_uid and v_int.target_university_ids != [focus_uid]:
            v_int = v_int.model_copy(update={"target_university_ids": [focus_uid]})
        if not v.is_baseline:
            if v.variant_id == "ranking_higher" and levers.ranking_change_pct is not None:
                mag = abs(float(levers.ranking_change_pct))
                v_int = v_int.model_copy(update={"ranking_change_pct": mag})
                v = v.model_copy(update={"label": f"Higher Ranking (+{mag:g}%)"})
            elif v.variant_id == "ranking_lower" and levers.ranking_change_pct is not None:
                mag = abs(float(levers.ranking_change_pct))
                v_int = v_int.model_copy(update={"ranking_change_pct": -mag})
                v = v.model_copy(update={"label": f"Lower Ranking (-{mag:g}%)"})
        synced_variants.append(v.model_copy(update={"intervention": v_int}))

    return spec.model_copy(
        update={
            "focus_university_id": focus_uid,
            "focus_university_name": focus_uname,
            "levers": levers,
            "comparison_variants": synced_variants,
            "cohort_size": req.cohort_size,
            "seed": req.seed,
            "snapshot_id": req.snapshot_id if req.snapshot_id is not None else spec.snapshot_id,
            "admission_year": req.admission_year if req.admission_year is not None else spec.admission_year,
        }
    )


def _allocate_group_seats(group: list[ProgramOffering], budget: int) -> dict[str, int]:
    if not group or budget <= 0:
        return {p.program_id: 0 for p in group}
    shares = {p.program_id: float(max(1, p.capacity)) for p in group}
    floor = {p.program_id: 1 for p in group} if len(group) <= budget else None
    return largest_remainder(shares, budget, floor=floor)


def _scale_quotas_with_stats(
    programs: list[ProgramOffering],
    cohort_size: int,
    overrides: dict[str, int] | None = None,
    *,
    priority_program_ids: set[str] | None = None,
) -> tuple[list[ProgramOffering], float, dict[str, Any]]:
    """Scale oversized program seat totals to the sample cohort via Hamilton largest-remainder without 1-seat clamping."""
    open_progs = [p for p in programs if p.status == "open" and p.capacity > 0]
    total_open = sum(p.capacity for p in open_progs)
    if len(open_progs) < 20 or total_open <= max(int(round(cohort_size * 1.1)), len(open_progs)):
        return programs, 1.0, {
            "raw_open_programs": len(open_progs),
            "scaled_open_programs": len(open_progs),
            "unrepresented_open_programs": 0,
            "target_total": total_open,
            "allocated_total": total_open,
            "seat_allocation_method": "unscaled",
        }

    ov = overrides or {}
    scalable = [p for p in open_progs if p.program_id not in ov]
    target_total = max(1, int(round(cohort_size * 0.86)))

    alloc: dict[str, int] = {}
    if not scalable:
        alloc = {}
    elif len(scalable) <= target_total:
        alloc = _allocate_group_seats(scalable, target_total)
    else:
        pri_ids = priority_program_ids or set()
        pri = [p for p in scalable if p.program_id in pri_ids]
        other = [p for p in scalable if p.program_id not in pri_ids]
        if pri and other:
            pri_cap = sum(p.capacity for p in pri)
            all_cap = sum(p.capacity for p in scalable)
            prop_pri = int(round(target_total * pri_cap / max(1, all_cap)))
            max_pri_budget = max(1, int(round(target_total * 0.6)))
            if len(pri) <= max_pri_budget:
                pri_budget = min(target_total - 1, max(len(pri), prop_pri)) if target_total > 1 else target_total
            else:
                pri_budget = min(target_total - 1, max_pri_budget) if target_total > 1 else target_total
            other_budget = max(0, target_total - pri_budget)
            alloc.update(_allocate_group_seats(pri, pri_budget))
            alloc.update(_allocate_group_seats(other, other_budget))
        else:
            alloc = _allocate_group_seats(scalable, target_total)

    scaled: list[ProgramOffering] = []
    new_total = 0
    scaled_open_count = 0
    unrepresented = 0
    for p in programs:
        if p.status == "open" and p.capacity > 0 and p.program_id not in ov:
            new_cap = int(alloc.get(p.program_id, 0))
            if new_cap <= 0:
                unrepresented += 1
                scaled.append(p.model_copy(update={"capacity": 0, "status": "closed"}))
            else:
                new_total += new_cap
                scaled_open_count += 1
                scaled.append(p.model_copy(update={"capacity": new_cap}))
        else:
            if p.status == "open" and p.capacity > 0:
                new_total += p.capacity
                scaled_open_count += 1
            scaled.append(p)
    eff_factor = round(new_total / total_open, 4) if total_open > 0 else 1.0
    return scaled, eff_factor, {
        "raw_open_programs": len(open_progs),
        "scaled_open_programs": scaled_open_count,
        "unrepresented_open_programs": unrepresented,
        "target_total": target_total,
        "allocated_total": new_total,
        "seat_allocation_method": "largest_remainder_proportional",
    }


def _scale_quotas_to_cohort(
    programs: list[ProgramOffering],
    cohort_size: int,
    overrides: dict[str, int] | None = None,
    *,
    priority_program_ids: set[str] | None = None,
) -> tuple[list[ProgramOffering], float]:
    """Scale oversized real program seat totals proportionally to the sample cohort."""
    scaled, eff_factor, _ = _scale_quotas_with_stats(
        programs,
        cohort_size,
        overrides=overrides,
        priority_program_ids=priority_program_ids,
    )
    return scaled, eff_factor


def execute_university_query_workbench(service: NationalService, req: UniversityQueryRunRequest) -> dict[str, Any]:
    """Execute a compiled/edited university query plan, compute question-aware stats & summary, and persist."""
    qlora_spec: tuple[Path | None, str, float, str | None] | None = None
    if req.execution_mode == "llm":
        llm_ok, llm_reason = check_university_llm_availability(
            live_execution_enabled=bool(service.settings.live_execution_enabled),
            model=req.model,
        )
        if not llm_ok:
            raise unavailable(
                "university_llm_unavailable",
                llm_reason or "Live LLM execution is unavailable in this environment.",
            )
    elif req.execution_mode == "local_qlora":
        qlora_spec = resolve_local_qlora_spec(Path(service.settings.state_dir), req.model)
        if qlora_spec[3] or qlora_spec[0] is None:
            raise unavailable(
                "university_qlora_unavailable",
                qlora_spec[3] or "No trained local QLoRA adapter is available.",
            )

    eff_snapshot = req.snapshot_id or (req.query_spec.snapshot_id if req.query_spec else None)
    eff_year = req.admission_year or (req.query_spec.admission_year if req.query_spec else None)
    raw_programs, catalog_meta = resolve_university_catalog(
        service,
        snapshot_id=eff_snapshot,
        admission_year=eff_year,
        as_of_year=req.as_of_year,
        strict_temporal=req.strict_temporal,
    )

    if req.query_spec is not None:
        query_spec = _sync_edited_query_spec(req.query_spec, raw_programs, req)
        compiler_source = "user_edited"
    else:
        query_spec, compiler_source = compile_university_query_with_source(
            req.prompt,
            catalog=raw_programs,
            context_university_id=req.context_university_id,
            snapshot_id=eff_snapshot,
            admission_year=catalog_meta.get("admission_year"),
            cohort_size=req.cohort_size,
            seed=req.seed,
            model=req.model,
            force_heuristic=(req.execution_mode != "llm"),
            force_llm=(req.execution_mode == "llm"),
        )

    if query_spec.unresolved_entities:
        raise invalid(
            "unresolved_university_entity",
            query_spec.unresolved_entities[0].reason,
            {"unresolved_entities": [u.model_dump(mode="json") for u in query_spec.unresolved_entities]},
        )
    if query_spec.out_of_scope_reasons:
        raise invalid(
            "out_of_scope_university_query",
            query_spec.out_of_scope_reasons[0],
            {"out_of_scope_reasons": query_spec.out_of_scope_reasons},
        )

    cv2_cohort = (
        _resolve_candidate_v2_cohort(service, req.candidate_v2_run_id, method=req.candidate_v2_method)
        if req.candidate_v2_run_id
        else None
    )
    eff_cohort_size = len(cv2_cohort.candidates) if cv2_cohort is not None else query_spec.cohort_size

    priority_program_ids = {
        p.program_id
        for p in raw_programs
        if (
            query_spec.levers.target_university_ids
            or query_spec.levers.target_program_ids
            or query_spec.levers.target_department_names
        )
        and (not query_spec.levers.target_university_ids or p.university_id in query_spec.levers.target_university_ids)
        and (not query_spec.levers.target_program_ids or p.program_id in query_spec.levers.target_program_ids)
        and (
            not query_spec.levers.target_department_names
            or any(d.lower() in p.department_name.lower() for d in query_spec.levers.target_department_names)
        )
    }
    programs, quota_scale_factor, scaling_stats = _scale_quotas_with_stats(
        raw_programs,
        eff_cohort_size,
        overrides=query_spec.levers.program_capacity_overrides,
        priority_program_ids=priority_program_ids or None,
    )
    if quota_scale_factor < 1.0 and query_spec.levers.base_aid_budget is not None:
        # Keep inferred baseline aid pools proportional when quotas are scaled to the sample cohort
        has_inferred_aid = any(a.key == "base_aid_budget" and a.source == "inferred" for a in query_spec.assumptions)
        if has_inferred_aid:
            scaled_aid = round(max(100_000.0, float(query_spec.levers.base_aid_budget) * quota_scale_factor), 2)
            query_spec = query_spec.model_copy(
                update={
                    "levers": query_spec.levers.model_copy(update={"base_aid_budget": scaled_aid}),
                    "comparison_variants": [
                        v.model_copy(
                            update={"intervention": v.intervention.model_copy(update={"base_aid_budget": scaled_aid})}
                        )
                        for v in query_spec.comparison_variants
                    ],
                }
            )

    use_empirical_priors = bool(eff_snapshot or len(programs) > 30)
    cohort_exam_year = (
        catalog_meta.get("as_of_year")
        if catalog_meta.get("future_leakage_prevented") or req.as_of_year is not None
        else catalog_meta.get("admission_year")
    )
    pref_cfg = req.preference_config or preset_preference_config(req.elasticity_preset)
    ruleset = PlacementRuleset()
    cohort = (
        cv2_cohort
        if cv2_cohort is not None
        else _resolve_candidate_cohort(
            service,
            req.population_id,
            programs,
            query_spec.cohort_size,
            query_spec.seed,
            empirical_priors=use_empirical_priors,
            populate_initial_preferences=False,
            exam_year=cohort_exam_year,
            use_ankara_od_flows=req.use_ankara_od_flows,
        )
    )

    from scenarios.placement.preference_model import resolve_program_major_appeal_bonuses

    preference_cache: dict[str, Any] = {}
    if use_empirical_priors:
        emp_bonuses = resolve_program_major_appeal_bonuses(programs, max_year=cohort_exam_year)
        if emp_bonuses:
            preference_cache["major_appeal_bonuses"] = emp_bonuses
    base_scope_int = UniversityPolicyIntervention(
        target_university_ids=list(query_spec.levers.target_university_ids),
        target_program_ids=list(query_spec.levers.target_program_ids),
        target_department_names=list(query_spec.levers.target_department_names),
        base_aid_budget=query_spec.levers.base_aid_budget,
        max_grant_per_student=query_spec.levers.max_grant_per_student,
    )

    def _run_one(intervention: UniversityPolicyIntervention, cfg: PreferenceModelConfig = pref_cfg) -> PlacementResult:
        return run_placement(
            candidates=cohort.candidates,
            programs=programs,
            ruleset=ruleset,
            intervention=intervention,
            seed=query_spec.seed,
            preference_config=cfg,
            preference_cache=preference_cache,
        )

    variant_summaries: list[dict[str, Any]] | None = None
    sweep_rows: list[dict[str, Any]] | None = None
    baseline_result: PlacementResult | None = None
    policy_result: PlacementResult | None = None
    active_policy_int = query_spec.levers

    # 1. Multi-variant path (e.g. "ranking got higher or lower" or "compare +10/+20/+30%")
    if query_spec.comparison_variants:
        variant_runs: list[tuple[Any, PlacementResult]] = []
        for var in query_spec.comparison_variants:
            res = _run_one(var.intervention)
            variant_runs.append((var, res))
            if var.is_baseline:
                baseline_result = res

        if baseline_result is None:
            baseline_result = _run_one(base_scope_int)

        non_base = [(v, r) for v, r in variant_runs if not v.is_baseline]
        if non_base:
            # Prefer positive/higher variant as primary comparison pair for detailed breakdown
            chosen_var, policy_result = non_base[-1]
            active_policy_int = chosen_var.intervention
        else:
            policy_result = baseline_result

        variant_summaries = []
        for var, res in variant_runs:
            cmp_v = compare_placement_scenarios(baseline_result, res)
            an_v = compute_target_university_analytics(
                query_spec=query_spec,
                candidates=cohort.candidates,
                programs=programs,
                baseline_result=baseline_result,
                policy_result=res,
                comparison=cmp_v,
                cohort_source=cohort.demographic_source,
                seed=query_spec.seed,
                top_k=pref_cfg.top_k_definition,
            )
            defs_v = an_v["application_definitions"]
            cut_scores = [p["policy_cutoff_score"] for p in an_v["programs"] if p["policy_cutoff_score"] is not None]
            variant_summaries.append({
                "variant_id": var.variant_id,
                "label": var.label,
                "is_baseline": var.is_baseline,
                "listed_anywhere": defs_v["listed_anywhere"]["policy"],
                "listed_anywhere_delta": defs_v["listed_anywhere"]["delta"],
                "fee_paying_listed": defs_v["fee_paying_listed"]["policy"],
                "listed_top_k": defs_v["listed_top_k"]["policy"],
                "first_choice": defs_v["first_choice"]["policy"],
                "placed": defs_v["placed"]["policy"],
                "filled": an_v["target_capacity"]["policy_filled"],
                "capacity": an_v["target_capacity"]["policy"],
                "mean_cutoff_score": round(sum(cut_scores) / len(cut_scores), 2) if cut_scores else None,
                "target_net_revenue": an_v["target_revenue"]["policy"],
            })

    # 2. Revenue / Tuition sweep path
    elif query_spec.sweep_tuition_pcts or query_spec.intent == "revenue_tradeoff":
        grid = query_spec.sweep_tuition_pcts or [-20.0, 0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 75.0, 100.0]
        if 0.0 not in grid:
            grid = sorted(set([0.0, *grid]))
        baseline_result = _run_one(base_scope_int)
        sweep_rows = []
        best_res: PlacementResult | None = None
        best_rev = -1.0
        best_int = active_policy_int
        for pct in grid:
            step_int = query_spec.levers.model_copy(
                update={
                    "tuition_change_pct": float(pct),
                }
            )
            res = baseline_result if pct == 0.0 else _run_one(step_int)
            cmp_s = compare_placement_scenarios(baseline_result, res)
            an_s = compute_target_university_analytics(
                query_spec=query_spec,
                candidates=cohort.candidates,
                programs=programs,
                baseline_result=baseline_result,
                policy_result=res,
                comparison=cmp_s,
                cohort_source=cohort.demographic_source,
                seed=query_spec.seed,
                top_k=pref_cfg.top_k_definition,
            )
            defs_s = an_s["application_definitions"]
            rev_s = an_s["target_revenue"]["policy"]
            sweep_rows.append({
                "tuition_change_pct": float(pct),
                "listed_anywhere": defs_s["listed_anywhere"]["policy"],
                "listed_top_k": defs_s["listed_top_k"]["policy"],
                "first_choice": defs_s["first_choice"]["policy"],
                "placed": defs_s["placed"]["policy"],
                "target_net_revenue": rev_s,
            })
            if rev_s > best_rev:
                best_rev = rev_s
                best_res = res
                best_int = step_int
        if query_spec.levers.tuition_change_pct is not None:
            policy_result = _run_one(query_spec.levers)
        else:
            policy_result = best_res or baseline_result
            active_policy_int = best_int

    # 3. Single baseline vs policy path
    else:
        baseline_result = _run_one(base_scope_int)
        policy_result = _run_one(query_spec.levers)

    assert baseline_result is not None and policy_result is not None
    comparison = compare_placement_scenarios(baseline_result, policy_result)
    analytics = compute_target_university_analytics(
        query_spec=query_spec,
        candidates=cohort.candidates,
        programs=programs,
        baseline_result=baseline_result,
        policy_result=policy_result,
        comparison=comparison,
        cohort_source=cohort.demographic_source,
        seed=query_spec.seed,
        top_k=pref_cfg.top_k_definition,
    )

    analytics["cohort_metadata"]["quota_scale_factor"] = quota_scale_factor
    analytics["cohort_metadata"]["empirical_priors_active"] = bool(
        use_empirical_priors and (cohort.field_provenance.get("scores", {}) or cohort.field_provenance.get("all_attributes", {})).get("source", "").startswith("osym")
    )

    elasticity_range = None
    if not pref_cfg.coefficients_calibrated:
        preset_cache_map: dict[ElasticityPreset, tuple[PlacementResult, PlacementResult]] | None = (
            {pref_cfg.elasticity_preset: (baseline_result, policy_result)}
            if req.preference_config is None
            else None
        )
        elasticity_range = compute_elasticity_sensitivity_range(
            candidates=cohort.candidates,
            programs=programs,
            target_program_ids=set(analytics["target_program_ids"]),
            fee_target_program_ids=set(analytics.get("fee_target_program_ids", [])),
            ruleset=ruleset,
            intervention=active_policy_int,
            seed=query_spec.seed,
            top_k=pref_cfg.top_k_definition,
            preference_cache=preference_cache,
            preset_results=preset_cache_map,
        )

    # 4. Optional Milestone 2 retention simulation (anchored on pre-policy baseline enrollees!)
    university_comparison = None
    if query_spec.simulation_mode in ("retention", "both") or query_spec.intent == "retention_impact":
        target_set = set(analytics["target_program_ids"])
        target_progs = [p for p in programs if p.program_id in target_set]
        fee_scale = catalog_fee_scale(programs)
        base_handoff = placement_result_to_student_cohort(baseline_result, cohort, programs)
        scoped_students = [s for s in base_handoff.get("students", []) if s.get("program_id") in target_set]
        has_paid_enrollees = any(
            float((s.get("financials") or {}).get("published_tuition") or 0.0) > 0.0
            for s in scoped_students
        )
        all_free_target = bool(analytics.get("all_target_programs_free", False))
        if len(scoped_students) >= 5 and (all_free_target or has_paid_enrollees):
            base_handoff["students"] = scoped_students
            base_handoff["student_count"] = len(scoped_students)
            students, courses = student_cohort_from_placement_handoff(base_handoff, seed=query_spec.seed, fee_scale=fee_scale)
        elif target_progs:
            students, courses = build_target_university_m2_cohort(
                target_progs,
                size=min(max(60, len(scoped_students) or 120), 200),
                seed=query_spec.seed,
                fee_scale=fee_scale,
            )
        else:
            students, courses = build_synthetic_university_cohort(size=min(query_spec.cohort_size, 200), seed=query_spec.seed)
        prog_uni_map = {p.program_id: p.university_id for p in programs}
        eff_terms = max(2, active_policy_int.semester_count)
        m2_ruleset = UniversityRuleset(default_hold_threshold=round(5_000.0 * fee_scale, 2))
        m2_weights = UtilityWeights(beta_net_cost=round(-0.32 / max(1.0, fee_scale), 4))
        university_comparison = run_replicated_university_experiment(
            students=students,
            courses=courses,
            policy_intervention=active_policy_int,
            baseline_intervention=base_scope_int.model_copy(update={"semester_count": eff_terms}),
            ruleset=m2_ruleset,
            weights=m2_weights,
            semester_count=eff_terms,
            replications=min(8, max(2, active_policy_int.replications)),
            base_seed=query_spec.seed,
            baseline_scenario_id="query_retention_baseline",
            policy_scenario_id="query_retention_policy",
            program_university_map=prog_uni_map,
        )

    llm_panel: dict[str, Any] | None = None
    if req.execution_mode == "llm":
        llm_panel = run_llm_applicant_panel(
            query_spec=query_spec,
            candidates=cohort.candidates,
            programs=programs,
            target_program_ids=set(analytics["target_program_ids"]),
            intervention=active_policy_int,
            sample_size=req.llm_sample_size,
            seed=query_spec.seed,
            model=req.model,
            max_agents_per_run=service.settings.max_agents_per_run,
        )
        if llm_panel.get("completed_agents", 0) == 0:
            errors = [a.get("error") for a in (llm_panel.get("agents") or []) if a.get("error")]
            raise unavailable(
                "university_llm_failed",
                errors[0] if errors else "Live LLM applicant panel failed to produce any valid responses.",
            )
    elif req.execution_mode == "local_qlora" and qlora_spec and qlora_spec[0]:
        try:
            llm_panel = run_local_qlora_applicant_panel(
                query_spec=query_spec,
                candidates=cohort.candidates,
                programs=programs,
                target_program_ids=set(analytics["target_program_ids"]),
                intervention=active_policy_int,
                adapter_dir=str(qlora_spec[0]),
                base_model=qlora_spec[1],
                temperature=qlora_spec[2],
                sample_size=req.llm_sample_size,
                seed=query_spec.seed,
                max_agents_per_run=service.settings.max_agents_per_run,
                model=req.model or f"qlora/{qlora_spec[0].parent.name}",
            )
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            raise unavailable("university_qlora_failed", str(exc)) from exc
        if llm_panel.get("completed_agents", 0) == 0:
            raise unavailable("university_qlora_failed", "Local QLoRA produced no applicant decisions.")

    summary = summarize_university_query(
        query_spec,
        analytics,
        elasticity_range=elasticity_range,
        variant_summaries=variant_summaries,
        sweep_rows=sweep_rows,
        university_comparison=university_comparison,
        llm_panel=llm_panel,
        allow_llm=(req.execution_mode == "llm"),
        model=req.model,
    )

    eff_model = (
        (req.model or "openai/gpt-4o-mini")
        if req.execution_mode == "llm"
        else (req.model or f"qlora/{qlora_spec[0].parent.name}")
        if req.execution_mode == "local_qlora" and qlora_spec and qlora_spec[0]
        else None
    )
    req_payload = req.model_dump(mode="json")
    result_payload = {
        "analytics": analytics,
        "elasticity_range": elasticity_range,
        "variants": variant_summaries,
        "sweep_rows": sweep_rows,
        "comparison": comparison.model_dump(mode="json"),
        "university_comparison": university_comparison.model_dump(mode="json") if university_comparison is not None else None,
        "llm_panel": llm_panel,
        "catalog_meta": catalog_meta,
    }
    result_sha256 = canonical_hash({
        "query_spec": query_spec.model_dump(mode="json"),
        "policy_result_sha256": policy_result.manifest.result_sha256,
        "baseline_result_sha256": baseline_result.manifest.result_sha256,
        "analytics": analytics,
        "llm_panel": llm_panel,
    })
    score_prov = (cohort.field_provenance.get("scores") or cohort.field_provenance.get("all_attributes") or {})
    manifest = {
        "engine_version": policy_result.manifest.engine_version,
        "execution_mode": req.execution_mode,
        "model": eff_model,
        "llm_sample_size": req.llm_sample_size if req.execution_mode == "llm" else None,
        "compiler_source": compiler_source,
        "catalog_source": catalog_meta["catalog_source"],
        "snapshot_id": catalog_meta.get("snapshot_id"),
        "admission_year": catalog_meta.get("admission_year"),
        "temporal_mode": catalog_meta.get("temporal_mode"),
        "as_of_year": catalog_meta.get("as_of_year"),
        "strict_temporal": catalog_meta.get("strict_temporal", req.strict_temporal),
        "rank_cutoff_year": catalog_meta.get("rank_cutoff_year"),
        "tuition_cutoff_year": catalog_meta.get("tuition_cutoff_year"),
        "future_leakage_prevented": catalog_meta.get("future_leakage_prevented", False),
        "quota_scale_factor": quota_scale_factor,
        "unrepresented_open_programs": scaling_stats["unrepresented_open_programs"],
        "seat_allocation_method": scaling_stats["seat_allocation_method"],
        "cohort_source": cohort.demographic_source,
        "candidate_source": "candidate_v2" if cv2_cohort is not None else "cohort_synth",
        "candidate_v2_run_id": req.candidate_v2_run_id,
        "candidate_v2_method": req.candidate_v2_method if cv2_cohort is not None else None,
        "cohort_score_source": score_prov.get("source"),
        "cohort_cdf_exam_year": score_prov.get("cdf_exam_year"),
        "cohort_size": len(cohort.candidates),
        "seed": query_spec.seed,
        "elasticity_preset": pref_cfg.elasticity_preset,
        "preference_model": pref_cfg.model_dump(mode="json"),
        "rivals_fixed": not bool(query_spec.levers.rival_response_enabled),
        "rivals_mode": "strategic_response" if query_spec.levers.rival_response_enabled else "fixed",
        "osym_verified": ruleset.osym_verified,
        "coefficients_calibrated": pref_cfg.coefficients_calibrated,
        "disclaimer": ruleset.disclosure_banner(),
        "result_sha256": result_sha256,
    }

    run_id = new_id("uquery")
    created_at = utc_now()
    record = {
        "run_id": run_id,
        "prompt": query_spec.original_prompt,
        "intent": query_spec.intent,
        "snapshot_id": eff_snapshot,
        "focus_university_id": query_spec.focus_university_id,
        "request_hash": canonical_hash(req_payload),
        "result_sha256": result_sha256,
        "osym_verified": ruleset.osym_verified,
        "coefficients_calibrated": pref_cfg.coefficients_calibrated,
        "query_spec": query_spec.model_dump(mode="json"),
        "request": req_payload,
        "result": result_payload,
        "summary": summary,
        "detailed_statistics": summary["detailed_statistics"],
        "manifest": manifest,
        "created_at": created_at,
    }
    service.db.insert_university_query_run(record)
    return {
        "run_id": run_id,
        "prompt": query_spec.original_prompt,
        "intent": query_spec.intent,
        "snapshot_id": eff_snapshot,
        "focus_university_id": query_spec.focus_university_id,
        "focus_university_name": query_spec.focus_university_name,
        "osym_verified": ruleset.osym_verified,
        "coefficients_calibrated": pref_cfg.coefficients_calibrated,
        "result_sha256": result_sha256,
        "created_at": created_at,
        "query_spec": record["query_spec"],
        "summary": summary,
        "detailed_statistics": record["detailed_statistics"],
        "result": result_payload,
        "manifest": manifest,
    }


def list_university_query_runs_workbench(service: NationalService) -> dict[str, Any]:
    rows = service.db.university_query_runs()
    return {"items": rows, "total": len(rows)}


def get_university_query_run_workbench(service: NationalService, run_id: str) -> dict[str, Any]:
    row = service.db.university_query_run(run_id)
    if row is None:
        raise not_found("unknown_university_query_run", f"No university query run '{run_id}'.")
    return row


def _resolve_scenario_and_intervention(
    scenario_id: str | None,
    explicit: UniversityPolicyIntervention | None,
) -> tuple[ScenarioConfig | None, UniversityPolicyIntervention]:
    scenario: ScenarioConfig | None = None
    if scenario_id:
        try:
            scenario = get_scenario(scenario_id)
        except KeyError as exc:
            raise not_found("scenario_not_found", str(exc)) from exc
        base_int = scenario.university_intervention or UniversityPolicyIntervention()
    else:
        base_int = UniversityPolicyIntervention()

    if explicit is not None:
        return scenario, explicit
    return scenario, base_int


def placement_programs_catalog() -> dict[str, Any]:
    """Return the built-in hypothetical demo placement programs and score metadata."""
    programs = build_standalone_demo_programs()
    ruleset = PlacementRuleset()
    return {
        "osym_verified": ruleset.osym_verified,
        "rule_fidelity": ruleset.rule_fidelity,
        "disclaimer": ruleset.disclosure_banner(),
        "score_types": ["SAY", "EA", "SÖZ", "DİL", "TYT"],
        "rank_thresholds": ruleset.rank_thresholds,
        "programs": [p.model_dump(mode="json") for p in programs],
    }


def _resolve_candidate_v2_cohort(
    service: NationalService,
    run_id: str,
    *,
    method: Literal["method_a", "method_b"] = "method_a",
    subset_policy: Literal["require_complete", "declared_paired_subset"] = "require_complete",
    strict_diploma: bool = False,
):
    """Build a CandidateCohort directly from a persisted Candidate V2 run using strict SerializedCandidateRowV2 validation."""
    from pydantic import ValidationError
    from societytwin.candidates.compatibility_v2 import serialized_v2_rows_to_placement_cohort

    row = service.db.candidate_v2_run(run_id, include_candidates=True)
    if row is None:
        raise not_found("unknown_candidate_v2_run", f"No candidate v2 run '{run_id}'.")
    raw_candidates = list(row.get("candidates") or [])
    if not raw_candidates:
        raise invalid("empty_candidate_v2_run", f"Candidate v2 run '{run_id}' contains no candidates.")

    req_meta = row.get("request") or {}
    run_manifest = row.get("manifest") or {}
    try:
        return serialized_v2_rows_to_placement_cohort(
            raw_candidates,
            run_id=run_id,
            method=method,
            subset_policy=subset_policy,
            strict_diploma=strict_diploma,
            seed=int(row.get("seed") or 42),
            source_population_id=req_meta.get("population_id"),
            run_manifest=run_manifest,
        )
    except ValidationError as exc:
        raise invalid(
            "malformed_candidate_v2_record",
            f"Malformed Candidate V2 record in run '{run_id}': {exc.errors()[0].get('msg', str(exc))}",
        ) from exc
    except ValueError as exc:
        msg = str(exc)
        code = "incomplete_method_b_coverage" if "Incomplete Method B coverage" in msg else "malformed_candidate_v2_record"
        raise invalid(code, msg) from exc


def _resolve_candidate_cohort(
    service: NationalService,
    population_id: str | None,
    programs: list[ProgramOffering],
    cohort_size: int,
    seed: int,
    *,
    empirical_priors: bool = False,
    populate_initial_preferences: bool = True,
    exam_year: int | None = None,
    use_ankara_od_flows: bool = False,
):
    if population_id:
        loaded = service._load(population_id)
        try:
            return build_tuik_anchored_candidates(
                loaded,
                programs,
                sample_size=cohort_size,
                seed=seed,
                empirical_priors=empirical_priors,
                populate_initial_preferences=populate_initial_preferences,
                exam_year=exam_year,
                use_ankara_od_flows=use_ankara_od_flows,
            )
        except ValueError as exc:
            raise invalid("insufficient_cohort", str(exc)) from exc
    return build_standalone_test_cohort(
        programs,
        size=cohort_size,
        seed=seed,
        empirical_priors=empirical_priors,
        populate_initial_preferences=populate_initial_preferences,
        exam_year=exam_year,
    )


def _placement_catalog(service: NationalService, req: PlacementRunRequest) -> tuple[list[ProgramOffering], dict[str, Any], dict[str, Any]]:
    """Programs for a placement run: a registry snapshot (with temporal guards & university filter) or the demo catalogue."""
    if not req.snapshot_id and req.admission_year is None and req.as_of_year is None and not req.strict_temporal:
        if req.university_keys is not None:
            raise invalid("snapshot_required", "admission_year and university_keys need a registry snapshot_id.")
        programs = build_standalone_demo_programs()
        meta = {
            "catalog_source": "standalone_demo_catalog",
            "snapshot_id": None,
            "admission_year": 2025,
            "temporal_mode": "ex_post_snapshot",
            "as_of_year": 2025,
            "strict_temporal": False,
            "future_leakage_prevented": False,
            "programs_loaded": len(programs),
            "quota_scale_factor": 1.0,
        }
        scaling_stats = {"unrepresented_open_programs": 0, "seat_allocation_method": "unscaled"}
        return programs, meta, scaling_stats

    if not req.snapshot_id and (req.university_keys is not None or req.admission_year is not None):
        raise invalid("snapshot_required", "admission_year and university_keys need a registry snapshot_id.")

    programs, meta = resolve_university_catalog(
        service,
        snapshot_id=req.snapshot_id,
        admission_year=req.admission_year,
        as_of_year=req.as_of_year,
        strict_temporal=req.strict_temporal,
    )
    meta = {k: v for k, v in meta.items() if k != "programs"}
    if req.university_keys is not None:
        wanted = set(req.university_keys)
        known = {p.university_id for p in programs}
        unknown = sorted(wanted - known)
        if unknown:
            raise invalid("unknown_university", f"University keys not in snapshot '{req.snapshot_id}': {unknown[:5]}")
        programs = [p for p in programs if p.university_id in wanted]
        meta["university_keys"] = sorted(wanted)
        meta["programs_after_university_filter"] = len(programs)
    if not any(p.status == "open" and p.capacity > 0 for p in programs):
        raise invalid("no_open_programs", "No selected program has a reported quota for this admission year.")

    should_scale = req.scale_quotas_to_cohort if req.scale_quotas_to_cohort is not None else (req.university_keys is None)
    if should_scale:
        overrides = (req.intervention.program_capacity_overrides if req.intervention else None) or None
        programs, factor, scaling_stats = _scale_quotas_with_stats(programs, req.cohort_size, overrides)
    else:
        factor = 1.0
        scaling_stats = {"unrepresented_open_programs": 0, "seat_allocation_method": "unscaled"}
    meta["quota_scale_factor"] = factor
    return programs, meta, scaling_stats


def _cohort_payload(cohort) -> dict[str, Any]:
    """The synthetic applicants a run used, so explorers can show profiles and preferences next to outcomes."""
    from societytwin.national.geography import UnknownProvince, province

    def _province_name(code: str | None) -> str | None:
        if not code:
            return None
        try:
            return province(code).name
        except UnknownProvince:
            return None

    return {
        "cohort_id": cohort.cohort_id,
        "demographic_source": cohort.demographic_source,
        "source_population_id": cohort.source_population_id,
        "seed": cohort.seed,
        "field_provenance": cohort.field_provenance,
        "data_kind": "synthetic",
        "candidates": [
            {
                "candidate_id": c.candidate_id,
                "age": c.age,
                "sex": c.sex,
                "education_level": c.education_level,
                "province_code": c.province_code,
                "province_name": _province_name(c.province_code),
                "diploma_eligible": c.diploma_eligible,
                "scores": c.scores,
                "raw_scores": c.raw_scores,
                "ranks": c.ranks,
                "obp_contribution": c.obp_contribution,
                "income_band": c.income_band,
                "liquid_budget": c.liquid_budget,
                "max_affordable_tuition": c.max_affordable_tuition,
                "need_aid_grant": c.need_aid_grant,
                "preferences": list(c.preferences),
                "field_provenance": dict(c.field_provenance),
            }
            for c in cohort.candidates
        ],
    }


def _bind_and_validate_cv2_snapshot(
    service: NationalService,
    cv2_cohort,
    requested_snapshot_id: str | None,
    requested_admission_year: int | None,
) -> tuple[str | None, int | None]:
    """Validate snapshot compatibility between a persisted Candidate V2 run and placement catalog."""
    cv2_meta = (cv2_cohort.field_provenance or {}).get("candidate_v2") or {}
    bound_snap = cv2_meta.get("snapshot_id")
    bound_cycle = cv2_meta.get("reference_cycle")
    if requested_snapshot_id and bound_snap and requested_snapshot_id != bound_snap:
        raise invalid(
            "candidate_v2_snapshot_mismatch",
            f"Candidate V2 run '{cv2_meta.get('run_id')}' was generated against snapshot '{bound_snap}', "
            f"cannot evaluate fixed codes against mismatched snapshot '{requested_snapshot_id}'.",
        )
    eff_snap = requested_snapshot_id
    eff_year = requested_admission_year
    if eff_snap is None and bound_snap:
        # Auto-bind when the bound snapshot is registered locally; allow standalone demo catalog in unit fixtures
        try:
            known = {s["snapshot_id"] for s in (service.list_university_registry_snapshots().get("items") or [])}
        except Exception:
            known = set()
        if bound_snap in known:
            eff_snap = bound_snap
            if eff_year is None and isinstance(bound_cycle, int):
                eff_year = bound_cycle
    return eff_snap, eff_year


def run_placement_workbench(service: NationalService, req: PlacementRunRequest) -> dict[str, Any]:
    """Execute Milestone 1 central placement (with optional baseline comparison) and persist it."""
    scenario, intervention = _resolve_scenario_and_intervention(req.scenario_id, req.intervention)
    cv2_cohort = (
        _resolve_candidate_v2_cohort(
            service,
            req.candidate_v2_run_id,
            method=req.candidate_v2_method,
            subset_policy=req.subset_policy,
            strict_diploma=req.strict_v2_diploma,
        )
        if req.candidate_v2_run_id
        else None
    )

    # Resolve & enforce explicit preference model identity (fixed submitted lists vs regenerated preference model)
    eff_pref_mode = req.preference_mode
    eff_pref_cfg = req.preference_config
    if eff_pref_mode == "fixed_list" and eff_pref_cfg is not None and eff_pref_cfg.enabled:
        raise invalid(
            "conflicting_preference_mode",
            "preference_mode='fixed_list' cannot be combined with an enabled preference_config.",
        )
    if eff_pref_mode == "regenerate_preference_model":
        if eff_pref_cfg is None:
            eff_pref_cfg = preset_preference_config("medium")
        elif not eff_pref_cfg.enabled:
            eff_pref_cfg = eff_pref_cfg.model_copy(update={"enabled": True})
    elif eff_pref_cfg is not None and eff_pref_cfg.enabled:
        eff_pref_mode = "regenerate_preference_model"
    else:
        eff_pref_mode = "fixed_list"
        eff_pref_cfg = None

    if cv2_cohort is not None:
        bound_snap, bound_year = _bind_and_validate_cv2_snapshot(
            service, cv2_cohort, req.snapshot_id, req.admission_year
        )
        eff_req = req.model_copy(
            update={
                "snapshot_id": bound_snap,
                "admission_year": bound_year,
                "cohort_size": max(20, len(cv2_cohort.candidates)),
            }
        )
        # Enforce Candidate V2 annual budget / tuition ceilings on paid choices when caller did not override intervention
        if req.intervention is None and req.scenario_id is None:
            if any(c.max_affordable_tuition is not None or c.liquid_budget is not None for c in cv2_cohort.candidates):
                intervention = intervention.model_copy(update={"affordability_filter_mode": "hard_exclude"})
    else:
        eff_req = req

    programs, catalog_meta, scaling_stats = _placement_catalog(service, eff_req)
    quota_scale_factor = float(catalog_meta.get("quota_scale_factor", 1.0))
    use_empirical_priors = bool(eff_req.snapshot_id or len(programs) > 30)
    cohort_exam_year = (
        catalog_meta.get("as_of_year")
        if catalog_meta.get("future_leakage_prevented") or eff_req.as_of_year is not None
        else catalog_meta.get("admission_year")
    )
    ruleset = req.ruleset
    if ruleset is None and req.ruleset_preset == "osym_2026_draft":
        yaml_path = Path(service.settings.repo_root) / "data" / "empirical_data" / "osym_ruleset" / "osym_kilavuz_ruleset_verified.yaml"
        if not yaml_path.is_file():
            raise unavailable(
                "osym_ruleset_unavailable",
                f"Requested ruleset_preset='osym_2026_draft', but {yaml_path} is not present.",
            )
        ruleset = PlacementRuleset.from_osym_yaml(yaml_path)
    if ruleset is None:
        ruleset = PlacementRuleset()
    if cv2_cohort is not None:
        cohort = cv2_cohort
    else:
        cohort = _resolve_candidate_cohort(
            service,
            req.population_id,
            programs,
            req.cohort_size,
            req.seed,
            empirical_priors=use_empirical_priors,
            exam_year=cohort_exam_year,
            use_ankara_od_flows=req.use_ankara_od_flows,
        )

    policy_result = run_placement(
        candidates=cohort.candidates,
        programs=programs,
        ruleset=ruleset,
        intervention=intervention,
        scenario=scenario,
        seed=req.seed,
        preference_config=eff_pref_cfg,
    )

    comparison_dict: dict[str, Any] | None = None
    if req.compare_baseline:
        base_intervention = (
            UniversityPolicyIntervention(affordability_filter_mode=intervention.affordability_filter_mode)
            if cv2_cohort is not None
            else UniversityPolicyIntervention()
        )
        baseline_result = run_placement(
            candidates=cohort.candidates,
            programs=programs,
            ruleset=ruleset,
            intervention=base_intervention,
            scenario=None,
            seed=req.seed,
            preference_config=eff_pref_cfg,
        )
        comp = compare_placement_scenarios(baseline_result, policy_result)
        comparison_dict = comp.model_dump(mode="json")
        summary = summarize_placement_comparison(comp)
    else:
        summary = summarize_placement_result(policy_result)

    handoff = placement_result_to_student_cohort(policy_result, cohort, programs)
    score_prov = (cohort.field_provenance.get("scores") or cohort.field_provenance.get("all_attributes") or {})
    imeta = (policy_result.aggregate_metrics or {}).get("intervention_metadata") or {}
    pref_origin = (
        f"candidate_v2:{req.candidate_v2_method}"
        if (req.candidate_v2_run_id and eff_pref_mode == "fixed_list")
        else ("placement_behavioral_logit" if eff_pref_mode == "regenerate_preference_model" else "cohort_synth_initial")
    )
    model_identity = {
        "preference_mode": eff_pref_mode,
        "preference_origin": pref_origin,
        "preference_lists_regenerated": bool(imeta.get("preference_lists_regenerated", False)),
        "submitted_preferences_sha256": imeta.get("submitted_preferences_sha256"),
        "consumed_preferences_sha256": imeta.get("consumed_preferences_sha256"),
        "snapshot_id": catalog_meta.get("snapshot_id"),
        "candidate_v2_bound_snapshot_id": ((cohort.field_provenance or {}).get("candidate_v2") or {}).get("snapshot_id"),
        "candidate_v2_catalog_sha256": ((cohort.field_provenance or {}).get("candidate_v2") or {}).get("catalog_sha256"),
        "candidate_v2_guide_sha256": ((cohort.field_provenance or {}).get("candidate_v2") or {}).get("guide_sha256"),
    }
    result_payload = {
        "placement_result": policy_result.model_dump(mode="json"),
        "comparison": comparison_dict,
        "handoff": handoff,
        "model_identity": model_identity,
        "demographic_source": cohort.demographic_source,
        "candidate_source": "candidate_v2" if req.candidate_v2_run_id else "cohort_synth",
        "candidate_v2_run_id": req.candidate_v2_run_id,
        "candidate_v2_method": req.candidate_v2_method if req.candidate_v2_run_id else None,
        "admitted_count": handoff["student_count"],
        "catalog_meta": catalog_meta,
        "catalog": catalog_meta,
        "cohort": _cohort_payload(cohort),
        "quota_scale_factor": quota_scale_factor,
        "unrepresented_open_programs": scaling_stats["unrepresented_open_programs"],
        "seat_allocation_method": scaling_stats["seat_allocation_method"],
        "cohort_cdf_exam_year": score_prov.get("cdf_exam_year"),
    }

    req_payload = req.model_dump(mode="json")
    run_id = new_id("uplace")
    created_at = utc_now()
    record = {
        "run_id": run_id,
        "scenario_id": req.scenario_id,
        "population_id": req.population_id,
        "request_hash": canonical_hash(req_payload),
        "result_sha256": policy_result.manifest.result_sha256,
        "osym_verified": policy_result.manifest.osym_verified,
        "request": req_payload,
        "result": result_payload,
        "summary": summary,
        "created_at": created_at,
    }
    service.db.insert_placement_run(record)
    return {
        "run_id": run_id,
        "scenario_id": req.scenario_id,
        "population_id": req.population_id,
        "osym_verified": policy_result.manifest.osym_verified,
        "rule_fidelity": policy_result.manifest.rule_fidelity,
        "disclaimer": policy_result.manifest.disclaimer,
        "result_sha256": policy_result.manifest.result_sha256,
        "created_at": created_at,
        "summary": summary,
        "result": result_payload,
    }


def list_placement_runs_workbench(service: NationalService) -> dict[str, Any]:
    rows = service.db.placement_runs()
    return {"items": rows, "total": len(rows)}


def get_placement_run_workbench(service: NationalService, run_id: str) -> dict[str, Any]:
    row = service.db.placement_run(run_id)
    if row is None:
        raise not_found("unknown_placement_run", f"No placement run '{run_id}'.")
    summary_disc = (row.get("summary") or {}).get("disclaimer")
    row.setdefault("disclaimer", summary_disc or PlacementRuleset().disclosure_banner())
    return row


def compare_placement_runs_workbench(service: NationalService, req: PlacementCompareRequest) -> dict[str, Any]:
    base_row = get_placement_run_workbench(service, req.baseline_run_id)
    pol_row = get_placement_run_workbench(service, req.policy_run_id)
    base_cv2 = (base_row["result"].get("candidate_v2_run_id"), base_row["result"].get("candidate_v2_method"))
    pol_cv2 = (pol_row["result"].get("candidate_v2_run_id"), pol_row["result"].get("candidate_v2_method"))
    if base_cv2 != pol_cv2:
        raise conflict(
            "cohort_mismatch",
            f"Candidate V2 cohort mismatch between baseline {base_cv2} and policy {pol_cv2}.",
        )
    base_res = PlacementResult.model_validate(base_row["result"]["placement_result"])
    pol_res = PlacementResult.model_validate(pol_row["result"]["placement_result"])
    try:
        comp = compare_placement_scenarios(base_res, pol_res)
    except ComparisonMismatchError as exc:
        raise conflict("cohort_mismatch", str(exc)) from exc
    return {
        "baseline_run_id": req.baseline_run_id,
        "policy_run_id": req.policy_run_id,
        "comparison": comp.model_dump(mode="json"),
        "summary": summarize_placement_comparison(comp),
    }


def _resolve_university_cohort(
    service: NationalService,
    placement_run_id: str | None,
    cohort_size: int,
    seed: int,
):
    if placement_run_id:
        place_row = get_placement_run_workbench(service, placement_run_id)
        handoff = place_row["result"]["handoff"]
        if not handoff.get("students"):
            raise invalid("empty_placement_handoff", f"Placement run '{placement_run_id}' has 0 admitted students.")
        return student_cohort_from_placement_handoff(handoff, seed=seed)
    return build_synthetic_university_cohort(size=cohort_size, seed=seed)


def run_university_workbench(service: NationalService, req: UniversityRunRequest) -> dict[str, Any]:
    """Execute Milestone 2 multi-semester policy simulation (with optional CRN comparison) and persist it."""
    _, intervention = _resolve_scenario_and_intervention(req.scenario_id, req.intervention)
    eff_semesters = req.semester_count if req.semester_count is not None else intervention.semester_count
    eff_replications = req.replications if req.replications is not None else (intervention.replications if req.compare_baseline else 1)
    eff_replications = min(eff_replications, 100)

    students, courses = _resolve_university_cohort(service, req.placement_run_id, req.cohort_size, req.seed)
    ruleset = req.ruleset or UniversityRuleset()
    weights = req.weights or UtilityWeights()

    single_result = run_university_simulation(
        students=students,
        courses=courses,
        ruleset=ruleset,
        weights=weights,
        intervention=intervention,
        scenario_id=req.scenario_id,
        semester_count=eff_semesters,
        seed=req.seed,
        record_decisions=False,
    )

    comparison_dict: dict[str, Any] | None = None
    if req.compare_baseline:
        comp = run_replicated_university_experiment(
            students=students,
            courses=courses,
            policy_intervention=intervention,
            baseline_intervention=UniversityPolicyIntervention(semester_count=eff_semesters),
            ruleset=ruleset,
            weights=weights,
            semester_count=eff_semesters,
            replications=max(1, eff_replications),
            base_seed=req.seed,
            baseline_scenario_id=f"{req.scenario_id or 'university'}_baseline",
            policy_scenario_id=req.scenario_id or "policy",
        )
        comparison_dict = comp.model_dump(mode="json")
        summary = summarize_university_comparison(comp)
    else:
        summary = summarize_university_result(single_result)

    # Compact per-student tail inside result_json to keep SQLite rows fast and crisp for UI
    single_dump = single_result.model_dump(mode="json")
    single_dump["final_students"] = single_dump["final_students"][:150]

    req_payload = req.model_dump(mode="json")
    run_id = new_id("univ")
    created_at = utc_now()
    record = {
        "run_id": run_id,
        "scenario_id": req.scenario_id,
        "placement_run_id": req.placement_run_id,
        "request_hash": canonical_hash(req_payload),
        "result_sha256": single_result.manifest.result_sha256,
        "osym_verified": single_result.manifest.osym_verified,
        "coefficients_calibrated": single_result.manifest.coefficients_calibrated,
        "request": req_payload,
        "result": single_dump,
        "comparison": comparison_dict,
        "summary": summary,
        "created_at": created_at,
    }
    service.db.insert_university_run(record)
    return {
        "run_id": run_id,
        "scenario_id": req.scenario_id,
        "placement_run_id": req.placement_run_id,
        "osym_verified": single_result.manifest.osym_verified,
        "coefficients_calibrated": single_result.manifest.coefficients_calibrated,
        "disclaimer": single_result.manifest.disclaimer,
        "result_sha256": single_result.manifest.result_sha256,
        "created_at": created_at,
        "summary": summary,
        "result": single_dump,
        "comparison": comparison_dict,
    }


def list_university_runs_workbench(service: NationalService) -> dict[str, Any]:
    rows = service.db.university_runs()
    return {"items": rows, "total": len(rows)}


def get_university_run_workbench(service: NationalService, run_id: str) -> dict[str, Any]:
    row = service.db.university_run(run_id)
    if row is None:
        raise not_found("unknown_university_run", f"No university simulation run '{run_id}'.")
    comp_disc = (row.get("comparison") or {}).get("disclaimer")
    summary_disc = (row.get("summary") or {}).get("disclaimer")
    row.setdefault("disclaimer", comp_disc or summary_disc or UniversityRuleset().disclosure_banner())
    return row


def run_university_sweep_workbench(service: NationalService, req: UniversitySweepRequest) -> dict[str, Any]:
    students, courses = _resolve_university_cohort(service, req.placement_run_id, req.cohort_size, req.seed)
    rows = run_tuition_sensitivity_sweep(
        students=students,
        courses=courses,
        tuition_pcts=tuple(req.tuition_pcts),
        aid_budget_pct=req.aid_budget_pct,
        semester_count=req.semester_count,
        replications=req.replications,
        base_seed=req.seed,
    )
    rules = UniversityRuleset()
    return {
        "placement_run_id": req.placement_run_id,
        "cohort_size": len(students),
        "semester_count": req.semester_count,
        "replications": req.replications,
        "osym_verified": rules.osym_verified,
        "coefficients_calibrated": rules.coefficients_calibrated,
        "disclaimer": rules.disclosure_banner(),
        "rows": rows,
    }


def calibrate_university_workbench(service: NationalService, req: UniversityCalibrateRequest) -> dict[str, Any]:
    """Run ex-ante SMM parameter calibration on an imported university SQLite snapshot."""
    from scenarios.placement.calibration import calibrate_preference_smm

    loaded = service._load(req.population_id) if req.population_id else None
    cv2_cohort = (
        _resolve_candidate_v2_cohort(service, req.candidate_v2_run_id, method=req.candidate_v2_method)
        if req.candidate_v2_run_id
        else None
    )
    if cv2_cohort is not None:
        _bind_and_validate_cv2_snapshot(service, cv2_cohort, req.snapshot_id, None)
    cv2_candidates = cv2_cohort.candidates if cv2_cohort is not None else None
    ev_dir = service.settings.repo_root / "data" / "raw" / "university" / "osym" / "evidence"
    try:
        res = calibrate_preference_smm(
            service.resolve_university_db_path(req.snapshot_id),
            req.snapshot_id,
            req.train_years,
            cohort_size=req.cohort_size,
            seed=req.seed,
            loaded_population=loaded,
            use_ankara_od_flows=req.use_ankara_od_flows,
            max_evals=req.max_evals,
            evidence_dir=ev_dir if ev_dir.is_dir() else None,
            candidate_records=cv2_candidates,
            allow_cross_year_cohort_transfer=req.allow_cross_year_cohort_transfer,
        )
    except ValueError as exc:
        raise invalid("invalid_temporal_or_calibration_config", str(exc)) from exc
    return {
        "snapshot_id": req.snapshot_id,
        "candidate_source": "candidate_v2" if req.candidate_v2_run_id else "cohort_synth",
        "candidate_v2_run_id": req.candidate_v2_run_id,
        "candidate_v2_method": req.candidate_v2_method if req.candidate_v2_run_id else None,
        "model_identity": {
            "preference_mode": "regenerated_behavioral_model",
            "preference_origin": "placement_behavioral_logit_smm",
            "Note": "SMM fits aggregate PreferenceModelConfig parameters; fixed Candidate V2 lists are not optimized here.",
        },
        "calibrated_config": res["calibrated_config"].model_dump(mode="json"),
        "parameter_estimates": res["parameter_estimates"],
        "parameter_se": res["parameter_se"],
        "parameter_se_metadata": res.get("parameter_se_metadata"),
        "smm_diagnostics": res["smm_diagnostics"],
    }


def backtest_university_workbench(service: NationalService, req: UniversityBacktestRequest) -> dict[str, Any]:
    """Run strict ex-ante walk-forward placement backtest with Split Conformal intervals."""
    from scenarios.placement.calibration import backtest_university_placement

    if req.calibration_year >= req.test_year:
        raise invalid(
            "invalid_temporal_split",
            f"calibration_year ({req.calibration_year}) must precede test_year ({req.test_year}).",
        )
    loaded = service._load(req.population_id) if req.population_id else None
    cv2_cohort = (
        _resolve_candidate_v2_cohort(service, req.candidate_v2_run_id, method=req.candidate_v2_method)
        if req.candidate_v2_run_id
        else None
    )
    if cv2_cohort is not None:
        _bind_and_validate_cv2_snapshot(service, cv2_cohort, req.snapshot_id, None)
    cv2_candidates = cv2_cohort.candidates if cv2_cohort is not None else None
    ev_dir = service.settings.repo_root / "data" / "raw" / "university" / "osym" / "evidence"
    try:
        out = backtest_university_placement(
            service.resolve_university_db_path(req.snapshot_id),
            req.snapshot_id,
            train_years=req.train_years,
            calibration_year=req.calibration_year,
            test_year=req.test_year,
            config=req.preference_config,
            cohort_size=req.cohort_size,
            seed=req.seed,
            alpha=req.alpha,
            loaded_population=loaded,
            use_ankara_od_flows=req.use_ankara_od_flows,
            calibrate_if_missing=req.calibrate_if_missing,
            max_evals=req.max_evals,
            evidence_dir=ev_dir if ev_dir.is_dir() else None,
            candidate_records=cv2_candidates,
            preference_mode=req.preference_mode,
            allow_cross_year_cohort_transfer=req.allow_cross_year_cohort_transfer,
            forecast_offset=req.forecast_offset,
            forecast_limit=req.forecast_limit,
        )
    except ValueError as exc:
        raise invalid("invalid_temporal_split", str(exc)) from exc
    out["candidate_v2_run_id"] = req.candidate_v2_run_id
    out["candidate_v2_method"] = req.candidate_v2_method if req.candidate_v2_run_id else None
    return out


def backtest_demographics_workbench(service: NationalService, req: DemographicForecastBacktestRequest) -> dict[str, Any]:
    """Run ex-ante TÜİK cohort-component + CQR quantile backtest against held-out census targets."""
    from societytwin.forecasting.cqr import forecast_tuik_demographics_backtest

    if not (req.train_end_year < req.calibration_year < req.test_year):
        raise invalid(
            "invalid_temporal_split",
            "Require train_end_year < calibration_year < test_year for ex-ante demographic backtesting.",
        )
    try:
        return forecast_tuik_demographics_backtest(
            service.settings.tuik_package_dir,
            train_end_year=req.train_end_year,
            calibration_year=req.calibration_year,
            test_year=req.test_year,
            alpha=req.alpha,
            ridge_alpha=req.ridge_alpha,
            model_backend=req.model_backend,
        )
    except ValueError as exc:
        raise invalid("insufficient_forecast_history", str(exc)) from exc


def evaluate_behavioral_gates_workbench(service: NationalService, req: BehavioralGatesRequest) -> dict[str, Any]:
    """Evaluate Phase 4 automated behavioral, bias-ablation, and calibration pre-publish gates."""
    from societytwin.validation.gates import GateThresholds, evaluate_behavioral_validation_gates

    thresholds = GateThresholds(
        min_law4736_adherence=req.min_law4736_adherence,
        min_missing_field_abstention=req.min_missing_field_abstention,
        max_paraphrase_shift=req.max_paraphrase_shift,
        max_paraphrase_tvd=req.max_paraphrase_tvd,
        max_district_ablation_tvd=req.max_district_ablation_tvd,
        max_district_ablation_jsd=req.max_district_ablation_jsd,
        max_ece=req.max_ece,
        max_brier=req.max_brier,
        conformal_alpha=req.conformal_alpha,
        conformal_tolerance=req.conformal_tolerance,
        max_baseline_jsd=req.max_baseline_jsd,
        require_calibrated_declaration=req.require_calibrated_declaration,
    )
    report = evaluate_behavioral_validation_gates(
        adherence_records=req.adherence_records,
        paraphrase_distributions=req.paraphrase_distributions,
        baseline_distribution=req.baseline_distribution,
        ablated_distribution=req.ablated_distribution,
        option_ids=req.option_ids,
        predicted_probs=req.predicted_probs,
        target_indices=req.target_indices,
        empirical_option_probs=req.empirical_option_probs,
        calibrated_declared=req.calibrated_declared,
        conformal_y_true=req.conformal_y_true,
        conformal_lower=req.conformal_lower,
        conformal_upper=req.conformal_upper,
        conformal_alpha=req.conformal_alpha,
        three_engine_comparison=req.three_engine_comparison,
        baseline_members=req.baseline_members,
        baseline_primary_choices=req.baseline_primary_choices,
        tariff_change_pct=req.tariff_change_pct,
        thresholds=thresholds,
        require_all_gates=req.require_all_gates,
    )
    return report.to_dict()


def _resolve_retention_catalog(
    service: NationalService,
    snapshot_id: str | None,
) -> tuple[list[ProgramOffering] | None, float]:
    if not snapshot_id:
        return None, 1.0
    from scenarios.placement.models import catalog_fee_scale

    progs, _ = load_programs_from_sqlite_snapshot(service.resolve_university_db_path(snapshot_id), snapshot_id)
    return progs, catalog_fee_scale(progs)


def run_university_retention_calibrate_workbench(
    service: NationalService,
    req: UniversityRetentionCalibrateRequest,
) -> dict[str, Any]:
    from scenarios.university.calibration import calibrate_retention_utility_smm

    target_progs, fee_scale = _resolve_retention_catalog(service, req.snapshot_id)
    try:
        out = calibrate_retention_utility_smm(
            observed_targets=req.observed_targets,
            target_programs=target_progs,
            cohort_size=req.cohort_size,
            semester_count=req.semester_count,
            fee_scale=fee_scale,
            max_evals=req.max_evals,
            alpha=req.alpha,
            seed=req.seed,
        )
    except ValueError as exc:
        raise invalid("invalid_retention_calibration_request", str(exc)) from exc
    return {
        "snapshot_id": req.snapshot_id,
        "coefficients_calibrated": True,
        "empirical_panel_grounded": out["empirical_panel_grounded"],
        "calibration_basis": out["calibration_basis"],
        "calibrated_weights": out["calibrated_weights"].model_dump(mode="json"),
        "parameter_estimates": out["parameter_estimates"],
        "parameter_se": out["parameter_se"],
        "parameter_uncertainty_ci": out["parameter_uncertainty_ci"],
        "smm_diagnostics": out["smm_diagnostics"],
    }


def run_university_retention_backtest_workbench(
    service: NationalService,
    req: UniversityRetentionBacktestRequest,
) -> dict[str, Any]:
    from scenarios.university.calibration import backtest_university_retention

    target_progs, fee_scale = _resolve_retention_catalog(service, req.snapshot_id)
    try:
        out = backtest_university_retention(
            observed_targets=req.observed_targets,
            target_programs=target_progs,
            cohort_size=req.cohort_size,
            semester_count=req.semester_count,
            fee_scale=fee_scale,
            max_evals=req.max_evals,
            alpha=req.alpha,
            seed=req.seed,
        )
    except ValueError as exc:
        raise invalid("invalid_retention_backtest_request", str(exc)) from exc
    return {
        "snapshot_id": req.snapshot_id,
        "coefficients_calibrated": out["coefficients_calibrated"],
        "empirical_panel_grounded": out["empirical_panel_grounded"],
        "calibration_basis": out["calibration_basis"],
        "disclosure": out["disclosure"],
        "split_sizes": out["split_sizes"],
        "calibrated_weights": out["calibrated_weights"].model_dump(mode="json"),
        "calibration_summary": out["calibration_summary"],
        "conformal": out["conformal"],
    }


def register_prospective_forecast_workbench(
    service: NationalService,
    req: ProspectiveForecastRegisterRequest,
) -> dict[str, Any]:
    from societytwin.national.service import code_version
    from societytwin.validation.pre_registration import register_prospective_forecast

    db_path = Path(service.settings.state_dir) / "preregistration.sqlite3"
    commit = (code_version(service.settings.repo_root) or {}).get("commit")
    try:
        return register_prospective_forecast(
            db_path,
            domain=req.domain,
            as_of_year=req.as_of_year,
            target_year=req.target_year,
            model_id=req.model_id,
            model_version=req.model_version,
            hypothesis=req.hypothesis,
            metrics=[m.model_dump(mode="json") for m in req.metrics],
            code_commit=commit,
        )
    except ValueError as exc:
        raise invalid("invalid_preregistration_request", str(exc)) from exc


def list_prospective_forecasts_workbench(
    service: NationalService,
    *,
    domain: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    from societytwin.validation.pre_registration import list_prospective_forecasts

    db_path = Path(service.settings.state_dir) / "preregistration.sqlite3"
    return list_prospective_forecasts(db_path, domain=domain, status=status)


def score_prospective_forecast_workbench(
    service: NationalService,
    record_id: str,
    req: ProspectiveForecastScoreRequest,
) -> dict[str, Any]:
    from societytwin.validation.pre_registration import score_prospective_forecast

    db_path = Path(service.settings.state_dir) / "preregistration.sqlite3"
    try:
        return score_prospective_forecast(
            db_path,
            record_id,
            req.actuals,
            actuals_source=req.actuals_source,
        )
    except KeyError as exc:
        raise not_found("unknown_preregistration_record", str(exc)) from exc
    except ValueError as exc:
        raise invalid("invalid_preregistration_score", str(exc)) from exc


def get_project_confidence_scorecard_workbench(
    service: NationalService,
    *,
    population_id: str | None = None,
) -> dict[str, Any]:
    from societytwin.validation.scorecard import compute_project_confidence_scorecard

    return compute_project_confidence_scorecard(service, population_id=population_id)


def benchmark_candidate_v2_placement_workbench(
    service: NationalService,
    req: CandidateV2BenchmarkRequest,
) -> dict[str, Any]:
    """Run repeated-seed paired placement evaluation comparing Candidate V2 Method A vs Method B."""
    import hashlib
    import json
    import statistics

    run_row = service.db.candidate_v2_run(req.candidate_v2_run_id, include_candidates=False)
    if run_row is None:
        raise not_found("unknown_candidate_v2_run", f"No candidate v2 run '{req.candidate_v2_run_id}'.")
    run_summary = run_row.get("summary") or {}
    method_b_info = run_summary.get("method_b") or {}
    method_b_transport = str(method_b_info.get("transport") or "unknown")
    is_live_llm = method_b_transport == "live_llm_api" and int(method_b_info.get("actual_model_calls") or 0) > 0

    cohort_a_full = _resolve_candidate_v2_cohort(service, req.candidate_v2_run_id, method="method_a")
    total_cohort_size = len(cohort_a_full.candidates)

    subset_policy = "require_complete" if req.comparison_scope == "require_full_coverage" else "declared_paired_subset"
    cohort_b = _resolve_candidate_v2_cohort(
        service,
        req.candidate_v2_run_id,
        method="method_b",
        subset_policy=subset_policy,
    )
    paired_ids = [c.candidate_id for c in cohort_b.candidates]
    paired_id_set = set(paired_ids)
    if len(paired_id_set) < total_cohort_size and req.comparison_scope == "require_full_coverage":
        raise invalid(
            "incomplete_method_b_coverage",
            f"Full-cohort comparison blocked: Method B covers {len(paired_id_set)}/{total_cohort_size} candidates.",
        )

    # Restrict Method A to the exact same paired candidate IDs and order so both methods compete under common quotas
    cand_a_by_id = {c.candidate_id: c for c in cohort_a_full.candidates}
    paired_a_candidates = [cand_a_by_id[cid] for cid in paired_ids]
    paired_b_candidates = list(cohort_b.candidates)
    excluded_ids = [c.candidate_id for c in cohort_a_full.candidates if c.candidate_id not in paired_id_set]

    bound_snap, bound_year = _bind_and_validate_cv2_snapshot(
        service, cohort_a_full, req.snapshot_id, req.admission_year
    )
    place_req = PlacementRunRequest(
        snapshot_id=bound_snap,
        admission_year=bound_year,
        candidate_v2_run_id=req.candidate_v2_run_id,
        candidate_v2_method="method_a",
        cohort_size=max(20, len(paired_ids)),
        ruleset_preset=req.ruleset_preset,
        university_keys=req.university_keys,
        scale_quotas_to_cohort=req.scale_quotas_to_cohort,
    )
    programs, catalog_meta, _ = _placement_catalog(service, place_req)
    # If paired subset has < 20 rows (e.g. 10 Method B rows), rescale quotas directly to exact paired denominator
    should_scale = req.scale_quotas_to_cohort if req.scale_quotas_to_cohort is not None else (req.university_keys is None)
    if should_scale and len(paired_ids) < 20 and catalog_meta.get("catalog_source") != "standalone_demo_catalog":
        raw_programs, _ = resolve_university_catalog(
            service,
            snapshot_id=bound_snap,
            admission_year=bound_year,
        )
        programs, _, _ = _scale_quotas_with_stats(raw_programs, max(1, len(paired_ids)), None)

    ruleset = PlacementRuleset()
    if req.ruleset_preset == "osym_2026_draft":
        yaml_path = Path(service.settings.repo_root) / "data" / "empirical_data" / "osym_ruleset" / "osym_kilavuz_ruleset_verified.yaml"
        if not yaml_path.is_file():
            raise unavailable("osym_ruleset_unavailable", f"Missing {yaml_path}.")
        ruleset = PlacementRuleset.from_osym_yaml(yaml_path)

    intervention = (
        UniversityPolicyIntervention(affordability_filter_mode="hard_exclude")
        if any(c.max_affordable_tuition is not None or c.liquid_budget is not None for c in paired_a_candidates)
        else UniversityPolicyIntervention()
    )

    method_metrics: dict[str, list[dict[str, float]]] = {"method_a": [], "method_b": []}
    for s in req.seeds:
        for method_key, cands_seq in (("method_a", paired_a_candidates), ("method_b", paired_b_candidates)):
            res = run_placement(
                candidates=cands_seq,
                programs=programs,
                ruleset=ruleset,
                intervention=intervention,
                seed=s,
            )
            agg = res.aggregate_metrics
            method_metrics[method_key].append({
                "placement_rate": float(agg.get("placement_rate") or 0.0),
                "first_choice_rate": float(agg.get("first_choice_rate") or 0.0),
                "top_3_choice_rate": float(agg.get("top_3_choice_rate") or 0.0),
                "seat_utilization_rate": float(agg.get("seat_utilization_rate") or 0.0),
            })

    def _agg_method(rows: list[dict[str, float]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k in ("placement_rate", "first_choice_rate", "top_3_choice_rate", "seat_utilization_rate"):
            vals = [r[k] for r in rows]
            out[k] = {
                "mean": round(statistics.mean(vals), 4),
                "std": round(statistics.pstdev(vals), 4) if len(vals) > 1 else 0.0,
            }
        return out

    summary_a = _agg_method(method_metrics["method_a"])
    summary_b = _agg_method(method_metrics["method_b"])
    deltas = {
        k: round(summary_b[k]["mean"] - summary_a[k]["mean"], 4)
        for k in ("placement_rate", "first_choice_rate", "top_3_choice_rate", "seat_utilization_rate")
    }
    is_full = len(paired_ids) == total_cohort_size
    return {
        "schema_version": "candidate-v2-placement-benchmark-v2",
        "model_fingerprint": {
            "candidate_v2_run_id": req.candidate_v2_run_id,
            "snapshot_id": bound_snap,
            "ruleset_id": ruleset.ruleset_id,
            "osym_verified": ruleset.osym_verified,
            "seeds": list(req.seeds),
            "cohort_size": len(paired_ids),
            "total_run_cohort_size": total_cohort_size,
            "program_count": len(programs),
            "common_total_seats": sum(p.capacity for p in programs if p.status == "open"),
            "catalog_source": catalog_meta.get("catalog_source"),
            "preference_mode": "fixed_list",
            "method_b_transport": method_b_transport,
            "method_b_is_live_llm": is_live_llm,
        },
        "coverage_audit": {
            "comparison_scope": "full_cohort" if is_full else "declared_paired_subset",
            "full_cohort_comparison_valid": is_full,
            "total_cohort_size": total_cohort_size,
            "method_a_available_count": total_cohort_size,
            "method_b_available_count": len(paired_ids),
            "paired_evaluated_count": len(paired_ids),
            "paired_candidate_ids": paired_ids,
            "excluded_candidate_count": len(excluded_ids),
            "excluded_candidates_sha256": (
                hashlib.sha256(json.dumps(excluded_ids).encode("utf-8")).hexdigest() if excluded_ids else None
            ),
            "method_b_transport": method_b_transport,
            "method_b_is_live_llm": is_live_llm,
        },
        "method_a": summary_a,
        "method_b": summary_b,
        "method_b_minus_a_deltas": deltas,
        "not_evaluable_metrics": [
            {
                "metric_id": "individual_preference_list_accuracy",
                "status": "not_evaluable",
                "reason": "Individual YKS applicant preference lists are not publicly available under Law 6114.",
            },
            {
                "metric_id": "institutional_obs_retention_panel",
                "status": "not_evaluable",
                "reason": "No institutional OBS student-semester transcript export is staged locally.",
            },
        ],
    }
