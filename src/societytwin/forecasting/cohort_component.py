"""Provincial cohort-component demographic forecaster strictly bounded by as_of_year."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AGE_BANDS: tuple[str, ...] = (
    "0_4",
    "5_9",
    "10_14",
    "15_19",
    "20_24",
    "25_29",
    "30_34",
    "35_39",
    "40_44",
    "45_49",
    "50_54",
    "55_59",
    "60_64",
    "65_69",
    "70_74",
    "75_79",
    "80_84",
    "85_89",
    "90_plus",
)
SEXES: tuple[str, ...] = ("male", "female")
_REPRODUCTIVE_IDX: tuple[int, ...] = (3, 4, 5, 6, 7, 8, 9)  # 15_19..45_49
_YOUNG_ADULT_IDX: tuple[int, ...] = (3, 4, 5, 6)  # 15_19..30_34

# Baseline relative annual mortality multiplier across 5-year age brackets (calibrated against crude death rate)
_REL_MORTALITY_WEIGHTS: tuple[float, ...] = (
    0.25, 0.08, 0.08, 0.14, 0.18, 0.22, 0.28, 0.36, 0.50,
    0.75, 1.15, 1.75, 2.65, 4.00, 6.20, 9.60, 14.50, 21.00, 32.00,
)
# Typical internal migration age concentration weights across 19 brackets (highest 15..34)
_MIGRATION_AGE_WEIGHTS: tuple[float, ...] = (
    0.05, 0.04, 0.04, 0.14, 0.25, 0.20, 0.11, 0.06, 0.04,
    0.03, 0.02, 0.01, 0.01, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
)
_SEX_RATIO_AT_BIRTH_MALE = 1.05 / 2.05


@dataclass(frozen=True)
class TuikDemographicPanel:
    """Province x year demographic time series loaded with optional max_year cutoff."""

    as_of_year: int | None
    provinces: tuple[str, ...]
    years: tuple[int, ...]
    age_sex: dict[tuple[str, int], dict[tuple[str, str], float]]
    totals: dict[tuple[str, int], float]
    indicators: dict[tuple[str, int, str], float]
    official_projections: dict[tuple[str, int], float]


def _read_province_year_csv(
    path: Path,
    *,
    wanted_indicators: set[str] | None,
    max_year: int | None,
) -> dict[tuple[str, int, str], float]:
    out: dict[tuple[str, int, str], float] = {}
    if not path.is_file():
        return out
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            raw_yr = (row.get("year") or "").strip()
            if not raw_yr.isdigit():
                continue
            yr = int(raw_yr)
            if max_year is not None and yr > max_year:
                continue
            ind = (row.get("indicator") or "").strip()
            if wanted_indicators is not None and ind not in wanted_indicators:
                continue
            code = (row.get("province_code") or "").strip().zfill(2)
            raw_val = (row.get("value") or "").strip()
            if not raw_val:
                continue
            try:
                out[(code, yr, ind)] = float(raw_val)
            except ValueError:
                continue
    return out


def load_tuik_demographic_panel(
    tuik_package_dir: Path | str,
    *,
    as_of_year: int | None = None,
    include_official_projections: bool = True,
) -> TuikDemographicPanel:
    """Load TÜİK provincial age/sex, fertility, mortality, and migration time series up to `as_of_year`."""
    root = Path(tuik_package_dir)
    age_raw = _read_province_year_csv(
        root / "population_by_age_sex.csv",
        wanted_indicators=None,
        max_year=as_of_year,
    )
    fert_raw = _read_province_year_csv(
        root / "vital_fertility_and_birth_indicators.csv",
        wanted_indicators={"crude_birth_rate", "total_fertility_rate"},
        max_year=as_of_year,
    )
    mort_raw = _read_province_year_csv(
        root / "vital_mortality_and_life_expectancy.csv",
        wanted_indicators={"crude_death_rate"},
        max_year=as_of_year,
    )
    mig_raw = _read_province_year_csv(
        root / "internal_migration_and_place_of_birth.csv",
        wanted_indicators={"internal_in_migration", "internal_out_migration", "internal_net_migration", "internal_net_migration_rate"},
        max_year=as_of_year,
    )

    age_sex: dict[tuple[str, int], dict[tuple[str, str], float]] = {}
    totals: dict[tuple[str, int], float] = {}
    provinces_set: set[str] = set()
    years_set: set[int] = set()

    for (code, yr, ind), val in age_raw.items():
        if not ind.startswith("pop_age_"):
            continue
        provinces_set.add(code)
        years_set.add(yr)
        if ind == "pop_age_total_total":
            totals[(code, yr)] = val
            continue
        for sex in SEXES:
            suffix = f"_{sex}"
            if ind.endswith(suffix):
                band = ind[len("pop_age_") : -len(suffix)]
                if band in AGE_BANDS:
                    age_sex.setdefault((code, yr), {})[(band, sex)] = val
                break

    indicators: dict[tuple[str, int, str], float] = {}
    indicators.update(fert_raw)
    indicators.update(mort_raw)
    indicators.update(mig_raw)

    official: dict[tuple[str, int], float] = {}
    if include_official_projections:
        proj_raw = _read_province_year_csv(
            root / "population_projections_2024_2030.csv",
            wanted_indicators={"projected_population"},
            max_year=None,
        )
        for (code, yr, _), val in proj_raw.items():
            official[(code, yr)] = val

    return TuikDemographicPanel(
        as_of_year=as_of_year,
        provinces=tuple(sorted(provinces_set)),
        years=tuple(sorted(years_set)),
        age_sex=age_sex,
        totals=totals,
        indicators=indicators,
        official_projections=official,
    )


def _latest_indicator(panel: TuikDemographicPanel, province_code: str, year: int, ind: str, default: float) -> float:
    for yr in range(year, year - 6, -1):
        val = panel.indicators.get((province_code, yr, ind))
        if val is not None:
            return float(val)
    return default


def project_cohort_component(
    panel: TuikDemographicPanel,
    province_code: str,
    base_year: int,
    *,
    horizon: int = 1,
) -> dict[str, Any]:
    """Advance provincial 5-year age-sex cohorts `horizon` years forward using ex-ante vital/migration rates."""
    if horizon < 1:
        raise ValueError("horizon must be >= 1")
    code = province_code.zfill(2)
    base_cells = panel.age_sex.get((code, base_year))
    if not base_cells:
        raise KeyError(f"Missing population_by_age_sex for province '{code}' year {base_year}")

    counts = {
        sex: [float(base_cells.get((band, sex), 0.0)) for band in AGE_BANDS]
        for sex in SEXES
    }
    base_total = float(panel.totals.get((code, base_year)) or sum(counts["male"]) + sum(counts["female"]))

    cbr = _latest_indicator(panel, code, base_year, "crude_birth_rate", 12.0) / 1000.0
    cdr = _latest_indicator(panel, code, base_year, "crude_death_rate", 5.8) / 1000.0
    net_mig_raw = panel.indicators.get((code, base_year, "internal_net_migration"))
    if net_mig_raw is None:
        net_mig_rate = _latest_indicator(panel, code, base_year, "internal_net_migration_rate", 0.0) / 1000.0
        net_mig_persons = net_mig_rate * base_total
    else:
        net_mig_persons = float(net_mig_raw)

    for _ in range(horizon):
        tot_now = max(1.0, sum(counts["male"]) + sum(counts["female"]))
        # Match aggregate crude death rate while preserving age-gradient mortality risk
        weighted_risk = sum(
            _REL_MORTALITY_WEIGHTS[i] * (counts["male"][i] + counts["female"][i])
            for i in range(len(AGE_BANDS))
        )
        mort_scale = (cdr * tot_now) / max(1e-6, weighted_risk)
        surv = [max(0.55, min(0.9995, 1.0 - _REL_MORTALITY_WEIGHTS[i] * mort_scale)) for i in range(len(AGE_BANDS))]

        next_counts = {"male": [0.0] * len(AGE_BANDS), "female": [0.0] * len(AGE_BANDS)}
        for sex in SEXES:
            arr = counts[sex]
            for i in range(len(AGE_BANDS)):
                survived = arr[i] * surv[i]
                if i < len(AGE_BANDS) - 1:
                    stay = survived * 0.8
                    advance = survived * 0.2
                    next_counts[sex][i] += stay
                    next_counts[sex][i + 1] += advance
                else:
                    next_counts[sex][i] += survived

        # Births driven by CBR (scaled softly by reproductive-age ratio stability)
        annual_births = max(0.0, cbr * tot_now)
        next_counts["male"][0] += annual_births * _SEX_RATIO_AT_BIRTH_MALE
        next_counts["female"][0] += annual_births * (1.0 - _SEX_RATIO_AT_BIRTH_MALE)

        # Distribute provincial internal net migration across young-adult mobility profile (50/50 sex split)
        mig_sum = sum(_MIGRATION_AGE_WEIGHTS)
        for i, mw in enumerate(_MIGRATION_AGE_WEIGHTS):
            if mw <= 0.0:
                continue
            delta_both = net_mig_persons * (mw / mig_sum)
            for sex in SEXES:
                next_counts[sex][i] = max(0.0, next_counts[sex][i] + 0.5 * delta_both)

        counts = next_counts

    proj_total = sum(counts["male"]) + sum(counts["female"])
    flat_cells = [counts[sex][i] for i in range(len(AGE_BANDS)) for sex in SEXES]
    cell_tot = max(1e-9, sum(flat_cells))
    shares = [v / cell_tot for v in flat_cells]
    return {
        "province_code": code,
        "base_year": base_year,
        "target_year": base_year + horizon,
        "base_total": round(base_total, 2),
        "projected_total": round(proj_total, 2),
        "growth_rate": round((proj_total / max(1.0, base_total)) - 1.0, 6),
        "age_sex_counts": {
            (band, sex): round(counts[sex][i], 2)
            for i, band in enumerate(AGE_BANDS)
            for sex in SEXES
        },
        "age_sex_shares": shares,
    }
