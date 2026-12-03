"""Türkiye provincial & regional socioeconomic, mobility, and concession enrichment (read-only sidecar)."""

from __future__ import annotations

import csv
import functools
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from societytwin.national.rng import Stream, cumulative
from societytwin.national.vocab import Evidence

# Default Turkish quintile multipliers anchored to TÜİK Income and Living Conditions Survey (SILC) spread
_QUINTILE_INCOME_RATIO: tuple[float, ...] = (0.38, 0.62, 0.88, 1.22, 2.15)
_DEFAULT_QUINTILE_SHARES: tuple[float, ...] = (0.20, 0.20, 0.20, 0.20, 0.20)
_DEFAULT_SES_SCORE = 112.0


def _load_latest_by_province(
    csv_path: Path,
    wanted_indicators: set[str],
    max_year: int | None,
) -> dict[tuple[str, str], tuple[int, float]]:
    out: dict[tuple[str, str], tuple[int, float]] = {}
    if not csv_path.is_file():
        return out
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            ind = (r.get("indicator") or "").strip()
            if ind not in wanted_indicators:
                continue
            raw_yr = (r.get("year") or "").strip()
            if not raw_yr.isdigit():
                continue
            yr = int(raw_yr)
            if max_year is not None and yr > max_year:
                continue
            code = (r.get("province_code") or "").strip().zfill(2)
            raw_val = (r.get("value") or "").strip()
            if not raw_val:
                continue
            try:
                val = float(raw_val)
            except ValueError:
                continue
            prev = out.get((code, ind))
            if prev is None or yr > prev[0]:
                out[(code, ind)] = (yr, val)
    return out


@functools.lru_cache(maxsize=8)
def load_provincial_socioeconomic_table(
    tuik_package_dir_str: str,
    *,
    reference_year: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Load latest <= reference_year SES, GDP, labour, vehicle, and population context per province."""
    root = Path(tuik_package_dir_str)
    ses = _load_latest_by_province(
        root / "socioeconomic_status_and_human_development.csv",
        {
            "ses_average_score",
            "ses_households_a_plus_highest",
            "ses_households_a_upper",
            "ses_households_b_lower_upper",
            "ses_households_c1_upper_middle",
            "hdi_overall_index",
        },
        reference_year,
    )
    gdp = _load_latest_by_province(
        root / "gdp_and_economy_by_sector.csv",
        {"gdp_per_capita_try", "gdp_per_capita_usd"},
        reference_year,
    )
    labour = _load_latest_by_province(
        root / "labor_force_indicators.csv",
        {"employment_rate", "unemployment_rate", "labor_force_participation_rate"},
        reference_year,
    )
    veh = _load_latest_by_province(
        root / "road_motor_vehicles_and_transfers.csv",
        {"registered_vehicles_car", "registered_vehicles_total"},
        reference_year,
    )
    pop = _load_latest_by_province(
        root / "population_by_age_sex.csv",
        {"pop_age_total_total"},
        reference_year,
    )
    wb = _load_latest_by_province(
        root / "wellbeing_and_life_satisfaction_indicators.csv",
        {"wb_ind_avg_daily_earnings_try", "wb_ind_dwelling_quality_problem_pct"},
        reference_year,
    )

    codes = sorted({k[0] for d in (ses, gdp, labour, veh, pop, wb) for k in d})
    out: dict[str, dict[str, Any]] = {}
    for code in codes:
        tot_pop = (pop.get((code, "pop_age_total_total")) or (None, None))[1]
        cars = (veh.get((code, "registered_vehicles_car")) or (None, None))[1]
        cars_per_1k = (1000.0 * cars / tot_pop) if (cars is not None and tot_pop and tot_pop > 0) else None
        # Household car penetration approximation (~3.1 persons per Turkish household)
        car_hh_rate = max(0.12, min(0.75, (cars_per_1k * 3.1) / 1000.0)) if cars_per_1k is not None else 0.34

        ses_score_pair = ses.get((code, "ses_average_score"))
        ses_a_plus = (ses.get((code, "ses_households_a_plus_highest")) or (None, None))[1]
        ses_a = (ses.get((code, "ses_households_a_upper")) or (None, None))[1]
        ses_b = (ses.get((code, "ses_households_b_lower_upper")) or (None, None))[1]
        ses_c1 = (ses.get((code, "ses_households_c1_upper_middle")) or (None, None))[1]
        if ses_a_plus is not None and ses_a is not None and ses_b is not None and ses_c1 is not None:
            top_sum = max(0.0, ses_a_plus + ses_a + ses_b + ses_c1)
            q5 = max(0.05, min(0.45, (ses_a_plus + ses_a) / 100.0))
            q4 = max(0.10, min(0.40, ses_b / 100.0))
            q3 = max(0.12, min(0.40, ses_c1 / 100.0))
            rem = max(0.10, 1.0 - (q5 + q4 + q3)) if top_sum <= 90.0 else 0.25
            q1 = 0.55 * rem
            q2 = 0.45 * rem
            raw_q = [q1, q2, q3, q4, q5]
            tot_q = sum(raw_q)
            quintile_shares = tuple(round(v / tot_q, 6) for v in raw_q)
        else:
            quintile_shares = _DEFAULT_QUINTILE_SHARES

        gdp_try_pair = gdp.get((code, "gdp_per_capita_try"))
        unemp_pair = labour.get((code, "unemployment_rate"))
        emp_pair = labour.get((code, "employment_rate"))
        hdi_pair = ses.get((code, "hdi_overall_index"))
        earn_pair = wb.get((code, "wb_ind_avg_daily_earnings_try"))

        out[code] = {
            "province_code": code,
            "ses_average_score": ses_score_pair[1] if ses_score_pair else _DEFAULT_SES_SCORE,
            "ses_source_year": ses_score_pair[0] if ses_score_pair else None,
            "quintile_shares": quintile_shares,
            "gdp_per_capita_try": gdp_try_pair[1] if gdp_try_pair else None,
            "gdp_source_year": gdp_try_pair[0] if gdp_try_pair else None,
            "unemployment_rate_pct": unemp_pair[1] if unemp_pair else None,
            "employment_rate_pct": emp_pair[1] if emp_pair else None,
            "labour_source_year": (unemp_pair or emp_pair or (None,))[0],
            "cars_per_1000_residents": round(cars_per_1k, 2) if cars_per_1k is not None else None,
            "estimated_household_car_rate": round(car_hh_rate, 4),
            "hdi_overall_index": hdi_pair[1] if hdi_pair else None,
            "avg_daily_earnings_try": earn_pair[1] if earn_pair else None,
        }
    return out


def _education_quintile_tilts(education_level: str | None) -> tuple[float, ...]:
    edu = (education_level or "").lower()
    if any(k in edu for k in ("higher", "university", "bachelor", "graduate")):
        return (0.45, 0.70, 1.00, 1.45, 2.15)
    if any(k in edu for k in ("upper_secondary", "high_school")):
        return (0.75, 0.95, 1.15, 1.15, 0.90)
    if any(k in edu for k in ("lower_secondary", "primary")):
        return (1.35, 1.25, 1.00, 0.65, 0.35)
    return (1.0, 1.0, 1.0, 1.0, 1.0)


def _labour_quintile_tilts(labour_status: str | None) -> tuple[float, ...]:
    lab = (labour_status or "").lower()
    if lab in ("employed", "working"):
        return (0.65, 0.85, 1.10, 1.30, 1.45)
    if lab == "unemployed":
        return (1.90, 1.45, 0.85, 0.45, 0.25)
    return (1.15, 1.10, 1.00, 0.90, 0.75)


def enrich_resident_socioeconomic(
    record: Mapping[str, Any],
    *,
    prov_stats: Mapping[str, Any] | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Deterministically enrich a synthetic resident without mutating core weights or attributes."""
    sid = str(record.get("synthetic_id") or "anon")
    code = str(record.get("province_code") or "06").zfill(2)
    stats = prov_stats or {
        "province_code": code,
        "ses_average_score": _DEFAULT_SES_SCORE,
        "quintile_shares": _DEFAULT_QUINTILE_SHARES,
        "gdp_per_capita_try": 420_000.0,
        "estimated_household_car_rate": 0.34,
    }
    base_q = stats.get("quintile_shares") or _DEFAULT_QUINTILE_SHARES
    edu_t = _education_quintile_tilts(record.get("education_level"))
    lab_t = _labour_quintile_tilts(record.get("labour_status"))
    raw_probs = [max(1e-6, q * e * l) for q, e, l in zip(base_q, edu_t, lab_t)]
    s_p = sum(raw_probs)
    probs = [v / s_p for v in raw_probs]

    stream = Stream(f"enrichment:socioeconomic:v1:{sid}", seed)
    q_idx = stream.weighted_index(cumulative(probs))
    quintile = q_idx + 1  # 1..5
    income_band = "low" if quintile <= 2 else ("middle" if quintile <= 4 else "high")

    ses_base = float(stats.get("ses_average_score") or _DEFAULT_SES_SCORE)
    ses_offset = (quintile - 3) * 14.0 + (stream.random() - 0.5) * 6.0
    ses_score = round(max(40.0, min(220.0, ses_base + ses_offset)), 2)

    # Car ownership calibrated to province vehicle penetration * quintile odds + settlement boost
    base_car = float(stats.get("estimated_household_car_rate") or 0.34)
    q_car_mult = (0.35, 0.65, 1.00, 1.35, 1.75)[q_idx]
    urban_mult = 1.05 if "centre" in str(record.get("urbanicity") or "").lower() else 0.85
    p_car = max(0.03, min(0.95, base_car * q_car_mult * urban_mult))
    car_ownership = stream.random() < p_car

    age_val = record.get("age")
    age = int(age_val) if isinstance(age_val, (int, float)) else 30
    labour = str(record.get("labour_status") or "").lower()
    edu = str(record.get("education_level") or "").lower()

    if age >= 65:
        occupation_status = "retired_senior"
        concession_eligible = True
        concession_reason = "Law 4736 free public transit entitlement (age >= 65)"
        concession_evidence = Evidence.RULE_CONSTRAINED
    elif 18 <= age <= 25 and ("upper_secondary" in edu or "higher" in edu) and labour not in ("employed", "working"):
        occupation_status = "student"
        concession_eligible = True
        concession_reason = "Eligible for municipal student transit discount fare"
        concession_evidence = Evidence.DERIVED
    elif labour in ("employed", "working"):
        occupation_status = "employed"
        concession_eligible = False
        concession_reason = "Standard adult tariff"
        concession_evidence = Evidence.DERIVED
    elif labour == "unemployed":
        occupation_status = "unemployed"
        concession_eligible = False
        concession_reason = "Standard adult tariff"
        concession_evidence = Evidence.DERIVED
    else:
        occupation_status = "not_in_labour_force"
        concession_eligible = False
        concession_reason = "Standard adult tariff"
        concession_evidence = Evidence.DERIVED

    gdp_pc = float(stats.get("gdp_per_capita_try") or 420_000.0)
    monthly_disposable_try = round((gdp_pc / 12.0) * 0.55 * _QUINTILE_INCOME_RATIO[q_idx], 0)

    return {
        **dict(record),
        "income_quintile": quintile,
        "income_band": income_band,
        "ses_score": ses_score,
        "car_ownership": car_ownership,
        "occupation_or_student_status": occupation_status,
        "concession_eligible": concession_eligible,
        "concession_reason": concession_reason,
        "estimated_monthly_disposable_income_try": monthly_disposable_try,
        "enrichment_evidence": {
            "income_quintile": Evidence.REGIONAL_SURVEY_INFERENCE,
            "income_band": Evidence.REGIONAL_SURVEY_INFERENCE,
            "ses_score": Evidence.REGIONAL_SURVEY_INFERENCE,
            "car_ownership": Evidence.REGIONAL_SURVEY_INFERENCE,
            "occupation_or_student_status": Evidence.DERIVED,
            "concession_eligible": concession_evidence,
            "estimated_monthly_disposable_income_try": Evidence.REGIONAL_SURVEY_INFERENCE,
        },
    }


def enrich_population_socioeconomic(
    records: Sequence[Mapping[str, Any]],
    tuik_package_dir: Path | str | None = None,
    *,
    reference_year: int | None = None,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Enrich a list of synthetic resident dicts with provincial SES/car/concession context."""
    table = (
        load_provincial_socioeconomic_table(str(Path(tuik_package_dir)), reference_year=reference_year)
        if tuik_package_dir is not None
        else {}
    )
    return [
        enrich_resident_socioeconomic(
            rec,
            prov_stats=table.get(str(rec.get("province_code") or "06").zfill(2)),
            seed=seed,
        )
        for rec in records
    ]


def province_economic_prompt_context(
    tuik_package_dir: Path | str | None,
    province_code: str,
    *,
    reference_year: int | None = None,
) -> list[dict[str, Any]]:
    """Return formatted provincial economic & mobility indicators compatible with render_prompts()."""
    if tuik_package_dir is None:
        return []
    table = load_provincial_socioeconomic_table(str(Path(tuik_package_dir)), reference_year=reference_year)
    st = table.get(province_code.zfill(2))
    if not st:
        return []
    out: list[dict[str, Any]] = []
    if st.get("gdp_per_capita_try") is not None:
        out.append({
            "indicator_id": "gdp_per_capita_try",
            "label": "Provincial GDP per capita",
            "value": st["gdp_per_capita_try"],
            "unit": "try",
            "source_year": st.get("gdp_source_year") or reference_year,
            "source_period": str(st.get("gdp_source_year") or reference_year),
        })
    if st.get("unemployment_rate_pct") is not None:
        out.append({
            "indicator_id": "unemployment_rate",
            "label": "Provincial unemployment rate",
            "value": st["unemployment_rate_pct"],
            "unit": "percent",
            "source_year": st.get("labour_source_year") or reference_year,
            "source_period": str(st.get("labour_source_year") or reference_year),
        })
    if st.get("ses_average_score") is not None and st.get("ses_source_year") is not None:
        out.append({
            "indicator_id": "ses_average_score",
            "label": "Provincial socioeconomic status (SES) index",
            "value": st["ses_average_score"],
            "unit": "index",
            "source_year": st["ses_source_year"],
            "source_period": str(st["ses_source_year"]),
        })
    if st.get("cars_per_1000_residents") is not None:
        out.append({
            "indicator_id": "cars_per_1000_residents",
            "label": "Registered passenger cars per 1,000 residents",
            "value": st["cars_per_1000_residents"],
            "unit": "cars",
            "source_year": reference_year or st.get("gdp_source_year"),
            "source_period": str(reference_year or st.get("gdp_source_year") or ""),
        })
    return out
