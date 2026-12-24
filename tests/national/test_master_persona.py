"""Tests for the 84-parameter, 4-layer Turkish Master Persona Enrichment Engine (`tr-master-persona-1.0`)."""

from __future__ import annotations

import pytest

from societytwin.enrichment.master_persona import (
    MASTER_PARAMETER_SPECS,
    MASTER_SCHEMA_VERSION,
    enrich_master_persona,
    master_persona_schema_catalog,
)
from societytwin.national.experiments import example_fare_definition
from societytwin.national.vocab import Evidence
from societytwin.population.canonical import from_master_enriched_persona


def test_master_schema_catalog_has_84_kvkk_compliant_parameters() -> None:
    cat = master_persona_schema_catalog()
    assert cat["schema_version"] == MASTER_SCHEMA_VERSION
    assert cat["total_parameters"] == 84
    assert cat["layer_counts"] == {"core": 36, "behavior": 17, "overlay": 13, "context": 18}
    assert cat["domain_parameter_counts"]["full_84"] == 84
    for dom in (
        "transit_mobility",
        "housing_energy",
        "economy_consumption",
        "digital_economy",
        "public_services_wellbeing",
        "education_career",
    ):
        assert 15 <= cat["domain_parameter_counts"][dom] <= 50

    fields = [s.field for s in MASTER_PARAMETER_SPECS]
    assert len(fields) == len(set(fields)) == 84
    forbidden_kvkk = {"religion", "sect", "ethnic_origin", "ethnicity", "political_party", "health_diagnosis", "criminal_record", "full_name"}
    assert not (set(fields) & forbidden_kvkk)


def test_ankara_district_grounding_vs_non_ankara_non_fabrication_and_invariants() -> None:
    ank_rec = {
        "synthetic_id": "TR-06-ADULT-01",
        "province_code": "06",
        "province_name": "Ankara",
        "age": 22,
        "age_group": "20-24",
        "sex": "female",
        "marital_status": "never_married",
        "education_level": "upper_secondary",
        "urbanicity": "province_district_centre",
        "reference_year": 2025,
    }
    p1 = enrich_master_persona(ank_rec, seed=42)
    p2 = enrich_master_persona(ank_rec, seed=42)
    p_diff = enrich_master_persona(ank_rec, seed=99)

    assert p1["values"] == p2["values"]
    assert p1["values"] != p_diff["values"]
    assert p1["total_parameters"] == 84
    assert p1["populated_parameters"] == 84
    assert p1["district_name"] is not None and len(p1["district_name"]) >= 3
    assert sum(p1["expenditure_shares"].values()) == pytest.approx(1.0, abs=1e-4)
    assert all(v > 0 for v in p1["expenditure_shares"].values())

    # Non-Ankara province never fabricates a district name
    ist_rec = {**ank_rec, "synthetic_id": "TR-34-ADULT-02", "province_code": "34", "province_name": "İstanbul", "age": 41, "age_group": "40-44"}
    ist = enrich_master_persona(ist_rec, seed=42)
    assert ist["district_name"] is None
    dist_attr = next(a for a in ist["attributes"] if a["field"] == "district_name")
    assert dist_attr["status"] == "unavailable" and "never fabricated" in (dist_attr["reason"] or "")

    # Minor (<15) hard structural constraints
    child_rec = {**ank_rec, "synthetic_id": "TR-06-CHILD-03", "age": 11, "age_group": "10-14", "marital_status": "not_applicable"}
    child = enrich_master_persona(child_rec, seed=42)
    cv = child["values"]
    assert cv["labour_status"] == "not_applicable"
    assert cv["employment_type"] == "not_applicable"
    assert cv["occupation_group"] == "not_applicable"
    assert cv["economic_sector"] == "not_applicable"
    assert cv["working_hours_weekly"] == 0
    assert cv["household_size"] >= 2
    assert cv["household_role"] == "dependent_minor"
    assert cv["egovernment_use"] is False
    assert cv["online_banking_use"] is False

    # Senior (65+) Law No. 4736 transit entitlement
    senior_rec = {**ank_rec, "synthetic_id": "TR-06-SENIOR-04", "age": 71, "age_group": "70-74", "marital_status": "married"}
    senior = enrich_master_persona(senior_rec, seed=42)
    assert senior["values"]["concession_eligibility"] == "65plus_free_law_4736"
    conc_attr = next(a for a in senior["attributes"] if a["field"] == "concession_eligibility")
    assert conc_attr["evidence"]["evidence"] == Evidence.RULE_CONSTRAINED


def test_canonical_persona_bridge_and_v2_api_endpoints(national_client, population_id: str) -> None:
    c = national_client
    schema_res = c.get("/api/v2/personas/schema")
    assert schema_res.status_code == 200
    schema = schema_res.json()
    assert schema["total_parameters"] == 84
    assert schema["layer_counts"]["core"] == 36

    rec_list = c.get(f"/api/v2/populations/{population_id}/records", params={"adult_only": True, "limit": 1}).json()["items"]
    sid = rec_list[0]["synthetic_id"]
    detail = c.get(f"/api/v2/populations/{population_id}/records/{sid}").json()
    assert "master_persona" in detail
    mp = detail["master_persona"]
    assert mp["total_parameters"] == 84
    assert "transit_mobility" in mp["domain_cards"]

    canonical = from_master_enriched_persona(detail["persona"], mp, raw_record=detail["record"])
    assert canonical.master_schema_version == MASTER_SCHEMA_VERSION
    assert canonical.get_attribute_value("income_quintile") in (1, 2, 3, 4, 5)
    assert canonical.get_attribute_value("price_sensitivity") is not None
    assert canonical.get_attribute_value("food_spending_share") is not None
    flat = canonical.flat_agent_attributes()
    assert "primary_commute_mode" in flat and "dwelling_tenure" in flat

    # Cohort sample personas endpoint includes master_highlights and master_schema
    cid = c.post("/api/v2/cohorts", json={"name": "master_test", "population_id": population_id, "filters": {"adult_only": True}}).json()["cohort_id"]
    smp = c.post(f"/api/v2/cohorts/{cid}/samples", json={"size": 5, "method": "simple_random", "seed": 11}).json()
    sp = c.get(f"/api/v2/samples/{smp['sample_id']}/personas").json()
    assert sp["master_schema"]["total_parameters"] == 84
    assert all("master_highlights" in item and item["master_total_parameters"] == 84 for item in sp["items"])

    # Experiment plan with master_domain injects the 4-layer domain-sliced prompt card
    defn = example_fare_definition(cid)
    defn["environment"]["province_code"] = None
    defn["cohort"]["sample_size"] = 5
    defn["persona"] = {"master_domain": "transit_mobility", "include_budget_ledger": True}
    exp = c.post("/api/v2/experiments", json=defn)
    assert exp.status_code == 201, exp.text
    plan = c.post(f"/api/v2/experiments/{exp.json()['experiment_id']}/plan").json()
    assert plan["executable"] is True
    assert "tr-master-persona-1.0 · Urban Transit & Mobility Policy" in plan["example_prompt"]["system"]
    assert "Deterministic Personal Budget-Shock Ledger" in plan["example_prompt"]["system"]

    # Enriched cohort filter (ses_tiers / income_quintiles) + stratified sample + run aggregate breakdown
    flt_preview = c.post(
        "/api/v2/cohorts/preview",
        json={"population_id": population_id, "filters": {"adult_only": True, "ses_tiers": ["A_Aplus", "B", "C1_C2", "D", "E"]}},
    )
    assert flt_preview.status_code == 200 and flt_preview.json()["eligible_records"] > 0

    strat_smp = c.post(
        f"/api/v2/cohorts/{cid}/samples",
        json={"size": 10, "method": "stratified", "seed": 21, "strata_field": "income_quintile"},
    )
    assert strat_smp.status_code == 201, strat_smp.text

    # Budget shock endpoint
    shock_res = c.post(
        "/api/v2/personas/budget-shock",
        json={
            "population_id": population_id,
            "synthetic_id": sid,
            "category": "utilities_heating",
            "title": "Winter Natural Gas +30%",
            "parameters": [{"name": "baseline_tariff", "value": 7.6}, {"name": "tariff_change_percent", "value": 30.0}],
        },
    )
    assert shock_res.status_code == 200, shock_res.text
    assert shock_res.json()["schema_version"] == "tr-budget-ledger-1.0"

    # Linked households endpoint (0 minors living alone)
    hh_res = c.get(f"/api/v2/populations/{population_id}/linked-households")
    assert hh_res.status_code == 200, hh_res.text
    hh_data = hh_res.json()
    assert hh_data["schema_version"] == "tr-linked-households-1.0"
    assert hh_data["total_households"] >= 1
    assert hh_data["minors_living_alone"] == 0

    # Copula diagnostics endpoint
    cop_res = c.get("/api/v2/personas/copula-diagnostics")
    assert cop_res.status_code == 200, cop_res.text
    assert cop_res.json()["validation"]["passed"] is True

    # Ankara 25-district atlas endpoint
    ank_res = c.get("/api/v2/geography/ankara-districts", params={"population_id": population_id})
    assert ank_res.status_code == 200, ank_res.text
    ank_data = ank_res.json()
    assert ank_data["district_count"] == 25
    assert any(d["district_name"] == "Çankaya" for d in ank_data["districts"])

    # New built-in scenarios & 4-layer grounding corpus builder
    sc_ids = {s["scenario_id"] for s in c.get("/api/v2/scenarios").json()["items"]}
    assert {
        "residential_natural_gas_001",
        "housing_rent_cap_001",
        "digital_edevlet_service_001",
        "urban_congestion_parking_001",
    } <= sc_ids

    from societytwin.training.corpus import build_master_domain_grounding_records

    m_recs = build_master_domain_grounding_records(max_records=6, seed=42)
    assert len(m_recs) == 6
    assert {r.domain for r in m_recs} == {"residential_natural_gas", "housing_rent_policy"}
