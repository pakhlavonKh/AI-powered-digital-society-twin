"""Explicit, loss-aware projection to the existing placement contract."""
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contracts_v2 import Academic, CandidateV2, Circumstances, Demographics, ExamResult, Money, PreferenceChoice, PreferenceList, CohortV2, validate_preference_list

SERIALIZED_V2_ROW_SCHEMA_VERSION = "candidate-v2-serialized-row-v2"
_VALID_PLATES_CACHE: set[str] | None = None


def _valid_plate_codes() -> set[str]:
    global _VALID_PLATES_CACHE
    if _VALID_PLATES_CACHE is None:
        from societytwin.national.geography import _ROWS

        _VALID_PLATES_CACHE = {r[0] for r in _ROWS}
    return _VALID_PLATES_CACHE


class SerializedMoneyV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: float = Field(ge=0.0)
    currency: str = Field(min_length=3, max_length=3)
    period: str = Field(min_length=1)
    reference_period: str | None = None

    @model_validator(mode="after")
    def _validate_annual_try(self) -> "SerializedMoneyV2":
        if not math.isfinite(self.amount):
            raise ValueError("money amount must be finite")
        if self.currency != "TRY":
            raise ValueError(f"placement handoff requires currency='TRY', got {self.currency!r}")
        if self.period != "annual":
            raise ValueError(f"placement handoff requires period='annual', got {self.period!r}")
        return self


class SerializedExamResultV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score_type: Literal["TYT", "SAY", "EA", "SÖZ", "DİL", "SOZ", "DIL"]
    raw_score_type: Literal["TYT", "SAY", "EA", "SOZ", "DIL"] | None = None
    cycle: int | None = Field(default=None, ge=1900, le=9999)
    score: float | None = Field(default=None, ge=0.0, le=600.0)
    placement_score: float | None = Field(default=None, ge=0.0, le=600.0)
    exam_score: float | None = Field(default=None, ge=0.0, le=600.0)
    score_kind: Literal[
        "placement_score",
        "exam_score",
        "placement_score_obp_adjusted",
        "raw_exam_score",
        "none",
    ] | None = None
    observed_national_rank: int | None = Field(default=None, gt=0)
    estimated_national_rank: int | None = Field(default=None, gt=0)
    estimated_rank_lower_bound: int | None = Field(default=None, gt=0)
    estimated_rank_upper_bound: int | None = Field(default=None, gt=0)
    cohort_rank: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _validate_bounds_and_kind(self) -> "SerializedExamResultV2":
        for val in (self.score, self.placement_score, self.exam_score):
            if val is not None and not math.isfinite(val):
                raise ValueError("exam scores must be finite")
        if (self.estimated_rank_lower_bound is None) != (self.estimated_rank_upper_bound is None):
            raise ValueError("estimated rank interval requires both lower and upper bounds")
        if (
            self.estimated_rank_lower_bound is not None
            and self.estimated_rank_upper_bound is not None
            and self.estimated_rank_lower_bound > self.estimated_rank_upper_bound
        ):
            raise ValueError("estimated rank interval bounds are reversed")
        if (
            self.score is not None
            and self.placement_score is None
            and self.exam_score is None
            and self.score_kind in (None, "none")
        ):
            raise ValueError("numeric score without placement_score/exam_score requires explicit score_kind")
        return self

    def normalized_score_type(self) -> str:
        return {"SOZ": "SÖZ", "DIL": "DİL"}.get(self.score_type, self.score_type)

    def resolved_placement_and_raw(self) -> tuple[float | None, float | None]:
        p_score = self.placement_score
        r_score = self.exam_score
        if p_score is None and self.score is not None and self.score_kind in (
            "placement_score",
            "placement_score_obp_adjusted",
        ):
            p_score = self.score
        if r_score is None and self.score is not None and self.score_kind in (
            "exam_score",
            "raw_exam_score",
        ):
            r_score = self.score
        return p_score, r_score


class SerializedDemographicsV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    age: int | None = Field(default=None, ge=0, le=120)
    age_source_bin: str | None = None
    sex: Literal["male", "female"] | None = None
    home_province: str | None = None
    educational_background: str | None = None
    applicant_status: str | None = None

    @model_validator(mode="after")
    def _validate_province(self) -> "SerializedDemographicsV2":
        if self.home_province is not None:
            code = self.home_province.strip()
            if code not in _valid_plate_codes():
                raise ValueError(f"invalid home_province plate code {self.home_province!r}")
        return self


class SerializedAcademicV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    availability: dict[str, Literal["available", "unavailable", "unknown"]] = Field(default_factory=dict)
    results: list[SerializedExamResultV2] = Field(default_factory=list)
    diploma_eligible: bool | None = None
    diploma_grade: float | None = Field(default=None, ge=0.0, le=100.0)
    obp_contribution: float | None = Field(default=None, ge=0.0, le=60.0)

    @model_validator(mode="after")
    def _validate_unique_score_types(self) -> "SerializedAcademicV2":
        seen: set[str] = set()
        for res in self.results:
            st = res.normalized_score_type()
            if st in seen:
                raise ValueError(f"duplicate score_type {st!r} in serialized academic.results")
            seen.add(st)
        return self


class SerializedCircumstancesV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    household_resource_category: Literal["low", "middle", "high"] | None = None
    annual_education_budget: float | None = Field(default=None, ge=0.0)
    currency: str = "TRY"
    period: str = "annual"
    reference_period: str | None = None
    annual_education_budget_money: SerializedMoneyV2 | None = None
    liquid_budget: float | None = Field(default=None, ge=0.0)
    liquid_budget_money: SerializedMoneyV2 | None = None
    tuition_ceiling: float | None = Field(default=None, ge=0.0)
    tuition_ceiling_money: SerializedMoneyV2 | None = None
    need_aid_grant: float | None = Field(default=None, ge=0.0)
    need_aid_grant_money: SerializedMoneyV2 | None = None
    allowed_provinces: list[str] | None = None

    @model_validator(mode="after")
    def _validate_money_units(self) -> "SerializedCircumstancesV2":
        for val in (self.annual_education_budget, self.liquid_budget, self.tuition_ceiling, self.need_aid_grant):
            if val is not None and not math.isfinite(val):
                raise ValueError("financial amounts must be finite")
        has_scalar_money = any(
            v is not None
            for v in (self.annual_education_budget, self.liquid_budget, self.tuition_ceiling, self.need_aid_grant)
        )
        if has_scalar_money:
            if self.currency != "TRY":
                raise ValueError(f"placement handoff requires currency='TRY', got {self.currency!r}")
            if self.period != "annual":
                raise ValueError(f"placement handoff requires period='annual', got {self.period!r}")
        if self.allowed_provinces is not None:
            if not self.allowed_provinces or not set(self.allowed_provinces) <= _valid_plate_codes():
                raise ValueError("allowed_provinces must contain valid two-digit plate codes")
        return self


class SerializedChoiceItemV2(BaseModel):
    model_config = ConfigDict(extra="allow")

    position: int = Field(ge=1)
    program_code: str = Field(min_length=1)


class SerializedPreferenceBlockV2(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: Literal["generated", "submitted_empty", "no_feasible_alternatives", "failed", "not_generated"] = "generated"
    choice_count: int | None = Field(default=None, ge=0)
    choices: list[SerializedChoiceItemV2] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_positions(self) -> "SerializedPreferenceBlockV2":
        positions = [c.position for c in self.choices]
        if positions != list(range(1, len(positions) + 1)):
            raise ValueError("serialized preference choices must have contiguous 1-based positions")
        codes = [c.program_code.strip() for c in self.choices]
        if any(not code for code in codes) or len(codes) != len(set(codes)):
            raise ValueError("serialized preference choices must contain non-empty unique program codes")
        return self


class SerializedCandidateRowV2(BaseModel):
    """Strict versioned contract for persisted Candidate V2 rows consumed by placement."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["candidate-v2-serialized-row-v2", "candidate-v2-serialized-row-v1"] = (
        SERIALIZED_V2_ROW_SCHEMA_VERSION
    )
    cohort_id: str | None = None
    reference_cycle: int | None = Field(default=None, ge=1900, le=9999)
    candidate_id: str = Field(min_length=1, max_length=64)
    demographics: SerializedDemographicsV2
    academic: SerializedAcademicV2
    circumstances: SerializedCircumstancesV2
    behavior: dict[str, Any] | None = None
    priorities: dict[str, Any] | None = None
    method_a: SerializedPreferenceBlockV2
    method_b: SerializedPreferenceBlockV2 | None = None
    compatibility: dict[str, Any] | None = None


def preferences_digest(candidates: list[Any]) -> str:
    """Deterministic SHA-256 over ordered (candidate_id, preferences) pairs."""
    canonical = [
        {"candidate_id": c.candidate_id, "preferences": list(c.preferences)}
        for c in sorted(candidates, key=lambda item: item.candidate_id)
    ]
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()



@dataclass(frozen=True)
class PlacementProjection:
    record: object
    limitations: tuple[str, ...]
    critical: tuple[str, ...] = ()
    approved: bool = False


def from_v1(record: dict, *, cohort_id: str) -> CandidateV2:
    """Preserve the v1 synthetic proxy without interpreting it as an exam result."""
    expected = {'candidate_id', 'age', 'home_location', 'score_type', 'achievement', 'educational_interests', 'annual_budget_try'}
    if set(record) != expected:
        raise ValueError('unexpected v1 candidate fields')
    if any(record[k] is not None for k in ('home_location', 'educational_interests', 'annual_budget_try')):
        raise ValueError('non-null v1 location, interests and budget require an explicit semantic mapping')
    proxy = {'score_type_label': record['score_type'], 'achievement': record['achievement']}
    return CandidateV2(cohort_id=cohort_id, candidate_id=record['candidate_id'],
        demographics=Demographics(age=record['age'], home_province=record['home_location']),
        academic=Academic(legacy_achievement_proxy=proxy))


def to_placement(candidate: CandidateV2, preferences: PreferenceList, *, cycle: int, strict: bool = True, cohort: CohortV2 | None = None, snapshot_id: str | None = None, program_codes: set[str] | None = None, max_length: int = 24) -> PlacementProjection:
    """Project one existing candidate, never sampling or interpreting a legacy proxy.

    Limitations accompany every result. Caller must retain the canonical record and
    manifest; the placement record is not a round-trip serialization.
    """
    from scenarios.placement.models import CandidateRecord
    if (preferences.cohort_id, preferences.candidate_id, preferences.decision_cycle) != (candidate.cohort_id, candidate.candidate_id, cycle):
        raise ValueError('candidate, cohort or cycle mismatch')
    if preferences.status not in ('generated', 'submitted_empty', 'no_feasible_alternatives'):
        raise ValueError('preferences not available for handoff')
    if any(r.cycle != cycle for r in candidate.academic.results):
        raise ValueError('projection requires results for the selected cycle only')
    critical = []
    if candidate.academic.diploma_eligible is None:
        critical.append('unknown diploma eligibility')
    aid = candidate.circumstances.need_aid_grant
    if aid is None:
        critical.append('unknown need-based aid')
    if cohort is None or snapshot_id is None or program_codes is None:
        critical.append('catalog and cohort validation not supplied')
    else:
        validate_preference_list(preferences, cohort, snapshot_id=snapshot_id, cycle=cycle, program_codes=program_codes, max_length=max_length)
        if not any(member == candidate for member in cohort.candidates):
            raise ValueError('candidate record does not match cohort member')
    for name, money in (('need_aid_grant', aid), ('liquid_budget', candidate.circumstances.liquid_budget)):
        if money is not None and (money.currency != 'TRY' or money.period != 'annual'):
            raise ValueError(f'{name} requires annual TRY for placement')
    if candidate.circumstances.external_support is not None:
        critical.append('external financial support cannot be represented by placement')
    if candidate.circumstances.relocation_constraints or candidate.circumstances.practical_constraints or candidate.circumstances.allowed_provinces is not None:
        critical.append('practical constraints cannot be represented by placement')
    if candidate.legacy_metadata.get('previously_placed_penalty'):
        critical.append('legacy prior-placement penalty requires review')
    if strict and critical:
        raise ValueError('decision-critical projection: ' + '; '.join(critical))
    names = {'SOZ': 'SÖZ', 'DIL': 'DİL'}
    scores = {names.get(r.score_type, r.score_type): r.placement_score for r in candidate.academic.results if r.placement_score is not None}
    raw = {names.get(r.score_type, r.score_type): r.exam_score for r in candidate.academic.results if r.exam_score is not None}
    limitations = ('cohort identity and snapshot remain in the external handoff',
                   'rank semantics, participation, academic cycle and legacy proxy remain in canonical record',
                   'evidence, applicant status, behavioral profile and priorities remain in canonical record',
                   'household, accommodation, relocation and practical constraints remain in canonical record',
                   'education budget and external support are not mapped to placement liquidity',
                   'placement defaults diploma eligibility and aid; they are not evidence of either')
    ceiling = candidate.circumstances.tuition_ceiling
    if ceiling is not None and (ceiling.currency != 'TRY' or ceiling.period != 'annual'):
        raise ValueError('placement tuition ceiling requires annual TRY')
    record = CandidateRecord(candidate_id=candidate.candidate_id, age=candidate.demographics.age,
        province_code=candidate.demographics.home_province, sex=candidate.demographics.sex,
        education_level=candidate.demographics.educational_background,
        scores=scores, raw_scores=raw, ranks={}, obp_contribution=candidate.academic.obp_contribution,
        diploma_eligible=candidate.academic.diploma_eligible,
        income_band=None, liquid_budget=candidate.circumstances.liquid_budget.amount if candidate.circumstances.liquid_budget else None,
        need_aid_grant=aid.amount if aid else 0.0, max_affordable_tuition=ceiling.amount if ceiling else None,
        preferences=[x.program_code for x in preferences.choices], field_provenance={})
    return PlacementProjection(record, limitations, tuple(critical), False)


def to_v1_preferences(value: PreferenceList) -> list[dict]:
    """Return the legacy shape only when a decision exists; retain the v2 envelope separately."""
    if value.status not in ('generated', 'submitted_empty', 'no_feasible_alternatives'):
        raise ValueError('cannot export a missing or failed generation as an empty choice')
    return [{'candidate_id': value.candidate_id, 'program_id': c.program_code, 'position': c.position} for c in value.choices]


@dataclass(frozen=True)
class ImportedPlacement:
    candidate: CandidateV2
    preferences: PreferenceList
    limitations: tuple[str, ...]


def from_placement(record, *, cohort_id: str, cycle: int, snapshot_id: str,
                   rank_semantics: str = 'unknown', method: str = 'legacy-placement',
                   method_version: str = 'unknown', configuration_ref: str = 'unknown') -> ImportedPlacement:
    """Import without guessing participation, rank semantics, or legacy provenance."""
    if rank_semantics not in ('unknown', 'cohort', 'observed_national', 'estimated_national'):
        raise ValueError('invalid rank semantics')
    keys = set(record.scores) | set(record.raw_scores) | set(record.ranks)
    names = {'SÖZ': 'SOZ', 'DİL': 'DIL'}
    results = []
    for key in sorted(keys):
        rank = record.ranks.get(key)
        kw = {}
        if rank is not None and rank_semantics != 'unknown':
            field = {'cohort':'cohort_rank', 'observed_national':'observed_national_rank', 'estimated_national':'estimated_national_rank'}[rank_semantics]
            kw[field] = rank
        results.append(ExamResult(score_type=names.get(key, key), cycle=cycle,
            exam_score=record.raw_scores.get(key), placement_score=record.scores.get(key), **kw))
    supplied = record.model_fields_set
    # Legacy defaults are not evidence. Only explicitly supplied values are retained.
    diploma = record.diploma_eligible if 'diploma_eligible' in supplied else None
    aid = Money(amount=record.need_aid_grant, currency='TRY', period='annual') if 'need_aid_grant' in supplied else None
    money = lambda x: Money(amount=x, currency='TRY', period='annual') if x is not None else None
    c = CandidateV2(cohort_id=cohort_id, candidate_id=record.candidate_id,
        demographics=Demographics(age=record.age, home_province=record.province_code, sex=record.sex, educational_background=record.education_level),
        academic=Academic(results=tuple(results), obp_contribution=record.obp_contribution, diploma_eligible=diploma),
        circumstances=Circumstances(liquid_budget=money(record.liquid_budget), tuition_ceiling=money(record.max_affordable_tuition), need_aid_grant=aid),
        legacy_metadata={'rank_semantics': rank_semantics, 'unclassified_ranks': dict(record.ranks) if rank_semantics == 'unknown' else {},
            'income_band_legacy': record.income_band, 'source_synthetic_id': record.source_synthetic_id,
            'source_population_id': record.source_population_id, 'population_weight': record.population_weight,
            'previously_placed_penalty': record.previously_placed_penalty,
            'legacy_field_provenance': dict(record.field_provenance), 'legacy_scores': dict(record.scores), 'legacy_raw_scores': dict(record.raw_scores), 'supplied_fields': sorted(supplied)})
    choices = tuple(PreferenceChoice(program_code=code, position=i) for i, code in enumerate(record.preferences, 1))
    prefs = PreferenceList(cohort_id=cohort_id, candidate_id=c.candidate_id, snapshot_id=snapshot_id,
        decision_cycle=cycle, method=method, method_version=method_version, configuration_ref=configuration_ref,
        status='generated' if choices else 'not_generated', choices=choices)
    issues = ['legacy rank semantics require explicit classification', 'legacy field provenance retained without reinterpretation',
              'legacy empty preferences have unknown generation status', 'legacy resource amounts assume annual TRY']
    return ImportedPlacement(c, prefs, tuple(issues))


def _map_v2_evidence_tag(classification: str | None) -> str:
    from societytwin.national.vocab import Evidence

    return {
        'observed': Evidence.DIRECT_SOURCE,
        'empirical_marginal': Evidence.MARGINAL_INFERENCE,
        'statistical_transfer': Evidence.DERIVED,
        'proxy': Evidence.ASSUMED,
        'experimental': Evidence.ASSUMED,
    }.get(classification or '', Evidence.ASSUMED)


def cohort_v2_to_placement_cohort(
    cohort: CohortV2,
    preferences_by_candidate: dict[str, PreferenceList] | None = None,
    *,
    cycle: int | None = None,
    strict: bool = False,
    snapshot_id: str | None = None,
    programs: list | None = None,
    max_length: int = 24,
    default_diploma_eligible: bool = True,
    default_need_aid_grant: float = 0.0,
):
    """Bridge a Candidate v2 CohortV2 (+ optional PreferenceLists) into placement CandidateCohort.

    When strict=True, delegates every candidate through strict `to_placement(...)` verification.
    When strict=False (the default bridge for simulation/workbench runs), fills missing
    placement-required defaults (`diploma_eligible`, `need_aid_grant`, empty `preferences`) and
    records explicit `Evidence.ASSUMED` provenance for every defaulted attribute.
    """
    from scenarios.placement.models import CandidateCohort, CandidateRecord
    from societytwin.national.vocab import Evidence

    if cycle is not None:
        eff_cycle = cycle
    elif preferences_by_candidate:
        eff_cycle = next(iter(preferences_by_candidate.values())).decision_cycle
    else:
        cycles = {r.cycle for c in cohort.candidates for r in c.academic.results}
        if len(cycles) == 1:
            eff_cycle = next(iter(cycles))
        elif len(cycles) > 1:
            raise ValueError('cohort contains multiple academic cycles; pass explicit cycle=')
        else:
            eff_cycle = 2026

    program_codes = {p.program_id for p in programs} if programs is not None else None
    pref_map = preferences_by_candidate or {}
    if strict and len(pref_map) != len(cohort.candidates):
        raise ValueError('strict Candidate v2 bridge requires a PreferenceList for every candidate')

    names = {'SOZ': 'SÖZ', 'DIL': 'DİL'}
    academic_ev = cohort.manifest.evidence.get('academic')
    edu_ev = cohort.manifest.evidence.get('education')
    score_evidence = _map_v2_evidence_tag(academic_ev.classification if academic_ev else None)
    edu_evidence = _map_v2_evidence_tag(edu_ev.classification if edu_ev else None)

    projected: list[CandidateRecord] = []
    assumed_defaults_used: set[str] = set()

    for cand in cohort.candidates:
        pref_obj = pref_map.get(cand.candidate_id)
        if strict:
            if pref_obj is None:
                raise ValueError(f'missing PreferenceList for candidate {cand.candidate_id}')
            proj = to_placement(
                cand,
                pref_obj,
                cycle=eff_cycle,
                strict=True,
                cohort=cohort,
                snapshot_id=snapshot_id,
                program_codes=program_codes,
                max_length=max_length,
            )
            rec = proj.record
            assert isinstance(rec, CandidateRecord)
            projected.append(rec)
            continue

        if pref_obj is not None:
            if (pref_obj.cohort_id, pref_obj.candidate_id, pref_obj.decision_cycle) != (
                cand.cohort_id,
                cand.candidate_id,
                eff_cycle,
            ):
                raise ValueError('candidate, cohort or cycle mismatch in PreferenceList')
            if snapshot_id is not None and program_codes is not None:
                validate_preference_list(
                    pref_obj,
                    cohort,
                    snapshot_id=snapshot_id,
                    cycle=eff_cycle,
                    program_codes=program_codes,
                    max_length=max_length,
                )
            prefs_list = [x.program_code for x in pref_obj.choices]
            prefs_prov = Evidence.DERIVED
        else:
            prefs_list = []
            prefs_prov = Evidence.ASSUMED
            assumed_defaults_used.add('preferences')

        cycle_results = [r for r in cand.academic.results if r.cycle == eff_cycle]
        if any(r.cycle != eff_cycle for r in cand.academic.results):
            raise ValueError(f'candidate {cand.candidate_id} has results outside cycle {eff_cycle}')

        scores = {names.get(r.score_type, r.score_type): r.placement_score for r in cycle_results if r.placement_score is not None}
        raw_scores = {names.get(r.score_type, r.score_type): r.exam_score for r in cycle_results if r.exam_score is not None}
        ranks = {}
        for r in cycle_results:
            rk = r.observed_national_rank or r.estimated_national_rank or r.cohort_rank
            if rk is not None:
                ranks[names.get(r.score_type, r.score_type)] = rk

        for field_name, money in (
            ('need_aid_grant', cand.circumstances.need_aid_grant),
            ('liquid_budget', cand.circumstances.liquid_budget),
            ('tuition_ceiling', cand.circumstances.tuition_ceiling),
        ):
            if money is not None and (money.currency != 'TRY' or money.period != 'annual'):
                raise ValueError(f'{field_name} requires annual TRY for placement')

        if cand.academic.diploma_eligible is not None:
            diploma_eligible = cand.academic.diploma_eligible
            diploma_prov = Evidence.DIRECT_SOURCE
        else:
            diploma_eligible = default_diploma_eligible
            diploma_prov = Evidence.ASSUMED
            assumed_defaults_used.add('diploma_eligible')

        if cand.circumstances.need_aid_grant is not None:
            aid_amount = float(cand.circumstances.need_aid_grant.amount)
            aid_prov = Evidence.DIRECT_SOURCE
        else:
            aid_amount = float(default_need_aid_grant)
            aid_prov = Evidence.ASSUMED
            assumed_defaults_used.add('need_aid_grant')

        liq_amount = float(cand.circumstances.liquid_budget.amount) if cand.circumstances.liquid_budget is not None else None
        ceil_amount = float(cand.circumstances.tuition_ceiling.amount) if cand.circumstances.tuition_ceiling is not None else None
        if liq_amount is None:
            assumed_defaults_used.add('liquid_budget')

        home_prov = cand.demographics.home_province
        if home_prov is not None and not (len(home_prov) == 2 and home_prov.isdigit()):
            home_prov = home_prov.zfill(2) if home_prov.isdigit() and len(home_prov) == 1 else None

        obp_val = cand.academic.obp_contribution
        if obp_val is not None:
            obp_val = max(0.0, min(60.0, float(obp_val)))

        prov_map = {
            'scores': score_evidence,
            'raw_scores': score_evidence,
            'education_level': edu_evidence,
            'diploma_eligible': diploma_prov,
            'need_aid_grant': aid_prov,
            'preferences': prefs_prov,
            'liquid_budget': Evidence.DIRECT_SOURCE if liq_amount is not None else Evidence.ASSUMED,
            'max_affordable_tuition': Evidence.DIRECT_SOURCE if ceil_amount is not None else Evidence.ASSUMED,
        }

        projected.append(
            CandidateRecord(
                candidate_id=cand.candidate_id,
                source_synthetic_id=cand.legacy_metadata.get('source_synthetic_id'),
                source_population_id=cand.legacy_metadata.get('source_population_id') or cohort.manifest.source_population,
                province_code=home_prov,
                age=cand.demographics.age,
                sex=cand.demographics.sex,
                education_level=cand.demographics.educational_background,
                population_weight=cand.legacy_metadata.get('population_weight'),
                diploma_eligible=diploma_eligible,
                scores=scores,
                raw_scores=raw_scores,
                ranks=ranks,
                obp_contribution=obp_val,
                previously_placed_penalty=bool(cand.legacy_metadata.get('previously_placed_penalty', False)),
                preferences=prefs_list,
                income_band=cand.legacy_metadata.get('income_band_legacy'),
                liquid_budget=liq_amount,
                max_affordable_tuition=ceil_amount,
                need_aid_grant=aid_amount,
                field_provenance=prov_map,
            )
        )

    demographic_source = 'tuik_population' if cohort.manifest.source_population else 'standalone_test_fixture'
    manifest_prov = {
        'candidate_v2_bridge': {
            'source': 'candidate_v2_bridge',
            'evidence': score_evidence,
            'source_cohort_id': cohort.manifest.cohort_id,
            'generator_version': cohort.manifest.generator_version,
            'decision_cycle': eff_cycle,
            'strict': strict,
            'assumed_defaults_applied': sorted(assumed_defaults_used),
        },
        'scores': {
            'source': academic_ev.source if academic_ev else 'candidate_v2',
            'evidence': score_evidence,
            'method': academic_ev.method if academic_ev else None,
        },
    }
    return CandidateCohort(
        cohort_id=cohort.manifest.cohort_id[:80],
        demographic_source=demographic_source,
        source_population_id=cohort.manifest.source_population,
        seed=cohort.manifest.seed,
        field_provenance=manifest_prov,
        candidates=projected,
    )


def serialized_v2_rows_to_placement_cohort(
    raw_candidates: list[dict[str, Any]],
    *,
    run_id: str,
    method: Literal["method_a", "method_b"] = "method_a",
    subset_policy: Literal["require_complete", "declared_paired_subset"] = "require_complete",
    strict_diploma: bool = False,
    allow_unadjusted_raw_score: bool = True,
    seed: int = 42,
    source_population_id: str | None = None,
    run_manifest: dict[str, Any] | None = None,
):
    """Validate persisted Candidate V2 rows under SerializedCandidateRowV2 and project to CandidateCohort.

    Never invents scores, demographics, income bands, provinces, or ages. Preserves distinct
    placement (`scores`) and exam (`raw_scores`) fields, conservative national rank upper bounds,
    and validated annual TRY budgets while failing closed on malformed or incompatible records.
    """
    from scenarios.placement.models import CandidateCohort, CandidateRecord

    if not raw_candidates:
        raise ValueError(f"Candidate v2 run '{run_id}' contains no candidates.")

    validated_rows: list[SerializedCandidateRowV2] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_candidates):
        if not isinstance(raw, dict):
            raise ValueError(f"Candidate v2 row #{idx} must be a JSON object.")
        parsed = SerializedCandidateRowV2.model_validate(raw)
        if parsed.candidate_id in seen_ids:
            raise ValueError(f"Duplicate candidate_id '{parsed.candidate_id}' in run '{run_id}'.")
        seen_ids.add(parsed.candidate_id)
        validated_rows.append(parsed)

    method_b_present = [
        r.candidate_id
        for r in validated_rows
        if r.method_b is not None and r.method_b.status != "failed"
    ]
    method_b_set = set(method_b_present)
    total_count = len(validated_rows)

    if method == "method_b" and len(method_b_set) < total_count:
        if subset_policy == "require_complete" or len(method_b_set) == 0:
            missing_count = total_count - len(method_b_set)
            first_missing = next(r.candidate_id for r in validated_rows if r.candidate_id not in method_b_set)
            raise ValueError(
                f"Incomplete Method B coverage in run '{run_id}': {len(method_b_set)}/{total_count} "
                f"candidates have valid Method B lists ({missing_count} missing, first='{first_missing}'). "
                f"Use subset_policy='declared_paired_subset' for paired subset evaluation."
            )

    selected_rows = (
        [r for r in validated_rows if r.candidate_id in method_b_set]
        if (method == "method_b" and subset_policy == "declared_paired_subset" and len(method_b_set) < total_count)
        else validated_rows
    )
    excluded_ids = [r.candidate_id for r in validated_rows if r.candidate_id not in {x.candidate_id for x in selected_rows}]

    records: list[CandidateRecord] = []
    assumed_defaults: set[str] = set()
    for row in selected_rows:
        pref_block = row.method_a if method == "method_a" else row.method_b
        if pref_block is None or pref_block.status == "failed":
            raise ValueError(
                f"Candidate '{row.candidate_id}' in run '{run_id}' has missing or failed {method} preferences."
            )
        ranked_codes = [ch.program_code.strip() for ch in pref_block.choices]

        scores: dict[str, float | None] = {}
        raw_scores: dict[str, float | None] = {}
        ranks: dict[str, int | None] = {}
        score_prov = "none"
        rank_prov = "none"
        obp = row.academic.obp_contribution

        for res in row.academic.results:
            st = res.normalized_score_type()
            p_val, r_val = res.resolved_placement_and_raw()
            if r_val is not None:
                raw_scores[st] = float(r_val)
            if p_val is not None:
                scores[st] = float(p_val)
                score_prov = "candidate_v2_placement_score"
            elif r_val is not None and obp is not None:
                scores[st] = round(float(r_val) + float(obp), 5)
                score_prov = "derived_raw_exam_plus_obp"
            elif r_val is not None and allow_unadjusted_raw_score:
                scores[st] = float(r_val)
                score_prov = "raw_exam_score_unadjusted_proxy"
                assumed_defaults.add("unadjusted_raw_exam_score_as_placement_score")

            if res.observed_national_rank is not None:
                ranks[st] = int(res.observed_national_rank)
                rank_prov = "observed_national_rank"
            elif res.estimated_national_rank is not None:
                ranks[st] = int(res.estimated_national_rank)
                rank_prov = "estimated_national_rank"
            elif res.estimated_rank_upper_bound is not None:
                ranks[st] = int(res.estimated_rank_upper_bound)
                rank_prov = "estimated_national_rank_upper_bound_conservative"

        if row.academic.diploma_eligible is not None:
            diploma_val: bool | None = bool(row.academic.diploma_eligible)
            diploma_prov = "direct_v2"
        elif strict_diploma:
            diploma_val = None
            diploma_prov = "unknown_preserved"
        else:
            diploma_val = True
            diploma_prov = "assumed_true_for_simulation_unobserved_in_v2"
            assumed_defaults.add("diploma_eligible")

        circ = row.circumstances
        budget_amt = (
            circ.annual_education_budget_money.amount
            if circ.annual_education_budget_money is not None
            else circ.annual_education_budget
        )
        liq_amt = (
            circ.liquid_budget_money.amount
            if circ.liquid_budget_money is not None
            else circ.liquid_budget
        )
        ceil_amt = (
            circ.tuition_ceiling_money.amount
            if circ.tuition_ceiling_money is not None
            else circ.tuition_ceiling
        )
        aid_amt = (
            circ.need_aid_grant_money.amount
            if circ.need_aid_grant_money is not None
            else circ.need_aid_grant
        )
        if ceil_amt is not None and budget_amt is not None:
            max_tuition: float | None = round(min(float(ceil_amt), float(budget_amt)), 2)
            tuition_prov = "min_tuition_ceiling_and_annual_education_budget_try"
        elif ceil_amt is not None:
            max_tuition = round(float(ceil_amt), 2)
            tuition_prov = "candidate_v2_tuition_ceiling_try"
        elif budget_amt is not None:
            max_tuition = round(float(budget_amt), 2)
            tuition_prov = "candidate_v2_annual_education_budget_try"
        else:
            max_tuition = None
            tuition_prov = "unknown_preserved"

        if aid_amt is not None:
            eff_aid = round(float(aid_amt), 2)
            aid_prov = "direct_v2_need_aid_grant_try"
        else:
            eff_aid = 0.0
            aid_prov = "assumed_zero_unobserved_in_v2"
            assumed_defaults.add("need_aid_grant")

        manifest_meta = run_manifest or {}
        ev_max_year = int(manifest_meta.get("evidence_max_year") or row.reference_cycle or 2026)

        rec_prov = {
            "candidate_v2_run_id": run_id,
            "method": method,
            "scores": score_prov,
            "raw_scores": "candidate_v2_exam_score" if raw_scores else "unknown_preserved",
            "ranks": rank_prov,
            "diploma_eligible": diploma_prov,
            "age": "direct_v2" if row.demographics.age is not None else "unknown_preserved",
            "province_code": "direct_v2" if row.demographics.home_province is not None else "unknown_preserved",
            "income_band": (
                "candidate_v2_household_resource_category"
                if circ.household_resource_category is not None
                else "unknown_preserved"
            ),
            "liquid_budget": "direct_v2_liquid_budget_try" if liq_amt is not None else "unknown_preserved",
            "max_affordable_tuition": tuition_prov,
            "need_aid_grant": aid_prov,
            "evidence_max_year": str(ev_max_year),
        }

        records.append(
            CandidateRecord(
                candidate_id=row.candidate_id,
                age=row.demographics.age,
                province_code=row.demographics.home_province,
                sex=row.demographics.sex,
                education_level=row.demographics.educational_background,
                scores=scores,
                raw_scores=raw_scores,
                ranks=ranks,
                obp_contribution=obp,
                diploma_eligible=diploma_val,
                income_band=circ.household_resource_category,
                liquid_budget=round(float(liq_amt), 2) if liq_amt is not None else None,
                need_aid_grant=eff_aid,
                max_affordable_tuition=max_tuition,
                preferences=ranked_codes,
                field_provenance=rec_prov,
            )
        )

    snap_meta = (run_manifest or {}).get("snapshot") or {}
    ev_max_year_cohort = int((run_manifest or {}).get("evidence_max_year") or 2026)
    return CandidateCohort(
        cohort_id=f"cv2-{run_id}"[:80],
        demographic_source="tuik_population" if source_population_id else "standalone_test_fixture",
        source_population_id=source_population_id,
        seed=int(seed),
        field_provenance={
            "candidate_v2": {
                "run_id": run_id,
                "method": method,
                "schema_version": SERIALIZED_V2_ROW_SCHEMA_VERSION,
                "snapshot_id": snap_meta.get("snapshot_id") or (run_manifest or {}).get("snapshot_id"),
                "catalog_sha256": (run_manifest or {}).get("catalog_sha256"),
                "guide_sha256": (run_manifest or {}).get("guide_sha256"),
                "reference_cycle": int((run_manifest or {}).get("reference_cycle") or 2026),
                "evidence_max_year": ev_max_year_cohort,
                "subset_policy": subset_policy,
                "total_run_candidates": total_count,
                "selected_candidates": len(records),
                "excluded_candidate_count": len(excluded_ids),
                "excluded_candidates_sha256": (
                    hashlib.sha256(json.dumps(excluded_ids).encode("utf-8")).hexdigest() if excluded_ids else None
                ),
                "submitted_preferences_sha256": preferences_digest(records),
                "assumed_defaults_applied": sorted(assumed_defaults),
                "silent_replacement": False,
            },
            "scores": {"source": "candidate_v2", "evidence": "modeled"},
        },
        candidates=records,
    )
