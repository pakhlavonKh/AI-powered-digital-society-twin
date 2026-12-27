"""Four-layer, 84-parameter Turkish Persona Enrichment Engine (`tr-master-persona-v1`).

Synthesizes and attaches statistically grounded individual, household, behavioural,
attitudinal, and environmental attributes from the 41-dataset TÜİK provincial +
Ankara 25-district package without mutating core synthetic population records,
sampling weights, or the fail-closed MatrAIx 12-field crosswalk.

Layers (aligned with ``docs/data/master-persona-variables.md``):
1. ``core``     (36 parameters): Demography, sub-provincial district (Ankara 25 districts),
                                 migration, household structure, dwelling/heating, education,
                                 labour/sector/occupation, and SES/income.
2. ``behavior`` (17 parameters): Mobility & transit concessions, ICT digital behaviour,
                                 and 7 Engel-tilted HBA expenditure shares summing to 1.0.
3. ``overlay``  (13 parameters): TÜİK YMA / municipal satisfaction overlays and continuous
                                 decision-sensitivity indices in [0, 1].
4. ``context``  (18 parameters): Direct official provincial/district environmental,
                                 economic, health, and climate indicators.

KVKK Art. 6 compliance: Zero sensitive special-category attributes (religion, ethnicity,
political party preference, medical diagnoses, criminal records, personal names, or
street addresses) are ever generated.
"""

from __future__ import annotations

import csv
import functools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from societytwin.config import REPO_ROOT_DEFAULT
from societytwin.national import geography as geo
from societytwin.national.rng import Stream, cumulative
from societytwin.national.vocab import VOCABULARIES, Evidence

MASTER_SCHEMA_VERSION = "tr-master-persona-1.0"
PersonaLayer = Literal["core", "behavior", "overlay", "context"]
ScenarioDomain = Literal[
    "transit_mobility",
    "housing_energy",
    "economy_consumption",
    "digital_economy",
    "public_services_wellbeing",
    "education_career",
    "full_84",
]


@dataclass(frozen=True)
class MasterParameterSpec:
    field: str
    label: str
    layer: PersonaLayer
    group: str
    dtype: str
    default_evidence: str
    dataset: str
    domains: tuple[str, ...]
    unit: str | None = None


MASTER_PARAMETER_SPECS: tuple[MasterParameterSpec, ...] = (
    # ============================================================ 1. CORE (36)
    # 1A. Demography & Migration (12)
    MasterParameterSpec("province_code", "Province plate code", "core", "Demography & Migration", "categorical", Evidence.DIRECT_SOURCE, "population_by_age_sex.csv", ("transit_mobility", "housing_energy", "economy_consumption", "digital_economy", "public_services_wellbeing", "education_career")),
    MasterParameterSpec("province_name", "Province of residence", "core", "Demography & Migration", "categorical", Evidence.DIRECT_SOURCE, "population_by_age_sex.csv", ("transit_mobility", "housing_energy", "economy_consumption", "digital_economy", "public_services_wellbeing", "education_career")),
    MasterParameterSpec("district_name", "District of residence (İlçe)", "core", "Demography & Migration", "categorical", Evidence.CONDITIONAL_SOURCE, "ankara_district_population_and_growth.csv", ("transit_mobility", "housing_energy", "public_services_wellbeing")),
    MasterParameterSpec("sex", "Sex", "core", "Demography & Migration", "categorical", Evidence.DIRECT_SOURCE, "population_by_age_sex.csv", ("transit_mobility", "economy_consumption", "digital_economy", "public_services_wellbeing", "education_career")),
    MasterParameterSpec("age_group", "Age group (5-year band)", "core", "Demography & Migration", "categorical", Evidence.DIRECT_SOURCE, "population_by_age_sex.csv", ("transit_mobility", "housing_energy", "economy_consumption", "digital_economy", "public_services_wellbeing", "education_career")),
    MasterParameterSpec("age", "Single-year age", "core", "Demography & Migration", "integer", Evidence.ASSUMED, "population_by_age_sex.csv", ("education_career",), "years"),
    MasterParameterSpec("marital_status", "Legal marital status", "core", "Demography & Migration", "categorical", Evidence.CONDITIONAL_SOURCE, "marital_status_by_sex.csv", ("housing_energy", "economy_consumption", "public_services_wellbeing")),
    MasterParameterSpec("urbanicity", "Administrative settlement type", "core", "Demography & Migration", "categorical", Evidence.CONDITIONAL_SOURCE, "population_urban_rural.csv", ("transit_mobility", "housing_energy", "digital_economy", "public_services_wellbeing")),
    MasterParameterSpec("degurba_class", "Degree of urbanisation (DEGURBA)", "core", "Demography & Migration", "categorical", Evidence.CONDITIONAL_SOURCE, "population_urban_rural.csv", ("transit_mobility", "housing_energy", "digital_economy")),
    MasterParameterSpec("born_in_other_province", "Born outside province of residence", "core", "Demography & Migration", "boolean", Evidence.CONDITIONAL_SOURCE, "internal_migration_and_place_of_birth.csv", ("housing_energy", "education_career")),
    MasterParameterSpec("moved_last_year", "Relocated across provinces in past year", "core", "Demography & Migration", "boolean", Evidence.CONDITIONAL_SOURCE, "internal_migration_and_place_of_birth.csv", ("housing_energy", "education_career")),
    MasterParameterSpec("migration_reason", "Primary internal migration reason", "core", "Demography & Migration", "categorical", Evidence.CONDITIONAL_SOURCE, "internal_migration_by_reason.csv", ("housing_energy", "education_career")),
    # 1B. Household & Dwelling (10)
    MasterParameterSpec("household_size", "Household member count", "core", "Household & Dwelling", "integer", Evidence.CONDITIONAL_SOURCE, "households_size_and_types.csv", ("housing_energy", "economy_consumption"), "persons"),
    MasterParameterSpec("household_type", "Household family composition", "core", "Household & Dwelling", "categorical", Evidence.CONDITIONAL_SOURCE, "households_size_and_types.csv", ("housing_energy", "economy_consumption")),
    MasterParameterSpec("household_role", "Position within household", "core", "Household & Dwelling", "categorical", Evidence.DERIVED, "households_size_and_types.csv", ("housing_energy", "economy_consumption", "education_career")),
    MasterParameterSpec("dwelling_tenure", "Housing tenure / ownership", "core", "Household & Dwelling", "categorical", Evidence.CONDITIONAL_SOURCE, "housing_stock_and_dwelling_characteristics.csv", ("housing_energy", "economy_consumption")),
    MasterParameterSpec("dwelling_rooms", "Dwelling room count class", "core", "Household & Dwelling", "categorical", Evidence.CONDITIONAL_SOURCE, "housing_stock_and_dwelling_characteristics.csv", ("housing_energy",)),
    MasterParameterSpec("building_age_band", "Building construction period", "core", "Household & Dwelling", "categorical", Evidence.CONDITIONAL_SOURCE, "housing_stock_and_dwelling_characteristics.csv", ("housing_energy",)),
    MasterParameterSpec("heating_system", "Primary residential heating system", "core", "Household & Dwelling", "categorical", Evidence.CONDITIONAL_SOURCE, "housing_stock_and_dwelling_characteristics.csv", ("housing_energy",)),
    MasterParameterSpec("heating_fuel", "Primary residential heating fuel", "core", "Household & Dwelling", "categorical", Evidence.CONDITIONAL_SOURCE, "housing_stock_and_dwelling_characteristics.csv", ("housing_energy",)),
    MasterParameterSpec("building_elevator_access", "Building elevator availability", "core", "Household & Dwelling", "boolean", Evidence.CONDITIONAL_SOURCE, "housing_stock_and_dwelling_characteristics.csv", ("housing_energy",)),
    MasterParameterSpec("building_parking_access", "Dedicated building parking availability", "core", "Household & Dwelling", "boolean", Evidence.CONDITIONAL_SOURCE, "housing_stock_and_dwelling_characteristics.csv", ("transit_mobility", "housing_energy")),
    # 1C. Education, Labour & Income (14)
    MasterParameterSpec("education_level", "Completed educational attainment", "core", "Education, Labour & Income", "categorical", Evidence.CONDITIONAL_SOURCE, "education_attainment_by_sex.csv", ("transit_mobility", "economy_consumption", "digital_economy", "public_services_wellbeing", "education_career")),
    MasterParameterSpec("student_status", "Current education enrollment status", "core", "Education, Labour & Income", "categorical", Evidence.DERIVED, "education_duration_and_schooling_expectancy.csv", ("transit_mobility", "digital_economy", "education_career")),
    MasterParameterSpec("labour_status", "ILO labour force status", "core", "Education, Labour & Income", "categorical", Evidence.CONDITIONAL_SOURCE, "labor_force_indicators.csv", ("transit_mobility", "economy_consumption", "digital_economy", "public_services_wellbeing", "education_career")),
    MasterParameterSpec("employment_type", "Employment arrangement", "core", "Education, Labour & Income", "categorical", Evidence.REGIONAL_SURVEY_INFERENCE, "labor_force_indicators.csv", ("economy_consumption", "education_career")),
    MasterParameterSpec("occupation_group", "ISCO-08 broad occupation group", "core", "Education, Labour & Income", "categorical", Evidence.REGIONAL_SURVEY_INFERENCE, "labor_force_indicators.csv", ("economy_consumption", "digital_economy", "education_career")),
    MasterParameterSpec("economic_sector", "NACE Rev.2 economic activity sector", "core", "Education, Labour & Income", "categorical", Evidence.CONDITIONAL_SOURCE, "enterprises_by_sector_and_size.csv", ("economy_consumption", "digital_economy", "education_career")),
    MasterParameterSpec("working_hours_weekly", "Usual weekly working hours", "core", "Education, Labour & Income", "integer", Evidence.REGIONAL_SURVEY_INFERENCE, "labor_force_indicators.csv", ("transit_mobility", "economy_consumption", "education_career"), "hours/week"),
    MasterParameterSpec("ses_tier", "TÜİK register-based SES tier", "core", "Education, Labour & Income", "categorical", Evidence.CONDITIONAL_SOURCE, "socioeconomic_status_and_human_development.csv", ("transit_mobility", "housing_energy", "economy_consumption", "digital_economy", "education_career")),
    MasterParameterSpec("ses_score", "Household Socioeconomic Status (SES) score", "core", "Education, Labour & Income", "float", Evidence.REGIONAL_SURVEY_INFERENCE, "socioeconomic_status_and_human_development.csv", ("economy_consumption", "education_career"), "index"),
    MasterParameterSpec("income_quintile", "Equivalised disposable income quintile", "core", "Education, Labour & Income", "integer", Evidence.REGIONAL_SURVEY_INFERENCE, "socioeconomic_status_and_human_development.csv", ("transit_mobility", "housing_energy", "economy_consumption", "digital_economy", "education_career")),
    MasterParameterSpec("income_band", "Household income bracket", "core", "Education, Labour & Income", "categorical", Evidence.DERIVED, "socioeconomic_status_and_human_development.csv", ("transit_mobility", "housing_energy", "economy_consumption")),
    MasterParameterSpec("estimated_monthly_disposable_income_try", "Estimated monthly disposable income", "core", "Education, Labour & Income", "currency_try", Evidence.REGIONAL_SURVEY_INFERENCE, "gdp_and_economy_by_sector.csv", ("transit_mobility", "housing_energy", "economy_consumption", "education_career"), "TRY/month"),
    MasterParameterSpec("financial_difficulty", "Perceived household budget strain", "core", "Education, Labour & Income", "categorical", Evidence.CONDITIONAL_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("transit_mobility", "housing_energy", "economy_consumption")),
    MasterParameterSpec("unexpected_expense_capacity", "Capacity to cover unexpected expense", "core", "Education, Labour & Income", "boolean", Evidence.REGIONAL_SURVEY_INFERENCE, "wellbeing_and_life_satisfaction_indicators.csv", ("housing_energy", "economy_consumption")),

    # ======================================================== 2. BEHAVIOR (17)
    # 2A. Mobility & Transit (4)
    MasterParameterSpec("car_ownership", "Household private car access", "behavior", "Mobility & Transit", "boolean", Evidence.REGIONAL_SURVEY_INFERENCE, "road_motor_vehicles_and_transfers.csv", ("transit_mobility", "housing_energy", "economy_consumption")),
    MasterParameterSpec("primary_commute_mode", "Primary daily transport mode", "behavior", "Mobility & Transit", "categorical", Evidence.CONDITIONAL_SOURCE, "ankara_public_transport_ego_and_rail.csv", ("transit_mobility", "public_services_wellbeing")),
    MasterParameterSpec("weekly_transit_trips", "Estimated weekly public transit boardings", "behavior", "Mobility & Transit", "integer", Evidence.REGIONAL_SURVEY_INFERENCE, "ankara_public_transport_ego_and_rail.csv", ("transit_mobility",), "trips/week"),
    MasterParameterSpec("concession_eligibility", "Public transit tariff / Law 4736 status", "behavior", "Mobility & Transit", "categorical", Evidence.RULE_CONSTRAINED, "ankara_public_transport_ego_and_rail.csv", ("transit_mobility", "public_services_wellbeing")),
    # 2B. Digital Behaviour (6)
    MasterParameterSpec("internet_at_home", "Fixed/broadband household internet access", "behavior", "Digital Behaviour", "boolean", Evidence.CONDITIONAL_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("digital_economy", "education_career")),
    MasterParameterSpec("internet_use_frequency", "Internet usage frequency", "behavior", "Digital Behaviour", "categorical", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_ict_survey_model", ("digital_economy", "education_career")),
    MasterParameterSpec("egovernment_use", "e-Devlet (e-Government) usage", "behavior", "Digital Behaviour", "boolean", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_ict_survey_model", ("digital_economy", "public_services_wellbeing")),
    MasterParameterSpec("ecommerce_use", "Online shopping (e-commerce) usage", "behavior", "Digital Behaviour", "boolean", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_ict_survey_model", ("economy_consumption", "digital_economy")),
    MasterParameterSpec("online_banking_use", "Digital / mobile banking usage", "behavior", "Digital Behaviour", "boolean", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_ict_survey_model", ("economy_consumption", "digital_economy")),
    MasterParameterSpec("social_media_and_news_use", "Digital news & social network engagement", "behavior", "Digital Behaviour", "categorical", Evidence.REGIONAL_SURVEY_INFERENCE, "sports_clubs_and_media_indicators.csv", ("digital_economy", "public_services_wellbeing")),
    # 2C. Consumption Budget Shares (7)
    MasterParameterSpec("food_spending_share", "Food & non-alcoholic beverages budget share", "behavior", "Consumption Budget Shares (HBA)", "share", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_hba_engel_model", ("economy_consumption",), "share"),
    MasterParameterSpec("housing_and_energy_spending_share", "Housing, rent & utilities budget share", "behavior", "Consumption Budget Shares (HBA)", "share", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_hba_engel_model", ("housing_energy", "economy_consumption"), "share"),
    MasterParameterSpec("transport_spending_share", "Transport & fuel/transit budget share", "behavior", "Consumption Budget Shares (HBA)", "share", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_hba_engel_model", ("transit_mobility", "economy_consumption"), "share"),
    MasterParameterSpec("restaurant_and_hotel_spending_share", "Dining out & hospitality budget share", "behavior", "Consumption Budget Shares (HBA)", "share", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_hba_engel_model", ("economy_consumption",), "share"),
    MasterParameterSpec("clothing_spending_share", "Clothing & footwear budget share", "behavior", "Consumption Budget Shares (HBA)", "share", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_hba_engel_model", ("economy_consumption",), "share"),
    MasterParameterSpec("communication_spending_share", "Telecom & internet budget share", "behavior", "Consumption Budget Shares (HBA)", "share", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_hba_engel_model", ("digital_economy", "economy_consumption"), "share"),
    MasterParameterSpec("recreation_and_other_spending_share", "Health, culture, education & other share", "behavior", "Consumption Budget Shares (HBA)", "share", Evidence.REGIONAL_SURVEY_INFERENCE, "tuik_hba_engel_model", ("economy_consumption", "education_career"), "share"),

    # ========================================================= 3. OVERLAY (13)
    # 3A. Subjective Wellbeing & Service Satisfaction (10)
    MasterParameterSpec("happiness_status", "Self-reported happiness category", "overlay", "Subjective Wellbeing & Service Satisfaction", "categorical", Evidence.CONDITIONAL_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("public_services_wellbeing",)),
    MasterParameterSpec("life_satisfaction_score", "Overall life satisfaction (1–10)", "overlay", "Subjective Wellbeing & Service Satisfaction", "integer", Evidence.CONDITIONAL_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("economy_consumption", "public_services_wellbeing"), "1-10 scale"),
    MasterParameterSpec("job_or_daily_activity_satisfaction", "Work / daily activity satisfaction", "overlay", "Subjective Wellbeing & Service Satisfaction", "categorical", Evidence.CONDITIONAL_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("education_career", "public_services_wellbeing")),
    MasterParameterSpec("perceived_night_safety", "Feels safe walking alone at night", "overlay", "Subjective Wellbeing & Service Satisfaction", "categorical", Evidence.CONDITIONAL_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("transit_mobility", "public_services_wellbeing")),
    MasterParameterSpec("health_service_satisfaction", "Public health service satisfaction", "overlay", "Subjective Wellbeing & Service Satisfaction", "categorical", Evidence.CONDITIONAL_SOURCE, "municipal_and_public_services_satisfaction.csv", ("public_services_wellbeing",)),
    MasterParameterSpec("education_service_satisfaction", "Public education service satisfaction", "overlay", "Subjective Wellbeing & Service Satisfaction", "categorical", Evidence.CONDITIONAL_SOURCE, "municipal_and_public_services_satisfaction.csv", ("education_career", "public_services_wellbeing")),
    MasterParameterSpec("public_transport_satisfaction", "Municipal public transit satisfaction", "overlay", "Subjective Wellbeing & Service Satisfaction", "categorical", Evidence.CONDITIONAL_SOURCE, "municipal_and_public_services_satisfaction.csv", ("transit_mobility", "public_services_wellbeing")),
    MasterParameterSpec("municipal_cleaning_and_water_satisfaction", "Municipal water & waste service satisfaction", "overlay", "Subjective Wellbeing & Service Satisfaction", "categorical", Evidence.CONDITIONAL_SOURCE, "municipal_and_public_services_satisfaction.csv", ("housing_energy", "public_services_wellbeing")),
    MasterParameterSpec("green_area_satisfaction", "Municipal parks & green space satisfaction", "overlay", "Subjective Wellbeing & Service Satisfaction", "categorical", Evidence.CONDITIONAL_SOURCE, "municipal_and_public_services_satisfaction.csv", ("housing_energy", "public_services_wellbeing")),
    MasterParameterSpec("perceived_housing_or_noise_problem", "Reports dwelling quality or street noise issue", "overlay", "Subjective Wellbeing & Service Satisfaction", "boolean", Evidence.CONDITIONAL_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("housing_energy", "public_services_wellbeing")),
    # 3B. Behavioral Decision Sensitivities (3)
    MasterParameterSpec("price_sensitivity", "Tariff / price shock sensitivity index", "overlay", "Behavioral Decision Sensitivities", "float", Evidence.DERIVED, "derived_from_income_strain_hh_size", ("transit_mobility", "housing_energy", "economy_consumption"), "0-1 index"),
    MasterParameterSpec("commute_time_sensitivity", "Travel-time & schedule rigidity sensitivity", "overlay", "Behavioral Decision Sensitivities", "float", Evidence.DERIVED, "derived_from_work_student_commute", ("transit_mobility",), "0-1 index"),
    MasterParameterSpec("digital_adoption_propensity", "Digital self-service adoption propensity", "overlay", "Behavioral Decision Sensitivities", "float", Evidence.DERIVED, "derived_from_ict_and_education", ("digital_economy", "education_career"), "0-1 index"),

    # ========================================================= 4. CONTEXT (18)
    MasterParameterSpec("nuts1_code", "İBBS-1 statistical region", "context", "Local Geographic & Infrastructure Context", "categorical", Evidence.DERIVED, "geography.py", ("economy_consumption", "education_career")),
    MasterParameterSpec("nuts2_code", "İBBS-2 statistical subregion", "context", "Local Geographic & Infrastructure Context", "categorical", Evidence.DERIVED, "geography.py", ("economy_consumption", "education_career")),
    MasterParameterSpec("nuts3_code", "İBBS-3 province code", "context", "Local Geographic & Infrastructure Context", "categorical", Evidence.DERIVED, "geography.py", ()),
    MasterParameterSpec("local_population", "Local resident population (district or province)", "context", "Local Geographic & Infrastructure Context", "integer", Evidence.DIRECT_SOURCE, "population_total_and_growth.csv", ("transit_mobility", "public_services_wellbeing"), "persons"),
    MasterParameterSpec("provincial_population_density_km2", "Provincial population density", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "population_total_and_growth.csv", ("transit_mobility", "housing_energy"), "persons/km²"),
    MasterParameterSpec("provincial_median_age", "Provincial median age", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "population_structural_indicators.csv", ("public_services_wellbeing",), "years"),
    MasterParameterSpec("local_ses_average_score", "Local average SES score (district or province)", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "socioeconomic_status_and_human_development.csv", ("housing_energy", "economy_consumption"), "index"),
    MasterParameterSpec("provincial_gdp_per_capita_try", "Provincial GDP per capita", "context", "Local Geographic & Infrastructure Context", "currency_try", Evidence.DIRECT_SOURCE, "gdp_and_economy_by_sector.csv", ("economy_consumption", "digital_economy"), "TRY"),
    MasterParameterSpec("provincial_unemployment_rate_pct", "Provincial unemployment rate", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "labor_force_indicators.csv", ("economy_consumption", "education_career"), "%"),
    MasterParameterSpec("provincial_employment_rate_pct", "Provincial employment rate", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "labor_force_indicators.csv", ("economy_consumption", "education_career"), "%"),
    MasterParameterSpec("provincial_mean_years_of_schooling", "Provincial mean years of schooling (25+)", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "education_duration_and_schooling_expectancy.csv", ("education_career",), "years"),
    MasterParameterSpec("provincial_cars_per_1000_residents", "Registered passenger cars per 1,000 residents", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DERIVED, "road_motor_vehicles_and_transfers.csv", ("transit_mobility",), "cars/1k"),
    MasterParameterSpec("provincial_physicians_per_10k_residents", "Physicians per 10,000 residents", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DERIVED, "health_infrastructure_and_personnel.csv", ("public_services_wellbeing",), "per 10k"),
    MasterParameterSpec("provincial_cinema_theatre_audience_per_100", "Cinema & theatre attendance per 100 residents", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("digital_economy",), "per 100"),
    MasterParameterSpec("provincial_pm10_air_pollution_ug_m3", "Provincial PM10 air pollution concentration", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "wellbeing_and_life_satisfaction_indicators.csv", ("housing_energy", "public_services_wellbeing"), "µg/m³"),
    MasterParameterSpec("provincial_annual_mean_temp_c", "Annual mean temperature (MGM)", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "climate_temperature_and_precipitation.csv", ("housing_energy",), "°C"),
    MasterParameterSpec("provincial_jan_mean_temp_c", "January mean winter temperature (MGM)", "context", "Local Geographic & Infrastructure Context", "float", Evidence.DIRECT_SOURCE, "climate_temperature_and_precipitation.csv", ("housing_energy",), "°C"),
    MasterParameterSpec("reference_year", "Population build reference year", "context", "Local Geographic & Infrastructure Context", "integer", Evidence.DERIVED, "manifest", ("transit_mobility", "housing_energy", "economy_consumption", "digital_economy", "public_services_wellbeing", "education_career")),
)

SPEC_BY_FIELD: dict[str, MasterParameterSpec] = {s.field: s for s in MASTER_PARAMETER_SPECS}
LAYER_TITLES: dict[PersonaLayer, str] = {
    "core": "Layer 1 · Core Demography, Household, Dwelling & Socioeconomics",
    "behavior": "Layer 2 · Mobility, Digital & Consumption Behaviour",
    "overlay": "Layer 3 · Survey-Grounded Wellbeing, Satisfaction & Sensitivities",
    "context": "Layer 4 · Local Geographic, Economic & Climate Context",
}
DOMAIN_LABELS: dict[str, str] = {
    "transit_mobility": "Urban Transit & Mobility Policy",
    "housing_energy": "Housing, Rent & Residential Energy",
    "economy_consumption": "Household Inflation, Tax & Consumption",
    "digital_economy": "Digital Services, FinTech & e-Devlet",
    "public_services_wellbeing": "Municipal Services & Civic Wellbeing",
    "education_career": "Education, Youth & Labour Market",
    "full_84": "Complete 84-Parameter Master Profile",
}


def resolve_tuik_data_dir(
    tuik_package_dir: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> Path | None:
    """Resolve the active 41-dataset TÜİK CSV folder (`tuik_package_dir` or tracked `tuik_province_data`)."""
    candidates: list[Path] = []
    if tuik_package_dir is not None:
        candidates.append(Path(tuik_package_dir))
    root = Path(repo_root) if repo_root is not None else REPO_ROOT_DEFAULT
    candidates.append(root / "tuik_province_data")
    candidates.append(REPO_ROOT_DEFAULT / "tuik_province_data")
    for cand in candidates:
        if cand.is_dir() and (cand / "socioeconomic_status_and_human_development.csv").is_file():
            return cand
    return None


def _read_latest_provincial(
    csv_path: Path,
    wanted: set[str] | None,
    max_year: int | None,
) -> dict[tuple[str, str], tuple[int, float]]:
    out: dict[tuple[str, str], tuple[int, float]] = {}
    if not csv_path.is_file():
        return out
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            ind = (row.get("indicator") or "").strip()
            if not ind or (wanted is not None and ind not in wanted):
                continue
            raw_yr = (row.get("year") or "").strip()
            yr = int(raw_yr[:4]) if len(raw_yr) >= 4 and raw_yr[:4].isdigit() else None
            if yr is None or (max_year is not None and yr > max_year):
                continue
            code = (row.get("province_code") or "").strip().zfill(2)
            raw_val = (row.get("value") or "").strip()
            if not raw_val:
                continue
            try:
                val = float(raw_val)
            except ValueError:
                continue
            prev = out.get((code, ind))
            if prev is None or yr >= prev[0]:
                out[(code, ind)] = (yr, val)
    return out


def _norm_probs(weights: Sequence[float], fallback: Sequence[float]) -> tuple[float, ...]:
    cleaned = [max(0.0, float(w)) for w in weights]
    tot = sum(cleaned)
    if tot <= 1e-9:
        fb_tot = sum(fallback)
        return tuple(float(x) / fb_tot for x in fallback)
    return tuple(w / tot for w in cleaned)


@functools.lru_cache(maxsize=8)
def load_master_tuik_tables(
    tuik_dir_str: str,
    reference_year: int | None = None,
) -> dict[str, Any]:
    """Load and normalize provincial (81 provinces) and Ankara (25 districts + EGO) lookup tables."""
    root = Path(tuik_dir_str)
    pop_tot = _read_latest_provincial(
        root / "population_total_and_growth.csv",
        {"total_population", "population_density"},
        reference_year,
    )
    pop_str = _read_latest_provincial(
        root / "population_structural_indicators.csv",
        {"median_age_total"},
        reference_year,
    )
    urb = _read_latest_provincial(
        root / "population_urban_rural.csv",
        {
            "pop_degurba_dense_urban_male",
            "pop_degurba_intermediate_urban_male",
            "pop_degurba_rural_male",
            "pop_degurba_dense_urban_female",
            "pop_degurba_intermediate_urban_female",
            "pop_degurba_rural_female",
        },
        reference_year,
    )
    hh = _read_latest_provincial(
        root / "households_size_and_types.csv",
        {
            "average_household_size",
            "households_one_person",
            "households_nuclear_couple_only",
            "households_nuclear_couple_with_children",
            "households_nuclear_lone_parent",
            "households_extended_family",
            "households_multi_person_no_family",
        },
        reference_year,
    )
    housing = _read_latest_provincial(
        root / "housing_stock_and_dwelling_characteristics.csv",
        {
            "ownership_owner_occupied_pct",
            "ownership_tenant_pct",
            "ownership_other_pct",
            "dwellings_1_2_rooms_pct",
            "dwellings_3_rooms_pct",
            "dwellings_4_rooms_pct",
            "dwellings_5plus_rooms_pct",
            "building_age_1980_and_before_pct",
            "building_age_1981_2000_pct",
            "building_age_2001_and_after_pct",
            "heating_system_individual_central_pct",
            "heating_system_building_central_pct",
            "heating_system_stove_pct",
            "heating_system_other_pct",
            "heating_fuel_natural_gas_pct",
            "heating_fuel_solid_pct",
            "heating_fuel_other_pct",
            "building_elevator_available_pct",
            "building_parking_available_pct",
        },
        reference_year,
    )
    mig_birth = _read_latest_provincial(
        root / "internal_migration_and_place_of_birth.csv",
        {"pop_born_in_other_province_pct", "internal_in_migration"},
        reference_year,
    )
    mig_reasons_keys = (
        "in_migration_reason_education",
        "in_migration_reason_starting_or_finding_job",
        "in_migration_reason_job_assignment_or_transfer",
        "in_migration_reason_marital_or_family_change",
        "in_migration_reason_better_housing_and_living_conditions",
        "in_migration_reason_buying_a_house",
        "in_migration_reason_dependent_household_family_member",
        "in_migration_reason_returning_to_family_or_hometown",
        "in_migration_reason_health_or_care",
        "in_migration_reason_retirement",
    )
    mig_reason = _read_latest_provincial(
        root / "internal_migration_by_reason.csv",
        set(mig_reasons_keys),
        reference_year,
    )
    labour = _read_latest_provincial(
        root / "labor_force_indicators.csv",
        {"employment_rate", "unemployment_rate", "labor_force_participation_rate"},
        reference_year,
    )
    gdp = _read_latest_provincial(
        root / "gdp_and_economy_by_sector.csv",
        {
            "gdp_per_capita_try",
            "gdp_sector_a_agriculture",
            "gdp_sector_bcde_industry",
            "gdp_sector_f_construction",
            "gdp_sector_ghi_services_trade_transport_accomm",
            "gdp_sector_j_info_communication",
            "gdp_sector_k_finance_insurance",
            "gdp_sector_mn_professional_admin_support",
            "gdp_sector_opq_public_admin_edu_health",
            "gdp_sector_rst_other_services",
        },
        reference_year,
    )
    ses = _read_latest_provincial(
        root / "socioeconomic_status_and_human_development.csv",
        {
            "ses_average_score",
            "ses_share_a_and_a_plus_pct",
            "ses_share_b_pct",
            "ses_share_c1_and_c2_middle_pct",
            "ses_share_d_lower_pct",
            "ses_share_e_lowest_pct",
        },
        reference_year,
    )
    edu_dur = _read_latest_provincial(
        root / "education_duration_and_schooling_expectancy.csv",
        {"mean_years_of_schooling_total"},
        reference_year,
    )
    veh = _read_latest_provincial(
        root / "road_motor_vehicles_and_transfers.csv",
        {"registered_vehicles_car"},
        reference_year,
    )
    wb = _read_latest_provincial(
        root / "wellbeing_and_life_satisfaction_indicators.csv",
        {
            "happiness_happy_male_pct",
            "happiness_neutral_male_pct",
            "happiness_unhappy_male_pct",
            "happiness_happy_female_pct",
            "happiness_neutral_female_pct",
            "happiness_unhappy_female_pct",
            "happiness_happy_total_pct",
            "happiness_neutral_total_pct",
            "happiness_unhappy_total_pct",
            "wellbeing_life_satisfaction_index",
            "wb_ind_job_satisfaction_pct",
            "wb_ind_feeling_safe_walking_night_pct",
            "wb_ind_failing_basic_needs_hh_pct",
            "wb_ind_internet_subscriptions_per_100",
            "wb_ind_avg_daily_earnings_try",
            "wb_ind_savings_deposit_per_capita_try",
            "wb_ind_dwelling_quality_problem_pct",
            "wb_ind_street_noise_problem_hh_pct",
            "wb_ind_cinema_theatre_audience_per_100",
            "wb_ind_pm10_air_pollution_ug_m3",
            "wb_ind_public_transport_satisfaction_pct",
            "wb_ind_public_health_service_satisfaction_pct",
            "wb_ind_public_edu_service_satisfaction_pct",
        },
        reference_year,
    )
    muni = _read_latest_provincial(
        root / "municipal_and_public_services_satisfaction.csv",
        {
            "muni_satisfaction_public_transport_pct",
            "muni_satisfaction_waste_collection_pct",
            "muni_satisfaction_network_water_pct",
            "muni_satisfaction_green_areas_pct",
            "public_satisfaction_health_pct",
            "public_satisfaction_education_pct",
        },
        reference_year,
    )
    health = _read_latest_provincial(
        root / "health_infrastructure_and_personnel.csv",
        {"physicians_total"},
        reference_year,
    )
    climate = _read_latest_provincial(
        root / "climate_temperature_and_precipitation.csv",
        {"annual_mean_temperature_c", "jan_mean_temperature_c"},
        reference_year,
    )

    def _v(tbl: dict, code: str, ind: str, default: float | None = None) -> float | None:
        pair = tbl.get((code, ind))
        return pair[1] if pair is not None else default

    def _yr(tbl: dict, code: str, ind: str) -> int | None:
        pair = tbl.get((code, ind))
        return pair[0] if pair is not None else None

    provinces: dict[str, dict[str, Any]] = {}
    for p in geo.PROVINCES:
        c = p.code
        tot_pop = _v(pop_tot, c, "total_population")
        cars = _v(veh, c, "registered_vehicles_car")
        docs = _v(health, c, "physicians_total")
        cars_1k = (1000.0 * cars / tot_pop) if (cars is not None and tot_pop and tot_pop > 0) else None
        docs_10k = (10_000.0 * docs / tot_pop) if (docs is not None and tot_pop and tot_pop > 0) else None
        in_mig = _v(mig_birth, c, "internal_in_migration")
        move_rate = (in_mig / tot_pop) if (in_mig is not None and tot_pop and tot_pop > 0) else 0.032

        provinces[c] = {
            "province_code": c,
            "total_population": round(tot_pop) if tot_pop is not None else None,
            "population_year": _yr(pop_tot, c, "total_population"),
            "population_density": _v(pop_tot, c, "population_density"),
            "median_age": _v(pop_str, c, "median_age_total"),
            "degurba_male": _norm_probs(
                (
                    _v(urb, c, "pop_degurba_dense_urban_male", 0.0) or 0.0,
                    _v(urb, c, "pop_degurba_intermediate_urban_male", 0.0) or 0.0,
                    _v(urb, c, "pop_degurba_rural_male", 0.0) or 0.0,
                ),
                (0.68, 0.17, 0.15),
            ),
            "degurba_female": _norm_probs(
                (
                    _v(urb, c, "pop_degurba_dense_urban_female", 0.0) or 0.0,
                    _v(urb, c, "pop_degurba_intermediate_urban_female", 0.0) or 0.0,
                    _v(urb, c, "pop_degurba_rural_female", 0.0) or 0.0,
                ),
                (0.69, 0.17, 0.14),
            ),
            "degurba_year": _yr(urb, c, "pop_degurba_dense_urban_male"),
            "born_other_pct": (_v(mig_birth, c, "pop_born_in_other_province_pct", 34.0) or 34.0) / 100.0,
            "born_other_year": _yr(mig_birth, c, "pop_born_in_other_province_pct"),
            "annual_move_rate": max(0.008, min(0.12, move_rate)),
            "mig_reason_probs": _norm_probs(
                tuple(_v(mig_reason, c, k, 0.0) or 0.0 for k in mig_reasons_keys),
                (0.18, 0.14, 0.11, 0.10, 0.16, 0.05, 0.14, 0.06, 0.03, 0.03),
            ),
            "mig_reason_year": _yr(mig_reason, c, "in_migration_reason_education"),
            "avg_hh_size": _v(hh, c, "average_household_size", 3.15) or 3.15,
            "hh_type_probs": _norm_probs(
                (
                    _v(hh, c, "households_one_person", 0.0) or 0.0,
                    _v(hh, c, "households_nuclear_couple_only", 0.0) or 0.0,
                    _v(hh, c, "households_nuclear_couple_with_children", 0.0) or 0.0,
                    _v(hh, c, "households_nuclear_lone_parent", 0.0) or 0.0,
                    _v(hh, c, "households_extended_family", 0.0) or 0.0,
                    _v(hh, c, "households_multi_person_no_family", 0.0) or 0.0,
                ),
                (0.19, 0.21, 0.36, 0.10, 0.11, 0.03),
            ),
            "hh_year": _yr(hh, c, "average_household_size"),
            "tenure_probs": _norm_probs(
                (
                    _v(housing, c, "ownership_owner_occupied_pct", 0.0) or 0.0,
                    _v(housing, c, "ownership_tenant_pct", 0.0) or 0.0,
                    _v(housing, c, "ownership_other_pct", 0.0) or 0.0,
                ),
                (0.57, 0.28, 0.15),
            ),
            "rooms_probs": _norm_probs(
                (
                    _v(housing, c, "dwellings_1_2_rooms_pct", 0.0) or 0.0,
                    _v(housing, c, "dwellings_3_rooms_pct", 0.0) or 0.0,
                    _v(housing, c, "dwellings_4_rooms_pct", 0.0) or 0.0,
                    _v(housing, c, "dwellings_5plus_rooms_pct", 0.0) or 0.0,
                ),
                (0.08, 0.39, 0.44, 0.09),
            ),
            "bldg_age_probs": _norm_probs(
                (
                    _v(housing, c, "building_age_1980_and_before_pct", 0.0) or 0.0,
                    _v(housing, c, "building_age_1981_2000_pct", 0.0) or 0.0,
                    _v(housing, c, "building_age_2001_and_after_pct", 0.0) or 0.0,
                ),
                (0.12, 0.31, 0.57),
            ),
            "heat_sys_probs": _norm_probs(
                (
                    _v(housing, c, "heating_system_individual_central_pct", 0.0) or 0.0,
                    _v(housing, c, "heating_system_building_central_pct", 0.0) or 0.0,
                    _v(housing, c, "heating_system_stove_pct", 0.0) or 0.0,
                    _v(housing, c, "heating_system_other_pct", 0.0) or 0.0,
                ),
                (0.49, 0.16, 0.28, 0.07),
            ),
            "heat_fuel_probs": _norm_probs(
                (
                    _v(housing, c, "heating_fuel_natural_gas_pct", 0.0) or 0.0,
                    _v(housing, c, "heating_fuel_solid_pct", 0.0) or 0.0,
                    _v(housing, c, "heating_fuel_other_pct", 0.0) or 0.0,
                ),
                (0.62, 0.26, 0.12),
            ),
            "elevator_rate": (_v(housing, c, "building_elevator_available_pct", 44.0) or 44.0) / 100.0,
            "parking_rate": (_v(housing, c, "building_parking_available_pct", 38.0) or 38.0) / 100.0,
            "housing_year": _yr(housing, c, "ownership_owner_occupied_pct"),
            "employment_rate": _v(labour, c, "employment_rate"),
            "unemployment_rate": _v(labour, c, "unemployment_rate"),
            "lfpr": _v(labour, c, "labor_force_participation_rate"),
            "labour_year": _yr(labour, c, "employment_rate"),
            "gdp_per_capita_try": _v(gdp, c, "gdp_per_capita_try"),
            "gdp_year": _yr(gdp, c, "gdp_per_capita_try"),
            "sector_probs": _norm_probs(
                (
                    _v(gdp, c, "gdp_sector_a_agriculture", 0.0) or 0.0,
                    _v(gdp, c, "gdp_sector_bcde_industry", 0.0) or 0.0,
                    _v(gdp, c, "gdp_sector_f_construction", 0.0) or 0.0,
                    _v(gdp, c, "gdp_sector_ghi_services_trade_transport_accomm", 0.0) or 0.0,
                    (_v(gdp, c, "gdp_sector_j_info_communication", 0.0) or 0.0)
                    + (_v(gdp, c, "gdp_sector_k_finance_insurance", 0.0) or 0.0),
                    _v(gdp, c, "gdp_sector_mn_professional_admin_support", 0.0) or 0.0,
                    _v(gdp, c, "gdp_sector_opq_public_admin_edu_health", 0.0) or 0.0,
                    _v(gdp, c, "gdp_sector_rst_other_services", 0.0) or 0.0,
                ),
                (0.08, 0.24, 0.07, 0.24, 0.09, 0.08, 0.15, 0.05),
            ),
            "ses_average_score": _v(ses, c, "ses_average_score", 125.0) or 125.0,
            "ses_tier_probs": _norm_probs(
                (
                    _v(ses, c, "ses_share_a_and_a_plus_pct", 0.0) or 0.0,
                    _v(ses, c, "ses_share_b_pct", 0.0) or 0.0,
                    _v(ses, c, "ses_share_c1_and_c2_middle_pct", 0.0) or 0.0,
                    _v(ses, c, "ses_share_d_lower_pct", 0.0) or 0.0,
                    _v(ses, c, "ses_share_e_lowest_pct", 0.0) or 0.0,
                ),
                (0.13, 0.17, 0.37, 0.19, 0.14),
            ),
            "ses_year": _yr(ses, c, "ses_average_score"),
            "mean_schooling_years": _v(edu_dur, c, "mean_years_of_schooling_total"),
            "schooling_year": _yr(edu_dur, c, "mean_years_of_schooling_total"),
            "cars_per_1000": round(cars_1k, 2) if cars_1k is not None else None,
            "hh_car_rate": max(0.12, min(0.76, ((cars_1k or 140.0) * 3.1) / 1000.0)),
            "physicians_per_10k": round(docs_10k, 2) if docs_10k is not None else None,
            "happiness_male": _norm_probs(
                (
                    _v(wb, c, "happiness_happy_male_pct", 0.0) or 0.0,
                    _v(wb, c, "happiness_neutral_male_pct", 0.0) or 0.0,
                    _v(wb, c, "happiness_unhappy_male_pct", 0.0) or 0.0,
                ),
                (0.53, 0.34, 0.13),
            ),
            "happiness_female": _norm_probs(
                (
                    _v(wb, c, "happiness_happy_female_pct", 0.0) or 0.0,
                    _v(wb, c, "happiness_neutral_female_pct", 0.0) or 0.0,
                    _v(wb, c, "happiness_unhappy_female_pct", 0.0) or 0.0,
                ),
                (0.58, 0.31, 0.11),
            ),
            "life_sat_index": _v(wb, c, "wellbeing_life_satisfaction_index", 0.55) or 0.55,
            "job_sat_pct": (_v(wb, c, "wb_ind_job_satisfaction_pct", 68.0) or 68.0) / 100.0,
            "night_safe_pct": (_v(wb, c, "wb_ind_feeling_safe_walking_night_pct", 60.0) or 60.0) / 100.0,
            "basic_needs_fail_pct": (_v(wb, c, "wb_ind_failing_basic_needs_hh_pct", 32.0) or 32.0) / 100.0,
            "internet_sub_per_100": _v(wb, c, "wb_ind_internet_subscriptions_per_100", 78.0) or 78.0,
            "dwelling_problem_pct": (_v(wb, c, "wb_ind_dwelling_quality_problem_pct", 21.0) or 21.0) / 100.0,
            "noise_problem_pct": (_v(wb, c, "wb_ind_street_noise_problem_hh_pct", 18.0) or 18.0) / 100.0,
            "cinema_theatre_per_100": _v(wb, c, "wb_ind_cinema_theatre_audience_per_100"),
            "pm10_ug_m3": _v(wb, c, "wb_ind_pm10_air_pollution_ug_m3"),
            "wb_year": _yr(wb, c, "wb_ind_feeling_safe_walking_night_pct"),
            "health_sat_pct": (_v(muni, c, "public_satisfaction_health_pct", 72.0) or 72.0) / 100.0,
            "edu_sat_pct": (_v(muni, c, "public_satisfaction_education_pct", 68.0) or 68.0) / 100.0,
            "transit_sat_pct": (_v(muni, c, "muni_satisfaction_public_transport_pct", 62.0) or 62.0) / 100.0,
            "water_waste_sat_pct": (
                ((_v(muni, c, "muni_satisfaction_waste_collection_pct", 70.0) or 70.0)
                 + (_v(muni, c, "muni_satisfaction_network_water_pct", 70.0) or 70.0))
                / 200.0
            ),
            "green_sat_pct": (_v(muni, c, "muni_satisfaction_green_areas_pct", 58.0) or 58.0) / 100.0,
            "muni_year": _yr(muni, c, "muni_satisfaction_public_transport_pct"),
            "annual_mean_temp_c": _v(climate, c, "annual_mean_temperature_c"),
            "jan_mean_temp_c": _v(climate, c, "jan_mean_temperature_c"),
            "climate_year": _yr(climate, c, "annual_mean_temperature_c"),
        }

    # Load Ankara 25-district population & SES tables
    ankara_districts: list[dict[str, Any]] = []
    dist_pop_path = root / "ankara_district_population_and_growth.csv"
    dist_ses_path = root / "ankara_district_socioeconomic_and_housing.csv"
    if dist_pop_path.is_file():
        d_pop: dict[tuple[str, str], tuple[int, float]] = {}
        with dist_pop_path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                dname = (row.get("district_name") or "").strip()
                ind = (row.get("indicator") or "").strip()
                raw_yr = (row.get("year") or "").strip()
                yr = int(raw_yr[:4]) if len(raw_yr) >= 4 and raw_yr[:4].isdigit() else None
                if not dname or not ind or yr is None or (reference_year is not None and yr > reference_year):
                    continue
                try:
                    val = float(row.get("value") or "")
                except ValueError:
                    continue
                prev = d_pop.get((dname, ind))
                if prev is None or yr >= prev[0]:
                    d_pop[(dname, ind)] = (yr, val)

        d_ses: dict[tuple[str, str], tuple[int, float]] = {}
        if dist_ses_path.is_file():
            with dist_ses_path.open("r", encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    dname = (row.get("district_name") or "").strip()
                    ind = (row.get("indicator") or "").strip()
                    raw_yr = (row.get("year") or "").strip()
                    yr = int(raw_yr[:4]) if len(raw_yr) >= 4 and raw_yr[:4].isdigit() else None
                    if not dname or not ind or yr is None or (reference_year is not None and yr > reference_year):
                        continue
                    try:
                        val = float(row.get("value") or "")
                    except ValueError:
                        continue
                    prev = d_ses.get((dname, ind))
                    if prev is None or yr >= prev[0]:
                        d_ses[(dname, ind)] = (yr, val)

        names = sorted({k[0] for k in d_pop if k[1] == "total_population"})
        for dname in names:
            tot = d_pop.get((dname, "total_population"), (2025, 0.0))[1]
            urb_p = d_pop.get((dname, "urban_center_population"), (2025, tot * 0.9))[1]
            rur_p = d_pop.get((dname, "rural_town_village_population"), (2025, max(0.0, tot - urb_p)))[1]
            ses_avg = d_ses.get((dname, "ses_average_score"), (2023, 145.0))[1]
            tiers = _norm_probs(
                (
                    d_ses.get((dname, "ses_pct_upper_a_aplus"), (2023, 0.0))[1],
                    d_ses.get((dname, "ses_pct_lower_upper_b"), (2023, 0.0))[1],
                    d_ses.get((dname, "ses_pct_middle_c1_c2"), (2023, 0.0))[1],
                    d_ses.get((dname, "ses_pct_lower_d"), (2023, 0.0))[1],
                    d_ses.get((dname, "ses_pct_lowest_e"), (2023, 0.0))[1],
                ),
                (0.20, 0.20, 0.36, 0.14, 0.10),
            )
            ankara_districts.append({
                "district_name": dname,
                "total_population": round(tot),
                "urban_pop": max(1.0, urb_p),
                "rural_pop": max(1.0, rur_p),
                "ses_average_score": ses_avg,
                "ses_tier_probs": tiers,
                "pop_year": d_pop.get((dname, "total_population"), (2025, 0.0))[0],
                "ses_year": d_ses.get((dname, "ses_average_score"), (2023, 0.0))[0],
            })

    return {"provinces": provinces, "ankara_districts": tuple(ankara_districts)}


_DISPLAY_LABELS: dict[str, str] = {
    "dense_urban": "Dense urban centre",
    "intermediate_urban": "Intermediate town / suburb",
    "rural": "Rural grid / village",
    "one_person": "One-person household",
    "nuclear_couple_only": "Married couple without resident children",
    "nuclear_couple_with_children": "Nuclear family with children",
    "nuclear_lone_parent": "Lone-parent family",
    "extended_family": "Extended multi-generational family",
    "multi_person_no_family": "Non-family shared household",
    "single_adult": "Single adult householder",
    "spouse_or_partner": "Spouse / joint householder",
    "lone_parent": "Lone parent householder",
    "adult_child_or_student": "Resident adult child / university student",
    "dependent_minor": "Dependent child (<18)",
    "elder_relative": "Co-residing elder parent / relative",
    "housemate": "Co-residing non-relative housemate",
    "owner_occupied": "Owner-occupied dwelling",
    "tenant": "Private tenant (rented)",
    "lodging_or_family_free": "Employer lodging / rent-free family unit",
    "1_2_rooms": "1–2 rooms (studio / 1+1)",
    "3_rooms": "3 rooms (2+1)",
    "4_rooms": "4 rooms (3+1)",
    "5plus_rooms": "5+ rooms (4+1 or larger)",
    "1980_and_before": "1980 or earlier (pre-code stock)",
    "1981_2000": "1981–2000 (pre-2000 seismic revision)",
    "2001_and_after": "2001 or newer",
    "individual_central_kombi": "Individual combi boiler (kombi / kat kaloriferi)",
    "building_central": "Central building/district heating",
    "stove_soba": "Traditional room stove (soba)",
    "other_ac_electric": "Air-conditioner / electric heater",
    "natural_gas": "Piped natural gas",
    "solid_coal_wood": "Coal / wood solid fuel",
    "electricity_or_other": "Electricity / LPG / geothermal",
    "not_student": "Not currently enrolled",
    "primary_or_secondary_student": "K–12 school student",
    "higher_education_student": "University / associate degree student",
    "adult_continuing_learner": "Postgraduate / continuing vocational learner",
    "employed": "Employed",
    "unemployed": "Unemployed (actively job-seeking)",
    "not_in_labour_force": "Not in labour force",
    "regular_salaried": "Private-sector salaried employee",
    "public_sector_salaried": "Public-sector / civil service employee",
    "self_employed_or_employer": "Self-employed / small business owner",
    "casual_or_seasonal": "Casual / seasonal worker",
    "professionals": "Professionals (ISCO-2)",
    "technicians_associate": "Technicians & associate professionals (ISCO-3)",
    "clerical_service_sales": "Clerical, service & retail workers (ISCO-4/5)",
    "skilled_agricultural_craft": "Skilled agricultural & craft trades (ISCO-6/7)",
    "plant_machine_elementary": "Operators, assemblers & elementary roles (ISCO-8/9)",
    "agriculture": "Agriculture, forestry & fishing (NACE A)",
    "manufacturing_industry": "Manufacturing, mining & utilities (NACE B–E)",
    "construction": "Construction (NACE F)",
    "wholesale_retail_trade": "Wholesale, retail, transport & hospitality (NACE G–I)",
    "info_communication_finance": "ICT, finance & insurance (NACE J–K)",
    "professional_admin_services": "Professional, scientific & admin services (NACE M–N)",
    "public_admin_education_health": "Public administration, education & healthcare (NACE O–Q)",
    "other_services": "Arts, personal & community services (NACE R–S)",
    "A_Aplus": "Tier A / A+ (Upper)",
    "B": "Tier B (Upper-Middle)",
    "C1_C2": "Tier C1 / C2 (Middle)",
    "D": "Tier D (Lower-Middle)",
    "E": "Tier E (Lowest)",
    "low": "Low income (Q1–Q2)",
    "middle": "Middle income (Q3–Q4)",
    "high": "High income (Q5)",
    "severe_strain": "Severe difficulty meeting basic household needs",
    "moderate_strain": "Moderate monthly budget strain",
    "manageable": "Manageable household budget",
    "comfortable": "Financially comfortable with savings buffer",
    "municipal_bus": "Municipal / public bus (EGO / ÖHO)",
    "metro_or_rail": "Urban rail / metro (Ankaray, Metro M1–M4, Başkentray)",
    "minibus_or_dolmus": "Minibus / dolmuş",
    "private_car": "Private passenger car",
    "walking_or_cycling": "Walking / active micromobility",
    "service_shuttle": "Employer / school shuttle (servis)",
    "non_commuter": "No regular daily commute",
    "65plus_free_law_4736": "Free municipal transit (Age 65+ Law No. 4736)",
    "student_concession": "Discounted student tariff / subscription",
    "minor_discounted": "Child / youth concession tariff",
    "standard_adult": "Full adult fare tariff",
    "daily": "Daily active user",
    "weekly": "Several times per week",
    "rarely": "Occasional (< weekly)",
    "never": "Non-user",
    "active_daily": "Daily digital news & social media user",
    "occasional": "Occasional reader / social user",
    "non_user": "Offline / traditional TV-only",
    "happy": "Happy",
    "neutral": "Moderately happy / neutral",
    "unhappy": "Unhappy",
    "satisfied": "Satisfied",
    "moderately_satisfied": "Partially satisfied / neutral",
    "dissatisfied": "Dissatisfied",
    "safe": "Feels safe",
    "cautious": "Somewhat cautious",
    "unsafe": "Feels unsafe",
    "education": "University / educational enrollment",
    "starting_or_finding_job": "Starting or seeking employment",
    "job_assignment_or_transfer": "Civil-service / corporate job assignment",
    "marital_or_family_change": "Marriage or family formation",
    "better_housing_and_living_conditions": "Better housing & neighbourhood conditions",
    "buying_a_house": "Home purchase",
    "dependent_household_family_member": "Moved with family / household",
    "returning_to_family_or_hometown": "Return to family / hometown",
    "health_or_care": "Healthcare or family caregiving",
    "retirement": "Retirement relocation",
    "not_applicable": "Not applicable",
}


def _format_display(spec: MasterParameterSpec, value: Any) -> str:
    if value is None:
        return "Not available"
    if value == "not_applicable":
        return "Not applicable"
    if spec.dtype == "boolean":
        return "Yes" if bool(value) else "No"
    if spec.dtype == "currency_try":
        return f"{float(value):,.0f} TRY" + ("/mo" if spec.unit == "TRY/month" else "")
    if spec.dtype == "share":
        return f"{float(value) * 100.0:.1f}%"
    if spec.dtype == "float":
        if spec.unit == "%":
            return f"{float(value):.1f}%"
        if spec.unit == "0-1 index":
            return f"{float(value):.2f}"
        if spec.unit == "°C":
            return f"{float(value):.1f} °C"
        return f"{float(value):,.1f}" + (f" {spec.unit}" if spec.unit and spec.unit != "index" else "")
    if spec.dtype == "integer":
        if spec.field == "reference_year":
            return str(int(value))
        if spec.field == "income_quintile":
            return f"Q{int(value)} (Quintile {int(value)} of 5)"
        if spec.field == "life_satisfaction_score":
            return f"{int(value)} / 10"
        return f"{int(value):,}" + (f" {spec.unit}" if spec.unit else "")
    if spec.field in VOCABULARIES and isinstance(value, str):
        try:
            return VOCABULARIES[spec.field].display(value)
        except KeyError:
            pass
    return _DISPLAY_LABELS.get(str(value), str(value))


def enrich_master_persona(
    record: Mapping[str, Any],
    *,
    tuik_package_dir: Path | str | None = None,
    repo_root: Path | str | None = None,
    reference_year: int | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Generate the deterministic 84-parameter, 4-layer persona profile for one resident record."""
    sid = str(record.get("synthetic_id") or "anon")
    code = str(record.get("province_code") or "06").zfill(2)
    prov_info = geo.province(code)
    ref_yr = int(record.get("reference_year") or reference_year or 2025)
    resolved_dir = resolve_tuik_data_dir(tuik_package_dir, repo_root)
    tables = (
        load_master_tuik_tables(str(resolved_dir), reference_year=ref_yr)
        if resolved_dir is not None
        else {"provinces": {}, "ankara_districts": ()}
    )
    pstats = tables["provinces"].get(code) or {}
    stream = Stream(f"enrichment:master:v1:{sid}", int(seed))

    age = int(record.get("age") if isinstance(record.get("age"), (int, float)) else 32)
    age_group = str(record.get("age_group") or f"{(age // 5) * 5}-{(age // 5) * 5 + 4}")
    sex = str(record.get("sex") or "female").lower()
    marital_raw = record.get("marital_status")
    marital = "not_applicable" if age < 15 else str(marital_raw or ("never_married" if age < 26 else "married"))
    urbanicity = str(record.get("urbanicity") or "province_district_centre")
    is_urban_center = "town" not in urbanicity.lower() and "village" not in urbanicity.lower() and "rural" not in urbanicity.lower()

    # --- 1. DEGURBA & District (Ankara 25 districts)
    deg_probs = pstats.get("degurba_male" if sex == "male" else "degurba_female") or (0.68, 0.17, 0.15)
    if is_urban_center:
        deg_tilted = _norm_probs((deg_probs[0] * 1.35, deg_probs[1] * 1.05, deg_probs[2] * 0.15), (0.78, 0.19, 0.03))
    else:
        deg_tilted = _norm_probs((deg_probs[0] * 0.08, deg_probs[1] * 0.85, deg_probs[2] * 1.95), (0.05, 0.30, 0.65))
    degurba_class = ("dense_urban", "intermediate_urban", "rural")[stream.weighted_index(cumulative(deg_tilted))]

    ank_districts: Sequence[dict[str, Any]] = tables.get("ankara_districts") or ()
    district_name: str | None = None
    dist_entry: dict[str, Any] | None = None
    if code == "06" and ank_districts:
        d_weights = [d["urban_pop"] if is_urban_center else d["rural_pop"] for d in ank_districts]
        dist_entry = ank_districts[stream.weighted_index(cumulative(_norm_probs(d_weights, [1.0] * len(ank_districts))))]
        district_name = dist_entry["district_name"]

    # --- 2. Migration & Place of Birth
    base_born_other = float(pstats.get("born_other_pct") or 0.34)
    age_mig_mult = 0.55 if age < 18 else (1.22 if 18 <= age <= 49 else 1.05)
    born_in_other = stream.random() < max(0.03, min(0.88, base_born_other * age_mig_mult))
    base_move = float(pstats.get("annual_move_rate") or 0.032)
    move_mult = 2.35 if 18 <= age <= 27 else (1.20 if 28 <= age <= 39 else 0.55)
    moved_last_year = stream.random() < max(0.004, min(0.30, base_move * move_mult))

    mig_reason_codes = (
        "education",
        "starting_or_finding_job",
        "job_assignment_or_transfer",
        "marital_or_family_change",
        "better_housing_and_living_conditions",
        "buying_a_house",
        "dependent_household_family_member",
        "returning_to_family_or_hometown",
        "health_or_care",
        "retirement",
    )
    if moved_last_year or born_in_other:
        r_probs = list(pstats.get("mig_reason_probs") or (0.18, 0.14, 0.11, 0.10, 0.16, 0.05, 0.14, 0.06, 0.03, 0.03))
        if age < 18:
            tilts = (0.25, 0.0, 0.0, 0.0, 0.4, 0.1, 3.8, 0.4, 0.2, 0.0)
        elif 18 <= age <= 24:
            tilts = (2.8, 1.5, 0.4, 0.7, 0.5, 0.1, 0.7, 0.4, 0.1, 0.0)
        elif age >= 60:
            tilts = (0.0, 0.1, 0.1, 0.3, 1.2, 1.1, 0.6, 2.5, 2.8, 4.0)
        else:
            tilts = (0.2, 1.5, 1.7, 1.3, 1.3, 1.3, 0.7, 0.7, 0.4, 0.1)
        adj_r = _norm_probs([p * t for p, t in zip(r_probs, tilts)], (0.1,) * 10)
        migration_reason = mig_reason_codes[stream.weighted_index(cumulative(adj_r))]
    else:
        migration_reason = "not_applicable"

    # --- 3. Education, Student Status & Labour Force
    edu_raw = record.get("education_level")
    if age < 6:
        education_level = "not_applicable"
    elif edu_raw and edu_raw not in ("unavailable", "not_applicable"):
        education_level = str(edu_raw)
    else:
        if age < 14:
            education_level = "primary"
        elif age < 18:
            education_level = "lower_secondary"
        else:
            edu_opts = ("primary", "lower_secondary", "upper_secondary", "higher_education", "masters")
            edu_p = (0.22, 0.18, 0.31, 0.25, 0.04) if age < 55 else (0.44, 0.16, 0.22, 0.16, 0.02)
            education_level = edu_opts[stream.weighted_index(cumulative(edu_p))]

    is_higher_edu = any(k in education_level for k in ("higher", "bachelor", "masters", "doctorate"))
    is_upper_sec = "upper_secondary" in education_level or "high_school" in education_level
    if 6 <= age <= 17:
        student_status = "primary_or_secondary_student"
    elif 18 <= age <= 24 and (is_upper_sec or is_higher_edu):
        p_uni = 0.62 if (18 <= age <= 22 and is_upper_sec) else (0.28 if is_higher_edu else 0.18)
        if migration_reason == "education":
            p_uni = max(p_uni, 0.85)
        student_status = "higher_education_student" if stream.random() < p_uni else "not_student"
    elif 25 <= age <= 32 and is_higher_edu and stream.random() < 0.09:
        student_status = "adult_continuing_learner"
    else:
        student_status = "not_student"

    lab_raw = record.get("labour_status")
    if age < 15:
        labour_status = "not_applicable"
    elif lab_raw and lab_raw not in ("unavailable", "not_applicable"):
        labour_status = "employed" if str(lab_raw) == "working" else str(lab_raw)
        if labour_status == "retired":
            labour_status = "not_in_labour_force"
    else:
        emp_rate = float(pstats.get("employment_rate") or 49.5) / 100.0
        unemp_rate = float(pstats.get("unemployment_rate") or 8.8) / 100.0
        if student_status in ("primary_or_secondary_student", "higher_education_student"):
            l_probs = (0.16, 0.06, 0.78) if age >= 18 else (0.03, 0.01, 0.96)
        elif age >= 65:
            l_probs = (0.12, 0.01, 0.87)
        else:
            sex_mult = 1.28 if sex == "male" else 0.74
            edu_mult = 1.30 if is_higher_edu else (1.05 if is_upper_sec else 0.82)
            p_emp = max(0.08, min(0.86, emp_rate * sex_mult * edu_mult))
            p_unemp = max(0.02, min(0.24, p_emp * (unemp_rate / max(0.20, 1.0 - unemp_rate))))
            p_nilf = max(0.04, 1.0 - p_emp - p_unemp)
            l_probs = _norm_probs((p_emp, p_unemp, p_nilf), (0.50, 0.08, 0.42))
        labour_status = ("employed", "unemployed", "not_in_labour_force")[stream.weighted_index(cumulative(l_probs))]

    if labour_status == "employed":
        emp_types = ("regular_salaried", "public_sector_salaried", "self_employed_or_employer", "casual_or_seasonal")
        pub_boost = 1.65 if code == "06" else 1.0
        et_w = (
            0.52,
            (0.24 if is_higher_edu else 0.08) * pub_boost,
            0.16 if not is_higher_edu else 0.12,
            0.03 if is_higher_edu else (0.18 if not is_urban_center else 0.09),
        )
        employment_type = emp_types[stream.weighted_index(cumulative(_norm_probs(et_w, (0.55, 0.18, 0.18, 0.09))))]

        occ_groups = (
            "professionals",
            "technicians_associate",
            "clerical_service_sales",
            "skilled_agricultural_craft",
            "plant_machine_elementary",
        )
        if is_higher_edu:
            occ_w = (0.54, 0.24, 0.16, 0.03, 0.03)
        elif is_upper_sec:
            occ_w = (0.07, 0.22, 0.39, 0.17, 0.15)
        else:
            occ_w = (0.01, 0.05, 0.26, 0.34 if not is_urban_center else 0.26, 0.34 if not is_urban_center else 0.42)
        occupation_group = occ_groups[stream.weighted_index(cumulative(occ_w))]

        sec_codes = (
            "agriculture",
            "manufacturing_industry",
            "construction",
            "wholesale_retail_trade",
            "info_communication_finance",
            "professional_admin_services",
            "public_admin_education_health",
            "other_services",
        )
        base_sec = list(pstats.get("sector_probs") or (0.08, 0.24, 0.07, 0.24, 0.09, 0.08, 0.15, 0.05))
        if employment_type == "public_sector_salaried":
            sec_tilts = (0.05, 0.15, 0.10, 0.10, 0.35, 0.30, 4.80, 0.40)
        elif not is_urban_center:
            sec_tilts = (3.60, 0.85, 1.10, 0.80, 0.20, 0.30, 0.70, 0.70)
        elif is_higher_edu:
            sec_tilts = (0.15, 0.85, 0.65, 0.75, 2.20, 2.00, 1.80, 0.90)
        else:
            sec_tilts = (0.75, 1.25, 1.35, 1.30, 0.45, 0.75, 0.60, 1.15)
        economic_sector = sec_codes[stream.weighted_index(cumulative(_norm_probs([b * t for b, t in zip(base_sec, sec_tilts)], base_sec)))]

        base_hrs = 40 if employment_type == "public_sector_salaried" else (48 if employment_type == "self_employed_or_employer" else 45)
        if student_status != "not_student":
            base_hrs = 22
        working_hours_weekly = max(12, min(65, round(base_hrs + (stream.random() - 0.5) * 8.0)))
    else:
        employment_type = "not_applicable"
        occupation_group = "not_applicable"
        economic_sector = "not_applicable"
        working_hours_weekly = 0

    # --- 4. Household Composition & Dwelling Characteristics
    ht_codes = (
        "one_person",
        "nuclear_couple_only",
        "nuclear_couple_with_children",
        "nuclear_lone_parent",
        "extended_family",
        "multi_person_no_family",
    )
    base_ht = list(pstats.get("hh_type_probs") or (0.19, 0.21, 0.36, 0.10, 0.11, 0.03))
    if age < 18:
        ht_tilts = (0.0, 0.0, 1.85, 1.35, 1.45, 0.0)
    elif marital == "married":
        ht_tilts = (0.0, 1.75 if (age >= 55 or age < 27) else 0.95, 1.70 if 25 <= age <= 54 else 0.75, 0.05, 1.15, 0.0)
    elif marital in ("divorced", "widowed"):
        ht_tilts = (2.25, 0.0, 0.0, 1.95 if age < 58 else 0.85, 1.25, 0.55)
    else:  # never_married adult
        ht_tilts = (
            1.75 if age >= 25 else 0.65,
            0.0,
            1.15 if age < 30 else 0.45,
            0.75 if age < 30 else 0.35,
            1.10,
            3.20 if student_status == "higher_education_student" else 1.40,
        )
    household_type = ht_codes[stream.weighted_index(cumulative(_norm_probs([b * t for b, t in zip(base_ht, ht_tilts)], (0.0, 0.25, 0.50, 0.10, 0.15, 0.0))))]

    avg_hh = float(pstats.get("avg_hh_size") or 3.15)
    if household_type == "one_person":
        household_size = 1
        household_role = "single_adult"
    elif household_type == "nuclear_couple_only":
        household_size = 2
        household_role = "spouse_or_partner"
    elif household_type == "nuclear_couple_with_children":
        extra_kids = 1 + stream.weighted_index(cumulative((0.36, 0.42, 0.16, 0.06)))
        household_size = min(7, max(3, round(2 + extra_kids * (avg_hh / 3.2))))
        household_role = "dependent_minor" if age < 18 else ("spouse_or_partner" if marital == "married" else "adult_child_or_student")
    elif household_type == "nuclear_lone_parent":
        household_size = 2 + stream.weighted_index(cumulative((0.58, 0.31, 0.11)))
        household_role = "dependent_minor" if age < 18 else ("lone_parent" if marital in ("divorced", "widowed") or age >= 32 else "adult_child_or_student")
    elif household_type == "extended_family":
        household_size = 4 + stream.weighted_index(cumulative((0.38, 0.34, 0.19, 0.09)))
        household_role = "dependent_minor" if age < 18 else ("elder_relative" if age >= 65 else ("spouse_or_partner" if marital == "married" else "adult_child_or_student"))
    else:
        household_size = 2 + stream.weighted_index(cumulative((0.52, 0.33, 0.15)))
        household_role = "housemate"

    # Respect IPU-linked core record household_type and household_size_class when already populated
    rec_ht_raw = record.get("household_type")
    rec_hsz_raw = record.get("household_size_class")
    if rec_ht_raw in ("one_person", "nuclear_family", "extended_family", "non_family_multi_person") and rec_hsz_raw:
        rec_sz = 10 if str(rec_hsz_raw) == "10+" else int(str(rec_hsz_raw))
        if rec_ht_raw == "one_person" and age >= 18:
            household_type = "one_person"
            household_size = 1
            household_role = "single_adult"
        elif rec_ht_raw == "extended_family":
            household_type = "extended_family"
            household_size = max(3, rec_sz)
            household_role = "dependent_minor" if age < 18 else ("elder_relative" if age >= 62 else ("spouse_or_partner" if marital == "married" else "adult_child_or_student"))
        elif rec_ht_raw == "non_family_multi_person" and age >= 18:
            household_type = "multi_person_no_family"
            household_size = max(2, rec_sz)
            household_role = "housemate"
        elif rec_ht_raw == "nuclear_family":
            if rec_sz <= 2 and marital == "married" and age >= 18:
                household_type = "nuclear_couple_only"
                household_size = 2
                household_role = "spouse_or_partner"
            elif rec_sz <= 2 or marital in ("divorced", "widowed"):
                household_type = "nuclear_lone_parent"
                household_size = max(2, rec_sz)
                household_role = "dependent_minor" if age < 18 else ("lone_parent" if marital in ("divorced", "widowed") or age >= 30 else "adult_child_or_student")
            else:
                household_type = "nuclear_couple_with_children"
                household_size = max(3, rec_sz)
                household_role = "dependent_minor" if age < 18 else ("spouse_or_partner" if marital == "married" else "adult_child_or_student")

    # --- 5. SES Tier, Income Quintile & Financial Strain (District-anchored in Ankara!)
    ses_tiers = ("A_Aplus", "B", "C1_C2", "D", "E")
    base_ses_probs = list((dist_entry["ses_tier_probs"] if dist_entry else pstats.get("ses_tier_probs")) or (0.13, 0.17, 0.37, 0.19, 0.14))
    local_ses_avg = float((dist_entry["ses_average_score"] if dist_entry else pstats.get("ses_average_score")) or 125.0)
    if is_higher_edu and labour_status == "employed":
        ses_tilts = (2.35, 1.65, 0.95, 0.40, 0.20)
    elif is_higher_edu:
        ses_tilts = (1.55, 1.35, 1.05, 0.65, 0.45)
    elif labour_status == "unemployed":
        ses_tilts = (0.30, 0.55, 0.95, 1.65, 1.95)
    elif is_upper_sec:
        ses_tilts = (0.85, 1.15, 1.25, 0.95, 0.70)
    else:
        ses_tilts = (0.40, 0.70, 1.05, 1.45, 1.55)
    ses_idx = stream.weighted_index(cumulative(_norm_probs([b * t for b, t in zip(base_ses_probs, ses_tilts)], base_ses_probs)))
    ses_tier = ses_tiers[ses_idx]
    # SES index 0 is A/A+ (highest), 4 is E (lowest) -> map cleanly to quintile 5..1 with modest noise
    q_weights_by_ses = (
        (0.01, 0.04, 0.12, 0.28, 0.55),  # A/A+
        (0.03, 0.10, 0.24, 0.41, 0.22),  # B
        (0.08, 0.24, 0.40, 0.21, 0.07),  # C1/C2
        (0.26, 0.42, 0.22, 0.08, 0.02),  # D
        (0.58, 0.28, 0.10, 0.03, 0.01),  # E
    )[ses_idx]
    q_idx = stream.weighted_index(cumulative(q_weights_by_ses))
    income_quintile = q_idx + 1
    income_band = "low" if income_quintile <= 2 else ("middle" if income_quintile <= 4 else "high")
    ses_score = round(max(45.0, min(225.0, local_ses_avg + (2 - ses_idx) * 14.5 + (stream.random() - 0.5) * 7.0)), 1)

    gdp_pc = float(pstats.get("gdp_per_capita_try") or 430_000.0)
    q_mult = (0.42, 0.66, 0.94, 1.32, 2.20)[q_idx]
    hh_scale = 1.0 + 0.22 * max(0, min(4, household_size - 1))
    monthly_income_try = float(round((gdp_pc / 12.0) * 0.56 * q_mult * (hh_scale / 1.45), -2))

    fail_base = float(pstats.get("basic_needs_fail_pct") or 0.32)
    strain_matrix = (
        (0.46 * (0.7 + fail_base), 0.38, 0.14, 0.02),
        (0.22 * (0.7 + fail_base), 0.46, 0.28, 0.04),
        (0.08, 0.34, 0.48, 0.10),
        (0.03, 0.16, 0.56, 0.25),
        (0.01, 0.05, 0.36, 0.58),
    )[q_idx]
    financial_difficulty = ("severe_strain", "moderate_strain", "manageable", "comfortable")[
        stream.weighted_index(cumulative(_norm_probs(strain_matrix, (0.15, 0.30, 0.40, 0.15))))
    ]
    p_unexp = (0.10, 0.26, 0.52, 0.78, 0.94)[q_idx] * (0.75 if financial_difficulty == "severe_strain" else 1.05)
    unexpected_expense_capacity = stream.random() < max(0.03, min(0.98, p_unexp))

    # --- 6. Dwelling & Heating (conditioned on province housing stock + tenure tilt by age/student/income)
    ten_base = list(pstats.get("tenure_probs") or (0.57, 0.28, 0.15))
    if student_status == "higher_education_student" and household_type in ("one_person", "multi_person_no_family"):
        ten_tilts = (0.18, 2.55, 1.35)
    elif moved_last_year:
        ten_tilts = (0.40, 2.25, 1.10)
    elif age >= 55:
        ten_tilts = (1.40, 0.55, 0.80)
    else:
        ten_tilts = (0.85 + 0.12 * q_idx, 1.25 - 0.08 * q_idx, 0.95)
    dwelling_tenure = ("owner_occupied", "tenant", "lodging_or_family_free")[
        stream.weighted_index(cumulative(_norm_probs([b * t for b, t in zip(ten_base, ten_tilts)], ten_base)))
    ]

    rm_base = list(pstats.get("rooms_probs") or (0.08, 0.39, 0.44, 0.09))
    rm_tilts = (2.4, 1.2, 0.5, 0.2) if household_size == 1 else ((0.4, 1.0, 1.3, 1.6) if household_size >= 4 else (0.8, 1.2, 1.1, 0.8))
    dwelling_rooms = ("1_2_rooms", "3_rooms", "4_rooms", "5plus_rooms")[
        stream.weighted_index(cumulative(_norm_probs([b * t for b, t in zip(rm_base, rm_tilts)], rm_base)))
    ]
    building_age_band = ("1980_and_before", "1981_2000", "2001_and_after")[
        stream.weighted_index(cumulative(pstats.get("bldg_age_probs") or (0.12, 0.31, 0.57)))
    ]
    hs_base = list(pstats.get("heat_sys_probs") or (0.49, 0.16, 0.28, 0.07))
    hs_tilts = (1.25, 1.20, 0.35, 0.95) if is_urban_center else (0.45, 0.20, 2.35, 1.10)
    heating_system = ("individual_central_kombi", "building_central", "stove_soba", "other_ac_electric")[
        stream.weighted_index(cumulative(_norm_probs([b * t for b, t in zip(hs_base, hs_tilts)], hs_base)))
    ]
    if heating_system == "stove_soba":
        heating_fuel = "solid_coal_wood" if stream.random() < 0.86 else "electricity_or_other"
    elif heating_system == "other_ac_electric":
        heating_fuel = "electricity_or_other"
    else:
        hf_base = pstats.get("heat_fuel_probs") or (0.62, 0.26, 0.12)
        heating_fuel = ("natural_gas", "solid_coal_wood", "electricity_or_other")[
            stream.weighted_index(cumulative(_norm_probs((hf_base[0] * 1.4, hf_base[1] * 0.5, hf_base[2] * 0.6), hf_base)))
        ]
    elev_p = float(pstats.get("elevator_rate") or 0.44) * (1.35 if building_age_band == "2001_and_after" and is_urban_center else 0.45)
    building_elevator_access = stream.random() < max(0.03, min(0.95, elev_p))
    park_p = float(pstats.get("parking_rate") or 0.38) * (1.30 if building_age_band == "2001_and_after" else 0.55) * (0.75 + 0.12 * q_idx)
    building_parking_access = stream.random() < max(0.05, min(0.95, park_p))

    # --- 7. Layer 2: Mobility, Digital & HBA Expenditure Shares
    base_car = float(pstats.get("hh_car_rate") or 0.38)
    car_p = base_car * (0.34, 0.64, 1.00, 1.36, 1.72)[q_idx] * (0.45 if student_status == "higher_education_student" and household_size == 1 else 1.0)
    car_ownership = stream.random() < max(0.03, min(0.95, car_p))

    if age >= 65:
        concession_eligibility = "65plus_free_law_4736"
    elif age < 18 or student_status in ("primary_or_secondary_student", "higher_education_student"):
        concession_eligibility = "student_concession" if age >= 15 else "minor_discounted"
    else:
        concession_eligibility = "standard_adult"

    has_metro = code in ("06", "34", "35", "16", "01", "07", "26", "27", "38", "41", "42", "55")
    is_commuter = labour_status == "employed" or student_status in ("primary_or_secondary_student", "higher_education_student")
    if not is_commuter and stream.random() < (0.62 if age >= 68 else 0.38):
        primary_commute_mode = "non_commuter"
    else:
        mode_codes = ("municipal_bus", "metro_or_rail", "minibus_or_dolmus", "private_car", "walking_or_cycling", "service_shuttle")
        m_weights = [
            0.28,
            0.24 if (has_metro and is_urban_center) else 0.0,
            0.16 if not has_metro else 0.11,
            (0.44 if car_ownership and age >= 18 else 0.03),
            0.18 if student_status != "not_student" or not is_urban_center else 0.11,
            0.14 if (labour_status == "employed" or student_status == "primary_or_secondary_student") else 0.02,
        ]
        primary_commute_mode = mode_codes[stream.weighted_index(cumulative(_norm_probs(m_weights, (0.35, 0.0, 0.20, 0.20, 0.15, 0.10))))]

    if primary_commute_mode in ("municipal_bus", "metro_or_rail", "minibus_or_dolmus"):
        weekly_transit_trips = (10 if is_commuter else 5) + int(stream.random() * 5)
    elif primary_commute_mode == "non_commuter":
        weekly_transit_trips = int(stream.random() * 3)
    else:
        weekly_transit_trips = int(stream.random() * 4)

    net_base = min(0.97, max(0.55, float(pstats.get("internet_sub_per_100") or 78.0) / 88.0))
    net_p = net_base * (0.78 if age >= 68 and household_size <= 2 else 1.06) * (0.85 + 0.05 * q_idx)
    internet_at_home = stream.random() < max(0.15, min(0.99, net_p))

    if age < 6:
        internet_use_frequency = "never"
    elif age >= 70 and not is_higher_edu:
        internet_use_frequency = ("daily", "weekly", "rarely", "never")[
            stream.weighted_index(cumulative((0.28, 0.20, 0.20, 0.32) if internet_at_home else (0.08, 0.10, 0.22, 0.60)))
        ]
    else:
        d_w = (0.88, 0.08, 0.03, 0.01) if (internet_at_home and (age < 45 or is_higher_edu)) else (0.62, 0.20, 0.11, 0.07)
        internet_use_frequency = ("daily", "weekly", "rarely", "never")[stream.weighted_index(cumulative(d_w))]

    uses_net = internet_use_frequency in ("daily", "weekly")
    egovernment_use = bool(age >= 16 and uses_net and stream.random() < (0.93 if is_higher_edu else (0.80 if age < 60 else 0.52)))
    ecommerce_use = bool(age >= 16 and uses_net and stream.random() < min(0.94, (0.35 + 0.11 * q_idx) * (1.25 if age < 45 else 0.65)))
    online_banking_use = bool(age >= 18 and uses_net and stream.random() < min(0.96, (0.42 + 0.11 * q_idx) * (1.20 if labour_status == "employed" else 0.78)))
    social_media_and_news_use = (
        "non_user"
        if not uses_net
        else ("active_daily" if (internet_use_frequency == "daily" and stream.random() < (0.86 if age < 50 else 0.58)) else "occasional")
    )

    # 7 HBA Consumption Budget Shares (Engel curve + rent/climate + car adjustments, normalized to 1.0000)
    jan_temp = float(pstats.get("jan_mean_temp_c") if pstats.get("jan_mean_temp_c") is not None else 2.0)
    cold_boost = 0.025 if jan_temp < 1.0 else (0.010 if jan_temp < 5.0 else -0.010)
    raw_shares = [
        (0.33, 0.28, 0.23, 0.19, 0.15)[q_idx] + 0.01 * max(0, household_size - 3),  # food
        (0.31 if dwelling_tenure == "tenant" else 0.22) + cold_boost - 0.012 * q_idx,  # housing & energy
        (0.21 if car_ownership else 0.11) + (0.02 if is_commuter else 0.0) + 0.008 * q_idx,  # transport
        (0.035, 0.050, 0.068, 0.088, 0.115)[q_idx] * (1.18 if age < 35 else 0.92),  # restaurant & hotel
        (0.045, 0.052, 0.058, 0.064, 0.072)[q_idx],  # clothing
        (0.048, 0.044, 0.040, 0.036, 0.031)[q_idx],  # communication
        (0.065, 0.085, 0.110, 0.145, 0.195)[q_idx],  # recreation, health, education & other
    ]
    raw_shares = [max(0.02, s + (stream.random() - 0.5) * 0.012) for s in raw_shares]
    s_tot = sum(raw_shares)
    norm_s = [round(s / s_tot, 4) for s in raw_shares[:-1]]
    norm_s.append(round(max(0.01, 1.0 - sum(norm_s)), 4))
    (
        food_spending_share,
        housing_and_energy_spending_share,
        transport_spending_share,
        restaurant_and_hotel_spending_share,
        clothing_spending_share,
        communication_spending_share,
        recreation_and_other_spending_share,
    ) = norm_s

    # --- 8. Layer 3: Survey-Grounded Wellbeing, Service Satisfaction & Decision Sensitivities
    hap_base = list(pstats.get("happiness_male" if sex == "male" else "happiness_female") or (0.55, 0.33, 0.12))
    hap_tilt = (0.62, 1.05, 2.15) if financial_difficulty == "severe_strain" else ((1.28, 0.92, 0.52) if financial_difficulty == "comfortable" else (1.0, 1.0, 1.0))
    happiness_status = ("happy", "neutral", "unhappy")[
        stream.weighted_index(cumulative(_norm_probs([b * t for b, t in zip(hap_base, hap_tilt)], hap_base)))
    ]
    ls_anchor = 4.2 + 3.6 * float(pstats.get("life_sat_index") or 0.55)
    ls_shift = {"happy": 1.4, "neutral": 0.0, "unhappy": -2.1}[happiness_status] + (q_idx - 2) * 0.35
    life_satisfaction_score = max(1, min(10, round(ls_anchor + ls_shift + (stream.random() - 0.5) * 1.2)))

    def _sat3(rate: float, tilt: float = 1.0) -> str:
        p_sat = max(0.10, min(0.90, rate * tilt))
        p_dis = max(0.05, min(0.70, (1.0 - p_sat) * 0.58))
        p_mod = max(0.05, 1.0 - p_sat - p_dis)
        return ("satisfied", "moderately_satisfied", "dissatisfied")[
            stream.weighted_index(cumulative(_norm_probs((p_sat, p_mod, p_dis), (0.60, 0.25, 0.15))))
        ]

    job_or_daily_activity_satisfaction = _sat3(float(pstats.get("job_sat_pct") or 0.68), 0.72 if labour_status == "unemployed" else 1.04)
    safe_base = float(pstats.get("night_safe_pct") or 0.60) * (1.12 if sex == "male" else 0.84)
    perceived_night_safety = ("safe", "cautious", "unsafe")[
        stream.weighted_index(cumulative(_norm_probs((safe_base, (1.0 - safe_base) * 0.62, (1.0 - safe_base) * 0.38), (0.55, 0.28, 0.17))))
    ]
    health_service_satisfaction = _sat3(float(pstats.get("health_sat_pct") or 0.72))
    education_service_satisfaction = _sat3(float(pstats.get("edu_sat_pct") or 0.68))
    public_transport_satisfaction = _sat3(float(pstats.get("transit_sat_pct") or 0.62), 0.92 if weekly_transit_trips >= 10 else 1.02)
    municipal_cleaning_and_water_satisfaction = _sat3(float(pstats.get("water_waste_sat_pct") or 0.70))
    green_area_satisfaction = _sat3(float(pstats.get("green_sat_pct") or 0.58))

    prob_issue = min(
        0.85,
        0.55 * float(pstats.get("dwelling_problem_pct") or 0.21)
        + 0.55 * float(pstats.get("noise_problem_pct") or 0.18),
    ) * (1.45 if building_age_band == "1980_and_before" or financial_difficulty == "severe_strain" else 0.85)
    perceived_housing_or_noise_problem = stream.random() < max(0.04, min(0.85, prob_issue))

    strain_bonus = {"severe_strain": 0.22, "moderate_strain": 0.10, "manageable": -0.04, "comfortable": -0.16}[financial_difficulty]
    price_sensitivity = round(max(0.05, min(0.98, 0.82 - 0.13 * q_idx + strain_bonus + 0.02 * max(0, household_size - 3))), 2)
    commute_time_sensitivity = round(
        max(
            0.08,
            min(
                0.96,
                (0.74 if labour_status == "employed" else (0.64 if student_status != "not_student" else 0.30))
                + (0.10 if working_hours_weekly >= 45 else 0.0)
                - (0.08 if primary_commute_mode == "non_commuter" else 0.0),
            ),
        ),
        2,
    )
    digital_adoption_propensity = round(
        max(
            0.04,
            min(
                0.99,
                (0.55 if internet_use_frequency == "daily" else (0.30 if internet_use_frequency == "weekly" else 0.08))
                + (0.16 if egovernment_use else 0.0)
                + (0.14 if online_banking_use else 0.0)
                + (0.10 if is_higher_edu else 0.0),
            ),
        ),
        2,
    )

    # --- 9. Assemble all 84 values & explicit provenance records
    local_pop = dist_entry["total_population"] if dist_entry else pstats.get("total_population")
    values: dict[str, Any] = {
        # CORE (36)
        "province_code": code,
        "province_name": prov_info.name,
        "district_name": district_name,
        "sex": sex,
        "age_group": age_group,
        "age": age,
        "marital_status": marital,
        "urbanicity": urbanicity,
        "degurba_class": degurba_class,
        "born_in_other_province": born_in_other,
        "moved_last_year": moved_last_year,
        "migration_reason": migration_reason,
        "household_size": household_size,
        "household_type": household_type,
        "household_role": household_role,
        "dwelling_tenure": dwelling_tenure,
        "dwelling_rooms": dwelling_rooms,
        "building_age_band": building_age_band,
        "heating_system": heating_system,
        "heating_fuel": heating_fuel,
        "building_elevator_access": building_elevator_access,
        "building_parking_access": building_parking_access,
        "education_level": education_level,
        "student_status": student_status,
        "labour_status": labour_status,
        "employment_type": employment_type,
        "occupation_group": occupation_group,
        "economic_sector": economic_sector,
        "working_hours_weekly": working_hours_weekly,
        "ses_tier": ses_tier,
        "ses_score": ses_score,
        "income_quintile": income_quintile,
        "income_band": income_band,
        "estimated_monthly_disposable_income_try": monthly_income_try,
        "financial_difficulty": financial_difficulty,
        "unexpected_expense_capacity": unexpected_expense_capacity,
        # BEHAVIOR (17)
        "car_ownership": car_ownership,
        "primary_commute_mode": primary_commute_mode,
        "weekly_transit_trips": weekly_transit_trips,
        "concession_eligibility": concession_eligibility,
        "internet_at_home": internet_at_home,
        "internet_use_frequency": internet_use_frequency,
        "egovernment_use": egovernment_use,
        "ecommerce_use": ecommerce_use,
        "online_banking_use": online_banking_use,
        "social_media_and_news_use": social_media_and_news_use,
        "food_spending_share": food_spending_share,
        "housing_and_energy_spending_share": housing_and_energy_spending_share,
        "transport_spending_share": transport_spending_share,
        "restaurant_and_hotel_spending_share": restaurant_and_hotel_spending_share,
        "clothing_spending_share": clothing_spending_share,
        "communication_spending_share": communication_spending_share,
        "recreation_and_other_spending_share": recreation_and_other_spending_share,
        # OVERLAY (13)
        "happiness_status": happiness_status,
        "life_satisfaction_score": life_satisfaction_score,
        "job_or_daily_activity_satisfaction": job_or_daily_activity_satisfaction,
        "perceived_night_safety": perceived_night_safety,
        "health_service_satisfaction": health_service_satisfaction,
        "education_service_satisfaction": education_service_satisfaction,
        "public_transport_satisfaction": public_transport_satisfaction,
        "municipal_cleaning_and_water_satisfaction": municipal_cleaning_and_water_satisfaction,
        "green_area_satisfaction": green_area_satisfaction,
        "perceived_housing_or_noise_problem": perceived_housing_or_noise_problem,
        "price_sensitivity": price_sensitivity,
        "commute_time_sensitivity": commute_time_sensitivity,
        "digital_adoption_propensity": digital_adoption_propensity,
        # CONTEXT (18)
        "nuts1_code": f"{prov_info.nuts1} ({geo.NUTS1_NAMES[prov_info.nuts1][0]})",
        "nuts2_code": prov_info.nuts2,
        "nuts3_code": prov_info.nuts3,
        "local_population": local_pop,
        "provincial_population_density_km2": pstats.get("population_density"),
        "provincial_median_age": pstats.get("median_age"),
        "local_ses_average_score": round(local_ses_avg, 2),
        "provincial_gdp_per_capita_try": pstats.get("gdp_per_capita_try"),
        "provincial_unemployment_rate_pct": pstats.get("unemployment_rate"),
        "provincial_employment_rate_pct": pstats.get("employment_rate"),
        "provincial_mean_years_of_schooling": pstats.get("mean_schooling_years"),
        "provincial_cars_per_1000_residents": pstats.get("cars_per_1000"),
        "provincial_physicians_per_10k_residents": pstats.get("physicians_per_10k"),
        "provincial_cinema_theatre_audience_per_100": pstats.get("cinema_theatre_per_100"),
        "provincial_pm10_air_pollution_ug_m3": pstats.get("pm10_ug_m3"),
        "provincial_annual_mean_temp_c": pstats.get("annual_mean_temp_c"),
        "provincial_jan_mean_temp_c": pstats.get("jan_mean_temp_c"),
        "reference_year": ref_yr,
    }

    source_years = {
        "population_by_age_sex.csv": pstats.get("population_year") or ref_yr,
        "population_total_and_growth.csv": pstats.get("population_year") or ref_yr,
        "population_structural_indicators.csv": pstats.get("population_year") or ref_yr,
        "population_urban_rural.csv": pstats.get("degurba_year") or ref_yr,
        "ankara_district_population_and_growth.csv": dist_entry["pop_year"] if dist_entry else None,
        "internal_migration_and_place_of_birth.csv": pstats.get("born_other_year") or ref_yr,
        "internal_migration_by_reason.csv": pstats.get("mig_reason_year") or ref_yr,
        "households_size_and_types.csv": pstats.get("hh_year") or ref_yr,
        "housing_stock_and_dwelling_characteristics.csv": pstats.get("housing_year") or 2021,
        "education_attainment_by_sex.csv": ref_yr,
        "education_duration_and_schooling_expectancy.csv": pstats.get("schooling_year") or ref_yr,
        "labor_force_indicators.csv": pstats.get("labour_year") or 2024,
        "enterprises_by_sector_and_size.csv": pstats.get("gdp_year") or 2024,
        "gdp_and_economy_by_sector.csv": pstats.get("gdp_year") or 2024,
        "socioeconomic_status_and_human_development.csv": (dist_entry["ses_year"] if dist_entry else pstats.get("ses_year")) or 2023,
        "road_motor_vehicles_and_transfers.csv": pstats.get("population_year") or ref_yr,
        "ankara_public_transport_ego_and_rail.csv": 2025 if code == "06" else pstats.get("population_year"),
        "wellbeing_and_life_satisfaction_indicators.csv": pstats.get("wb_year") or 2015,
        "municipal_and_public_services_satisfaction.csv": pstats.get("muni_year") or 2013,
        "health_infrastructure_and_personnel.csv": 2024,
        "climate_temperature_and_precipitation.csv": pstats.get("climate_year") or 2025,
    }

    attributes: list[dict[str, Any]] = []
    layers: dict[PersonaLayer, list[dict[str, Any]]] = {"core": [], "behavior": [], "overlay": [], "context": []}
    available_count = 0
    for spec in MASTER_PARAMETER_SPECS:
        val = values.get(spec.field)
        if val is None:
            status = "unavailable"
            reason = (
                "District-level TÜİK tables in the loaded package cover Ankara (25 districts) only; never fabricated for other provinces."
                if spec.field == "district_name"
                else "Source indicator not reported in the loaded provincial package."
            )
        elif val == "not_applicable":
            status = "not_applicable"
            reason = "Outside universe for this resident's age, migration history, or labour force status."
            available_count += 1
        elif spec.field == "age":
            status = "hidden"
            reason = "Single-year age is uniformly sampled within the 5-year ADNKS age band."
            available_count += 1
        else:
            status = "available"
            reason = None
            available_count += 1

        ev_code = (
            Evidence.DERIVED
            if (spec.field == "concession_eligibility" and concession_eligibility != "65plus_free_law_4736")
            else spec.default_evidence
        )
        geo_lvl = "district" if (dist_entry is not None and spec.field in ("district_name", "ses_tier", "ses_score", "local_population", "local_ses_average_score")) else "province"
        entry = {
            "field": spec.field,
            "label": spec.label,
            "layer": spec.layer,
            "group": spec.group,
            "dtype": spec.dtype,
            "unit": spec.unit,
            "value": val,
            "display": _format_display(spec, val),
            "status": status,
            "reason": reason,
            "domains": list(spec.domains),
            "evidence": {
                "evidence": ev_code,
                "dataset": spec.dataset,
                "source_year": source_years.get(spec.dataset),
                "geo_level": geo_lvl,
            },
        }
        attributes.append(entry)
        layers[spec.layer].append(entry)

    domain_cards = {dom: render_master_persona_card(values, attributes, domain=dom) for dom in DOMAIN_LABELS}
    layer_counts = {k: len(v) for k, v in layers.items()}

    return {
        "schema_version": MASTER_SCHEMA_VERSION,
        "synthetic_id": sid,
        "province_code": code,
        "province_name": prov_info.name,
        "district_name": district_name,
        "total_parameters": len(MASTER_PARAMETER_SPECS),
        "populated_parameters": available_count,
        "layer_counts": layer_counts,
        "layer_titles": LAYER_TITLES,
        "domain_labels": DOMAIN_LABELS,
        "tuik_package_loaded": resolved_dir is not None,
        "values": values,
        "attributes": attributes,
        "layers": layers,
        "expenditure_shares": {
            "food": food_spending_share,
            "housing_and_energy": housing_and_energy_spending_share,
            "transport": transport_spending_share,
            "restaurant_and_hotel": restaurant_and_hotel_spending_share,
            "clothing": clothing_spending_share,
            "communication": communication_spending_share,
            "recreation_and_other": recreation_and_other_spending_share,
        },
        "highlights": {
            "district_or_settlement": district_name or _format_display(SPEC_BY_FIELD["degurba_class"], degurba_class),
            "ses_tier": _format_display(SPEC_BY_FIELD["ses_tier"], ses_tier),
            "income_quintile": f"Q{income_quintile} ({_format_display(SPEC_BY_FIELD['estimated_monthly_disposable_income_try'], monthly_income_try)})",
            "household": f"{household_size}-person · {_format_display(SPEC_BY_FIELD['dwelling_tenure'], dwelling_tenure)}",
            "occupation_or_role": (
                _format_display(SPEC_BY_FIELD["occupation_group"], occupation_group)
                if labour_status == "employed"
                else (
                    _format_display(SPEC_BY_FIELD["student_status"], student_status)
                    if student_status != "not_student"
                    else _format_display(SPEC_BY_FIELD["labour_status"], labour_status)
                )
            ),
            "primary_commute": _format_display(SPEC_BY_FIELD["primary_commute_mode"], primary_commute_mode),
            "car_ownership": "Car access" if car_ownership else "No car",
            "life_satisfaction": f"{life_satisfaction_score}/10 ({_format_display(SPEC_BY_FIELD['happiness_status'], happiness_status)})",
        },
        "domain_cards": domain_cards,
    }


def render_master_persona_card(
    values: Mapping[str, Any],
    attributes: Sequence[Mapping[str, Any]],
    *,
    domain: str = "transit_mobility",
) -> str:
    """Render a focused domain-salient prompt card (or full 84-parameter card) avoiding prompt dilution."""
    selected = [
        a
        for a in attributes
        if a["status"] == "available" and (domain == "full_84" or domain in a["domains"])
    ]
    title = DOMAIN_LABELS.get(domain, domain)
    lines = [
        f"Multi-Layer Grounded Persona Profile ({MASTER_SCHEMA_VERSION} · {title} · {len(selected)} active parameters):",
    ]
    for layer_key in ("core", "behavior", "overlay", "context"):
        layer_items = [a for a in selected if a["layer"] == layer_key and a["field"] != "province_code"]
        if not layer_items:
            continue
        lines.append(f"[{layer_key.upper()}]")
        for item in layer_items:
            ev = item["evidence"]["evidence"]
            lines.append(f"- {item['label']}: {item['display']} [{ev}]")
    lines.append(
        "Constraint: Sensitive personal categories (KVKK Art. 6: religion, ethnicity, political party, health records) "
        "are intentionally unmodelled; do not assume or invent them."
    )
    return "\n".join(lines)


def master_persona_schema_catalog() -> dict[str, Any]:
    """Return the complete metadata catalog of all 84 parameters across the 4 layers."""
    by_layer: dict[str, int] = {"core": 0, "behavior": 0, "overlay": 0, "context": 0}
    for s in MASTER_PARAMETER_SPECS:
        by_layer[s.layer] += 1
    domain_counts = {
        dom: sum(1 for s in MASTER_PARAMETER_SPECS if dom == "full_84" or dom in s.domains)
        for dom in DOMAIN_LABELS
    }
    return {
        "schema_version": MASTER_SCHEMA_VERSION,
        "total_parameters": len(MASTER_PARAMETER_SPECS),
        "layer_counts": by_layer,
        "layer_titles": LAYER_TITLES,
        "domain_labels": DOMAIN_LABELS,
        "domain_parameter_counts": domain_counts,
        "parameters": [
            {
                "field": s.field,
                "label": s.label,
                "layer": s.layer,
                "group": s.group,
                "dtype": s.dtype,
                "unit": s.unit,
                "default_evidence": s.default_evidence,
                "dataset": s.dataset,
                "domains": list(s.domains),
            }
            for s in MASTER_PARAMETER_SPECS
        ],
    }


ANKARA_DISTRICTS: tuple[str, ...] = (
    "Akyurt", "Altındağ", "Ayaş", "Bala", "Beypazarı", "Çamlıdere", "Çankaya",
    "Çubuk", "Elmadağ", "Etimesgut", "Evren", "Gölbaşı", "Güdül", "Haymana",
    "Kahramankazan", "Kalecik", "Keçiören", "Kızılcahamam", "Mamak", "Nallıhan",
    "Polatlı", "Pursaklar", "Sincan", "Şereflikoçhisar", "Yenimahalle",
)

ENRICHED_FILTER_VOCABULARIES: dict[str, dict[str, Any]] = {
    "district_name": {
        "attribute": "district_name",
        "categories": [
            *[{"code": d, "label_en": d, "label_tr": d} for d in ANKARA_DISTRICTS],
            {"code": "unavailable", "label_en": "Outside Ankara (no district table)", "label_tr": "İlçe verisi yok"},
        ],
    },
    "ses_tier": {
        "attribute": "ses_tier",
        "categories": [
            {"code": "A_Aplus", "label_en": "Tier A / A+ (Upper)", "label_tr": "Üst (A/A+)"},
            {"code": "B", "label_en": "Tier B (Upper-Middle)", "label_tr": "Üst-Altı (B)"},
            {"code": "C1_C2", "label_en": "Tier C1 / C2 (Middle)", "label_tr": "Orta (C1/C2)"},
            {"code": "D", "label_en": "Tier D (Lower-Middle)", "label_tr": "Alt-Üstü (D)"},
            {"code": "E", "label_en": "Tier E (Lowest)", "label_tr": "En Alt (E)"},
        ],
    },
    "income_quintile": {
        "attribute": "income_quintile",
        "categories": [
            {"code": "Q1", "label_en": "Q1 (Lowest 20%)", "label_tr": "1. Dilim"},
            {"code": "Q2", "label_en": "Q2 (Lower-middle 20%)", "label_tr": "2. Dilim"},
            {"code": "Q3", "label_en": "Q3 (Middle 20%)", "label_tr": "3. Dilim"},
            {"code": "Q4", "label_en": "Q4 (Upper-middle 20%)", "label_tr": "4. Dilim"},
            {"code": "Q5", "label_en": "Q5 (Highest 20%)", "label_tr": "5. Dilim"},
        ],
    },
    "dwelling_tenure": {
        "attribute": "dwelling_tenure",
        "categories": [
            {"code": "owner_occupied", "label_en": "Owner-occupied", "label_tr": "Ev sahibi"},
            {"code": "tenant", "label_en": "Tenant (rented)", "label_tr": "Kiracı"},
            {"code": "lodging_or_family_free", "label_en": "Lodging / rent-free family", "label_tr": "Lojman / kira ödemeyen"},
        ],
    },
    "car_ownership": {
        "attribute": "car_ownership",
        "categories": [
            {"code": "yes", "label_en": "Has household car", "label_tr": "Otomobil var"},
            {"code": "no", "label_en": "No household car", "label_tr": "Otomobil yok"},
        ],
    },
    "primary_commute_mode": {
        "attribute": "primary_commute_mode",
        "categories": [
            {"code": "municipal_bus", "label_en": "Municipal / public bus", "label_tr": "Belediye / halk otobüsü"},
            {"code": "metro_or_rail", "label_en": "Urban rail / metro", "label_tr": "Metro / raylı sistem"},
            {"code": "minibus_or_dolmus", "label_en": "Minibus / dolmuş", "label_tr": "Minibüs / dolmuş"},
            {"code": "private_car", "label_en": "Private passenger car", "label_tr": "Özel otomobil"},
            {"code": "walking_or_cycling", "label_en": "Walking / cycling", "label_tr": "Yaya / bisiklet"},
            {"code": "service_shuttle", "label_en": "Employer / school shuttle", "label_tr": "Servis"},
            {"code": "non_commuter", "label_en": "Non-commuter", "label_tr": "Düzenli ulaşım yok"},
        ],
    },
    "student_status": {
        "attribute": "student_status",
        "categories": [
            {"code": "not_student", "label_en": "Not enrolled", "label_tr": "Öğrenci değil"},
            {"code": "primary_or_secondary_student", "label_en": "K–12 school student", "label_tr": "İlk/ortaöğretim öğrencisi"},
            {"code": "higher_education_student", "label_en": "University student", "label_tr": "Üniversite öğrencisi"},
            {"code": "adult_continuing_learner", "label_en": "Continuing / postgraduate learner", "label_tr": "Lisansüstü / sürekli eğitim"},
        ],
    },
}


def extract_enriched_filter_tags(
    record: Mapping[str, Any],
    *,
    tuik_package_dir: Path | str | None = None,
    repo_root: Path | str | None = None,
    reference_year: int | None = None,
    seed: int = 42,
) -> dict[str, str]:
    """Return normalized string tags for cohort filtering, stratification, and result breakdowns."""
    mp = enrich_master_persona(
        record,
        tuik_package_dir=tuik_package_dir,
        repo_root=repo_root,
        reference_year=reference_year,
        seed=seed,
    )
    vals = mp["values"]
    return {
        "district_name": str(vals["district_name"]) if vals.get("district_name") else "unavailable",
        "ses_tier": str(vals.get("ses_tier") or "C1_C2"),
        "income_quintile": f"Q{int(vals.get('income_quintile') or 3)}",
        "dwelling_tenure": str(vals.get("dwelling_tenure") or "owner_occupied"),
        "car_ownership": "yes" if vals.get("car_ownership") else "no",
        "primary_commute_mode": str(vals.get("primary_commute_mode") or "non_commuter"),
        "student_status": str(vals.get("student_status") or "not_student"),
    }


# True geographic (lat, lon), zone, and EGO Bus/Rail transit coverage for all 25 official Ankara districts
_ANKARA_DISTRICT_GEO_META: dict[str, tuple[float, float, str, tuple[str, ...]]] = {
    "Akyurt": (40.133, 33.085, "suburban_corridor", ("EGO 4. Bölge Commuter",)),
    "Altındağ": (39.965, 32.895, "metropolitan_core", ("Metro M4", "Ankaray / M1 Ulus", "Başkentray", "EGO 4. Bölge")),
    "Ayaş": (40.017, 32.333, "outer_rural", ("EGO Outer Corridor (Batı)",)),
    "Bala": (39.555, 33.123, "outer_rural", ("Outer Rural Bus",)),
    "Beypazarı": (40.168, 31.921, "outer_rural", ("EGO Beypazarı Regional Corridor",)),
    "Çamlıdere": (40.490, 32.476, "outer_rural", ("Northern Rural Bus",)),
    "Çankaya": (39.880, 32.855, "metropolitan_core", ("Ankaray A1", "Metro M1", "Metro M2", "Metro M4 Kızılay", "EGO 3. & 5. Bölge")),
    "Çubuk": (40.239, 33.032, "suburban_corridor", ("EGO Çubuk Commuter Corridor",)),
    "Elmadağ": (39.921, 33.231, "suburban_corridor", ("EGO Elmadağ–Hasanoğlan Corridor",)),
    "Etimesgut": (39.946, 32.668, "metropolitan_core", ("Başkentray", "Metro M1/M2/M3 Feeders", "EGO 5. Bölge")),
    "Evren": (39.024, 33.805, "outer_rural", ("Southeast Rural Minibus",)),
    "Gölbaşı": (39.789, 32.805, "suburban_corridor", ("EGO 5. Bölge Gölbaşı Express",)),
    "Güdül": (40.211, 32.244, "outer_rural", ("Northwest Rural Bus",)),
    "Haymana": (39.433, 32.496, "outer_rural", ("Southern Rural Bus",)),
    "Kahramankazan": (40.205, 32.684, "suburban_corridor", ("EGO Kahramankazan Industrial Corridor",)),
    "Kalecik": (40.098, 33.409, "outer_rural", ("EGO Kalecik Corridor",)),
    "Keçiören": (40.012, 32.862, "metropolitan_core", ("Metro M4 (Şehitler–Kızılay)", "EGO 2. Bölge")),
    "Kızılcahamam": (40.471, 32.651, "outer_rural", ("Northern Regional Bus",)),
    "Mamak": (39.927, 32.948, "metropolitan_core", ("Ankaray A1 Dikimevi", "Başkentray (Saimekadın–Kayaş)", "EGO 3. Bölge")),
    "Nallıhan": (40.186, 31.352, "outer_rural", ("Western Regional Bus",)),
    "Polatlı": (39.584, 32.147, "suburban_corridor", ("EGO Polatlı Corridor", "YHT Regional Rail")),
    "Pursaklar": (40.041, 32.905, "suburban_corridor", ("EGO 2. & 4. Bölge Airport Axis",)),
    "Sincan": (39.975, 32.578, "metropolitan_core", ("Metro M3 (Batıkent–OSB/Törekent)", "Başkentray", "EGO 1. Bölge")),
    "Şereflikoçhisar": (38.940, 33.540, "outer_rural", ("Salt Lake Regional Bus",)),
    "Yenimahalle": (39.978, 32.785, "metropolitan_core", ("Metro M1 (Kızılay–Batıkent)", "Metro M3", "Teleferik", "Başkentray", "EGO 1. Bölge")),
}


def build_ankara_districts_atlas(
    *,
    tuik_package_dir: Path | str | None = None,
    repo_root: Path | str | None = None,
    reference_year: int = 2025,
    district_record_counts: Mapping[str, tuple[int, float]] | None = None,
) -> dict[str, Any]:
    """Return spatial coordinates, population, 5-tier SES, and transit metadata for Ankara's 25 districts."""
    resolved = resolve_tuik_data_dir(tuik_package_dir, repo_root)
    tables = load_master_tuik_tables(str(resolved), reference_year=reference_year) if resolved else {"ankara_districts": ()}
    by_name = {d["district_name"]: d for d in tables.get("ankara_districts") or ()}

    lats = [v[0] for v in _ANKARA_DISTRICT_GEO_META.values()]
    lons = [v[1] for v in _ANKARA_DISTRICT_GEO_META.values()]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)

    items: list[dict[str, Any]] = []
    for dname in ANKARA_DISTRICTS:
        lat, lon, zone, transit = _ANKARA_DISTRICT_GEO_META[dname]
        # Project lon -> SVG X [70..830], lat -> SVG Y [60..460] (north up)
        svg_x = round(70.0 + ((lon - min_lon) / max(1e-6, max_lon - min_lon)) * 760.0, 1)
        svg_y = round(460.0 - ((lat - min_lat) / max(1e-6, max_lat - min_lat)) * 400.0, 1)
        d_row = by_name.get(dname) or {}
        tot_pop = int(d_row.get("total_population") or 0)
        urb_pop = float(d_row.get("urban_pop") or 0.0)
        tiers = d_row.get("ses_tier_probs") or (0.20, 0.20, 0.36, 0.14, 0.10)
        rec_pair = (district_record_counts or {}).get(dname, (0, 0.0))
        items.append({
            "district_name": dname,
            "lat": lat,
            "lon": lon,
            "svg_x": svg_x,
            "svg_y": svg_y,
            "zone": zone,
            "total_population": tot_pop,
            "urban_share_pct": round((urb_pop / tot_pop) * 100.0, 1) if tot_pop > 0 else 0.0,
            "ses_average_score": round(float(d_row.get("ses_average_score") or 135.0), 2),
            "ses_upper_ab_pct": round((float(tiers[0]) + float(tiers[1])) * 100.0, 1),
            "ses_middle_c_pct": round(float(tiers[2]) * 100.0, 1),
            "ses_lower_de_pct": round((float(tiers[3]) + float(tiers[4])) * 100.0, 1),
            "transit_corridors": list(transit),
            "synthetic_records": int(rec_pair[0]),
            "represented_population": round(float(rec_pair[1]), 1),
        })

    tot_ank_pop = sum(i["total_population"] for i in items)
    return {
        "schema_version": "tr-ankara-districts-atlas-1.0",
        "province_code": "06",
        "province_name": "Ankara",
        "reference_year": reference_year,
        "district_count": len(items),
        "total_official_population": tot_ank_pop,
        "ses_min": min((i["ses_average_score"] for i in items), default=0.0),
        "ses_max": max((i["ses_average_score"] for i in items), default=0.0),
        "districts": items,
    }
