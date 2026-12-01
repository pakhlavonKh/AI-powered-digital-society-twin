"""Explicit, loss-aware projection to the existing placement contract."""
from dataclasses import dataclass
from .contracts_v2 import Academic, CandidateV2, Circumstances, Demographics, ExamResult, Money, PreferenceChoice, PreferenceList, CohortV2, validate_preference_list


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
