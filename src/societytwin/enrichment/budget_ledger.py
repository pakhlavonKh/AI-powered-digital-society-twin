"""Deterministic Neuro-Symbolic Personal Budget-Shock Ledger (`tr-budget-ledger-v1`).

Computes exact pre- and post-policy monthly TRY expenditure, statutory exemptions
(e.g., Law No. 4736 65+ free transit, owner-occupier insulation from tenant rent shocks,
non-gas heating insulation from piped natural gas hikes, car-free insulation from parking
tariffs), and disposable-income burden share (%) so LLM agents never guess arithmetic.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def detect_policy_ledger_domain(
    *,
    category: str | None = None,
    title: str = "",
    description: str = "",
    parameters: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Infer the household expenditure ledger channel from scenario metadata."""
    cat = (category or "").strip().lower()
    blob = f"{cat} {title} {description} " + " ".join(str(p.get("name") or "") for p in parameters)
    low = blob.lower()
    if any(k in low for k in ("parking", "congestion", "otopark", "toll")):
        return "parking_congestion"
    if any(k in low for k in ("transit", "transport", "bus", "metro", "ego", "rail", "dolmus", "fare")):
        return "transit_mobility"
    if any(k in low for k in ("rent", "kira", "tenant", "lease", "housing_rent")):
        return "housing_rent"
    if any(k in low for k in ("natural gas", "doğalgaz", "heating", "electricity", "kwh", "energy", "utility", "utilities")):
        return "utilities_heating"
    if any(k in low for k in ("edevlet", "e-devlet", "digital", "online service")):
        return "digital_service"
    return "general_consumption"


def _extract_shock_numbers(parameters: Sequence[Mapping[str, Any]]) -> tuple[float | None, float | None, float]:
    by_name = {str(p.get("name") or "").strip().lower(): p.get("value") for p in parameters}

    def _num(keys: tuple[str, ...]) -> float | None:
        for k in keys:
            v = by_name.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return float(v)
        return None

    base = _num(("baseline_tariff", "baseline_fare", "current_price", "baseline_rent"))
    new = _num(("new_tariff", "new_fare", "proposed_price", "new_rent"))
    pct = _num(("tariff_change_percent", "increase_percentage", "price_change_pct", "rent_cap_pct"))
    if pct is None and base is not None and new is not None and base > 0:
        pct = ((new - base) / base) * 100.0
    if new is None and base is not None and pct is not None:
        new = base * (1.0 + pct / 100.0)
    return base, new, float(pct or 0.0)


def compute_personal_budget_shock(
    master_values: Mapping[str, Any],
    *,
    parameters: Sequence[Mapping[str, Any]] = (),
    category: str | None = None,
    title: str = "",
    description: str = "",
) -> dict[str, Any]:
    """Deterministically compute monthly TRY shock and % disposable-income burden for one persona."""
    domain = detect_policy_ledger_domain(
        category=category,
        title=title,
        description=description,
        parameters=parameters,
    )
    base_unit, new_unit, pct_change = _extract_shock_numbers(parameters)
    income = max(4_500.0, float(master_values.get("estimated_monthly_disposable_income_try") or 28_000.0))
    rate = pct_change / 100.0

    applicable = True
    note = "Standard household exposure."
    baseline_spend = 0.0
    delta_try = 0.0

    if domain == "transit_mobility":
        weekly_trips = int(master_values.get("weekly_transit_trips") or 0)
        monthly_trips = weekly_trips * 4.33
        concession = str(master_values.get("concession_eligibility") or "standard_adult")
        unit_fare = base_unit if (base_unit is not None and base_unit > 0) else 21.0
        new_fare = new_unit if (new_unit is not None and new_unit >= 0) else unit_fare * (1.0 + rate)
        if concession == "65plus_free_law_4736":
            applicable = False
            baseline_spend = 0.0
            delta_try = 0.0
            note = "Exempt under Law No. 4736 (Age 65+ free municipal public transit entitlement; 0 TRY fare shock)."
        elif monthly_trips <= 0.1:
            applicable = False
            baseline_spend = 0.0
            delta_try = 0.0
            note = f"No regular weekly public transit boardings (primary mode: {master_values.get('primary_commute_mode')})."
        else:
            disc_mult = 0.48 if concession in ("student_concession", "minor_discounted") else 1.0
            baseline_spend = round(monthly_trips * unit_fare * disc_mult, 2)
            projected = round(monthly_trips * new_fare * disc_mult, 2)
            delta_try = round(projected - baseline_spend, 2)
            note = (
                f"{weekly_trips} rides/week (~{monthly_trips:.0f}/mo) at "
                f"{'discounted student (~48%)' if disc_mult < 1.0 else 'full adult'} tariff."
            )

    elif domain == "utilities_heating":
        h_share = float(master_values.get("housing_and_energy_spending_share") or 0.25)
        tenure = str(master_values.get("dwelling_tenure") or "owner_occupied")
        # Energy/utilities represent ~38% of housing+energy for tenants (who also pay rent), ~72% for owner-occupiers
        energy_subshare = 0.38 if tenure == "tenant" else 0.72
        jan_t = float(master_values.get("provincial_jan_mean_temp_c") if master_values.get("provincial_jan_mean_temp_c") is not None else 2.0)
        winter_mult = 1.22 if jan_t < 1.0 else (1.08 if jan_t < 5.0 else 0.88)
        fuel = str(master_values.get("heating_fuel") or "natural_gas")
        is_gas_policy = "gas" in title.lower() or "doğalgaz" in title.lower() or "gas" in description.lower()
        if is_gas_policy and fuel != "natural_gas":
            applicable = False
            baseline_spend = round(income * h_share * energy_subshare * 0.6, 2)
            delta_try = 0.0
            note = f"Household heats with {fuel.replace('_', ' ')} rather than piped natural gas (direct gas tariff delta = 0 TRY)."
        else:
            baseline_spend = round(income * h_share * energy_subshare * winter_mult, 2)
            delta_try = round(baseline_spend * rate, 2)
            note = f"Residential utility/heating spend ({fuel.replace('_', ' ')}, Jan mean {jan_t:.1f} °C)."

    elif domain == "housing_rent":
        tenure = str(master_values.get("dwelling_tenure") or "owner_occupied")
        h_share = float(master_values.get("housing_and_energy_spending_share") or 0.28)
        if tenure != "tenant":
            applicable = False
            baseline_spend = 0.0
            delta_try = 0.0
            note = f"Direct rent change = 0 TRY because dwelling tenure is {tenure.replace('_', ' ')} (not a private tenant)."
        else:
            baseline_spend = round(income * max(0.18, h_share * 0.74), 2)
            delta_try = round(baseline_spend * rate, 2)
            note = f"Private tenant spending ~{(baseline_spend / income) * 100:.1f}% of monthly disposable income on rent."

    elif domain == "parking_congestion":
        has_car = bool(master_values.get("car_ownership"))
        mode = str(master_values.get("primary_commute_mode") or "non_commuter")
        if not has_car:
            applicable = False
            baseline_spend = 0.0
            delta_try = 0.0
            note = "No household car ownership (0 TRY direct congestion/parking charge)."
        else:
            trips_per_mo = 20.0 if mode == "private_car" else 6.0
            unit_fee = base_unit if (base_unit is not None and base_unit > 0) else 50.0
            new_fee = new_unit if (new_unit is not None and new_unit >= 0) else unit_fee * (1.0 + rate)
            baseline_spend = round(trips_per_mo * unit_fee, 2)
            delta_try = round(trips_per_mo * (new_fee - unit_fee), 2)
            note = f"Car-owning household (~{trips_per_mo:.0f} central car trips/mo; primary commute: {mode})."

    elif domain == "digital_service":
        uses_egov = bool(master_values.get("egovernment_use"))
        freq = str(master_values.get("internet_use_frequency") or "daily")
        baseline_spend = round(income * float(master_values.get("communication_spending_share") or 0.04), 2)
        delta_try = 0.0
        applicable = True
        note = (
            f"Digital readiness: internet={freq}, e-Devlet={'active' if uses_egov else 'non-user'}, "
            f"adoption propensity={master_values.get('digital_adoption_propensity', 0.5):.2f}."
        )

    else:
        t_share = float(master_values.get("food_spending_share") or 0.24) + float(master_values.get("transport_spending_share") or 0.15)
        baseline_spend = round(income * t_share, 2)
        delta_try = round(baseline_spend * rate, 2)
        note = "Broad household essential consumption basket exposure."

    projected_spend = round(max(0.0, baseline_spend + delta_try), 2)
    burden_pct = round((delta_try / income) * 100.0, 2)

    if not applicable or abs(delta_try) < 5.0:
        tier = "insulated_or_exempt"
    elif delta_try < 0:
        tier = "relief_benefit"
    elif burden_pct < 1.2:
        tier = "negligible"
    elif burden_pct < 3.5:
        tier = "moderate_squeeze"
    else:
        tier = "severe_squeeze"

    sign = "+" if delta_try > 0 else ""
    bsign = "+" if burden_pct > 0 else ""
    prompt_block = "\n".join([
        "Deterministic Personal Budget-Shock Ledger (pre-computed in Python; do not re-estimate arithmetic):",
        f"- Policy channel: {domain} ({note})",
        f"- Estimated household monthly disposable income: {income:,.0f} TRY/mo",
        f"- Baseline vs. post-policy channel spend: {baseline_spend:,.0f} TRY/mo -> {projected_spend:,.0f} TRY/mo ({sign}{delta_try:,.0f} TRY/mo)",
        f"- Net disposable-income burden change: {bsign}{burden_pct:.2f}% of monthly budget (classification: {tier})",
    ])

    return {
        "schema_version": "tr-budget-ledger-1.0",
        "domain": domain,
        "applicable": applicable,
        "exposure_note": note,
        "monthly_disposable_income_try": income,
        "baseline_monthly_spend_try": baseline_spend,
        "projected_monthly_spend_try": projected_spend,
        "monthly_delta_try": delta_try,
        "disposable_income_burden_pct": burden_pct,
        "burden_tier": tier,
        "prompt_ledger_block": prompt_block,
    }
