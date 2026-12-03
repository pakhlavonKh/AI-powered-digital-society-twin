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
