"""Canonical Internal Persona Registry & Cross-Cohort Adapters (Workstream A).

Reconciles SocietyTwin synthetic Turkish personas (`TR_SYNTHETIC`), MatrAIx external
reference personas (`MATRAIX_REFERENCE`), and future empirical survey records
(`TR_EMPIRICAL`) under one normalized contract with strict attribute-level
provenance while preventing unlabelled merging or fabricated missing values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from societytwin.common import canonical_hash

CohortKind = Literal["TR_SYNTHETIC", "MATRAIX_REFERENCE", "TR_EMPIRICAL", "MIXED_CALIBRATED"]
AttributeStatus = Literal["observed", "inferred", "synthetic", "unavailable"]

KNOWN_TURKISH_PROVINCES: dict[str, str] = {
    "Adana": "01",
    "Ankara": "06",
    "Antalya": "07",
    "Bursa": "16",
    "Gaziantep": "27",
    "İstanbul": "34",
    "Istanbul": "34",
    "İzmir": "35",
    "Izmir": "35",
    "Konya": "42",
}

_DIRECT_DEMOGRAPHIC_KEYS = (
    "age",
    "age_group",
    "sex",
    "marital_status",
    "education_level",
    "region",
    "province_code",
    "province_name",
    "district_code",
)
_DIRECT_SOCIOECONOMIC_KEYS = (
    "employment",
    "income_band",
    "income_quintile",
    "household_income_try",
    "household_type",
    "urbanicity",
    "car_ownership",
    "concession_eligibility",
)
_DIRECT_BEHAVIORAL_KEYS = (
    "price_sensitivity",
    "risk_aversion",
    "institutional_trust",
    "environmental_concern",
)


class PersonaSourceMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_type: Literal["matraix", "societytwin_synthetic", "empirical_survey", "other"]
    dataset_name: str = Field(min_length=1, max_length=160)
    dataset_version: str = Field(default="1.0", min_length=1, max_length=64)
    source_record_id: str = Field(min_length=1, max_length=128)
    source_population: str = Field(min_length=1, max_length=300)
    license: str = Field(default="unspecified", min_length=1, max_length=160)


class PersonaDemographics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    age: int | None = Field(default=None, ge=0, le=120)
    age_group: str | None = None
    sex: str | None = None
    marital_status: str | None = None
    education_level: str | None = None
    region: str | None = None
    province_code: str | None = None
    province_name: str | None = None
    district_code: str | None = None


class PersonaSocioeconomics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employment: str | None = None
    income_band: str | None = None
    income_quintile: int | None = Field(default=None, ge=1, le=5)
    household_income_try: float | None = Field(default=None, ge=0.0)
    household_type: str | None = None
    urbanicity: str | None = None
    car_ownership: bool | None = None
    concession_eligibility: str | None = None


class PersonaBehavioralTraits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price_sensitivity: float | None = Field(default=None, ge=0.0, le=1.0)
    risk_aversion: float | None = Field(default=None, ge=0.0, le=1.0)
    institutional_trust: float | None = Field(default=None, ge=0.0, le=1.0)
    environmental_concern: float | None = Field(default=None, ge=0.0, le=1.0)


class AttributeProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value_status: AttributeStatus
    source_reference: str = Field(min_length=1, max_length=200)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    transformation: str | None = Field(default=None, max_length=300)


class CanonicalPersona(BaseModel):
    """Unified internal persona representation preserving provenance and missingness."""

    model_config = ConfigDict(extra="forbid")

    persona_id: str = Field(min_length=1, max_length=128)
    cohort_id: str = Field(min_length=1, max_length=128)
    cohort_type: CohortKind
    source: PersonaSourceMetadata
    demographics: PersonaDemographics = Field(default_factory=PersonaDemographics)
    socioeconomics: PersonaSocioeconomics = Field(default_factory=PersonaSocioeconomics)
    behavioral_traits: PersonaBehavioralTraits = Field(default_factory=PersonaBehavioralTraits)
    attribute_metadata: dict[str, AttributeProvenance] = Field(default_factory=dict)
    missing_attributes: list[str] = Field(default_factory=list)
    original_record_hash: str = Field(min_length=8, max_length=128)
    analysis_weight: float = Field(default=1.0, gt=0.0)
    unmapped_fields: dict[str, Any] = Field(default_factory=dict)
    master_schema_version: str | None = None
    master_values: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_missing_consistency(self) -> CanonicalPersona:
        self.missing_attributes = sorted(set(self.missing_attributes))
        return self

    def get_attribute_value(self, field_name: str) -> Any:
        for group in (self.demographics, self.socioeconomics, self.behavioral_traits):
            if hasattr(group, field_name):
                val = getattr(group, field_name)
                if val is not None:
                    return val
        if field_name in self.master_values:
            val = self.master_values[field_name]
            if val not in (None, "not_applicable"):
                return val
        return None

    def flat_agent_attributes(self) -> dict[str, Any]:
        """Flatten explicitly available attributes without inventing defaults for missing ones."""
        out: dict[str, Any] = {
            "persona_id": self.persona_id,
            "cohort_id": self.cohort_id,
            "cohort_type": self.cohort_type,
        }
        for mk, mv in self.master_values.items():
            if mv is not None and mv != "not_applicable":
                out[mk] = mv
        for key in _DIRECT_DEMOGRAPHIC_KEYS + _DIRECT_SOCIOECONOMIC_KEYS + _DIRECT_BEHAVIORAL_KEYS:
            val = self.get_attribute_value(key)
            if val is not None:
                out[key] = val
        if self.socioeconomics.employment is not None:
            out["labour_status"] = self.socioeconomics.employment
        if self.socioeconomics.concession_eligibility is not None:
            out["concession_eligible"] = (
                self.socioeconomics.concession_eligibility in ("65plus_free_law_4736", "student_concession")
            )
        return out


def _map_societytwin_status(raw_status: str | None, *, inferred_hint: bool = False) -> AttributeStatus:
    if raw_status in ("unavailable", "hidden", "not_applicable"):
        return "unavailable"
    if inferred_hint:
        return "inferred"
    return "synthetic"


def from_societytwin_persona(
    persona: Mapping[str, Any],
    *,
    raw_record: Mapping[str, Any] | None = None,
    enriched: Mapping[str, Any] | None = None,
    cohort_id: str = "tr_synthetic_default",
    cohort_type: CohortKind = "TR_SYNTHETIC",
    dataset_name: str = "societytwin_tuik_synthetic_population",
    dataset_version: str = "2.0",
    license_info: str = "TÜİK Research Aggregate Derivative",
) -> CanonicalPersona:
    """Adapt a SocietyTwin ``build_persona`` payload (+ optional socioeconomic enrichment) into CanonicalPersona."""
    rec = dict(raw_record or {})
    by_field = {str(a.get("field")): a for a in (persona.get("attributes") or []) if isinstance(a, Mapping)}
    prov = dict(persona.get("provenance") or {})
    source_id = str(persona.get("synthetic_id") or rec.get("synthetic_id") or persona.get("persona_id") or "tr_unknown")
    pid = str(persona.get("persona_id") or f"per-{canonical_hash({'id': source_id, 'cohort': cohort_id})[:16]}")

    def _attr(field: str) -> tuple[Any, dict[str, Any]]:
        entry = by_field.get(field, {})
        val = entry.get("value", rec.get(field))
        if entry.get("status") == "unavailable" or val in (None, "not_applicable", "unavailable"):
            return None, entry
        return val, entry

    age_val, age_entry = _attr("age")
    age_grp_val, age_grp_entry = _attr("age_group")
    sex_val, sex_entry = _attr("sex")
    mar_val, mar_entry = _attr("marital_status")
    edu_val, edu_entry = _attr("education_level")
    lab_val, lab_entry = _attr("labour_status")
    htype_val, htype_entry = _attr("household_type")
    urb_val, urb_entry = _attr("urbanicity")
    pname_val, pname_entry = _attr("province_name")
    pcode_raw = persona.get("province_code") or rec.get("province_code")
    pcode = str(pcode_raw).zfill(2) if pcode_raw else None
    pname = str(pname_val) if pname_val else rec.get("province_name")

    # Never assume adult exact age if build_persona kept age hidden/synthetic; only expose when visible.
    exposed_age = int(age_val) if (age_val is not None and age_entry.get("status") == "visible") else None
    inc_q: int | None = None
    inc_band: str | None = None
    inc_try: float | None = None
    car_own: bool | None = None
    conc: str | None = None
    if enriched is not None:
        if isinstance(enriched.get("income_quintile"), (int, float)):
            inc_q = int(enriched["income_quintile"])
        if enriched.get("income_band") is not None:
            inc_band = str(enriched["income_band"])
        if isinstance(enriched.get("estimated_monthly_disposable_income_try"), (int, float)):
            inc_try = float(enriched["estimated_monthly_disposable_income_try"])
        elif isinstance(enriched.get("household_income_try"), (int, float)):
            inc_try = float(enriched["household_income_try"])
        if isinstance(enriched.get("car_ownership"), bool):
            car_own = bool(enriched["car_ownership"])
        if enriched.get("concession_eligibility") is not None:
            conc = str(enriched["concession_eligibility"])
        elif isinstance(enriched.get("concession_eligible"), bool):
            conc = "65plus_free_law_4736" if (exposed_age is not None and exposed_age >= 65 and enriched["concession_eligible"]) else "standard"

    demographics = PersonaDemographics(
        age=exposed_age,
        age_group=str(age_grp_val) if age_grp_val is not None else None,
        sex=str(sex_val) if sex_val is not None else None,
        marital_status=str(mar_val) if mar_val is not None else None,
        education_level=str(edu_val) if edu_val is not None else None,
        region=f"TR-{pcode}" if pcode else None,
        province_code=pcode,
        province_name=str(pname) if pname else None,
        district_code=str(rec["district_code"]) if rec.get("district_code") else None,
    )
    socioeconomics = PersonaSocioeconomics(
        employment=str(lab_val) if lab_val is not None else None,
        income_band=inc_band,
        income_quintile=inc_q,
        household_income_try=inc_try,
        household_type=str(htype_val) if htype_val is not None else None,
        urbanicity=str(urb_val) if urb_val is not None else None,
        car_ownership=car_own,
        concession_eligibility=conc,
    )
    behavioral = PersonaBehavioralTraits()

    meta: dict[str, AttributeProvenance] = {}
    missing: list[str] = []
    field_sources: list[tuple[str, Any, dict[str, Any], bool, str]] = [
        ("age", demographics.age, age_entry, False, "build_persona"),
        ("age_group", demographics.age_group, age_grp_entry, False, "build_persona"),
        ("sex", demographics.sex, sex_entry, False, "build_persona"),
        ("marital_status", demographics.marital_status, mar_entry, False, "build_persona"),
        ("education_level", demographics.education_level, edu_entry, False, "build_persona"),
        ("province_name", demographics.province_name, pname_entry, False, "build_persona"),
        ("employment", socioeconomics.employment, lab_entry, False, "build_persona"),
        ("household_type", socioeconomics.household_type, htype_entry, False, "build_persona"),
        ("urbanicity", socioeconomics.urbanicity, urb_entry, False, "build_persona"),
        ("income_band", socioeconomics.income_band, {}, True, "enrich_resident_socioeconomic"),
        ("income_quintile", socioeconomics.income_quintile, {}, True, "enrich_resident_socioeconomic"),
        ("household_income_try", socioeconomics.household_income_try, {}, True, "enrich_resident_socioeconomic"),
        ("car_ownership", socioeconomics.car_ownership, {}, True, "enrich_resident_socioeconomic"),
        ("concession_eligibility", socioeconomics.concession_eligibility, {}, True, "enrich_resident_socioeconomic"),
    ]
    for fname, val, entry, from_enrich, default_ref in field_sources:
        if val is None:
            missing.append(fname)
            meta[fname] = AttributeProvenance(
                value_status="unavailable",
                source_reference=str(entry.get("evidence", {}).get("table_id") or default_ref),
                transformation=str(entry.get("reason")) if entry.get("reason") else "not_available_or_hidden",
            )
        else:
            st = _map_societytwin_status(entry.get("status"), inferred_hint=from_enrich)
            meta[fname] = AttributeProvenance(
                value_status=st,
                source_reference=str(entry.get("evidence", {}).get("table_id") or default_ref),
                confidence=None,
                transformation=str(entry.get("evidence", {}).get("method") or ("nuts2_silc_hba_copula" if from_enrich else "ipf_allocation")),
            )

    for bfield in _DIRECT_BEHAVIORAL_KEYS:
        missing.append(bfield)
        meta[bfield] = AttributeProvenance(
            value_status="unavailable",
            source_reference="behavioral_traits",
            transformation="not_directly_observed_never_assumed",
        )

    raw_payload_hash = canonical_hash({"persona": dict(persona), "raw": rec, "prov_seed": prov.get("generation_seed")})
    weight = float(persona.get("population_weight") or rec.get("population_weight") or 1.0)
    if weight <= 0.0:
        weight = 1.0

    return CanonicalPersona(
        persona_id=pid,
        cohort_id=cohort_id,
        cohort_type=cohort_type,
        source=PersonaSourceMetadata(
            source_type="societytwin_synthetic",
            dataset_name=dataset_name,
            dataset_version=str(prov.get("generator_version") or dataset_version),
            source_record_id=source_id,
            source_population=f"Synthetic Türkiye population ({pname or 'national'}, year={prov.get('reference_year', 'unspecified')})",
            license=license_info,
        ),
        demographics=demographics,
        socioeconomics=socioeconomics,
        behavioral_traits=behavioral,
        attribute_metadata=meta,
        missing_attributes=missing,
        original_record_hash=raw_payload_hash,
        analysis_weight=weight,
    )


def from_master_enriched_persona(
    persona: Mapping[str, Any],
    master_profile: Mapping[str, Any],
    *,
    raw_record: Mapping[str, Any] | None = None,
    cohort_id: str = "tr_synthetic_master_v1",
    cohort_type: CohortKind = "TR_SYNTHETIC",
    dataset_name: str = "societytwin_tuik_master_84",
    dataset_version: str = "1.0",
    license_info: str = "TÜİK Research Aggregate Derivative",
) -> CanonicalPersona:
    """Build a full 84-parameter ``CanonicalPersona`` from ``build_persona`` + ``enrich_master_persona``."""
    mvals = dict(master_profile.get("values") or {})
    base = from_societytwin_persona(
        persona,
        raw_record={**dict(raw_record or {}), "district_code": mvals.get("district_name") or (raw_record or {}).get("district_code")},
        enriched={
            "income_quintile": mvals.get("income_quintile"),
            "income_band": mvals.get("income_band"),
            "estimated_monthly_disposable_income_try": mvals.get("estimated_monthly_disposable_income_try"),
            "car_ownership": mvals.get("car_ownership"),
            "concession_eligibility": mvals.get("concession_eligibility"),
        },
        cohort_id=cohort_id,
        cohort_type=cohort_type,
        dataset_name=dataset_name,
        dataset_version=dataset_version,
        license_info=license_info,
    )
    meta = dict(base.attribute_metadata)
    missing_set = set(base.missing_attributes)
    ps = mvals.get("price_sensitivity")
    btraits = PersonaBehavioralTraits(
        price_sensitivity=float(ps) if isinstance(ps, (int, float)) else None,
    )
    if btraits.price_sensitivity is not None:
        missing_set.discard("price_sensitivity")
        meta["price_sensitivity"] = AttributeProvenance(
            value_status="inferred",
            source_reference="derived_from_income_strain_hh_size",
            transformation="monotonic_income_strain_index",
        )
    if base.socioeconomics.employment is None and mvals.get("labour_status") not in (None, "not_applicable"):
        base_soc = base.socioeconomics.model_copy(update={"employment": str(mvals["labour_status"])})
        missing_set.discard("employment")
    else:
        base_soc = base.socioeconomics
    if base.socioeconomics.household_type is None and mvals.get("household_type") not in (None, "not_applicable"):
        base_soc = base_soc.model_copy(update={"household_type": str(mvals["household_type"])})
        missing_set.discard("household_type")

    for attr_entry in master_profile.get("attributes") or []:
        if not isinstance(attr_entry, Mapping):
            continue
        fname = str(attr_entry.get("field") or "")
        if not fname or fname in meta:
            continue
        st_raw = str(attr_entry.get("status") or "")
        ev_info = dict(attr_entry.get("evidence") or {})
        ev_code = str(ev_info.get("evidence") or "")
        if st_raw in ("unavailable", "not_applicable"):
            v_status: AttributeStatus = "unavailable"
            missing_set.add(fname)
        elif ev_code == "DIRECT_SOURCE":
            v_status = "observed"
        elif ev_code in ("CONDITIONAL_SOURCE", "RULE_CONSTRAINED"):
            v_status = "synthetic"
        else:
            v_status = "inferred"
        meta[fname] = AttributeProvenance(
            value_status=v_status,
            source_reference=str(ev_info.get("dataset") or "master_persona"),
            transformation=ev_code or "master_enrichment",
        )

    return base.model_copy(
        update={
            "socioeconomics": base_soc,
            "behavioral_traits": btraits,
            "attribute_metadata": meta,
            "missing_attributes": sorted(missing_set),
            "master_schema_version": str(master_profile.get("schema_version") or "tr-master-persona-1.0"),
            "master_values": mvals,
        }
    )


def _matraix_status(prov_entry: Mapping[str, Any] | None) -> AttributeStatus:
    st = str((prov_entry or {}).get("source_type") or "").lower()
    if st in ("observed", "direct_observation", "survey_observed"):
        return "observed"
    if "synthetic" in st:
        return "synthetic"
    return "inferred"


def from_matraix_persona(
    raw: Mapping[str, Any] | str | Path,
    *,
    cohort_id: str = "matraix_reference_default",
    dataset_name: str = "matraix_persona_reference",
    dataset_version: str = "1.0",
    source_population: str = "MatrAIx external persona record (do not equate with Turkish residents unless explicitly documented)",
    license_info: str = "External MatrAIx Research License",
) -> CanonicalPersona:
    """Normalize a MatrAIx YAML/dict persona into ``CanonicalPersona`` without inventing missing TR traits."""
    if isinstance(raw, (str, Path)):
        text = Path(raw).read_text(encoding="utf-8")
        loaded = yaml.safe_load(text)
        payload = loaded if loaded is not None else {}
    elif isinstance(raw, Mapping):
        payload = dict(raw)
    else:
        raise TypeError("MatrAIx persona payload must be a mapping or YAML path.")
    if not isinstance(payload, Mapping):
        raise TypeError("MatrAIx persona payload must parse to a mapping.")

    pid_raw = str(payload.get("persona_id") or payload.get("id") or "").strip()
    if not pid_raw:
        raise ValueError("MatrAIx persona is missing non-empty 'persona_id'.")

    dims = dict(payload.get("dimensions") or {})
    meta_block = dict(payload.get("metadata") or {})
    src_attrs = dict(meta_block.get("source_attributes") or {})
    field_prov = dict(meta_block.get("field_provenance") or {})

    # Extract only explicitly attested fields; never invent Turkish provinces or income/car values.
    prov_name_raw = dims.get("dst_residence_province") or meta_block.get("province")
    prov_name = str(prov_name_raw).strip() if isinstance(prov_name_raw, str) and prov_name_raw.strip() else None
    prov_code = KNOWN_TURKISH_PROVINCES.get(prov_name or "") if prov_name else None

    age_raw = src_attrs.get("age") or dims.get("age")
    exact_age = int(age_raw) if isinstance(age_raw, (int, float)) else None
    age_grp = dims.get("dst_age_group") or dims.get("age_bracket") or src_attrs.get("age_group")
    age_grp_str = str(age_grp).strip() if age_grp is not None else None

    sex_raw = src_attrs.get("gender") or src_attrs.get("sex") or dims.get("gender_identity") or dims.get("dst_sex")
    sex_str = str(sex_raw).strip().lower() if sex_raw is not None else None

    mar_raw = dims.get("demo_marital_status") or src_attrs.get("marital_status")
    mar_str = str(mar_raw).strip() if mar_raw is not None else None

    edu_raw = dims.get("highest_education") or dims.get("dst_education_level")
    edu_str = str(edu_raw).strip() if edu_raw is not None else None

    emp_raw = dims.get("demo_employment_status") or dims.get("dst_labour_status")
    emp_str = str(emp_raw).strip().lower() if emp_raw is not None else None

    hh_raw = dims.get("lstyle_household_size") or dims.get("dst_household_type")
    hh_str = str(hh_raw).strip() if hh_raw is not None else None

    region_raw = dims.get("region") or dims.get("country") or dims.get("geo_region") or meta_block.get("region")
    region_str = str(region_raw).strip() if region_raw is not None else (f"TR-{prov_code}" if prov_code else None)

    conc_raw = dims.get("dst_concession_eligibility")
    conc_str = str(conc_raw).strip() if conc_raw is not None else None

    demographics = PersonaDemographics(
        age=exact_age,
        age_group=age_grp_str,
        sex=sex_str,
        marital_status=mar_str,
        education_level=edu_str,
        region=region_str,
        province_code=prov_code,
        province_name=prov_name,
        district_code=None,
    )
    socioeconomics = PersonaSocioeconomics(
        employment=emp_str,
        income_band=str(dims["income_band"]) if dims.get("income_band") is not None else None,
        income_quintile=int(dims["income_quintile"]) if isinstance(dims.get("income_quintile"), (int, float)) else None,
        household_income_try=float(dims["household_income_try"]) if isinstance(dims.get("household_income_try"), (int, float)) else None,
        household_type=hh_str,
        urbanicity=str(dims["dst_urbanicity"]) if dims.get("dst_urbanicity") is not None else None,
        car_ownership=bool(dims["car_ownership"]) if isinstance(dims.get("car_ownership"), bool) else None,
        concession_eligibility=conc_str,
    )

    known_dim_keys = {
        "dst_residence_province", "age_bracket", "dst_age_group", "gender_identity", "dst_sex",
        "demo_marital_status", "highest_education", "dst_education_level", "demo_employment_status",
        "dst_labour_status", "lstyle_household_size", "dst_household_type", "region", "country",
        "geo_region", "income_band", "income_quintile", "household_income_try", "dst_urbanicity",
        "car_ownership", "dst_concession_eligibility", "age", "dst_reference_year",
    }
    unmapped = {k: v for k, v in dims.items() if k not in known_dim_keys}

    meta: dict[str, AttributeProvenance] = {}
    missing: list[str] = []
    attr_map_refs = {
        "age": ("age", demographics.age),
        "age_group": ("dst_age_group" if "dst_age_group" in dims else "age_bracket", demographics.age_group),
        "sex": ("gender_identity", demographics.sex),
        "marital_status": ("demo_marital_status", demographics.marital_status),
        "education_level": ("highest_education", demographics.education_level),
        "province_name": ("dst_residence_province", demographics.province_name),
        "employment": ("demo_employment_status", socioeconomics.employment),
        "income_band": ("income_band", socioeconomics.income_band),
        "income_quintile": ("income_quintile", socioeconomics.income_quintile),
        "household_income_try": ("household_income_try", socioeconomics.household_income_try),
        "household_type": ("lstyle_household_size", socioeconomics.household_type),
        "car_ownership": ("car_ownership", socioeconomics.car_ownership),
        "concession_eligibility": ("dst_concession_eligibility", socioeconomics.concession_eligibility),
    }
    for fname, (src_key, val) in attr_map_refs.items():
        if val is None:
            missing.append(fname)
            meta[fname] = AttributeProvenance(
                value_status="unavailable",
                source_reference=src_key,
                transformation="not_present_in_matraix_record",
            )
        else:
            p_entry = field_prov.get(src_key) or field_prov.get("persona_id")
            meta[fname] = AttributeProvenance(
                value_status=_matraix_status(p_entry),
                source_reference=src_key,
                confidence=None,
                transformation=str((p_entry or {}).get("method") or "explicit_matraix_crosswalk"),
            )
    for bfield in _DIRECT_BEHAVIORAL_KEYS:
        missing.append(bfield)
        meta[bfield] = AttributeProvenance(
            value_status="unavailable",
            source_reference="behavioral_traits",
            transformation="not_present_in_matraix_record",
        )

    effective_pop = (
        f"MatrAIx derivative exported from {meta_block.get('source_population', 'unspecified')} ({prov_name})"
        if prov_name
        else str(payload.get("source_population") or meta_block.get("source_population") or source_population)
    )
    if meta_block.get("source_population") and "ankara" not in str(meta_block.get("source_population")).lower() and not prov_name:
        effective_pop = str(meta_block.get("source_population"))

    return CanonicalPersona(
        persona_id=f"mx-{pid_raw}",
        cohort_id=cohort_id,
        cohort_type="MATRAIX_REFERENCE",
        source=PersonaSourceMetadata(
            source_type="matraix",
            dataset_name=str(payload.get("source") or dataset_name),
            dataset_version=str(payload.get("version") or dataset_version),
            source_record_id=pid_raw,
            source_population=effective_pop,
            license=license_info,
        ),
        demographics=demographics,
        socioeconomics=socioeconomics,
        behavioral_traits=PersonaBehavioralTraits(),
        attribute_metadata=meta,
        missing_attributes=missing,
        original_record_hash=canonical_hash(dict(payload)),
        analysis_weight=1.0,
        unmapped_fields=unmapped,
    )


def build_cohort_profile(
    personas: Sequence[CanonicalPersona],
    *,
    cohort_id: str,
    cohort_type: CohortKind,
    label: str | None = None,
) -> dict[str, Any]:
    """Validate cohort separation (no unlabelled mixing) and compute attribute availability profile."""
    if not personas:
        raise ValueError(f"Cohort '{cohort_id}' contains no personas.")
    found_types = {p.cohort_type for p in personas}
    if found_types != {cohort_type}:
        raise ValueError(
            f"Cohort '{cohort_id}' rejected mixed or mismatched cohort types {sorted(found_types)} != {cohort_type}."
        )
    seen_ids: set[str] = set()
    dup_ids: list[str] = []
    for p in personas:
        if p.persona_id in seen_ids:
            dup_ids.append(p.persona_id)
        seen_ids.add(p.persona_id)
    if dup_ids:
        raise ValueError(f"Cohort '{cohort_id}' contains duplicate persona_id values: {dup_ids[:5]}")

    fields = _DIRECT_DEMOGRAPHIC_KEYS + _DIRECT_SOCIOECONOMIC_KEYS + _DIRECT_BEHAVIORAL_KEYS
    n = len(personas)
    coverage: dict[str, dict[str, Any]] = {}
    for f in fields:
        present = sum(1 for p in personas if p.get_attribute_value(f) is not None)
        statuses: dict[str, int] = {}
        for p in personas:
            prov = p.attribute_metadata.get(f)
            st = prov.value_status if prov else ("unavailable" if p.get_attribute_value(f) is None else "synthetic")
            statuses[st] = statuses.get(st, 0) + 1
        coverage[f] = {
            "available_count": present,
            "missing_count": n - present,
            "coverage_rate": round(present / float(n), 4),
            "statuses": statuses,
        }

    populations = sorted({p.source.source_population for p in personas})
    licenses = sorted({p.source.license for p in personas})
    datasets = sorted({p.source.dataset_name for p in personas})
    return {
        "cohort_id": cohort_id,
        "label": label or f"{cohort_id} ({cohort_type})",
        "cohort_type": cohort_type,
        "n_personas": n,
        "unique_personas": len(seen_ids),
        "datasets": datasets,
        "source_populations": populations,
        "licenses": licenses,
        "turkish_representative_claim": False,
        "provenance_disclosure": (
            "Synthetic population calibrated to aggregate TÜİK marginals only; not human ground truth."
            if cohort_type == "TR_SYNTHETIC"
            else "External MatrAIx reference cohort; never assume equivalence with national Turkish residents."
            if cohort_type == "MATRAIX_REFERENCE"
            else f"Cohort {cohort_type}"
        ),
        "attribute_coverage": coverage,
    }
