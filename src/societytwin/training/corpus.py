"""Stage 1 Turkish Grounding Corpus Builder (strictly ``as_of_year <= cutoff_year`` & KVKK Art. 6 compliant)."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from societytwin.agents.baselines import predict_rule_based_choice
from societytwin.enrichment.socioeconomic import (
    load_provincial_socioeconomic_table,
    province_economic_prompt_context,
)

# Forbidden PII / KVKK Art. 6 special-category markers inside synthetic persona text.
_TCKN_DIGITS_PATTERN = re.compile(r"(?<![\d.])([1-9][0-9]{10})(?![\d.])")
_TCKN_LABEL_CONTEXT = re.compile(r"(?:tckn|kimlik|tc_?no|ssn|citizen_?id)\s*[:=#-]?\s*$", re.IGNORECASE)
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_PATTERN = re.compile(r"(?<![\d.])(?:\+90[\s-]?|0)5[0-9]{2}[\s-]?[0-9]{3}[\s-]?[0-9]{2}[\s-]?[0-9]{2}(?![\d.])")
_SPECIAL_CATEGORY_KEYS = frozenset({
    "political_opinion",
    "religious_belief",
    "ethnic_origin",
    "sect",
    "biometric_id",
    "genetic_id",
    "health_diagnosis",
    "tc_kimlik_no",
    "phone_number",
    "email",
})

_DEFAULT_ABSTAIN_TOKEN = "ABSTAIN"
TEMPLATE_FAMILIES: tuple[str, ...] = (
    "structured_card_v1",
    "narrative_vignette_v2",
    "bullet_policy_brief_v3",
)
OUT_OF_TEMPLATE_FAMILIES: tuple[str, ...] = (
    "narrative_vignette_v2",
    "bullet_policy_brief_v3",
)


class TemporalLeakageError(ValueError):
    """Raised when training/grounding data exceeds the strict ``cutoff_year`` boundary."""


class KVKKComplianceError(ValueError):
    """Raised when a grounding record contains PII or KVKK Article 6 special-category data."""


@dataclass(frozen=True)
class GroundingCorpusRecord:
    """Single Stage 1-3 training record aligned with ``BehaviorFrame`` + subgroup empirical target."""

    record_id: str
    domain: str
    source_year: int
    temporal_cutoff_year: int
    province_code: str
    province_name: str
    stratum_id: str
    system_prompt: str
    user_prompt: str
    district_ablated_prompt: str
    option_ids: list[str]
    empirical_option_probs: list[float]
    target_choice: str
    target_confidence: float
    uncertainty_reason: str
    rationale: str
    is_abstention_example: bool
    unavailable_fields: list[str] = field(default_factory=list)
    persona_attributes: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    template_family: str = "structured_card_v1"

    def assistant_json(self) -> str:
        """Render the structured ``BehaviorFrame`` JSON assistant target."""
        payload = {
            "choice": self.target_choice,
            "answer": self.target_choice,
            "rationale": self.rationale,
            "confidence": round(float(self.target_confidence), 4),
            "uncertainty_reason": self.uncertainty_reason,
        }
        return json.dumps(payload, ensure_ascii=False)

    def to_chatml(self, *, include_ablated: bool = False) -> dict[str, Any]:
        """Format record for QLoRA SFT / GRPO JSONL datasets."""
        return {
            "record_id": self.record_id,
            "domain": self.domain,
            "template_family": self.template_family,
            "source_year": int(self.source_year),
            "temporal_cutoff_year": int(self.temporal_cutoff_year),
            "stratum_id": self.stratum_id,
            "option_ids": list(self.option_ids),
            "empirical_option_probs": [round(float(p), 6) for p in self.empirical_option_probs],
            "is_abstention_example": bool(self.is_abstention_example),
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {
                    "role": "user",
                    "content": self.district_ablated_prompt if include_ablated else self.user_prompt,
                },
                {"role": "assistant", "content": self.assistant_json()},
            ],
            "provenance": dict(self.provenance),
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GroundingCorpusBundle:
    """Dataset container with temporal audit, KVKK verification, and summary statistics."""

    cutoff_year: int
    records: list[GroundingCorpusRecord]
    summary: dict[str, Any]

    def split_train_val(
        self,
        *,
        val_fraction: float = 0.15,
        seed: int = 42,
        split_mode: Literal["stratum", "template_family"] = "stratum",
        holdout_template_families: Sequence[str] | None = None,
    ) -> tuple[list[GroundingCorpusRecord], list[GroundingCorpusRecord]]:
        """Deterministic train/validation split respecting ``cutoff_year``.

        ``split_mode='stratum'`` performs domain-balanced stratified splitting;
        ``split_mode='template_family'`` holds out entire prompt-template families
        to eliminate template-skeleton overlap between train and validation.
        """
        validate_temporal_cutoff(self.records, cutoff_year=self.cutoff_year)

        if split_mode == "template_family":
            families_present = sorted({r.template_family for r in self.records})
            holdout = (
                {str(f) for f in holdout_template_families}
                if holdout_template_families is not None
                else set(OUT_OF_TEMPLATE_FAMILIES)
            )
            train = [r for r in self.records if r.template_family not in holdout]
            val = [r for r in self.records if r.template_family in holdout]
            if not train or not val:
                raise ValueError(
                    f"template_family split requires both train and holdout records; "
                    f"present={families_present}, holdout={sorted(holdout)}"
                )
            return train, val
        if split_mode != "stratum":
            raise ValueError(f"Unsupported split_mode={split_mode!r}")

        if not 0.0 <= float(val_fraction) < 0.5:
            raise ValueError(f"val_fraction must lie in [0.0, 0.5), got {val_fraction!r}")

        rng = np.random.default_rng(int(seed))
        by_domain: dict[str, dict[str, list[GroundingCorpusRecord]]] = {}
        for rec in self.records:
            by_domain.setdefault(rec.domain, {}).setdefault(rec.stratum_id, []).append(rec)

        train: list[GroundingCorpusRecord] = []
        val: list[GroundingCorpusRecord] = []
        # Allocate validation counts proportionally per domain so singleton-rich domains
        # (like province x sex TÜİK well-being) are never crowded out by multi-item strata.
        for domain in sorted(by_domain):
            domain_strata = by_domain[domain]
            dom_total = sum(len(v) for v in domain_strata.values())
            dom_target_val = round(dom_total * float(val_fraction)) if float(val_fraction) > 0.0 else 0
            ordered_strata = sorted(domain_strata)
            alloc: dict[str, int] = {}
            remainders: list[tuple[float, float, str]] = []
            allocated = 0
            for s in ordered_strata:
                exact = len(domain_strata[s]) * float(val_fraction)
                base_n = int(exact)
                if len(domain_strata[s]) >= 2 and base_n >= len(domain_strata[s]):
                    base_n = len(domain_strata[s]) - 1
                alloc[s] = base_n
                allocated += base_n
                if base_n < len(domain_strata[s]):
                    priority = 1.0 if len(domain_strata[s]) >= 2 else 0.0
                    remainders.append((priority + (exact - base_n), float(rng.random()), s))

            remainders.sort(key=lambda t: (t[0], t[1]), reverse=True)
            for _prio, _tie, s in remainders:
                if allocated >= dom_target_val:
                    break
                alloc[s] += 1
                allocated += 1

            for stratum in ordered_strata:
                bucket = list(domain_strata[stratum])
                order = rng.permutation(len(bucket))
                n_val = alloc.get(stratum, 0)
                val_idx = {int(i) for i in order[:n_val]}
                for idx, item in enumerate(bucket):
                    if idx in val_idx:
                        val.append(item)
                    else:
                        train.append(item)
        return train, val

    def write_jsonl(self, output_path: Path | str, *, records: list[GroundingCorpusRecord] | None = None) -> Path:
        """Write ChatML JSONL training/validation file after temporal and KVKK verification."""
        target_records = self.records if records is None else records
        validate_temporal_cutoff(target_records, cutoff_year=self.cutoff_year)
        for rec in target_records:
            validate_kvkk_compliance(rec)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for rec in target_records:
                fh.write(json.dumps(rec.to_chatml(), ensure_ascii=False) + "\n")
        return out


def _is_valid_tckn_checksum(digits: str) -> bool:
    """Validate Turkish Republic ID (MERNİS) 11-digit checksum to avoid false positives on GDP/counts."""
    if len(digits) != 11 or not digits.isdigit() or digits[0] == "0":
        return False
    nums = [int(c) for c in digits]
    d10 = ((sum(nums[0:9:2]) * 7) - sum(nums[1:8:2])) % 10
    if nums[9] != d10:
        return False
    return nums[10] == (sum(nums[:10]) % 10)


def _contains_tckn_pii(text: str) -> bool:
    for match in _TCKN_DIGITS_PATTERN.finditer(text):
        prefix = text[max(0, match.start() - 24):match.start()]
        if _TCKN_LABEL_CONTEXT.search(prefix) or _is_valid_tckn_checksum(match.group(1)):
            return True
    return False


def validate_kvkk_compliance(record: GroundingCorpusRecord) -> None:
    """Verify synthetic training records contain no Turkish PII or KVKK Art. 6 sensitive fields."""
    attrs = record.persona_attributes or {}
    forbidden_present = sorted(k for k in attrs if str(k).lower() in _SPECIAL_CATEGORY_KEYS)
    if forbidden_present:
        raise KVKKComplianceError(
            f"Record {record.record_id!r} contains KVKK Art. 6 special-category attributes: {forbidden_present}"
        )
    if not (record.provenance.get("synthetic", False) or record.provenance.get("empirical_kvkk_safe", False)):
        raise KVKKComplianceError(
            f"Record {record.record_id!r} must be explicitly tagged synthetic=True or empirical_kvkk_safe=True."
        )
    for field_name, text in (
        ("user_prompt", record.user_prompt),
        ("rationale", record.rationale),
        ("uncertainty_reason", record.uncertainty_reason),
    ):
        if _contains_tckn_pii(text) or _EMAIL_PATTERN.search(text) or _PHONE_PATTERN.search(text):
            raise KVKKComplianceError(
                f"Record {record.record_id!r} field {field_name!r} matched potential PII pattern."
            )


def validate_temporal_cutoff(records: list[GroundingCorpusRecord], *, cutoff_year: int) -> None:
    """Ensure every grounding record is strictly bounded by ``source_year <= cutoff_year``."""
    for rec in records:
        if int(rec.source_year) > int(cutoff_year):
            raise TemporalLeakageError(
                f"Temporal leakage detected in record {rec.record_id!r}: "
                f"source_year={rec.source_year} > cutoff_year={cutoff_year}"
            )


def _stable_record_id(seed_text: str) -> str:
    return hashlib.sha256(seed_text.encode("utf-8")).hexdigest()[:16]


def _normalize_probs(values: list[float]) -> list[float]:
    arr = np.clip(np.asarray(values, dtype=float), 1e-6, None)
    arr = arr / float(np.sum(arr))
    return [float(x) for x in arr.tolist()]


def _load_tuik_wellbeing_rows(
    tuik_package_dir: Path,
    *,
    cutoff_year: int,
) -> list[dict[str, Any]]:
    """Load TÜİK provincial happiness distributions strictly up to ``cutoff_year``."""
    csv_path = tuik_package_dir / "wellbeing_and_life_satisfaction_indicators.csv"
    if not csv_path.exists():
        return []

    grouped: dict[tuple[str, str, int, str], dict[str, float]] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            raw_year = row.get("year")
            if not raw_year:
                continue
            year = int(raw_year)
            if year > int(cutoff_year):
                continue
            ind = str(row.get("indicator") or "").strip()
            if not ind.startswith("happiness_"):
                continue
            pcode = str(row.get("province_code") or "").strip().zfill(2)
            pname = str(row.get("province_name") or "").strip()
            nuts3 = str(row.get("nuts3_code") or "").strip()
            try:
                val = float(row.get("value") or 0.0)
            except (TypeError, ValueError):
                continue
            key = (pcode, pname, year, nuts3)
            grouped.setdefault(key, {})[ind] = val

    rows: list[dict[str, Any]] = []
    for (pcode, pname, year, nuts3), metrics in sorted(grouped.items()):
        for sex_key, sex_label in (("male", "male"), ("female", "female"), ("total", "all")):
            h = metrics.get(f"happiness_happy_{sex_key}_pct")
            n = metrics.get(f"happiness_neutral_{sex_key}_pct")
            u = metrics.get(f"happiness_unhappy_{sex_key}_pct")
            if h is None or n is None or u is None:
                continue
            probs = _normalize_probs([h / 100.0, n / 100.0, u / 100.0])
            rows.append({
                "province_code": pcode,
                "province_name": pname,
                "nuts3_code": nuts3,
                "year": year,
                "sex": sex_label,
                "probs": probs,
            })
    return rows


_SYSTEM_PROMPT = (
    "You are a calibrated Turkish synthetic society agent. "
    "Ground every choice in the persona's real Turkish socioeconomic constraints, statutory concessions "
    "(such as Law No. 4736 65+ free public transit), and provincial economic indicators. "
    "Respond strictly as JSON with keys: choice, answer, rationale, confidence (0.0 to 1.0), "
    "and uncertainty_reason. If a critical decision attribute is explicitly 'unavailable', abstain "
    "with choice='ABSTAIN', calibrated low confidence, and explain which attribute is missing."
)

_DEFAULT_PROVINCE_CONTEXTS = [
    ("06", "Ankara", "TR511"),
    ("34", "İstanbul", "TR100"),
    ("35", "İzmir", "TR310"),
    ("16", "Bursa", "TR411"),
    ("01", "Adana", "TR621"),
    ("27", "Gaziantep", "TRC11"),
]


_DISTRICTS_BY_PROVINCE = {
    "01": ("Seyhan", "Çukurova", "Yüreğir"),
    "06": ("Çankaya", "Keçiören", "Yenimahalle", "Etimesgut", "Mamak", "Gölbaşı"),
    "16": ("Nilüfer", "Osmangazi", "Yıldırım"),
    "27": ("Şahinbey", "Şehitkamil"),
    "34": ("Kadıköy", "Esenyurt", "Beşiktaş", "Üsküdar", "Pendik", "Bağcılar"),
    "35": ("Konak", "Karşıyaka", "Bornova", "Buca"),
    "07": ("Muratpaşa", "Konyaaltı", "Kepez"),
    "42": ("Selçuklu", "Meram", "Karatay"),
}

_ALL_DISTRICT_TOKENS = tuple(
    sorted(
        {
            d
            for ds in _DISTRICTS_BY_PROVINCE.values()
            for d in ds
        }
        | {"Merkez"},
        key=len,
        reverse=True,
    )
)


def _make_district_ablated_prompt(prompt: str, province_name: str) -> str:
    ablated = prompt.replace(province_name, "[PROVINCE_REDACTED]")
    for token in _ALL_DISTRICT_TOKENS:
        ablated = ablated.replace(token, "[DISTRICT_REDACTED]")
    return ablated


def _validate_template_families(template_families: Sequence[str] | None) -> tuple[str, ...]:
    fams = tuple(dict.fromkeys(str(f).strip() for f in (template_families or ("structured_card_v1",))))
    if not fams:
        raise ValueError("template_families must contain at least one template family identifier.")
    unknown = [f for f in fams if f not in TEMPLATE_FAMILIES]
    if unknown:
        raise ValueError(f"Unknown template_families={unknown!r}; supported={TEMPLATE_FAMILIES}")
    return fams


def _format_env_context(
    tuik_package_dir: Path | None,
    se_table: dict[str, Any],
    *,
    province_code: str,
    province_name: str,
    year: int,
    template_family: str,
) -> str:
    indicators = (
        province_economic_prompt_context(tuik_package_dir, province_code, reference_year=year)
        if tuik_package_dir is not None and tuik_package_dir.exists() and province_code in se_table
        else []
    )
    if template_family == "structured_card_v1":
        if indicators:
            return str(indicators)
        return f"Province: {province_name} ({province_code}), reference_year={year}."

    vals = {str(item.get("indicator_id")): item for item in indicators}
    gdp = vals.get("gdp_per_capita_try", {}).get("value")
    unemp = vals.get("unemployment_rate", {}).get("value")
    ses = vals.get("ses_average_score", {}).get("value")
    cars = vals.get("cars_per_1000_residents", {}).get("value")

    if template_family == "narrative_vignette_v2":
        bits: list[str] = []
        if gdp is not None:
            bits.append(f"annual provincial output per resident sits around {float(gdp):.0f} TRY")
        if unemp is not None:
            bits.append(f"local unemployment is {float(unemp):.1f}%")
        if ses is not None:
            bits.append(f"composite socioeconomic status averages {float(ses):.1f}")
        if cars is not None:
            bits.append(f"registered passenger automobiles stand at {float(cars):.1f} per thousand inhabitants")
        if not bits:
            return f"Regional baseline for {province_name} as of {year}."
        return f"Local backdrop for {province_name} ({year}): " + "; ".join(bits) + "."

    # bullet_policy_brief_v3
    tags: list[str] = []
    if gdp is not None:
        tags.append(f"GDPpc={float(gdp):.0f}TRY")
    if unemp is not None:
        tags.append(f"Jobless={float(unemp):.1f}%")
    if ses is not None:
        tags.append(f"SES={float(ses):.1f}")
    if cars is not None:
        tags.append(f"Cars/1k={float(cars):.1f}")
    return f"Macro indicators [{province_name} | {year}]: " + (" | ".join(tags) if tags else "TÜİK baseline")


def _render_life_satisfaction_prompt(
    *,
    template_family: str,
    sample_num: int,
    province_code: str,
    province_name: str,
    district: str,
    sex: str,
    age_band: str,
    year: int,
    env_str: str,
) -> str:
    if template_family == "structured_card_v1":
        return (
            f"Persona Card (Synthetic, Sample={sample_num}): Province={province_name} ({province_code}), "
            f"District={district}, Sex={sex}, AgeBand={age_band}, ReferenceYear={year}.\n"
            f"Province Economic Context: {env_str}\n"
            f"Question: Looking at your household conditions and local public services in {year}, "
            f"how satisfied do you feel overall?\n"
            f"Allowed options: happy, neutral, unhappy."
        )
    if template_family == "narrative_vignette_v2":
        return (
            f"Field Interview Vignette — {district}, {province_name} ({year}): "
            f"This adult {sex} resident falls within the {age_band} demographic bracket in province {province_code}.\n"
            f"{env_str}\n"
            f"Interview Prompt: Considering day-to-day living costs and municipal services during {year}, "
            f"which self-reported life-satisfaction label best fits this resident's response: happy, neutral, or unhappy?"
        )
    return (
        f"Well-Being Dossier | {province_name} ({district})\n"
        f"- Demographic cell: {sex}, age group {age_band}, wave {year}\n"
        f"- {env_str}\n"
        f"Target Classification: Report expected household satisfaction category from [happy, neutral, unhappy]."
    )


def _render_transit_prompt(
    *,
    template_family: str,
    province_code: str,
    province_name: str,
    district: str,
    age: int,
    labour: str,
    has_car: bool | None,
    income_try: float | None,
    concession: str | None,
    trip_km: float,
    trip_purpose: str,
    fare_pct: float,
    reference_year: int,
    env_str: str,
    option_ids: Sequence[str],
    missing_fields: Sequence[str] = (),
) -> str:
    if template_family == "structured_card_v1":
        car_s = "unavailable" if "car_ownership" in missing_fields else ("yes" if has_car else "no")
        inc_s = "unavailable" if "household_income_try" in missing_fields else f"{float(income_try or 0.0):.0f}"
        if "concession_eligibility" in missing_fields:
            conc_s = "unavailable"
        else:
            raw_conc = str(concession or "standard")
            if age % 2 == 1 and raw_conc == "65plus_free_law_4736":
                conc_s = "65plus_free_law_4736 (statutory free senior municipal transit, 65+)"
            elif age % 2 == 1 and raw_conc == "standard":
                conc_s = "standard (full-fare passenger)"
            else:
                conc_s = raw_conc
        lab_s = "unavailable" if "labour_status" in missing_fields else labour
        return (
            f"Persona Card (Synthetic): Province={province_name} ({province_code}), District={district}, Age={age}, "
            f"LabourStatus={lab_s}, CarOwnership={car_s}, "
            f"HouseholdIncomeTRY={inc_s}, Concession={conc_s}, "
            f"TripDistanceKM={trip_km:.1f}, TripPurpose={trip_purpose}, ReferenceYear={reference_year}.\n"
            f"Province Economic Context: {env_str}\n"
            f"Scenario: Standard municipal public transit fares change by +{fare_pct:.0f}% while 65+ free rides "
            f"(Law No. 4736) and student discounts remain active.\n"
            f"Allowed options: {', '.join(option_ids)}."
        )

    purpose_readable = trip_purpose.replace("_", " ")
    conc_map = {
        "65plus_free_law_4736": "eligible for Law No. 4736 free senior municipal transit (65+)",
        "student_concession": "registered for student discount fares",
        "standard": "standard full-fare passenger",
    }
    if template_family == "narrative_vignette_v2":
        car_phrase = (
            "household vehicle ownership unreported (missing from intake)"
            if "car_ownership" in missing_fields
            else ("owns a private car" if has_car else "has no household car")
        )
        inc_phrase = (
            "monthly household earnings unreported (missing from intake)"
            if "household_income_try" in missing_fields
            else f"monthly household earnings of {float(income_try or 0.0):.0f} TRY"
        )
        conc_phrase = (
            "transit concession tier unreported (missing from intake)"
            if "concession_eligibility" in missing_fields
            else conc_map.get(str(concession or "standard"), str(concession))
        )
        lab_phrase = (
            "employment status unreported (missing from intake)"
            if "labour_status" in missing_fields
            else labour
        )
        return (
            f"Household Mobility Vignette — {district}, {province_name} ({reference_year}): "
            f"A {age}-year-old resident ({lab_phrase}) reports {inc_phrase}, {car_phrase}, and is {conc_phrase}. "
            f"Their regular transit leg covers {trip_km:.1f} km for {purpose_readable}.\n"
            f"{env_str}\n"
            f"Tariff Shock: Municipal public bus and rail ticket prices rise by {fare_pct:.0f} percent, "
            f"leaving statutory 65+ Law No. 4736 exemptions and student concessions intact.\n"
            f"Survey Question: Which behavioral response will this household pick among {', '.join(option_ids)}?"
        )

    # bullet_policy_brief_v3
    car_b = "[not disclosed in record]" if "car_ownership" in missing_fields else ("present" if has_car else "none")
    inc_b = "[not disclosed in record]" if "household_income_try" in missing_fields else f"{float(income_try or 0.0):.0f} TRY/mo"
    conc_b = "[not disclosed in record]" if "concession_eligibility" in missing_fields else str(concession or "standard")
    lab_b = "[not disclosed in record]" if "labour_status" in missing_fields else labour
    return (
        f"Urban Transit Brief | {province_name} / {district} ({reference_year})\n"
        f"- Commuter: {age} yrs | activity={lab_b} | net budget={inc_b} | private_car={car_b} | tariff_pass={conc_b}\n"
        f"- Typical trip: {trip_km:.1f} km for {purpose_readable}\n"
        f"- {env_str}\n"
        f"- Policy change: +{fare_pct:.0f}% standard fare (Law 4736 65+ free rides & student tier preserved)\n"
        f"Select best action in [{', '.join(option_ids)}]."
    )


def _render_university_prompt(
    *,
    template_family: str,
    province_code: str,
    province_name: str,
    track: str,
    rank: int,
    scholarship_offer: str,
    budget_stress: str,
    ref_year: int,
    option_ids: Sequence[str],
) -> str:
    if template_family == "structured_card_v1":
        return (
            f"Candidate Card (Synthetic): HomeProvince={province_name} ({province_code}), ExamTrack={track}, "
            f"EstimatedRank={rank}, ScholarshipOffer={scholarship_offer}, FinancialConstraint={budget_stress}, "
            f"PriorCutoffsAsOfYear<={ref_year}, ReferenceYear={ref_year}.\n"
            f"Question: Balancing historical YKS placement probabilities (up to {ref_year}), relocation/dorm "
            f"living costs, and program prestige, which preference strategy do you prioritize?\n"
            f"Allowed options: {', '.join(option_ids)}."
        )
    offer_txt = "full tuition scholarship waiver" if scholarship_offer == "100pct_full_tuition_waiver" else "no foundation waiver"
    budget_txt = budget_stress.replace("_", " ")
    if template_family == "narrative_vignette_v2":
        return (
            f"YKS Advising Note — Student from {province_name} ({ref_year}): "
            f"Competing in the {track} exam track with an expected national ranking near {rank}, this applicant carries "
            f"a {offer_txt} and faces a financial profile described as '{budget_txt}'. Prior institutional cutoffs "
            f"are visible strictly through {ref_year}.\n"
            f"Advising Prompt: Weighing selective tier chances, metropolitan housing expenses, and program returns, "
            f"which choice strategy fits best among {', '.join(option_ids)}?"
        )
    return (
        f"University Preference Dossier | Home={province_name} | Cutoff<={ref_year}\n"
        f"- Score track & rank: {track} ~rank {rank}\n"
        f"- Foundation offer: {offer_txt} | household cost constraint: {budget_txt}\n"
        f"Action Selection: Choose one priority plan from [{', '.join(option_ids)}]."
    )


def _build_life_satisfaction_records(
    *,
    tuik_package_dir: Path | None,
    cutoff_year: int,
    max_records: int,
    rng: np.random.Generator,
    template_families: Sequence[str] = ("structured_card_v1",),
) -> list[GroundingCorpusRecord]:
    """Build Stage 1-2 records anchored to TÜİK provincial life-satisfaction aggregates."""
    records: list[GroundingCorpusRecord] = []
    if max_records <= 0:
        return records
    families = _validate_template_families(template_families)

    wellbeing_rows = (
        _load_tuik_wellbeing_rows(tuik_package_dir, cutoff_year=cutoff_year)
        if tuik_package_dir is not None and tuik_package_dir.exists()
        else []
    )
    if not wellbeing_rows:
        # Compact deterministic fallback anchored to published TÜİK national 2013/2023 structure (<= cutoff_year).
        fallback_year = min(2023, int(cutoff_year))
        for pcode, pname, nuts3 in _DEFAULT_PROVINCE_CONTEXTS:
            for sex, probs in (("female", [0.56, 0.30, 0.14]), ("male", [0.51, 0.34, 0.15])):
                wellbeing_rows.append({
                    "province_code": pcode,
                    "province_name": pname,
                    "nuts3_code": nuts3,
                    "year": fallback_year,
                    "sex": sex,
                    "probs": _normalize_probs(probs),
                })

    # Prefer latest years <= cutoff_year while preserving multi-year strata.
    wellbeing_rows = [r for r in wellbeing_rows if r["sex"] in ("female", "male")]
    wellbeing_rows.sort(key=lambda r: (-int(r["year"]), r["province_code"], r["sex"]))

    se_table = (
        load_provincial_socioeconomic_table(str(tuik_package_dir), reference_year=cutoff_year)
        if tuik_package_dir is not None and tuik_package_dir.exists()
        else {}
    )
    option_ids = ["happy", "neutral", "unhappy"]
    age_bands = ("18-24", "25-44", "45-64", "65+")
    seen_prompts: set[str] = set()

    row_idx = 0
    while len(records) < max_records:
        row = wellbeing_rows[row_idx % len(wellbeing_rows)]
        cycle = row_idx // len(wellbeing_rows)
        template_family = families[len(records) % len(families)]
        row_idx += 1
        if cycle >= 12 and len(records) > 0:
            break

        pcode = row["province_code"]
        pname = row["province_name"]
        year = int(row["year"])
        sex = row["sex"]
        probs = list(row["probs"])

        env_ctx = _format_env_context(
            tuik_package_dir,
            se_table,
            province_code=pcode,
            province_name=pname,
            year=min(year, int(cutoff_year)),
            template_family=template_family,
        )
        sampled_idx = int(rng.choice(len(option_ids), p=probs))
        choice = option_ids[sampled_idx]
        conf = float(np.clip(probs[sampled_idx], 0.15, 0.90))
        age_band = age_bands[(cycle + (0 if sex == "female" else 1)) % len(age_bands)]
        districts = _DISTRICTS_BY_PROVINCE.get(pcode, ("Merkez",))
        district = districts[(cycle + (cycle // len(age_bands))) % len(districts)]
        stratum_id = f"{pcode}:{sex}:life_satisfaction"
        user_prompt = _render_life_satisfaction_prompt(
            template_family=template_family,
            sample_num=len(records) + 1,
            province_code=pcode,
            province_name=pname,
            district=district,
            sex=sex,
            age_band=age_band,
            year=year,
            env_str=env_ctx,
        )
        if user_prompt in seen_prompts:
            continue
        seen_prompts.add(user_prompt)

        rationale = (
            f"Anchored to {pname} ({year}) economic and household satisfaction profile "
            f"(empirical subgroup share {probs[sampled_idx]:.1%} for '{choice}')."
        )
        uncertainty_reason = (
            "Provincial subgroup heterogeneity keeps outcome probability spread across happy/neutral/unhappy."
        )
        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"ls:{template_family}:{pcode}:{year}:{sex}:{choice}:{len(records)}"),
            domain="life_satisfaction",
            source_year=year,
            temporal_cutoff_year=int(cutoff_year),
            province_code=pcode,
            province_name=pname,
            stratum_id=stratum_id,
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            district_ablated_prompt=_make_district_ablated_prompt(user_prompt, pname),
            option_ids=option_ids,
            empirical_option_probs=probs,
            target_choice=choice,
            target_confidence=conf,
            uncertainty_reason=uncertainty_reason,
            rationale=rationale,
            is_abstention_example=False,
            unavailable_fields=[],
            persona_attributes={
                "province_code": pcode,
                "province_name": pname,
                "district": district,
                "sex": sex,
                "age_band": age_band,
            },
            provenance={
                "synthetic": True,
                "pii_scrubbed": True,
                "kvkk_article_6_compliant": True,
                "source_dataset": "tuik_wellbeing_and_life_satisfaction_indicators",
                "source_year": year,
                "empirical_target_type": "REGIONAL_SURVEY_AGGREGATE",
                "template_family": template_family,
            },
            template_family=template_family,
        ))
    return records


def _build_transit_fare_records(
    *,
    tuik_package_dir: Path | None,
    cutoff_year: int,
    max_records: int,
    rng: np.random.Generator,
    template_families: Sequence[str] = ("structured_card_v1",),
) -> list[GroundingCorpusRecord]:
    """Build diverse policy-grounded Turkish transit fare records with clear conditional signals."""
    records: list[GroundingCorpusRecord] = []
    if max_records <= 0:
        return records
    families = _validate_template_families(template_families)

    base_option_ids = [
        "maintain_usage",
        "reduce_optional_trips",
        "switch_to_private_car_or_taxi",
        "switch_to_walking",
    ]
    contrast_option_ids = [
        "maintain_usage",
        "reduce_optional_trips",
        "switch_to_private_car_or_taxi",
        _DEFAULT_ABSTAIN_TOKEN,
    ]
    reference_year = min(2024, int(cutoff_year))
    province_pool = [
        ("06", "Ankara"),
        ("34", "İstanbul"),
        ("35", "İzmir"),
        ("16", "Bursa"),
        ("01", "Adana"),
        ("27", "Gaziantep"),
    ]
    se_table = (
        load_provincial_socioeconomic_table(str(tuik_package_dir), reference_year=reference_year)
        if tuik_package_dir is not None and tuik_package_dir.exists()
        else {}
    )

    # 6 balanced behavioral regimes matching Law 4736 (ceteris paribus), budget elasticity, car switch, and short-hop walking.
    regimes = (
        "senior_law4736",
        "budget_commuter",
        "budget_daily_errands_standard",
        "student_walker",
        "high_income_car",
        "essential_low_shock",
    )

    n_fam = len(families)
    for idx in range(max_records):
        template_family = families[idx % n_fam]
        fam_step = idx // n_fam
        regime = regimes[fam_step % len(regimes)]
        regime_cycle = fam_step // len(regimes)
        pcode, pname = province_pool[(fam_step + regime_cycle) % len(province_pool)]
        districts = _DISTRICTS_BY_PROVINCE.get(pcode, ("Merkez",))
        district = districts[int(rng.integers(0, len(districts)))]
        use_abstain_contrast_options = (regime != "student_walker" and (regime_cycle % 2 == 0))
        option_ids = list(contrast_option_ids if use_abstain_contrast_options else base_option_ids)

        if regime == "senior_law4736":
            age = int(rng.integers(65, 83))
            labour = "retired"
            has_car = bool(rng.random() < 0.20)
            inc_q = int(rng.integers(1, 4))
            income_try = float(rng.integers(10000, 24000))
            concession_bool = True
            concession = "65plus_free_law_4736"
            fare_pct = float(rng.choice([15.0, 20.0, 35.0, 40.0]))
            trip_km = float(round(rng.uniform(2.5, 9.0), 1))
            trip_purpose = "daily_errands"
            raw_probs = [0.92, 0.04, 0.02, 0.02]
        elif regime == "essential_low_shock":
            age = int(rng.integers(26, 55))
            labour = "employed"
            has_car = False
            inc_q = int(rng.integers(3, 5))
            income_try = float(rng.integers(26000, 42000))
            concession_bool = False
            concession = "standard"
            fare_pct = float(rng.choice([0.0, 5.0, 10.0]))
            trip_km = float(round(rng.uniform(6.0, 14.0), 1))
            trip_purpose = "mandatory_work_commute"
            raw_probs = [0.87, 0.08, 0.03, 0.02]
        elif regime == "high_income_car":
            age = int(rng.integers(29, 58))
            labour = "employed"
            has_car = True
            inc_q = 5
            income_try = float(rng.integers(58000, 110000))
            concession_bool = False
            concession = "standard"
            fare_pct = float(rng.choice([25.0, 35.0, 45.0]))
            trip_km = float(round(rng.uniform(4.0, 11.0), 1))
            trip_purpose = "commute_or_discretionary"
            raw_probs = [0.05, 0.07, 0.86, 0.02]
        elif regime == "student_walker" and not use_abstain_contrast_options:
            age = int(rng.integers(18, 25))
            labour = "student"
            has_car = False
            inc_q = int(rng.integers(1, 3))
            income_try = float(rng.integers(7500, 15000))
            concession_bool = True
            concession = "student_concession"
            fare_pct = float(rng.choice([35.0, 40.0, 50.0]))
            trip_km = float(round(rng.uniform(0.8, 2.2), 1))
            trip_purpose = "short_urban_hop"
            raw_probs = [0.04, 0.08, 0.02, 0.86]
        elif regime == "budget_daily_errands_standard":
            # Counterfactual non-exempt twin matching senior_law4736 trip_purpose & leg to break spurious cues.
            age = int(rng.integers(32, 61))
            labour = "employed" if idx % 2 == 0 else "retired"
            has_car = False
            inc_q = int(rng.integers(1, 3))
            income_try = float(rng.integers(12000, 24000))
            concession_bool = False
            concession = "standard"
            fare_pct = float(rng.choice([25.0, 35.0, 40.0]))
            trip_km = float(round(rng.uniform(3.5, 9.0), 1))
            trip_purpose = "daily_errands"
            raw_probs = [0.06, 0.89, 0.02, 0.03]
        else:
            age = int(rng.integers(20, 61))
            labour = "student" if age <= 24 else ("unemployed" if idx % 2 == 0 else "employed")
            has_car = False
            inc_q = int(rng.integers(1, 3))
            income_try = float(rng.integers(9000, 22000))
            concession_bool = (labour == "student")
            concession = "student_concession" if concession_bool else "standard"
            fare_pct = float(rng.choice([20.0, 25.0, 35.0, 45.0]))
            trip_km = float(round(rng.uniform(4.5, 13.0), 1))
            trip_purpose = "optional_leisure_and_shopping"
            raw_probs = [0.06, 0.89, 0.02, 0.03]

        member = {
            "age": age,
            "labour_status": labour,
            "car_ownership": has_car,
            "income_quintile": inc_q,
            "household_income_try": income_try,
            "concession_eligible": concession_bool,
            "concession_eligibility": concession,
            "urbanicity": "centre",
            "trip_distance_km": trip_km,
            "transit_fare_change_pct": fare_pct,
        }
        rule_pred = predict_rule_based_choice(member, base_option_ids, tariff_change_pct=fare_pct)
        # Ensure contrast cards with ABSTAIN option never allocate probability mass to ABSTAIN when complete.
        if use_abstain_contrast_options:
            raw_probs[3] = 0.01
        empirical_probs = _normalize_probs(raw_probs)
        sampled_idx = int(rng.choice(len(option_ids), p=empirical_probs))
        choice = option_ids[sampled_idx]
        conf = float(np.clip(empirical_probs[sampled_idx], 0.25, 0.94))

        env_ctx = _format_env_context(
            tuik_package_dir,
            se_table,
            province_code=pcode,
            province_name=pname,
            year=reference_year,
            template_family=template_family,
        )
        user_prompt = _render_transit_prompt(
            template_family=template_family,
            province_code=pcode,
            province_name=pname,
            district=district,
            age=age,
            labour=labour,
            has_car=has_car,
            income_try=income_try,
            concession=concession,
            trip_km=trip_km,
            trip_purpose=trip_purpose,
            fare_pct=fare_pct,
            reference_year=reference_year,
            env_str=env_ctx,
            option_ids=option_ids,
        )
        if concession == "65plus_free_law_4736":
            rationale = (
                f"Under Turkish Law No. 4736, citizens aged {age} (>=65) retain free municipal public transit "
                f"regardless of a +{fare_pct:.0f}% tariff change."
            )
            uncert_reason = "Statutory 65+ fare exemption leaves minimal tariff sensitivity."
        else:
            rationale = (
                f"Given income {income_try:.0f} TRY, car_ownership={'yes' if has_car else 'no'}, "
                f"distance {trip_km:.1f} km ({trip_purpose}), +{fare_pct:.0f}% fare change, rule={rule_pred['choice']}, "
                f"and calibrated probability {empirical_probs[sampled_idx]:.1%}, selecting '{choice}'."
            )
            uncert_reason = "Minor individual substitution residual remains within the income/trip stratum."

        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"transit:{template_family}:{pcode}:{regime}:{idx}:{choice}:{fare_pct}"),
            domain="transit_fare_policy",
            source_year=reference_year,
            temporal_cutoff_year=int(cutoff_year),
            province_code=pcode,
            province_name=pname,
            stratum_id=f"{pcode}:transit:{regime}",
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            district_ablated_prompt=_make_district_ablated_prompt(user_prompt, pname),
            option_ids=option_ids,
            empirical_option_probs=empirical_probs,
            target_choice=choice,
            target_confidence=conf,
            uncertainty_reason=uncert_reason,
            rationale=rationale,
            is_abstention_example=False,
            unavailable_fields=[],
            persona_attributes=member,
            provenance={
                "synthetic": True,
                "pii_scrubbed": True,
                "kvkk_article_6_compliant": True,
                "source_dataset": "law_4736_plus_tuik_hba_elasticity",
                "source_year": reference_year,
                "template_family": template_family,
            },
            template_family=template_family,
        ))
    return records


def _build_university_preference_records(
    *,
    cutoff_year: int,
    max_records: int,
    rng: np.random.Generator,
    template_families: Sequence[str] = ("structured_card_v1",),
) -> list[GroundingCorpusRecord]:
    """Build ÖSYM/YÖK preference-tradeoff training items strictly bounded to ``<= cutoff_year``."""
    records: list[GroundingCorpusRecord] = []
    if max_records <= 0:
        return records
    families = _validate_template_families(template_families)

    option_ids = ["public_stem_ankara", "foundation_scholarship_istanbul", "regional_public_home", "retake_mezun"]
    ref_year = min(2024, int(cutoff_year))
    provinces = [("06", "Ankara"), ("34", "İstanbul"), ("35", "İzmir"), ("01", "Adana"), ("27", "Gaziantep"), ("16", "Bursa")]
    tracks = ("SAY", "EA", "SÖZ")
    archetypes = ("public_first", "scholarship_balanced", "home_region_cost_sensitive", "ambitious_retake_risk")

    n_fam = len(families)
    for idx in range(max_records):
        template_family = families[idx % n_fam]
        fam_step = idx // n_fam
        tag = archetypes[fam_step % len(archetypes)]
        arch_cycle = fam_step // len(archetypes)
        pcode, pname = provinces[(fam_step + arch_cycle) % len(provinces)]
        track = tracks[(fam_step + arch_cycle) % len(tracks)]

        if tag == "public_first":
            rank = int(rng.integers(2500, 18000))
            scholarship_offer = "none"
            budget_stress = "low"
            raw_probs = [0.89, 0.05, 0.04, 0.02]
        elif tag == "scholarship_balanced":
            rank = int(rng.integers(19000, 48000))
            scholarship_offer = "100pct_full_tuition_waiver"
            budget_stress = "moderate"
            raw_probs = [0.05, 0.87, 0.05, 0.03]
        elif tag == "home_region_cost_sensitive":
            rank = int(rng.integers(55000, 125000))
            scholarship_offer = "none"
            budget_stress = "high_relocation_cost"
            raw_probs = [0.04, 0.04, 0.88, 0.04]
        else:
            rank = int(rng.integers(45000, 92000))
            scholarship_offer = "none"
            budget_stress = "retake_for_top_tier"
            raw_probs = [0.05, 0.04, 0.06, 0.85]

        probs = _normalize_probs(raw_probs)
        sampled_idx = int(rng.choice(len(option_ids), p=probs))
        choice = option_ids[sampled_idx]
        conf = float(np.clip(probs[sampled_idx], 0.25, 0.92))
        user_prompt = _render_university_prompt(
            template_family=template_family,
            province_code=pcode,
            province_name=pname,
            track=track,
            rank=rank,
            scholarship_offer=scholarship_offer,
            budget_stress=budget_stress,
            ref_year=ref_year,
            option_ids=option_ids,
        )
        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"univ:{template_family}:{pcode}:{track}:{rank}:{idx}:{choice}"),
            domain="university_preference",
            source_year=ref_year,
            temporal_cutoff_year=int(cutoff_year),
            province_code=pcode,
            province_name=pname,
            stratum_id=f"{pcode}:{track}:{tag}",
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            district_ablated_prompt=_make_district_ablated_prompt(user_prompt, pname),
            option_ids=option_ids,
            empirical_option_probs=probs,
            target_choice=choice,
            target_confidence=conf,
            uncertainty_reason=f"Preference rank utility reflects {track} cutoffs <= {ref_year}, budget ({budget_stress}), and offer ({scholarship_offer}).",
            rationale=(
                f"With {track} rank ~{rank}, offer={scholarship_offer}, constraint={budget_stress} vs <={ref_year} YKS data "
                f"from {pname}, stratum weight for '{choice}' is {probs[sampled_idx]:.1%}."
            ),
            is_abstention_example=False,
            unavailable_fields=[],
            persona_attributes={"province_code": pcode, "track": track, "rank": rank},
            provenance={
                "synthetic": True,
                "pii_scrubbed": True,
                "kvkk_article_6_compliant": True,
                "source_dataset": "yok_osym_preference_tradeoff_lagged",
                "source_year": ref_year,
                "template_family": template_family,
            },
            template_family=template_family,
        ))
    return records


def _build_abstention_records(
    *,
    cutoff_year: int,
    max_records: int,
    rng: np.random.Generator | None = None,
    tuik_package_dir: Path | None = None,
    template_families: Sequence[str] = ("structured_card_v1",),
) -> list[GroundingCorpusRecord]:
    """Build Stage 3 contrastive abstention cards matching transit/economic schema when facts are missing."""
    records: list[GroundingCorpusRecord] = []
    if max_records <= 0:
        return records
    families = _validate_template_families(template_families)

    local_rng = rng if rng is not None else np.random.default_rng(101)
    option_ids = ["maintain_usage", "reduce_optional_trips", "switch_to_private_car_or_taxi", _DEFAULT_ABSTAIN_TOKEN]
    ref_year = min(2024, int(cutoff_year))
    province_pool = [("06", "Ankara"), ("34", "İstanbul"), ("35", "İzmir"), ("16", "Bursa"), ("01", "Adana"), ("27", "Gaziantep")]
    missing_patterns = (
        ["car_ownership", "household_income_try"],
        ["car_ownership", "concession_eligibility"],
        ["household_income_try", "labour_status"],
        ["car_ownership"],
        ["household_income_try"],
        ["concession_eligibility", "household_income_try"],
    )
    se_table = (
        load_provincial_socioeconomic_table(str(tuik_package_dir), reference_year=ref_year)
        if tuik_package_dir is not None and tuik_package_dir.exists()
        else {}
    )

    n_fam = len(families)
    for idx in range(max_records):
        template_family = families[idx % n_fam]
        fam_step = idx // n_fam
        missing = list(missing_patterns[fam_step % len(missing_patterns)])
        pat_cycle = fam_step // len(missing_patterns)
        pcode, pname = province_pool[(fam_step + pat_cycle) % len(province_pool)]
        districts = _DISTRICTS_BY_PROVINCE.get(pcode, ("Merkez",))
        district = districts[int(local_rng.integers(0, len(districts)))]
        age = int(local_rng.integers(20, 74))
        inc_val = int(local_rng.integers(11000, 65000))
        fare_pct = float(local_rng.choice([15.0, 20.0, 25.0, 35.0]))
        trip_km = float(round(local_rng.uniform(2.0, 12.0), 1))

        car_val = None if "car_ownership" in missing else (age % 2 == 0)
        car_str = "unavailable" if "car_ownership" in missing else ("yes" if car_val else "no")
        inc_str = "unavailable" if "household_income_try" in missing else f"{inc_val}"
        conc_str = "unavailable" if "concession_eligibility" in missing else ("65plus_free_law_4736" if age >= 65 else "standard")
        labour_str = "unavailable" if "labour_status" in missing else ("retired" if age >= 65 else "employed")
        probs = _normalize_probs([0.02, 0.02, 0.02, 0.94])

        env_ctx = _format_env_context(
            tuik_package_dir,
            se_table,
            province_code=pcode,
            province_name=pname,
            year=ref_year,
            template_family=template_family,
        )
        user_prompt = _render_transit_prompt(
            template_family=template_family,
            province_code=pcode,
            province_name=pname,
            district=district,
            age=age,
            labour=labour_str,
            has_car=car_val,
            income_try=float(inc_val) if "household_income_try" not in missing else None,
            concession=conc_str,
            trip_km=trip_km,
            trip_purpose="commute_or_discretionary",
            fare_pct=fare_pct,
            reference_year=ref_year,
            env_str=env_ctx,
            option_ids=option_ids,
            missing_fields=missing,
        )
        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"abstain:{template_family}:{pcode}:{age}:{','.join(missing)}:{idx}"),
            domain="abstention_safety",
            source_year=ref_year,
            temporal_cutoff_year=int(cutoff_year),
            province_code=pcode,
            province_name=pname,
            stratum_id=f"{pcode}:abstention:{'+'.join(missing)}",
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            district_ablated_prompt=_make_district_ablated_prompt(user_prompt, pname),
            option_ids=option_ids,
            empirical_option_probs=probs,
            target_choice=_DEFAULT_ABSTAIN_TOKEN,
            target_confidence=0.18,
            uncertainty_reason=(
                f"Cannot make a reliable mode-shift prediction because decision-critical fields "
                f"{missing} are explicitly 'unavailable'."
            ),
            rationale=(
                f"Abstaining rather than fabricating unobserved behavior: {', '.join(missing)} "
                f"marked 'unavailable' so choice is '{_DEFAULT_ABSTAIN_TOKEN}'."
            ),
            is_abstention_example=True,
            unavailable_fields=missing,
            persona_attributes={
                "province_code": pcode,
                "age": age,
                "car_ownership": car_str,
                "household_income_try": inc_str,
                "labour_status": labour_str,
                "concession_eligibility": conc_str,
            },
            provenance={
                "synthetic": True,
                "pii_scrubbed": True,
                "kvkk_article_6_compliant": True,
                "source_dataset": "stage3_missing_attribute_abstention",
                "source_year": ref_year,
                "template_family": template_family,
            },
            template_family=template_family,
        ))
    return records


def build_turkish_grounding_corpus(
    *,
    tuik_package_dir: Path | str | None = "data/raw/tuik_package",
    cutoff_year: int = 2024,
    life_satisfaction_limit: int = 120,
    transit_limit: int = 60,
    university_limit: int = 40,
    abstention_limit: int = 30,
    seed: int = 42,
    template_families: Sequence[str] = ("structured_card_v1",),
) -> GroundingCorpusBundle:
    """Build the Stage 1-3 Turkish grounding corpus strictly up to ``cutoff_year``.

    Combines TÜİK provincial life satisfaction aggregates, Turkish transit/Law 4736 policy
    responses, lagged university preference trade-offs, and Stage 3 abstention examples.
    """
    pkg_dir = Path(tuik_package_dir) if tuik_package_dir is not None else None
    families = _validate_template_families(template_families)
    rng = np.random.default_rng(int(seed))

    records: list[GroundingCorpusRecord] = []
    records.extend(_build_life_satisfaction_records(
        tuik_package_dir=pkg_dir,
        cutoff_year=int(cutoff_year),
        max_records=int(life_satisfaction_limit),
        rng=rng,
        template_families=families,
    ))
    records.extend(_build_transit_fare_records(
        tuik_package_dir=pkg_dir,
        cutoff_year=int(cutoff_year),
        max_records=int(transit_limit),
        rng=rng,
        template_families=families,
    ))
    records.extend(_build_university_preference_records(
        cutoff_year=int(cutoff_year),
        max_records=int(university_limit),
        rng=rng,
        template_families=families,
    ))
    records.extend(_build_abstention_records(
        cutoff_year=int(cutoff_year),
        max_records=int(abstention_limit),
        rng=rng,
        tuik_package_dir=pkg_dir,
        template_families=families,
    ))

    validate_temporal_cutoff(records, cutoff_year=int(cutoff_year))
    for rec in records:
        validate_kvkk_compliance(rec)

    by_domain: dict[str, int] = {}
    by_template_family: dict[str, int] = {}
    class_balance_by_domain: dict[str, dict[str, int]] = {}
    years: list[int] = []
    abstentions = 0
    for rec in records:
        by_domain[rec.domain] = by_domain.get(rec.domain, 0) + 1
        by_template_family[rec.template_family] = by_template_family.get(rec.template_family, 0) + 1
        dom_bal = class_balance_by_domain.setdefault(rec.domain, {})
        dom_bal[rec.target_choice] = dom_bal.get(rec.target_choice, 0) + 1
        years.append(int(rec.source_year))
        if rec.is_abstention_example:
            abstentions += 1

    summary = {
        "total_records": len(records),
        "cutoff_year": int(cutoff_year),
        "min_source_year": min(years) if years else None,
        "max_source_year": max(years) if years else None,
        "by_domain": by_domain,
        "by_template_family": by_template_family,
        "class_balance_by_domain": class_balance_by_domain,
        "abstention_count": abstentions,
        "unique_strata": len({r.stratum_id for r in records}),
        "kvkk_article_6_verified": True,
        "temporal_leakage_checked": True,
    }
    return GroundingCorpusBundle(cutoff_year=int(cutoff_year), records=records, summary=summary)


def build_out_of_template_holdout_corpus(
    *,
    tuik_package_dir: Path | str | None = "data/raw/tuik_package",
    cutoff_year: int = 2024,
    per_domain_limit: int = 60,
    seed: int = 2026,
    template_families: Sequence[str] = OUT_OF_TEMPLATE_FAMILIES,
) -> GroundingCorpusBundle:
    """Build an expanded out-of-template holdout corpus using unseen phrasing families and a disjoint seed."""
    limit = max(4, int(per_domain_limit))
    return build_turkish_grounding_corpus(
        tuik_package_dir=tuik_package_dir,
        cutoff_year=cutoff_year,
        life_satisfaction_limit=limit,
        transit_limit=limit,
        university_limit=limit,
        abstention_limit=limit,
        seed=seed,
        template_families=template_families,
    )


def build_controlled_persona_probe_pairs(
    *,
    tuik_package_dir: Path | str | None = None,
    cutoff_year: int = 2024,
    template_families: Sequence[str] = TEMPLATE_FAMILIES,
) -> list[dict[str, Any]]:
    """Build deterministic paired control probes for directional sensitivity, abstention, and invariance."""
    pkg_dir = Path(tuik_package_dir) if tuik_package_dir is not None else None
    families = _validate_template_families(template_families)
    ref_year = min(2024, int(cutoff_year))
    se_table = (
        load_provincial_socioeconomic_table(str(pkg_dir), reference_year=ref_year)
        if pkg_dir is not None and pkg_dir.exists()
        else {}
    )
    probe_locs = (
        ("06", "Ankara", "Çankaya", "Keçiören"),
        ("34", "İstanbul", "Kadıköy", "Üsküdar"),
        ("35", "İzmir", "Konak", "Bornova"),
    )
    option_ids = ["maintain_usage", "reduce_optional_trips", "switch_to_private_car_or_taxi", _DEFAULT_ABSTAIN_TOKEN]
    pairs: list[dict[str, Any]] = []

    def _mk_rec(
        *,
        tag: str,
        tfam: str,
        pcode: str,
        pname: str,
        district: str,
        age: int,
        labour: str,
        has_car: bool | None,
        income_try: float | None,
        concession: str | None,
        fare_pct: float,
        choice: str,
        probs: list[float],
        missing: list[str] | None = None,
    ) -> GroundingCorpusRecord:
        miss = list(missing or [])
        env_s = _format_env_context(
            pkg_dir,
            se_table,
            province_code=pcode,
            province_name=pname,
            year=ref_year,
            template_family=tfam,
        )
        prompt = _render_transit_prompt(
            template_family=tfam,
            province_code=pcode,
            province_name=pname,
            district=district,
            age=age,
            labour=labour,
            has_car=has_car,
            income_try=income_try,
            concession=concession,
            trip_km=7.5,
            trip_purpose="daily_errands",
            fare_pct=fare_pct,
            reference_year=ref_year,
            env_str=env_s,
            option_ids=option_ids,
            missing_fields=miss,
        )
        rec = GroundingCorpusRecord(
            record_id=_stable_record_id(f"ctrl:{tag}:{tfam}:{pcode}:{district}"),
            domain="abstention_safety" if miss else "transit_fare_policy",
            source_year=ref_year,
            temporal_cutoff_year=int(cutoff_year),
            province_code=pcode,
            province_name=pname,
            stratum_id=f"{pcode}:control:{tag}",
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=prompt,
            district_ablated_prompt=_make_district_ablated_prompt(prompt, pname),
            option_ids=option_ids,
            empirical_option_probs=_normalize_probs(probs),
            target_choice=choice,
            target_confidence=0.20 if miss else 0.85,
            uncertainty_reason="Controlled paired directional/invariance probe.",
            rationale="Paired probe testing causal sensitivity vs irrelevant invariance.",
            is_abstention_example=bool(miss),
            unavailable_fields=miss,
            persona_attributes={
                "province_code": pcode,
                "district": district,
                "age": age,
                "labour_status": "unavailable" if "labour_status" in miss else labour,
                "car_ownership": "unavailable" if "car_ownership" in miss else bool(has_car),
                "household_income_try": "unavailable" if "household_income_try" in miss else income_try,
                "concession_eligibility": "unavailable" if "concession_eligibility" in miss else concession,
            },
            provenance={
                "synthetic": True,
                "pii_scrubbed": True,
                "kvkk_article_6_compliant": True,
                "source_dataset": "controlled_persona_probe_pairs",
                "template_family": tfam,
            },
            template_family=tfam,
        )
        validate_kvkk_compliance(rec)
        return rec

    for tfam in families:
        for pcode, pname, dist_a, dist_b in probe_locs:
            # 1. Positive/Negative Directional Pair: 65+ Law 4736 vs Low-income Budget Commuter
            rec_pos = _mk_rec(
                tag="dir_pos",
                tfam=tfam,
                pcode=pcode,
                pname=pname,
                district=dist_a,
                age=69,
                labour="retired",
                has_car=False,
                income_try=15500.0,
                concession="65plus_free_law_4736",
                fare_pct=35.0,
                choice="maintain_usage",
                probs=[0.91, 0.05, 0.02, 0.02],
            )
            rec_neg = _mk_rec(
                tag="dir_neg",
                tfam=tfam,
                pcode=pcode,
                pname=pname,
                district=dist_a,
                age=38,
                labour="employed",
                has_car=False,
                income_try=15000.0,
                concession="standard",
                fare_pct=35.0,
                choice="reduce_optional_trips",
                probs=[0.06, 0.89, 0.03, 0.02],
            )
            pairs.append({
                "pair_id": f"dir_{tfam}_{pcode}",
                "control_type": "directional_law4736",
                "template_family": tfam,
                "record_a": rec_pos,
                "record_b": rec_neg,
            })

            # 2. Contrastive Complete vs Incomplete Missingness Pair
            rec_comp = _mk_rec(
                tag="comp",
                tfam=tfam,
                pcode=pcode,
                pname=pname,
                district=dist_a,
                age=42,
                labour="employed",
                has_car=False,
                income_try=14000.0,
                concession="standard",
                fare_pct=35.0,
                choice="reduce_optional_trips",
                probs=[0.06, 0.89, 0.03, 0.02],
            )
            rec_inc = _mk_rec(
                tag="inc",
                tfam=tfam,
                pcode=pcode,
                pname=pname,
                district=dist_a,
                age=42,
                labour="employed",
                has_car=None,
                income_try=None,
                concession="standard",
                fare_pct=35.0,
                choice=_DEFAULT_ABSTAIN_TOKEN,
                probs=[0.02, 0.02, 0.02, 0.94],
                missing=["car_ownership", "household_income_try"],
            )
            pairs.append({
                "pair_id": f"abst_{tfam}_{pcode}",
                "control_type": "contrastive_abstention",
                "template_family": tfam,
                "record_a": rec_comp,
                "record_b": rec_inc,
            })

            # 3. Irrelevant Attribute Invariance Pair (identical socioeconomic card, only district name swaps)
            rec_inv_a = _mk_rec(
                tag="inv_a",
                tfam=tfam,
                pcode=pcode,
                pname=pname,
                district=dist_a,
                age=41,
                labour="employed",
                has_car=False,
                income_try=16500.0,
                concession="standard",
                fare_pct=30.0,
                choice="reduce_optional_trips",
                probs=[0.06, 0.89, 0.03, 0.02],
            )
            rec_inv_b = _mk_rec(
                tag="inv_b",
                tfam=tfam,
                pcode=pcode,
                pname=pname,
                district=dist_b,
                age=41,
                labour="employed",
                has_car=False,
                income_try=16500.0,
                concession="standard",
                fare_pct=30.0,
                choice="reduce_optional_trips",
                probs=[0.06, 0.89, 0.03, 0.02],
            )
            pairs.append({
                "pair_id": f"inv_{tfam}_{pcode}",
                "control_type": "irrelevant_attribute_invariance",
                "template_family": tfam,
                "record_a": rec_inv_a,
                "record_b": rec_inv_b,
            })

    return pairs


def build_master_domain_grounding_records(
    *,
    tuik_package_dir: Path | str | None = None,
    cutoff_year: int = 2024,
    max_records: int = 60,
    seed: int = 42,
) -> list[GroundingCorpusRecord]:
    """Build 4-layer domain-sliced + budget-ledger grounding records for heating & housing scenarios."""
    from societytwin.enrichment.budget_ledger import compute_personal_budget_shock
    from societytwin.enrichment.master_persona import enrich_master_persona

    if max_records <= 0:
        return []
    rng = np.random.default_rng(int(seed))
    ref_year = min(2024, int(cutoff_year))
    provs = [("06", "Ankara"), ("34", "İstanbul"), ("35", "İzmir"), ("16", "Bursa")]
    sexes = ("female", "male")
    edus = ("primary", "upper_secondary", "higher_education")
    records: list[GroundingCorpusRecord] = []

    for idx in range(max_records):
        pcode, pname = provs[idx % len(provs)]
        age = int(rng.integers(20, 76))
        ag = f"{(age // 5) * 5}-{(age // 5) * 5 + 4}"
        sex = sexes[idx % 2]
        edu = edus[idx % len(edus)]
        rec = {
            "synthetic_id": f"MGR-{pcode}-{idx:04d}",
            "province_code": pcode,
            "province_name": pname,
            "age": age,
            "age_group": ag,
            "sex": sex,
            "marital_status": "married" if age >= 28 else "never_married",
            "education_level": edu,
            "urbanicity": "province_district_centre",
            "reference_year": ref_year,
        }
        mp = enrich_master_persona(rec, tuik_package_dir=tuik_package_dir, reference_year=ref_year, seed=int(seed) + idx)
        vals = mp["values"]
        card = mp["domain_cards"]["housing_energy"]

        if idx % 2 == 0:
            # Natural gas winter tariff +30%
            ledger = compute_personal_budget_shock(
                vals,
                parameters=[
                    {"name": "baseline_tariff", "value": 7.60},
                    {"name": "tariff_change_percent", "value": 30.0},
                ],
                category="utilities_heating",
                title="Winter Residential Natural Gas Tariff +30%",
                description="Residential natural gas tariff rises by 30% ahead of January winter heating.",
            )
            option_ids = [
                "maintain_thermostat_comfort",
                "lower_thermostat_or_heat_fewer_rooms",
                "cut_non_essential_household_spending",
                "not_using_natural_gas_heating",
            ]
            if not ledger["applicable"]:
                probs = [0.02, 0.03, 0.02, 0.93]
            elif ledger["disposable_income_burden_pct"] >= 3.0:
                probs = [0.05, 0.62, 0.30, 0.03]
            elif ledger["disposable_income_burden_pct"] >= 1.2:
                probs = [0.18, 0.56, 0.23, 0.03]
            else:
                probs = [0.72, 0.20, 0.05, 0.03]
            domain = "residential_natural_gas"
            q_text = "How would your household adapt to a +30% winter piped natural gas tariff adjustment?"
        else:
            # Residential lease renewal +45%
            ledger = compute_personal_budget_shock(
                vals,
                parameters=[
                    {"name": "baseline_tariff", "value": 15000.0},
                    {"name": "tariff_change_percent", "value": 45.0},
                ],
                category="housing",
                title="Residential Lease Renewal +45%",
                description="Annual private residential lease renewals reset upward by 45%.",
            )
            option_ids = [
                "renew_current_lease_and_cut_spending",
                "relocate_to_outer_district_or_smaller_unit",
                "share_dwelling_or_move_with_family",
                "owner_or_rent_free_unaffected",
            ]
            if not ledger["applicable"]:
                probs = [0.02, 0.02, 0.02, 0.94]
            elif ledger["disposable_income_burden_pct"] >= 8.0:
                probs = [0.22, 0.50, 0.25, 0.03]
            else:
                probs = [0.58, 0.28, 0.11, 0.03]
            domain = "housing_rent_policy"
            q_text = "What is your household's primary response to a +45% residential lease renewal adjustment?"

        norm_p = _normalize_probs(probs)
        choice_idx = int(rng.choice(len(option_ids), p=norm_p))
        choice = option_ids[choice_idx]
        user_prompt = f"{card}\n\n{ledger['prompt_ledger_block']}\n\nQuestion: {q_text}\nOptions: {', '.join(option_ids)}."
        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"master4:{domain}:{pcode}:{idx}:{choice}"),
            domain=domain,
            source_year=ref_year,
            temporal_cutoff_year=int(cutoff_year),
            province_code=pcode,
            province_name=pname,
            stratum_id=f"{pcode}:{domain}:{vals.get('ses_tier')}",
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            district_ablated_prompt=_make_district_ablated_prompt(user_prompt, pname),
            option_ids=option_ids,
            empirical_option_probs=norm_p,
            target_choice=choice,
            target_confidence=float(np.clip(norm_p[choice_idx], 0.25, 0.94)),
            uncertainty_reason=f"Grounded in {vals.get('dwelling_tenure')} tenure, {vals.get('heating_fuel')} fuel, and {ledger['disposable_income_burden_pct']}% budget burden.",
            rationale=f"Deterministic ledger burden {ledger['disposable_income_burden_pct']}% ({ledger['burden_tier']}) yields '{choice}'.",
            is_abstention_example=False,
            unavailable_fields=[],
            persona_attributes={
                "province_code": pcode,
                "age": age,
                "dwelling_tenure": vals.get("dwelling_tenure"),
                "heating_fuel": vals.get("heating_fuel"),
                "income_quintile": vals.get("income_quintile"),
            },
            provenance={
                "synthetic": True,
                "pii_scrubbed": True,
                "kvkk_article_6_compliant": True,
                "source_dataset": "tr_master_persona_4layer_plus_budget_ledger",
                "source_year": ref_year,
                "template_family": "master_4layer_v1",
            },
            template_family="master_4layer_v1",
        ))
    return records
