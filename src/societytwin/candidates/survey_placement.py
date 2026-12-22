"""Checked fixed-list handoff to the existing placement engine, for offline experiments."""
from collections import Counter
import csv
from hashlib import sha256
import json
from statistics import mean

from scenarios.placement.engine import run_placement
from scenarios.placement.models import PlacementRuleset, ProgramOffering
from societytwin.national.university_service import _scale_quotas_with_stats
from societytwin.university.osym_2026_national import _infer_baraj_group

from societytwin.national.candidates_v2_service import _serialize_candidate_row
from .compatibility_v2 import serialized_v2_rows_to_placement_cohort
from .method_a_engine import MethodConfig, Scenario, catalog_hash, run

YEAR = 2026
SEED = 42
CONFIG = MethodConfig(restriction_policy="exclude_specialist", missing_policy="exclude_unknown_tuition")
SCENARIO = Scenario(scenario_ref="baseline")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def save(path, data):
    with path.open("x", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)


def offerings(catalog, guide, snapshot, size):
    """Use only the target-cycle preplacement quota. Net tuition already includes awards."""
    with guide.open(encoding="utf-8-sig", newline="") as stream:
        quotas = {r["program_code"]: r["preplacement_genel_quota"] for r in csv.DictReader(stream)
                  if r["kilavuz_year"] == str(YEAR)}
    raw = []
    for row in catalog:
        p = row["feature"]
        check((p.snapshot_id, p.admission_cycle) == (snapshot, YEAR), "catalog snapshot mismatch")
        quota = quotas.get(p.program_code, "")
        if (p.tuition is None or p.campus_province != "06" or not quota.isdigit() or int(quota) <= 0
                or row.get("restriction", {}).get("status") == "applicability_unknown"):
            continue
        check(p.tuition.currency == "TRY" and p.tuition.period == "annual", "invalid tuition units")
        score = {"SOZ": "SÖZ", "DIL": "DİL"}.get(p.score_type, p.score_type)
        raw.append(ProgramOffering(
            program_id=p.program_code, university_id=p.university_id, university_name=p.university_name,
            university_type={"Devlet": "state", "Vakıf": "foundation"}.get(row["university_type"], "other"),
            province_code=p.campus_province, department_name=p.program_name,
            degree_level="associate" if p.degree_level == "OnLisans" else "bachelor",
            score_type=score, capacity=int(quota), university_rank=p.historical_admission_rank,
            baraj_group=_infer_baraj_group(p.program_name, score),
            tuition_annual=p.tuition.amount, scholarship_pct=0))
    check(raw and len(raw) == len({p.program_id for p in raw}), "missing or duplicate programs")
    scaled, factor, stats = _scale_quotas_with_stats(raw, size)
    codes = {p.program_id for p in scaled if p.status == "open" and p.capacity > 0}
    selected = [row for row in catalog if row["feature"].program_code in codes]
    check(len(selected) == len(codes) and codes, "open catalog mismatch")
    return selected, scaled, dict(stats=stats, factor=factor, raw={p.program_id: p.capacity for p in raw})


def handoff(cohort, preferences, programs, snapshot, rules, catalog):
    by_id = {p.candidate_id: p for p in preferences}
    ids = {c.candidate_id for c in cohort.candidates}
    check(len(preferences) == len(by_id) and ids == by_id.keys(), "preference identity mismatch")
    available = {p.program_id for p in programs if p.status == "open" and p.capacity > 0}
    for p in preferences:
        check((p.cohort_id, p.snapshot_id, p.decision_cycle) ==
              (cohort.manifest.cohort_id, snapshot, YEAR), "cohort or snapshot mismatch")
        check(p.status in {"generated", "submitted_empty", "no_feasible_alternatives"}
              and (p.status == "generated") == bool(p.choices), "invalid preference status")
        check(len(p.choices) <= rules.max_preferences and all(
            choice.program_code in available for choice in p.choices), "unavailable program or excess choices")
    lookup = {r["feature"].program_code: r for r in catalog}
    check(available == lookup.keys() and all(
        (p["feature"].snapshot_id, p["feature"].admission_cycle) == (snapshot, YEAR)
        for p in catalog), "catalog binding mismatch")
    rows = [_serialize_candidate_row(c, by_id[c.candidate_id], lookup, {}, None, None, None, None)
            for c in cohort.candidates]
    bridge = serialized_v2_rows_to_placement_cohort(
        rows, run_id=cohort.manifest.cohort_id, method="method_a", seed=SEED,
        strict_diploma=False, allow_unadjusted_raw_score=False,
        run_manifest={"snapshot_id": snapshot, "catalog_sha256": catalog_hash(catalog),
                      "reference_cycle": YEAR})
    submitted = {k: [x.program_code for x in p.choices] for k, p in by_id.items()}
    check({c.candidate_id: list(c.preferences) for c in bridge.candidates} == submitted,
          "adapter changed preferences")
    result = run_placement(bridge.candidates, programs, ruleset=rules, seed=SEED, preference_config=None)
    meta = result.aggregate_metrics["intervention_metadata"]
    payload = [dict(candidate_id=k, preferences=submitted[k]) for k in sorted(ids)]
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    check(meta["preference_mode"] == "fixed_list" and not meta["preference_lists_regenerated"]
          and digest == meta["submitted_preferences_sha256"] == meta["consumed_preferences_sha256"],
          "engine replaced submitted preferences")
    outcomes = result.candidate_outcomes
    check(result.manifest.invariants_passed and len(outcomes) == len(ids) and
          {o.candidate_id for o in outcomes} == ids, "duplicate or missing outcomes")
    used = Counter(o.assigned_program_id for o in outcomes if o.assigned_program_id)
    check(all(used[p.program_id] <= p.capacity for p in programs), "quota exceeded")
    records = {c.candidate_id: c for c in bridge.candidates}
    offers = {p.program_id: p for p in programs}
    for o in outcomes:
        choices = submitted[o.candidate_id]
        if o.assigned_program_id:
            program = offers[o.assigned_program_id]
            candidate = records[o.candidate_id]
            check(program.score_type in candidate.scores and o.score_type_used == program.score_type
                  and any(e.program_id == o.assigned_program_id and e.reason_code == "ELIGIBLE"
                          for e in o.preference_evaluations), "assignment not eligible")
            check(o.assigned_program_id in choices and
                  choices.index(o.assigned_program_id) + 1 == o.assigned_preference_rank,
                  "assignment outside submitted order")
    return bridge, result


def execute(folder, cohort, answers, catalog, programs, snapshot, before=None):
    survey = cohort.manifest.lineage.get("survey")
    check(bool(survey) == bool(answers), "missing or unexpected survey responses")
    if answers:
        check(survey["scenario"] == folder.name and
              [a["candidate_id"] for a in answers] == [c.candidate_id for c in cohort.candidates]
              and all(a["scenario"] == folder.name and a["data_origin"] == "synthetic_evidence_constrained"
                      for a in answers), "wrong survey arm")
    folder.mkdir(exist_ok=False)
    rules = PlacementRuleset()
    prefs, stats, _ = run(cohort, catalog, SCENARIO, CONFIG)
    bridge, result = handoff(cohort, prefs, programs, snapshot, rules, catalog)
    features = {row["feature"].program_code: row["feature"] for row in catalog}
    offers = {p.program_id: p for p in programs}
    outcomes = result.candidate_outcomes
    assignments = {o.candidate_id: o.assigned_program_id for o in outcomes}
    first = {p.candidate_id: p.choices[0].program_code if p.choices else None for p in prefs}
    placed = [o for o in outcomes if o.assigned_program_id]
    seats = sum(p.capacity for p in programs if p.status == "open")
    n = len(outcomes)
    ranks = [o.assigned_preference_rank for o in placed]
    selected = [features[o.assigned_program_id] for o in placed]
    old, old_first = before if before is not None else (assignments, first)
    check(old.keys() == assignments.keys(), "comparison identity mismatch")
    metrics = dict(
        eligible_lists=sum(any(e.reason_code == "ELIGIBLE" for e in o.preference_evaluations)
                           for o in outcomes),
        n=n, lists=sum(bool(p.choices) for p in prefs), empty=sum(not p.choices for p in prefs),
        placed=len(placed), unplaced=n-len(placed), seats=seats,
        placed_pct=100*len(placed)/n, unplaced_pct=100*(n-len(placed))/n,
        first_choice=ranks.count(1), top_three=sum(r <= 3 for r in ranks),
        first_pct=100*ranks.count(1)/n, top_three_pct=100*sum(r <= 3 for r in ranks)/n,
        average_position=mean(ranks) if ranks else None, utilization_pct=100*len(placed)/seats,
        changed=sum(old[k] != v for k, v in assignments.items()),
        changed_first=sum(old_first[k] != v for k, v in first.items()),
        gained=sum(not old[k] and bool(v) for k, v in assignments.items()),
        lost=sum(bool(old[k]) and not v for k, v in assignments.items()),
        by_university=Counter(p.university_name for p in selected),
        by_field=Counter(p.subject or "unknown" for p in selected),
        by_sector=Counter(offers[p.program_code].university_type for p in selected),
        by_scholarship=Counter(p.scholarship or "unknown" for p in selected),
        unplaced_reasons=Counter(o.unplaced_reason or "unknown" for o in outcomes if not o.assigned_program_id),
        audits=Counter(e.reason_code for o in outcomes for e in o.preference_evaluations),
        compatible_pairs=stats["compatible_pairs"], ties=len(result.tie_break_events),
        preference_audit=result.aggregate_metrics["intervention_metadata"])
    save(folder / "config.json", dict(snapshot=snapshot, year=YEAR, seed=SEED, arm=folder.name,
        rules=rules.model_dump(mode="json"), method=CONFIG.model_dump(mode="json"),
        scenario=SCENARIO.model_dump(mode="json"), catalog_hash=catalog_hash(catalog),
        bridge_defaults=dict(diploma_eligible=True, need_aid_grant=0.0), preference_config=None))
    save(folder / "answers.json", answers)
    save(folder / "preferences.json", [p.model_dump(mode="json") for p in prefs])
    for name, model in [("cohort", cohort), ("bridge", bridge), ("placement", result)]:
        with (folder / f"{name}.json").open("x", encoding="utf8") as stream:
            stream.write(model.model_dump_json())
    save(folder / "metrics.json", metrics)
    return metrics, (assignments, first)
