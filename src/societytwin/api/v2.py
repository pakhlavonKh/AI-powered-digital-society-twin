"""/api/v2: the national pipeline (Türkiye-wide populations, cohorts, personas, experiments, runs).

/api/v1 stays unchanged and serves the historical Ankara fixtures and recorded MatrAIx runs.
Handlers validate input and delegate to ``NationalService``; mutations are loopback-only (app middleware).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from scenarios.schema import ScenarioConfig
from societytwin.errors import WorkbenchError, conflict, invalid, not_found
from societytwin.experiments.multi_model_lab import PairedExperimentRequest
from societytwin.national.candidates_v2_service import CandidateV2RunRequest
from societytwin.national.cohorts import CohortDefinitionRequest, CohortSampleRequest
from societytwin.national.experiments import (
    ExperimentDefinition,
    example_fare_definition,
)
from societytwin.national.generator import MAX_SIZE, GenerationConfig
from societytwin.national.rng import MAX_SEED
from societytwin.national.service import NationalService
from societytwin.national.store import MAX_PAGE, SORTABLE, PopulationFilter
from societytwin.national.university_service import (
    BehavioralGatesRequest,
    DemographicForecastBacktestRequest,
    PlacementCompareRequest,
    PlacementRunRequest,
    ProspectiveForecastRegisterRequest,
    ProspectiveForecastScoreRequest,
    CandidateV2BenchmarkRequest,
    UniversityBacktestRequest,
    UniversityCalibrateRequest,
    UniversityQueryPlanRequest,
    UniversityQueryRunRequest,
    UniversityRetentionBacktestRequest,
    UniversityRetentionCalibrateRequest,
    UniversityRunRequest,
    UniversitySweepRequest,
)


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference_year: int = Field(default=2025, ge=1990, le=2100)
    synthetic_size: int = Field(default=10_000, ge=1, le=MAX_SIZE)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    province_codes: list[str] | None = Field(default=None, max_length=81)
    min_records_per_province: int = Field(default=0, ge=0, le=100_000)
    calibrate: bool = True


class CohortPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    population_id: str = Field(min_length=1, max_length=160)
    filters: PopulationFilter = Field(default_factory=PopulationFilter)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    confirm: Literal[True] = Field(description="Explicit confirmation that the reviewed plan should execute.")


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class ScenarioPromptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=3, max_length=4000, description="Natural language prompt describing the policy scenario")
    model: str | None = Field(default=None, max_length=128, description="Optional LLM model identifier")
    save: bool = Field(default=True, description="Whether to register and save the generated scenario to catalog")


class BudgetShockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    population_id: str = Field(min_length=1, max_length=160)
    synthetic_id: str = Field(min_length=1, max_length=160)
    category: str | None = Field(default=None, max_length=64)
    title: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=4000)
    parameters: list[dict[str, str | float | int | None]] = Field(default_factory=list, max_length=20)


def _filters(
    province_codes: Annotated[list[str] | None, Query()] = None,
    age_min: Annotated[int | None, Query(ge=0, le=120)] = None,
    age_max: Annotated[int | None, Query(ge=0, le=120)] = None,
    age_groups: Annotated[list[str] | None, Query()] = None,
    sexes: Annotated[list[str] | None, Query()] = None,
    marital_statuses: Annotated[list[str] | None, Query()] = None,
    education_levels: Annotated[list[str] | None, Query()] = None,
    labour_statuses: Annotated[list[str] | None, Query()] = None,
    household_size_classes: Annotated[list[str] | None, Query()] = None,
    household_types: Annotated[list[str] | None, Query()] = None,
    urbanicities: Annotated[list[str] | None, Query()] = None,
    district_names: Annotated[list[str] | None, Query()] = None,
    ses_tiers: Annotated[list[str] | None, Query()] = None,
    income_quintiles: Annotated[list[str] | None, Query()] = None,
    dwelling_tenures: Annotated[list[str] | None, Query()] = None,
    car_ownerships: Annotated[list[str] | None, Query()] = None,
    primary_commute_modes: Annotated[list[str] | None, Query()] = None,
    student_statuses: Annotated[list[str] | None, Query()] = None,
    adult_only: bool = False,
) -> PopulationFilter:
    try:
        return PopulationFilter(province_codes=province_codes, age_min=age_min, age_max=age_max, age_groups=age_groups, sexes=sexes,
                                marital_statuses=marital_statuses, education_levels=education_levels, labour_statuses=labour_statuses,
                                household_size_classes=household_size_classes, household_types=household_types,
                                urbanicities=urbanicities, district_names=district_names, ses_tiers=ses_tiers,
                                income_quintiles=income_quintiles, dwelling_tenures=dwelling_tenures,
                                car_ownerships=car_ownerships, primary_commute_modes=primary_commute_modes,
                                student_statuses=student_statuses, adult_only=adult_only)
    except ValueError as exc:
        raise WorkbenchError("invalid", "invalid_filter", "Invalid population filter", [str(exc)]) from exc


def _svc(request: Request) -> NationalService:
    return request.app.state.workbench.national


def _state_dir(request: Request):
    wb = getattr(request.app.state, "workbench", None)
    if wb is not None:
        return wb.national.settings.state_dir
    from societytwin.config import load_settings
    return load_settings().state_dir


S = Annotated[NationalService, Depends(_svc)]
F = Annotated[PopulationFilter, Depends(_filters)]


def build_router() -> APIRouter:
    r = APIRouter(prefix="/api/v2")

    @r.get("/overview", tags=["national"])
    def overview(s: S):
        return s.overview()

    @r.get("/geography/ankara-districts", tags=["geography"],
           description="Return spatial coordinates, 2025 population, 5-tier SES, and EGO transit coverage across Ankara's 25 districts.")
    def ankara_districts(
        s: S,
        reference_year: Annotated[int, Query(ge=2000, le=2100)] = 2025,
        population_id: str | None = None,
    ):
        return s.ankara_districts(reference_year=reference_year, population_id=population_id)

    @r.get("/capabilities", tags=["national"])
    def capabilities(s: S):
        return s.capabilities()

    @r.get("/geography/provinces", tags=["national"])
    def provinces(s: S, reference_year: Annotated[int, Query(ge=1990, le=2100)] = 2025, population_id: str | None = None):
        return s.geography(reference_year, population_id)

    @r.get("/environments/{province_code}", tags=["national"])
    def environment(province_code: str, s: S, reference_year: Annotated[int, Query(ge=1990, le=2100)] = 2025):
        return s.environment(province_code, reference_year)

    @r.get("/controls", tags=["data"])
    def controls(s: S):
        return s.controls_status()

    @r.post("/controls/build", tags=["data"], description="Normalise the available official tables into the control store.")
    def controls_build(s: S):
        return s.build_controls()

    @r.get("/data-sources", tags=["data"])
    def data_sources(request: Request, s: S):
        wb = request.app.state.workbench
        return {"controls": s.controls_status(), "root_manifest": wb.datasets()["manifest"],
                "package": {"directory": "data/raw/tuik_package", "present": s.settings.tuik_package_dir.is_dir(),
                            "files": sum(1 for p in s.settings.tuik_package_dir.iterdir() if p.is_file() and not p.name.startswith("."))
                            if s.settings.tuik_package_dir.is_dir() else 0,
                            "mapping_file": "data/tuik_package_mapping.yaml", "mapping_present": s.settings.tuik_mapping_path.is_file()},
                "optional_modules": s.optional_modules_status()}

    @r.get("/populations", tags=["population"])
    def populations(s: S):
        return s.list_populations()

    @r.post("/populations", status_code=201, tags=["population"],
            description="Generate a synthetic population (or reuse the identical existing build) and validate it.")
    def generate(body: GenerateRequest, s: S):
        return s.generate(GenerationConfig(reference_year=body.reference_year, synthetic_size=body.synthetic_size, seed=body.seed,
                                           provinces=tuple(PopulationFilter(province_codes=body.province_codes).province_codes)
                                           if body.province_codes else None,
                                           min_records_per_province=body.min_records_per_province, calibrate=body.calibrate))

    @r.get("/populations/{population_id}", tags=["population"])
    def population(population_id: str, s: S):
        return s.population(population_id)

    @r.get("/populations/{population_id}/summary", tags=["population"])
    def summary(population_id: str, s: S, filters: F):
        return s.summary(population_id, filters)

    @r.get("/populations/{population_id}/records", tags=["population"])
    def records(population_id: str, s: S, filters: F, sort: Literal[SORTABLE] = "synthetic_id",  # type: ignore[valid-type]
                direction: Literal["asc", "desc"] = "asc", offset: Annotated[int, Query(ge=0)] = 0,
                limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50):
        return s.records(population_id, filters, sort, direction, offset, limit)

    @r.get("/populations/{population_id}/records/{synthetic_id}", tags=["population"])
    def record(population_id: str, synthetic_id: str, s: S, visible_fields: Annotated[list[str] | None, Query()] = None):
        return s.record(population_id, synthetic_id, visible_fields)

    @r.get("/populations/{population_id}/linked-households", tags=["population"],
           description="Synthesize and list multi-member linked households with shared dwelling, car, and OECD-equivalised income.")
    def linked_households(
        population_id: str,
        s: S,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 25,
    ):
        return s.linked_households(population_id, offset=offset, limit=limit)

    @r.get("/validation/accuracy", tags=["validation"],
           description="Held-out accuracy benchmarks (population and survey) from the latest local report; 'unavailable' if none.")
    def accuracy(s: S):
        return s.accuracy_report()

    @r.get("/populations/{population_id}/validation", tags=["validation"])
    def validation(population_id: str, s: S, province_code: str | None = None):
        return s.validation(population_id, province_code)

    @r.get("/populations/{population_id}/heldout-validation", tags=["validation"],
           description="Evaluate synthetic population against uncalibrated margins or cross-year held-out control tables.")
    def heldout_validation(
        population_id: str,
        s: S,
        target_reference_year: Annotated[int | None, Query(ge=1990, le=2100)] = None,
        province_code: str | None = None,
    ):
        return s.heldout_validation(
            population_id,
            target_reference_year=target_reference_year,
            province_code=province_code,
        )

    @r.post("/cohorts/preview", tags=["cohorts"], description="Counts only; nothing is saved.")
    def cohort_preview(body: CohortPreviewRequest, s: S):
        return s.preview_cohort(body.population_id, body.filters)

    @r.post("/cohorts", status_code=201, tags=["cohorts"])
    def cohort_create(body: CohortDefinitionRequest, s: S):
        return s.create_cohort(body)

    @r.get("/cohorts", tags=["cohorts"])
    def cohort_list(s: S):
        return s.cohorts()

    @r.get("/cohorts/{cohort_id}", tags=["cohorts"])
    def cohort_get(cohort_id: str, s: S):
        return s.cohort(cohort_id)

    @r.post("/cohorts/{cohort_id}/samples", status_code=201, tags=["cohorts"],
            description="Draw (or reuse the identical) seeded sample from the cohort.")
    def cohort_sample(cohort_id: str, body: CohortSampleRequest, s: S):
        return s.draw_sample(cohort_id, body)

    @r.get("/samples/{sample_id}", tags=["cohorts"])
    def sample(sample_id: str, s: S):
        return s.sample(sample_id)

    @r.get("/personas/schema", tags=["personas"],
           description="Return the 84-parameter, 4-layer Turkish Master Persona catalog and scenario domain presets.")
    def personas_schema(s: S):
        return s.persona_schema()

    @r.get("/personas/copula-diagnostics", tags=["personas"],
           description="Return WVS Wave 7 Türkiye 6x6 Gaussian copula rank-correlation matrix, Cholesky PSD check, and recovery MAE.")
    def personas_copula_diagnostics(s: S):
        return s.copula_diagnostics()

    @r.post("/personas/budget-shock", tags=["personas"],
            description="Compute deterministic TRY/month personal budget-shock ledger for one persona under policy parameters.")
    def personas_budget_shock(body: BudgetShockRequest, s: S):
        return s.persona_budget_shock(
            body.population_id,
            body.synthetic_id,
            body.parameters,
            category=body.category,
            title=body.title,
            description=body.description,
        )

    @r.get("/samples/{sample_id}/personas", tags=["personas"])
    def sample_personas(sample_id: str, s: S, offset: Annotated[int, Query(ge=0)] = 0,
                        limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 24,
                        visible_fields: Annotated[list[str] | None, Query()] = None):
        return s.sample_personas(sample_id, offset, limit, visible_fields)

    @r.get("/scenarios", tags=["experiments"],
           description="List all available policy scenarios from registered scenario directories.")
    def list_scenarios(
        request: Request,
        category: Annotated[str | None, Query(description="Filter scenarios by policy category")] = None,
        province: Annotated[str | None, Query(description="Filter scenarios by province code or name")] = None,
    ):
        from scenarios.adapter import list_available_scenarios, scenario_dirs_for_state
        search_dirs, _ = scenario_dirs_for_state(_state_dir(request))
        return {"items": list_available_scenarios(custom_dirs=search_dirs, category=category, province=province)}

    @r.get("/scenarios/{scenario_id}", tags=["experiments"],
           description="Retrieve full scenario configuration by scenario_id.")
    def get_scenario_detail(scenario_id: str, request: Request):
        from scenarios.adapter import get_scenario, scenario_dirs_for_state
        search_dirs, _ = scenario_dirs_for_state(_state_dir(request))
        try:
            return get_scenario(scenario_id, custom_dirs=search_dirs).model_dump(mode="json")
        except KeyError as exc:
            raise not_found("scenario_not_found", str(exc))

    @r.get("/scenarios/{scenario_id}/experiment-definition", tags=["experiments"],
           description="Transform a scenario into an experiment definition for a given cohort.")
    def get_scenario_experiment_definition(
        scenario_id: str,
        request: Request,
        cohort_id: Annotated[str | None, Query()] = None,
        question_id: Annotated[str | None, Query()] = None,
        seed: Annotated[int, Query()] = 7,
    ):
        from scenarios.adapter import (
            UnsupportedQuestionTypeError,
            get_scenario,
            scenario_dirs_for_state,
            scenario_to_experiment_definition,
        )
        from scenarios.schema import UnknownQuestionError
        search_dirs, _ = scenario_dirs_for_state(_state_dir(request))
        try:
            scenario = get_scenario(scenario_id, custom_dirs=search_dirs)
            return scenario_to_experiment_definition(scenario, cohort_id or "", question_id, seed)
        except KeyError as exc:
            raise not_found("scenario_not_found", str(exc))
        except UnknownQuestionError as exc:
            raise not_found("question_not_found", str(exc))
        except UnsupportedQuestionTypeError as exc:
            raise invalid("unsupported_question_type", str(exc))

    @r.get("/scenarios/{scenario_id}/experiment-batch", tags=["experiments"],
           description="Compile all executable questions of a multi-question scenario into a seed-aligned experiment battery.")
    def get_scenario_experiment_batch(
        scenario_id: str,
        request: Request,
        cohort_id: Annotated[str | None, Query()] = None,
        seed: Annotated[int, Query()] = 7,
    ):
        from scenarios.adapter import (
            get_scenario,
            scenario_dirs_for_state,
            scenario_to_experiment_batch,
        )
        search_dirs, _ = scenario_dirs_for_state(_state_dir(request))
        try:
            scenario = get_scenario(scenario_id, custom_dirs=search_dirs)
            return scenario_to_experiment_batch(scenario, cohort_id or "", seed)
        except KeyError as exc:
            raise not_found("scenario_not_found", str(exc))

    @r.post("/scenarios", status_code=201, tags=["experiments"],
           description="Create and register a custom policy scenario definition.")
    def create_scenario(body: ScenarioConfig, request: Request):
        from scenarios.adapter import (
            ScenarioConflictError,
            save_custom_scenario,
            scenario_dirs_for_state,
        )
        search_dirs, save_dir = scenario_dirs_for_state(_state_dir(request))
        try:
            saved = save_custom_scenario(body, target_dir=save_dir, search_dirs=search_dirs)
            return saved.model_dump(mode="json")
        except ScenarioConflictError as exc:
            raise conflict("scenario_conflict", str(exc))
        except (ValueError, KeyError) as exc:
            raise invalid("scenario_invalid", str(exc))

    @r.post("/scenarios/from-prompt", status_code=201, tags=["experiments"],
           description="Compile a natural language prompt into a validated policy scenario.")
    def create_scenario_from_prompt(body: ScenarioPromptRequest, request: Request):
        from scenarios.adapter import (
            ScenarioConflictError,
            save_custom_scenario,
            scenario_dirs_for_state,
        )
        from scenarios.compiler import compile_scenario_from_prompt
        search_dirs, save_dir = scenario_dirs_for_state(_state_dir(request))
        try:
            scenario = compile_scenario_from_prompt(body.prompt, model=body.model)
            if body.save:
                saved = save_custom_scenario(scenario, target_dir=save_dir, search_dirs=search_dirs)
                return saved.model_dump(mode="json")
            return scenario.model_dump(mode="json")
        except WorkbenchError:
            raise
        except ScenarioConflictError as exc:
            raise conflict("scenario_conflict", str(exc)) from exc
        except (ValueError, KeyError, RuntimeError) as exc:
            raise invalid("scenario_compilation_failed", str(exc)) from exc

    @r.get("/examples/fare-experiment", tags=["experiments"],
           description="The demonstration design with explicitly HYPOTHETICAL fare parameters.")
    def example(cohort_id: str, request: Request):
        try:
            from scenarios.adapter import (
                get_scenario,
                scenario_dirs_for_state,
                scenario_to_experiment_definition,
            )
            search_dirs, _ = scenario_dirs_for_state(_state_dir(request))
            scenario = get_scenario("transport_fare_001", custom_dirs=search_dirs)
            return scenario_to_experiment_definition(scenario, cohort_id)
        except KeyError:
            return example_fare_definition(cohort_id)

    @r.post("/experiments", status_code=201, tags=["experiments"], description="Saves a definition. Nothing runs.")
    def experiment_create(body: ExperimentDefinition, s: S):
        return s.create_experiment(body)

    @r.get("/experiments", tags=["experiments"])
    def experiment_list(s: S):
        return s.experiments()

    @r.get("/experiments/{experiment_id}", tags=["experiments"])
    def experiment_get(experiment_id: str, s: S):
        return s.experiment(experiment_id)

    @r.post("/experiments/{experiment_id}/plan", status_code=201, tags=["experiments"],
            description="Reviewed plan: eligible records, sample, personas, calls, cost, warnings, blockers. Makes no calls.")
    def experiment_plan(experiment_id: str, s: S):
        return s.plan(experiment_id)

    @r.post("/experiments/{experiment_id}/runs", status_code=202, tags=["experiments"],
            description="Executes a reviewed plan once. Stub runs complete in the request; MatrAIx runs are queued for the worker.")
    def experiment_run(experiment_id: str, body: RunRequest, s: S):
        return s.start_run(experiment_id, body.plan_hash, body.idempotency_key)

    @r.get("/runs", tags=["results"])
    def runs(s: S):
        return s.runs()

    @r.get("/runs/{run_id}", tags=["results"])
    def run(run_id: str, s: S):
        return s.run(run_id)

    @r.get("/runs/{run_id}/responses", tags=["results"])
    def run_responses(run_id: str, s: S, final_only: bool = True, offset: Annotated[int, Query(ge=0)] = 0,
                      limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50):
        return s.run_responses(run_id, final_only, offset, limit)

    @r.get("/runs/{run_id}/text-summary", tags=["results"],
           description="Retrieve an executive textual summary of the simulation run results.")
    def run_text_summary(run_id: str, s: S):
        return s.run_text_summary(run_id)

    @r.get("/runs/{run_id}/aggregate", tags=["results"])
    def run_aggregate(run_id: str, s: S, group_by: Annotated[list[str] | None, Query()] = None,
                      min_group: Annotated[int, Query(ge=1, le=1000)] = 10):
        return s.run_aggregate(run_id, group_by or [], min_group)

    @r.post("/runs/{run_id}/replay", status_code=202, tags=["results"],
            description="Reproduces a completed run exactly from the response cache; makes no backend calls.")
    def run_replay(run_id: str, body: ReplayRequest, s: S):
        return s.replay(run_id, body.idempotency_key)

    # ------------------------------------------------------------------ university placement & policy
    @r.get("/placement/programs", tags=["university-placement"],
           description="Default hypothetical general-quota placement program catalog (osym_verified=false).")
    def placement_programs(s: S):
        return s.placement_programs()

    @r.post("/placement/runs", status_code=201, tags=["university-placement"],
            description="Execute an offline deterministic university placement run (with optional baseline comparison).")
    def placement_run_create(body: PlacementRunRequest, s: S):
        return s.run_placement_simulation(body)

    @r.get("/placement/runs", tags=["university-placement"],
           description="List persisted university placement simulation runs.")
    def placement_runs_list(s: S):
        return s.list_placement_runs()

    @r.get("/placement/runs/{run_id}", tags=["university-placement"],
           description="Retrieve full persisted placement run outcomes, comparison, and handoff payload.")
    def placement_run_get(run_id: str, s: S):
        return s.get_placement_run(run_id)

    @r.post("/placement/compare", tags=["university-placement"],
            description="Compare two persisted placement runs executed on the identical candidate cohort.")
    def placement_runs_compare(body: PlacementCompareRequest, s: S):
        return s.compare_placement_runs(body)

    @r.post("/university/runs", status_code=201, tags=["university-simulation"],
            description="Execute a multi-semester post-admission policy simulation (synthetic/uncalibrated defaults).")
    def university_run_create(body: UniversityRunRequest, s: S):
        return s.run_university_simulation_job(body)

    @r.get("/university/runs", tags=["university-simulation"],
           description="List persisted multi-semester university policy runs.")
    def university_runs_list(s: S):
        return s.list_university_runs()

    @r.get("/university/runs/{run_id}", tags=["university-simulation"],
           description="Retrieve a persisted multi-semester university simulation run and CRN comparison.")
    def university_run_get(run_id: str, s: S):
        return s.get_university_run(run_id)

    @r.post("/university/sweep", tags=["university-simulation"],
            description="Sweep tuition percentage sensitivity curves with paired CRN replications.")
    def university_sweep_run(body: UniversitySweepRequest, s: S):
        return s.run_university_sweep(body)

    @r.post("/university/query/plan", tags=["university-simulation"],
            description="Compile a natural-language university question into a zero-cost reviewable query plan.")
    def university_query_plan(body: UniversityQueryPlanRequest, s: S):
        return s.plan_university_query(body)

    @r.post("/university/query/runs", status_code=201, tags=["university-simulation"],
            description="Execute a compiled/edited university prompt simulation and persist answer + statistics.")
    def university_query_run_create(body: UniversityQueryRunRequest, s: S):
        return s.run_university_query(body)

    @r.get("/university/query/runs", tags=["university-simulation"],
           description="List persisted prompt-driven university simulation runs.")
    def university_query_runs_list(s: S):
        return s.list_university_query_runs()

    @r.get("/university/query/runs/{run_id}", tags=["university-simulation"],
           description="Retrieve a persisted prompt-driven university simulation run.")
    def university_query_run_get(run_id: str, s: S):
        return s.get_university_query_run(run_id)

    @r.post("/university/calibrate", tags=["university-simulation"],
            description="Calibrate preference model elasticities via ex-ante SMM on historical admissions years.")
    def university_calibrate(body: UniversityCalibrateRequest, s: S):
        return s.calibrate_university_model(body)

    @r.post("/university/backtest", tags=["university-simulation"],
            description="Run strict ex-ante walk-forward university placement backtest with Split Conformal intervals.")
    def university_backtest(body: UniversityBacktestRequest, s: S):
        return s.backtest_university_model(body)

    @r.post("/university/candidate-v2-benchmark", tags=["university-simulation"],
            description="Run repeated-seed Candidate V2 Method A vs Method B placement benchmark with explicit not_evaluable metrics.")
    def university_candidate_v2_benchmark(body: CandidateV2BenchmarkRequest, s: S):
        return s.benchmark_candidate_v2_placement(body)

    @r.post("/forecasting/demographics/backtest", tags=["validation"],
            description="Run ex-ante provincial cohort-component + CQR quantile backtest against held-out TÜİK census years.")
    def demographics_forecast_backtest(body: DemographicForecastBacktestRequest, s: S):
        return s.backtest_demographic_forecast(body)

    @r.post("/validation/behavioral-gates", tags=["validation"],
            description="Run Phase 4 automated behavioral, bias-ablation, paraphrase sensitivity, ECE/Brier, conformal PICP, and 3-engine baseline gates.")
    def behavioral_validation_gates(body: BehavioralGatesRequest, s: S):
        return s.evaluate_behavioral_gates(body)

    @r.post("/university/retention/calibrate", tags=["university"],
            description="Calibrate multi-semester student retention UtilityWeights via Powell SMM with parameter SEs.")
    def university_retention_calibrate(body: UniversityRetentionCalibrateRequest, s: S):
        return s.calibrate_university_retention(body)

    @r.post("/university/retention/backtest", tags=["university"],
            description="Run ex-ante retention calibration and finite-sample Split Conformal backtesting over cohorts.")
    def university_retention_backtest(body: UniversityRetentionBacktestRequest, s: S):
        return s.backtest_university_retention(body)

    @r.post("/validation/preregister", status_code=201, tags=["validation"],
            description="Register an ex-ante forecast bundle with a tamper-evident SHA-256 commitment hash.")
    def preregister_forecast(body: ProspectiveForecastRegisterRequest, s: S):
        return s.register_prospective_forecast(body)

    @r.get("/validation/preregister", tags=["validation"],
           description="List prospective pre-registered forecasts and verify commitment hash integrity.")
    def list_preregistered_forecasts(s: S, domain: str | None = None, status: str | None = None):
        return s.list_prospective_forecasts(domain=domain, status=status)

    @r.post("/validation/preregister/{record_id}/score", tags=["validation"],
            description="Verify SHA-256 commitment and score a registered forecast against published actuals.")
    def score_preregistered_forecast(record_id: str, body: ProspectiveForecastScoreRequest, s: S):
        return s.score_prospective_forecast(record_id, body)

    @r.get("/validation/project-scorecard", tags=["validation"],
           description="Aggregate the 5 empirical confidence pillars into an honest structural vs empirical readiness scorecard.")
    def project_confidence_scorecard(s: S, population_id: str | None = None):
        return s.project_confidence_scorecard(population_id=population_id)

    @r.get("/validation/empirical-bundle", tags=["validation"],
           description="Inspect staged empirical handover checksums, human microdata counts, and 2025->2026 placement backtests.")
    def validation_empirical_bundle(s: S, refresh: bool = False):
        return s.empirical_bundle_report(refresh=refresh)

    # ------------------------------------------------------------------ Multi-Model Simulation Lab (MatrAIx x TR)
    @r.get("/lab/overview", tags=["multi-model-lab"],
           description="List strictly separated TR_SYNTHETIC & MATRAIX_REFERENCE cohorts, agents, scenarios, and runs.")
    def lab_overview(s: S, seed: Annotated[int, Query(ge=0, le=MAX_SEED)] = 42):
        return s.lab_overview(seed=seed)

    @r.get("/lab/cohorts", tags=["multi-model-lab"],
           description="List separated persona cohorts with attribute coverage and provenance disclosures.")
    def lab_cohorts(s: S, seed: Annotated[int, Query(ge=0, le=MAX_SEED)] = 42):
        return s.lab_cohorts(seed=seed)

    @r.get("/lab/agents", tags=["multi-model-lab"],
           description="List unified BehavioralAgent adapters with capabilities and health checks.")
    def lab_agents(s: S):
        return s.lab_agents()

    @r.post("/lab/experiments", status_code=201, tags=["multi-model-lab"],
            description="Execute a reproducible paired multi-model experiment across cohorts without silent attribute imputation.")
    def lab_run_experiment(body: PairedExperimentRequest, s: S):
        return s.lab_run_experiment(body)

    @r.get("/lab/experiments", tags=["multi-model-lab"],
           description="List persisted paired multi-model experiments.")
    def lab_list_experiments(s: S):
        return s.lab_list_experiments()

    @r.get("/lab/experiments/{experiment_id}", tags=["multi-model-lab"],
           description="Retrieve a full paired multi-model experiment artifact and normalized predictions.")
    def lab_get_experiment(experiment_id: str, s: S):
        return s.lab_get_experiment(experiment_id)

    @r.get("/lab/experiments/{experiment_id}/comparison", tags=["multi-model-lab"],
           description="Retrieve independent paired comparison metrics for a stored lab experiment.")
    def lab_get_experiment_comparison(experiment_id: str, s: S):
        doc = s.lab_get_experiment(experiment_id)
        return {
            "experiment_id": doc["experiment_id"],
            "run_id": doc["run_id"],
            "spec_sha256": doc["spec_sha256"],
            "scenario": doc["scenario"],
            "comparison": doc["comparison"],
        }

    # ------------------------------------------------------------------ read-only university SQLite registry & candidates
    @r.get("/university-registry/status", tags=["university-registry"],
           description="Availability and snapshot metadata for the local university SQLite registry.")
    def university_registry_status(s: S):
        return s.university_registry_status()

    @r.get("/university-registry/snapshots", tags=["university-registry"],
           description="List imported university workbook snapshots from SQLite.")
    def university_registry_snapshots(s: S):
        return s.list_university_registry_snapshots()

    @r.get("/university-registry/snapshots/{snapshot_id}/universities", tags=["university-registry"],
           description="List universities and program counts for an imported SQLite snapshot.")
    def university_registry_universities(snapshot_id: str, s: S):
        return s.list_university_registry_universities(snapshot_id)

    @r.get("/university-registry/snapshots/{snapshot_id}/programs", tags=["university-registry"],
           description="Query programs, universities, and latest admissions/tuition for an imported SQLite snapshot.")
    def university_registry_programs(
        snapshot_id: str,
        s: S,
        university_key: str | None = None,
        score_type: str | None = None,
        degree_level: str | None = None,
        q: str | None = None,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50,
    ):
        return s.query_university_registry_programs(snapshot_id, university_key, score_type, degree_level, q, offset, limit)

    @r.get("/university-registry/snapshots/{snapshot_id}/catalogue", tags=["university-registry"],
           description="Every registry table (universities, programs, admissions, tuition, issues) of one snapshot.")
    def university_registry_catalogue(snapshot_id: str, s: S):
        return s.get_university_registry_catalogue(snapshot_id)

    @r.get("/university-registry/snapshots/{snapshot_id}/programs/{program_code}", tags=["university-registry"],
           description="Retrieve full multi-year admissions, tuition, and quality issues for one registry program.")
    def university_registry_program_detail(snapshot_id: str, program_code: str, s: S):
        return s.get_university_registry_program(snapshot_id, program_code)

    @r.get("/university-registry/snapshots/{snapshot_id}/issues", tags=["university-registry"],
           description="List importer data quality issues recorded for a university registry snapshot.")
    def university_registry_issues(
        snapshot_id: str,
        s: S,
        severity: str | None = None,
        review_status: str | None = None,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
    ):
        return s.list_university_registry_issues(snapshot_id, severity, review_status, offset, limit)

    @r.get("/university-registry/candidates/preview", tags=["university-registry"],
           description="Generate a deterministic synthetic applicant cohort preview (candidate-development-v1).")
    def university_registry_candidates_preview(
        s: S,
        seed: Annotated[int, Query(ge=0, le=MAX_SEED)] = 42,
        size: Annotated[int, Query(ge=1, le=500)] = 50,
        snapshot_id: str | None = None,
    ):
        return s.preview_university_candidates(seed=seed, size=size, snapshot_id=snapshot_id)

    # ------------------------------------------------------------------ Candidate Population v2 pipeline
    @r.get("/candidates-v2/status", tags=["candidates-v2"],
           description="Readiness, verified evidence hashes, registry snapshots, and LLM availability for Candidate Population v2.")
    def candidates_v2_status(s: S):
        return s.get_candidates_v2_status()

    @r.post("/candidates-v2/runs", status_code=201, tags=["candidates-v2"],
            description="Execute the staged Candidate Population v2 pipeline (demographics -> academic -> economic -> intelligence -> Method A/B).")
    def candidates_v2_run_create(body: CandidateV2RunRequest, s: S):
        return s.run_candidates_v2_pipeline(body)

    @r.get("/candidates-v2/runs", tags=["candidates-v2"],
           description="List persisted Candidate Population v2 runs.")
    def candidates_v2_runs_list(s: S):
        return s.list_candidates_v2_runs()

    @r.get("/candidates-v2/runs/{run_id}", tags=["candidates-v2"],
           description="Retrieve diagnostics, summary, Method A/B comparisons, and candidate preview for one Candidate Population v2 run.")
    def candidates_v2_run_get(run_id: str, s: S):
        return s.get_candidates_v2_run(run_id)

    @r.get("/candidates-v2/runs/{run_id}/candidates", tags=["candidates-v2"],
           description="Query paginated and filtered v2 synthetic candidates from a persisted Candidate Population v2 run.")
    def candidates_v2_run_candidates(
        run_id: str,
        s: S,
        score_type: str | None = None,
        resource_category: str | None = None,
        status: str | None = None,
        has_method_b: bool = False,
        q: str | None = None,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 25,
    ):
        return s.query_candidates_v2_run_candidates(
            run_id,
            score_type=score_type,
            resource_category=resource_category,
            status=status,
            has_method_b=has_method_b,
            q=q,
            offset=offset,
            limit=limit,
        )

    return r
