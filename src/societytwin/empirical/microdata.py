"""Human survey microdata adapters mapping KVKK-safe WVS Wave 7 & EBRD LiTS IV into CanonicalPersona."""

from __future__ import annotations

import csv
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from societytwin.common import canonical_hash
from societytwin.empirical.kvkk import EBRD_KVKK_DENYLIST, WVS_KVKK_ART6_DENYLIST, assert_kvkk_safe_headers
from societytwin.population.canonical import (
    _DIRECT_BEHAVIORAL_KEYS,
    _DIRECT_DEMOGRAPHIC_KEYS,
    _DIRECT_SOCIOECONOMIC_KEYS,
    AttributeProvenance,
    CanonicalPersona,
    PersonaBehavioralTraits,
    PersonaDemographics,
    PersonaSocioeconomics,
    PersonaSourceMetadata,
)

# Single-province NUTS-2 codes in Türkiye where NUTS-2 == province without ambiguity.
_WVS_SINGLE_PROVINCE_REGION: dict[int, tuple[str, str, str]] = {
    792101: ("34", "İstanbul", "TR10"),
    792109: ("06", "Ankara", "TR51"),
    792104: ("35", "İzmir", "TR31"),
}

_WVS_SAFE_OUTCOME_CODES: tuple[tuple[str, str], ...] = (
    ("Q46", "wvs_q46_happiness"),
    ("Q48", "wvs_q48_freedom_of_choice"),
    ("Q49", "wvs_q49_life_satisfaction"),
    ("Q50", "wvs_q50_household_finance_sat"),
    ("Q57", "wvs_q57_generalized_trust"),
    ("Q111", "wvs_q111_env_vs_growth"),
    ("Q112", "wvs_q112_corruption_perception"),
    ("Q121", "wvs_q121_immigration_impact"),
)

_EBRD_SAFE_OUTCOME_CODES: tuple[str, ...] = (
    "q226a", "q226b", "q228", "q229",
    "q401b", "q401c", "q401d", "q401e", "q401f",
    "q403a", "q403d", "q403k",
    "q601",
)

_EBRD_MISSING_LABELS = frozenset({"", "don't know", "refused", "not applicable", "difficult to say", "-1", "-2"})


def _age_band(age: int | None) -> str | None:
    if age is None or age < 15:
        return None
    if age >= 85:
        return "85+"
    lo = (age // 5) * 5
    return f"{lo}-{lo + 4}"


def _parse_wvs_float(raw: Any) -> float | None:
    if raw is None:
        return None
    txt = str(raw).strip()
    if txt == "":
        return None
    try:
        val = float(txt)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val


def _valid_wvs_positive(raw: Any) -> int | None:
    val = _parse_wvs_float(raw)
    if val is None or val < 0:
        return None
    return int(round(val))


def _normalize_wvs_outcome(raw: Any) -> Any:
    val = _parse_wvs_float(raw)
    if val is None:
        return "missing:blank"
    iv = int(round(val))
    if iv < 0:
        return f"missing:{iv}"
    return iv


def from_wvs_tr_row(
    row: Mapping[str, Any],
    *,
    cohort_id: str = "wvs_wave7_tr_2018",
    dataset_name: str = "wvs_wave7_turkey_2018_kvkk_safe",
) -> CanonicalPersona:
    """Convert one WVS Wave 7 Türkiye respondent row into a ``TR_EMPIRICAL`` CanonicalPersona."""
    bad = [k for k in row if k in WVS_KVKK_ART6_DENYLIST]
    if bad:
        from societytwin.training.corpus import KVKKComplianceError

        raise KVKKComplianceError(f"WVS row contains forbidden KVKK Art. 6 keys: {bad[:5]}")

    interview_num = _valid_wvs_positive(row.get("D_INTERVIEW"))
    rid = str(interview_num) if interview_num is not None else canonical_hash(dict(row))[:12]

    sex_code = _valid_wvs_positive(row.get("Q260"))
    sex = "male" if sex_code == 1 else "female" if sex_code == 2 else None

    age_raw = _valid_wvs_positive(row.get("Q262"))
    age = age_raw if (age_raw is not None and 18 <= age_raw <= 110) else None
    age_grp = _age_band(age)

    mar_code = _valid_wvs_positive(row.get("Q273"))
    mar_map = {
        1: "married",
        2: "living_together",
        3: "divorced",
        4: "separated",
        5: "widowed",
        6: "never_married",
    }
    marital = mar_map.get(mar_code) if mar_code is not None else None

    edu_raw = _parse_wvs_float(row.get("Q275"))
    edu_code = int(round(edu_raw)) if (edu_raw is not None and edu_raw >= 0) else None
    edu_map = {
        0: "illiterate_or_none",
        1: "primary",
        2: "lower_secondary",
        3: "upper_secondary",
        4: "post_secondary",
        5: "short_tertiary",
        6: "higher_education",
        7: "masters",
        8: "doctorate",
    }
    edu = edu_map.get(edu_code) if edu_code is not None else None

    emp_code = _valid_wvs_positive(row.get("Q279"))
    emp_map = {
        1: "employed_full_time",
        2: "employed_part_time",
        3: "self_employed",
        4: "retired",
        5: "homemaker_not_in_labor_force",
        6: "student",
        7: "unemployed_seeking",
        8: "other_not_in_labor_force",
    }
    employment = emp_map.get(emp_code) if emp_code is not None else None

    step_code = _valid_wvs_positive(row.get("Q288"))
    income_quintile = min(5, max(1, (step_code + 1) // 2)) if (step_code is not None and 1 <= step_code <= 10) else None
    income_band = f"wvs_step_{step_code}_of_10" if (step_code is not None and 1 <= step_code <= 10) else None

    hh_size = _valid_wvs_positive(row.get("Q270"))
    hh_type = (
        "single_person" if hh_size == 1 else f"household_size_{hh_size}"
        if (hh_size is not None and hh_size >= 2) else None
    )

    urb_code = _valid_wvs_positive(row.get("H_URBRURAL"))
    urbanicity = "urban" if urb_code == 1 else "rural" if urb_code == 2 else None

    reg_code = _valid_wvs_positive(row.get("N_REGION_WVS"))
    prov_code, prov_name, nuts2 = _WVS_SINGLE_PROVINCE_REGION.get(reg_code or -1, (None, None, None))
    region_str = nuts2 or (f"WVS-{reg_code}" if reg_code is not None else None)

    w_raw = _parse_wvs_float(row.get("W_WEIGHT"))
    weight = float(w_raw) if (w_raw is not None and w_raw > 0) else 1.0

    demographics = PersonaDemographics(
        age=age,
        age_group=age_grp,
        sex=sex,
        marital_status=marital,
        education_level=edu,
        region=region_str,
        province_code=prov_code,
        province_name=prov_name,
        district_code=None,
    )
    socioeconomics = PersonaSocioeconomics(
        employment=employment,
        income_band=income_band,
        income_quintile=income_quintile,
        household_income_try=None,
        household_type=hh_type,
        urbanicity=urbanicity,
        car_ownership=None,
        concession_eligibility=None,
    )

    meta: dict[str, AttributeProvenance] = {}
    missing: list[str] = []
    source_cols = {
        "age": ("Q262", demographics.age),
        "age_group": ("Q262", demographics.age_group),
        "sex": ("Q260", demographics.sex),
        "marital_status": ("Q273", demographics.marital_status),
        "education_level": ("Q275", demographics.education_level),
        "region": ("N_REGION_WVS", demographics.region),
        "province_code": ("N_REGION_WVS", demographics.province_code),
        "province_name": ("N_REGION_WVS", demographics.province_name),
        "district_code": ("unavailable_in_wvs", None),
        "employment": ("Q279", socioeconomics.employment),
        "income_band": ("Q288", socioeconomics.income_band),
        "income_quintile": ("Q288", socioeconomics.income_quintile),
        "household_income_try": ("unavailable_in_wvs", None),
        "household_type": ("Q270", socioeconomics.household_type),
        "urbanicity": ("H_URBRURAL", socioeconomics.urbanicity),
        "car_ownership": ("unavailable_in_wvs", None),
        "concession_eligibility": ("unavailable_in_wvs", None),
    }
    for fname in _DIRECT_DEMOGRAPHIC_KEYS + _DIRECT_SOCIOECONOMIC_KEYS:
        src_ref, val = source_cols[fname]
        if val is None:
            missing.append(fname)
            meta[fname] = AttributeProvenance(
                value_status="unavailable",
                source_reference=src_ref,
                transformation="missing_refusal_or_not_collected",
            )
        else:
            meta[fname] = AttributeProvenance(
                value_status="observed",
                source_reference=src_ref,
                confidence=1.0,
                transformation="direct_wvs_wave7_crosswalk",
            )
    for bfield in _DIRECT_BEHAVIORAL_KEYS:
        missing.append(bfield)
        meta[bfield] = AttributeProvenance(
            value_status="unavailable",
            source_reference="behavioral_traits",
            transformation="never_imputed_use_unmapped_fields_constructs",
        )

    unmapped: dict[str, Any] = {
        "survey_wave": "WVS_Wave_7_Turkey_2018",
        "non_equivalence_warning": (
            "2018 pre-pandemic national attitudes only; NOT direct 2025/2026 Ankara transit fare "
            "elasticity or YKS 24-choice applicant preferences."
        ),
        "observed_outcomes": {
            out_key: _normalize_wvs_outcome(row.get(wvs_col))
            for wvs_col, out_key in _WVS_SAFE_OUTCOME_CODES
            if wvs_col in row
        },
    }

    return CanonicalPersona(
        persona_id=f"wvs7-{rid}",
        cohort_id=cohort_id,
        cohort_type="TR_EMPIRICAL",
        source=PersonaSourceMetadata(
            source_type="empirical_survey",
            dataset_name=dataset_name,
            dataset_version="6-0-0",
            source_record_id=rid,
            source_population="Türkiye adults 18+ (WVS Wave 7, Mar–May 2018; N=2,415 probability sample)",
            license="INTERNAL_TEAM_ONLY (WVSA non-redistribution)",
        ),
        demographics=demographics,
        socioeconomics=socioeconomics,
        behavioral_traits=PersonaBehavioralTraits(),
        attribute_metadata=meta,
        missing_attributes=missing,
        original_record_hash=canonical_hash({k: row[k] for k in sorted(row) if k not in WVS_KVKK_ART6_DENYLIST}),
        analysis_weight=weight,
        unmapped_fields=unmapped,
    )


def load_wvs_tr_personas(
    csv_path: str | Path,
    *,
    max_rows: int | None = None,
    nuts2_filter: str | None = None,
) -> list[CanonicalPersona]:
    """Load KVKK-safe WVS Wave 7 Türkiye CSV into ``TR_EMPIRICAL`` CanonicalPersona objects."""
    path = Path(csv_path)
    sample = path.read_text(encoding="utf-8-sig")[:4096]
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","

    personas: list[CanonicalPersona] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=delimiter)
        headers = [h for h in (reader.fieldnames or []) if h and h.strip()]
        assert_kvkk_safe_headers(headers, dataset_kind="wvs_wave7_tr")
        for row in reader:
            row.pop(None, None)
            row.pop("", None)
            p = from_wvs_tr_row(row)
            if nuts2_filter and p.demographics.region != nuts2_filter:
                continue
            personas.append(p)
            if max_rows is not None and len(personas) >= max_rows:
                break
    return personas


def _clean_ebrd_str(raw: Any) -> str | None:
    if raw is None:
        return None
    txt = str(raw).strip()
    if txt.lower() in _EBRD_MISSING_LABELS:
        return None
    return txt


def _clean_ebrd_float(raw: Any) -> float | None:
    txt = _clean_ebrd_str(raw)
    if txt is None:
        return None
    try:
        val = float(txt)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def from_ebrd_lits4_tr_row(
    row: Mapping[str, Any],
    *,
    cohort_id: str = "ebrd_lits4_tr_2022_2023",
    dataset_name: str = "ebrd_lits4_turkey_2022_2023_kvkk_safe",
) -> CanonicalPersona:
    """Convert one EBRD LiTS IV Türkiye respondent row into a ``TR_EMPIRICAL`` CanonicalPersona."""
    hhid = str(row.get("hhid") or "").strip() or canonical_hash(dict(row))[:12]

    sex_raw = _clean_ebrd_str(row.get("q1031"))
    sex = "male" if sex_raw == "Male" else "female" if sex_raw == "Female" else None

    age_raw = _clean_ebrd_float(row.get("q1051"))
    age = int(round(age_raw)) if (age_raw is not None and 15 <= age_raw <= 110) else None
    age_grp = _age_band(age)

    mar_raw = _clean_ebrd_str(row.get("q107b"))
    mar_map = {
        "Married": "married",
        "Single (never married)": "never_married",
        "Widowed": "widowed",
        "Divorced": "divorced",
        "Separated": "separated",
    }
    marital = mar_map.get(mar_raw or "", None)

    edu_raw = _clean_ebrd_str(row.get("q109b"))
    edu_map = {
        "No degree / No education": "illiterate_or_none",
        "Primary education": "primary",
        "Lower secondary education": "lower_secondary",
        "(Upper) secondary education": "upper_secondary",
        "Tertiary education (not a university diploma)": "short_tertiary",
        "Bachelor's degree or more": "higher_education",
    }
    edu = edu_map.get(edu_raw or "", None)

    emp_raw = _clean_ebrd_str(row.get("q701"))
    if emp_raw is None:
        employment = None
    elif "full time" in emp_raw.lower():
        employment = "employed_full_time"
    elif "part time" in emp_raw.lower():
        employment = "employed_part_time"
    elif "self-employed" in emp_raw.lower() or "self employed" in emp_raw.lower():
        employment = "self_employed"
    elif "student" in emp_raw.lower():
        employment = "student"
    elif "unemployed" in emp_raw.lower() or "looking for" in emp_raw.lower():
        employment = "unemployed_seeking"
    elif "retired" in emp_raw.lower() or "not seeking" in emp_raw.lower():
        employment = "not_in_labor_force"
    else:
        employment = "other"

    income_try_raw = _clean_ebrd_float(row.get("q225"))
    income_try = income_try_raw if (income_try_raw is not None and income_try_raw >= 0) else None
    step_raw = _clean_ebrd_float(row.get("q237")) or _clean_ebrd_float(row.get("q235"))
    step_int = int(round(step_raw)) if (step_raw is not None and 1 <= step_raw <= 10) else None
    income_quintile = min(5, max(1, (step_int + 1) // 2)) if step_int is not None else None
    income_band = f"ebrd_ladder_{step_int}_of_10" if step_int is not None else None

    hh_size_raw = _clean_ebrd_float(row.get("q1"))
    hh_size = int(round(hh_size_raw)) if (hh_size_raw is not None and hh_size_raw >= 1) else None
    hh_type = "single_person" if hh_size == 1 else f"household_size_{hh_size}" if hh_size else None

    urb_raw = _clean_ebrd_str(row.get("urbanity"))
    urbanicity = urb_raw.lower() if urb_raw in ("Urban", "Rural") else None

    region_name = _clean_ebrd_str(row.get("region"))
    # Only NUTS-1 "İstanbul" maps unambiguously to one province ("34"); multi-province NUTS-1 stays None.
    prov_code = "34" if region_name == "İstanbul" else None
    prov_name = "İstanbul" if region_name == "İstanbul" else None

    w_raw = _clean_ebrd_float(row.get("weight_trt")) or _clean_ebrd_float(row.get("weight"))
    weight = float(w_raw) if (w_raw is not None and w_raw > 0) else 1.0

    demographics = PersonaDemographics(
        age=age,
        age_group=age_grp,
        sex=sex,
        marital_status=marital,
        education_level=edu,
        region=region_name,
        province_code=prov_code,
        province_name=prov_name,
        district_code=None,
    )
    socioeconomics = PersonaSocioeconomics(
        employment=employment,
        income_band=income_band,
        income_quintile=income_quintile,
        household_income_try=income_try,
        household_type=hh_type,
        urbanicity=urbanicity,
        car_ownership=None,
        concession_eligibility=None,
    )

    meta: dict[str, AttributeProvenance] = {}
    missing: list[str] = []
    source_cols = {
        "age": ("q1051", demographics.age),
        "age_group": ("q1051", demographics.age_group),
        "sex": ("q1031", demographics.sex),
        "marital_status": ("q107b", demographics.marital_status),
        "education_level": ("q109b", demographics.education_level),
        "region": ("region", demographics.region),
        "province_code": ("region", demographics.province_code),
        "province_name": ("region", demographics.province_name),
        "district_code": ("unavailable_in_ebrd", None),
        "employment": ("q701", socioeconomics.employment),
        "income_band": ("q237", socioeconomics.income_band),
        "income_quintile": ("q237", socioeconomics.income_quintile),
        "household_income_try": ("q225", socioeconomics.household_income_try),
        "household_type": ("q1", socioeconomics.household_type),
        "urbanicity": ("urbanity", socioeconomics.urbanicity),
        "car_ownership": ("unavailable_in_ebrd", None),
        "concession_eligibility": ("unavailable_in_ebrd", None),
    }
    for fname in _DIRECT_DEMOGRAPHIC_KEYS + _DIRECT_SOCIOECONOMIC_KEYS:
        src_ref, val = source_cols[fname]
        if val is None:
            missing.append(fname)
            meta[fname] = AttributeProvenance(
                value_status="unavailable",
                source_reference=src_ref,
                transformation="missing_refusal_or_not_collected",
            )
        else:
            meta[fname] = AttributeProvenance(
                value_status="observed",
                source_reference=src_ref,
                confidence=1.0,
                transformation="direct_ebrd_lits4_crosswalk",
            )
    for bfield in _DIRECT_BEHAVIORAL_KEYS:
        missing.append(bfield)
        meta[bfield] = AttributeProvenance(
            value_status="unavailable",
            source_reference="behavioral_traits",
            transformation="never_imputed_use_unmapped_fields_constructs",
        )

    observed_outcomes = {
        f"ebrd_{col}": str(row.get(col) if row.get(col) not in (None, "") else "missing:blank").strip()
        for col in _EBRD_SAFE_OUTCOME_CODES
        if col in row
    }
    safe_hash_payload = {
        k: row[k]
        for k in sorted(row)
        if k not in EBRD_KVKK_DENYLIST and not k.lower().startswith("q811")
    }

    return CanonicalPersona(
        persona_id=f"ebrd4-{hhid}",
        cohort_id=cohort_id,
        cohort_type="TR_EMPIRICAL",
        source=PersonaSourceMetadata(
            source_type="empirical_survey",
            dataset_name=dataset_name,
            dataset_version="LiTS-IV-2022-2023",
            source_record_id=hhid,
            source_population="Türkiye households (EBRD LiTS IV, Nov 2022–Jul 2023; N=1,109, 12 NUTS-1 regions)",
            license="INTERNAL_TEAM_ONLY (EBRD LiTS portal attribution)",
        ),
        demographics=demographics,
        socioeconomics=socioeconomics,
        behavioral_traits=PersonaBehavioralTraits(),
        attribute_metadata=meta,
        missing_attributes=missing,
        original_record_hash=canonical_hash(safe_hash_payload),
        analysis_weight=weight,
        unmapped_fields={
            "survey_wave": "EBRD_LiTS_IV_Turkey_2022_2023",
            "non_equivalence_warning": (
                "2022-2023 household shock/trust survey; NOT direct 2025/2026 Ankara transit fare "
                "elasticity or YKS 24-choice applicant preferences."
            ),
            "observed_outcomes": observed_outcomes,
        },
    )


def load_ebrd_lits4_tr_personas(
    csv_path: str | Path,
    *,
    max_rows: int | None = None,
    region_filter: str | None = None,
) -> list[CanonicalPersona]:
    """Load KVKK-safe EBRD LiTS IV Türkiye CSV into ``TR_EMPIRICAL`` CanonicalPersona objects."""
    path = Path(csv_path)
    personas: list[CanonicalPersona] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        headers = [h for h in (reader.fieldnames or []) if h and h.strip()]
        assert_kvkk_safe_headers(headers, dataset_kind="ebrd_lits4_tr", include_hardened_ebrd=False)
        for row in reader:
            p = from_ebrd_lits4_tr_row(row)
            if region_filter and p.demographics.region != region_filter:
                continue
            personas.append(p)
            if max_rows is not None and len(personas) >= max_rows:
                break
    return personas
