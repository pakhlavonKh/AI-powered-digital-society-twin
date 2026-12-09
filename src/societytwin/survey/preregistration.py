"""Pre-registered real-model evaluation: frozen items, cohorts, metrics, baselines, analysis plan and cost estimate.

Nothing here calls a model. ``freeze()`` writes the specification with its SHA-256 BEFORE any real-model run; the
evaluation must then use exactly this spec (the runner can check the hash). Ground-truth values for the reserved items
are deliberately NOT read here: only their identifiers are frozen, so the specification cannot be tuned to them.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

PREREG_VERSION = "survey-prereg-1"

# Reserved TÜİK 2015 Provincial Well-being Index items: published province shares, never used for any fitting, tuning
# or development in this repository. Personal-life items without a 2013 counterpart are PRIMARY.
RESERVED_ITEMS = [
    {"item_id": "wbi2015_health_satisfaction", "indicator": "wb_ind_health_satisfaction_pct", "role": "primary",
     "question": "How satisfied are you with your health?",
     "options": [["very_satisfied", "Very satisfied"], ["satisfied", "Satisfied"], ["neither", "Neither satisfied nor dissatisfied"],
                 ["dissatisfied", "Dissatisfied"], ["very_dissatisfied", "Very dissatisfied"]],
     "published_as": "share satisfied (very satisfied + satisfied)", "positive": ["very_satisfied", "satisfied"]},
    {"item_id": "wbi2015_safe_walking_night", "indicator": "wb_ind_feeling_safe_walking_night_pct", "role": "primary",
     "question": "How safe do you feel walking alone at night in the area where you live?",
     "options": [["very_safe", "Very safe"], ["safe", "Safe"], ["unsafe", "Unsafe"], ["very_unsafe", "Very unsafe"]],
     "published_as": "share feeling safe (very safe + safe)", "positive": ["very_safe", "safe"]},
    {"item_id": "wbi2015_social_relations", "indicator": "wb_ind_social_relations_satisfaction_pct", "role": "primary",
     "question": "How satisfied are you with your social relations (family, friends, neighbours)?",
     "options": [["very_satisfied", "Very satisfied"], ["satisfied", "Satisfied"], ["neither", "Neither satisfied nor dissatisfied"],
                 ["dissatisfied", "Dissatisfied"], ["very_dissatisfied", "Very dissatisfied"]],
     "published_as": "share satisfied", "positive": ["very_satisfied", "satisfied"]},
    {"item_id": "wbi2015_social_life", "indicator": "wb_ind_social_life_satisfaction_pct", "role": "primary",
     "question": "How satisfied are you with your social life?",
     "options": [["very_satisfied", "Very satisfied"], ["satisfied", "Satisfied"], ["neither", "Neither satisfied nor dissatisfied"],
                 ["dissatisfied", "Dissatisfied"], ["very_dissatisfied", "Very dissatisfied"]],
     "published_as": "share satisfied", "positive": ["very_satisfied", "satisfied"]},
    {"item_id": "wbi2015_happiness", "indicator": "wb_ind_happiness_level_pct", "role": "secondary",
     "question": "Thinking about your life as a whole, how happy would you say you are?",
     "options": [["very_happy", "Very happy"], ["happy", "Happy"], ["neither", "Neither happy nor unhappy"],
                 ["unhappy", "Unhappy"], ["very_unhappy", "Very unhappy"]],
     "published_as": "share happy", "positive": ["very_happy", "happy"],
     "note": "Same construct as the 2013 final-test item; a temporal replication, not independent of it."},
]
EXCLUDED_ITEMS = [
    {"indicator": "wb_ind_job_satisfaction_pct", "reason": "Asked of employed persons only; personas carry no labour status."},
    {"indicator": "wb_ind_failing_basic_needs_hh_pct", "reason": "Household-level item; personas carry no income or household."},
    {"indicator": "wb_ind_middle_or_higher_income_hh_pct", "reason": "Household income group; not a persona attribute."},
]

SPEC = {
    "prereg_version": PREREG_VERSION,
    "estimand": "Province share of adults (18+) giving the positive answer, as published by TÜİK for 2015.",
    "items": RESERVED_ITEMS,
    "excluded_items": EXCLUDED_ITEMS,
    "language_arms": ["en", "tr"],
    "population": {"generator": "national-generator-1.1+national-age-seeds-1", "synthetic_size": 100000, "seed": 42,
                   "age_seed_calibration_year": 2023, "reference_year": 2025,
                   "note": "Population reference year differs from the 2015 survey; stated as a limitation, not adjusted."},
    "cohorts": [{"cohort_seed": s, "size": 1000, "method": "stratified", "strata_field": "province_code",
                 "filters": {"adult_only": True}} for s in (101, 202, 303)],
    "model_arms": [
        {"arm": "pilot", "models": ["<to be chosen and approved>"], "temperature": [0.0, 1.0], "repetitions": 1,
         "option_order": ["original", "reversed"]},
    ],
    "baselines": ["M0_uniform", "M1_national_average", "M2_demographic (ridge on population features, LOO penalty)"],
    "estimators": ["direct persona share", "hybrid MRP (no prior)", "hybrid MRP + M2 prior"],
    "metrics": {"primary": "province mean absolute error (pp) of the positive share vs TÜİK 2015",
                "secondary": ["RMSE pp", "Pearson r across provinces", "skill vs M1 (1 − MSE/MSE_M1)",
                              "calibration slope", "test–retest agreement between temperature-0 repeats",
                              "within-province answer entropy vs baseline (mode-collapse check)",
                              "option-order sensitivity (TVD between orders)", "valid-response rate", "tokens, latency, cost"]},
    "splits": "50 NUTS-1-stratified 50/50 province splits; baselines and any stacking weights fitted on train provinces only.",
    "decision_rule": ("The AI arm is reported as adding predictive value only if its hybrid estimate beats M2 on the "
                      "primary metric with a province-cluster bootstrap 95% CI of the paired difference excluding zero "
                      "(split 0), and the median over splits is also better. Otherwise the result is reported as negative."),
    "stopping": "No interim looks at reserved ground truth. Ground truth is read once, after all runs are complete.",
    "stages": [
        {"stage": 0, "name": "offline verification", "status": "done",
         "design": "Stub backend end to end; estimator, gate and safeguards tested on simulations. No model calls."},
        {"stage": 1, "name": "engineering pilot (development items only)",
         "items": ["lss2013:public_satisfaction_health_pct", "lss2013:muni_satisfaction_public_transport_pct"],
         "personas": 1000, "option_orders": 2, "temperature": [0.0], "languages": ["en"], "models": 1,
         "objectives": ["valid-response rate >= 95%", "option-order sensitivity (TVD between orders)",
                        "national error vs TÜİK and vs M1 (±3.1 pp sampling half-width at 1000 personas)",
                        "within-province answer diversity (mode-collapse check)"],
         "justification": ("1000 personas is the smallest cohort whose national 95% half-width (≈3 pp) is below the "
                           "between-province SD of the items (≈8 pp); province-level value is NOT testable at this size "
                           "(simulation: even perfect-signal personas need ≈5000 to beat M2). Development items keep the "
                           "reserved 2015 items untouched."),
         "stop_rule": "Do not proceed to stage 2 if the valid-response rate < 95% or order sensitivity TVD > 0.10."},
        {"stage": 2, "name": "confirmatory (reserved 2015 primary items)", "personas": 5000, "option_orders": 2,
         "temperature": [0.0], "languages": ["en"], "models": 1,
         "justification": "Smallest size at which the simulation shows a detectable gain over M2 for a perfect-signal source.",
         "decision_rule": "As 'decision_rule' above; the gate (estimator.gated_estimates) decides adoption."},
        {"stage": 3, "name": "model and language comparison", "condition": "only if stage 2 adopts the hybrid",
         "design": "Second model and Turkish wording on the stage-2 cohort."},
    ],
    "contamination_note": ("Published 2015 tables may be in model pre-training data; this favours the model. Results are "
                           "interpreted with that caveat; a prospective item (unpublished release) is the clean follow-up."),
}


def spec_sha256(spec: dict | None = None) -> str:
    return hashlib.sha256(json.dumps(spec or SPEC, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def freeze(path: Path, spec: dict | None = None) -> dict:
    spec = spec or SPEC
    payload = {"spec": spec, "sha256": spec_sha256(spec)}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(payload, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return payload


def call_plan(spec: dict | None = None) -> dict:
    """Number of model calls the pre-registered design needs (per model)."""
    spec = spec or SPEC
    items = len(spec["items"])
    personas = sum(c["size"] for c in spec["cohorts"])
    arm = spec["model_arms"][0]
    conditions = len(arm["temperature"]) * len(arm["option_order"]) * len(spec["language_arms"]) * arm["repetitions"]
    return {"items": items, "personas": personas, "conditions_per_item": conditions,
            "calls_per_model": items * personas * conditions}


def stage_call_plan(stage: int, spec: dict | None = None) -> dict:
    """Calls per model for one stage (items × personas × option orders × temperatures × languages)."""
    spec = spec or SPEC
    st = next(x for x in spec["stages"] if x["stage"] == stage)
    items = len(st.get("items") or [i for i in spec["items"] if i["role"] == "primary"])
    calls = items * st["personas"] * st["option_orders"] * len(st["temperature"]) * len(st["languages"])
    return {"stage": stage, "items": items, "personas": st["personas"], "calls_per_model": calls}


def estimate_cost(input_tokens_per_call: int, output_tokens_per_call: int, price_per_mtok: dict | None,
                  spec: dict | None = None) -> dict:
    """Token volume and (if a price table entry is supplied) USD cost per model. Prices are never assumed."""
    plan = call_plan(spec)
    tin = plan["calls_per_model"] * input_tokens_per_call
    tout = plan["calls_per_model"] * output_tokens_per_call
    out = {**plan, "input_tokens": tin, "output_tokens": tout, "usd": None,
           "usd_basis": "unknown: no price supplied (configure SOCIETYTWIN_MODEL_PRICES)"}
    if price_per_mtok:
        usd = (tin * float(price_per_mtok["input_per_mtok"]) + tout * float(price_per_mtok["output_per_mtok"])) / 1e6
        out["usd"] = math.ceil(usd * 100) / 100
        out["usd_basis"] = f"price table entry ({price_per_mtok.get('source', 'source not stated')}, {price_per_mtok.get('as_of', 'date not stated')})"
    return out
