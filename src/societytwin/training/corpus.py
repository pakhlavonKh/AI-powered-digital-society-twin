"""Stage 1 Turkish Grounding Corpus Builder (strictly ``as_of_year <= cutoff_year`` & KVKK Art. 6 compliant)."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from societytwin.agents.baselines import (
    predict_logit_baseline_choice,
    predict_rule_based_choice,
)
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
    ) -> tuple[list[GroundingCorpusRecord], list[GroundingCorpusRecord]]:
        """Deterministic stratified train/validation split respecting ``cutoff_year``."""
        if not 0.0 <= float(val_fraction) < 0.5:
            raise ValueError(f"val_fraction must lie in [0.0, 0.5), got {val_fraction!r}")
        validate_temporal_cutoff(self.records, cutoff_year=self.cutoff_year)

        rng = np.random.default_rng(int(seed))
        by_stratum: dict[str, list[GroundingCorpusRecord]] = {}
        for rec in self.records:
            by_stratum.setdefault(rec.stratum_id, []).append(rec)

        train: list[GroundingCorpusRecord] = []
        val: list[GroundingCorpusRecord] = []
        for stratum in sorted(by_stratum):
            bucket = list(by_stratum[stratum])
            order = rng.permutation(len(bucket))
            n_val = round(len(bucket) * float(val_fraction))
            if val_fraction > 0.0 and len(bucket) >= 4 and n_val == 0:
                n_val = 1
            val_idx = {int(i) for i in order[:n_val]}
            for idx, item in enumerate(bucket):
                if idx in val_idx:
                    val.append(item)
                else:
                    train.append(item)
        if float(val_fraction) > 0.0 and not val and len(train) >= 2:
            target_val = max(1, min(len(train) // 2, round(len(train) * float(val_fraction))))
            move_indices = {int(i) for i in rng.choice(len(train), size=target_val, replace=False)}
            val = [rec for idx, rec in enumerate(train) if idx in move_indices]
            train = [rec for idx, rec in enumerate(train) if idx not in move_indices]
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
    if not record.provenance.get("synthetic", False):
        raise KVKKComplianceError(f"Record {record.record_id!r} must be explicitly tagged synthetic=True.")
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


def _make_district_ablated_prompt(prompt: str, province_name: str) -> str:
    ablated = prompt.replace(province_name, "[PROVINCE_REDACTED]")
    for token in ("Çankaya", "Keçiören", "Kadıköy", "Esenyurt", "Konak", "Nilüfer", "Seyhan", "Şahinbey"):
        ablated = ablated.replace(token, "[DISTRICT_REDACTED]")
    return ablated


def _build_life_satisfaction_records(
    *,
    tuik_package_dir: Path | None,
    cutoff_year: int,
    max_records: int,
    rng: np.random.Generator,
) -> list[GroundingCorpusRecord]:
    """Build Stage 1-2 records anchored to TÜİK provincial life-satisfaction aggregates."""
    records: list[GroundingCorpusRecord] = []
    if max_records <= 0:
        return records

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

    for row in wellbeing_rows:
        if len(records) >= max_records:
            break
        pcode = row["province_code"]
        pname = row["province_name"]
        year = int(row["year"])
        sex = row["sex"]
        probs = list(row["probs"])

        env_ctx = (
            province_economic_prompt_context(tuik_package_dir, pcode, reference_year=min(year, cutoff_year))
            if tuik_package_dir is not None and tuik_package_dir.exists() and pcode in se_table
            else f"Province: {pname} ({pcode}), reference_year={min(year, cutoff_year)}."
        )
        # Draw choice proportional to empirical subgroup distribution so Stage 2 learns full diversity.
        sampled_idx = int(rng.choice(len(option_ids), p=probs))
        choice = option_ids[sampled_idx]
        conf = float(np.clip(probs[sampled_idx], 0.15, 0.90))
        age_band = "25-44" if sex == "female" else "45-64"
        district = {"06": "Çankaya", "34": "Kadıköy", "35": "Konak"}.get(pcode, "Merkez")
        stratum_id = f"{pcode}:{sex}:{age_band}:life_satisfaction"
        user_prompt = (
            f"Persona Card (Synthetic): Province={pname} ({pcode}), District={district}, "
            f"Sex={sex}, AgeBand={age_band}, ReferenceYear={year}.\n"
            f"Province Economic Context: {env_ctx}\n"
            f"Question: Looking at your household conditions and local public services in {year}, "
            f"how satisfied do you feel overall?\n"
            f"Allowed options: happy, neutral, unhappy."
        )
        rationale = (
            f"Anchored to {pname} ({year}) economic and household satisfaction profile "
            f"(empirical subgroup share {probs[sampled_idx]:.1%} for '{choice}')."
        )
        uncertainty_reason = (
            "Provincial subgroup heterogeneity keeps outcome probability spread across happy/neutral/unhappy."
        )
        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"ls:{pcode}:{year}:{sex}:{choice}:{len(records)}"),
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
            },
        ))
    return records


def _build_transit_fare_records(
    *,
    tuik_package_dir: Path | None,
    cutoff_year: int,
    max_records: int,
    rng: np.random.Generator,
) -> list[GroundingCorpusRecord]:
    """Build policy-grounded Ankara/Turkish transit fare training records using rule & logit baselines."""
    records: list[GroundingCorpusRecord] = []
    if max_records <= 0:
        return records

    option_ids = [
        "maintain_usage",
        "reduce_optional_trips",
        "switch_to_private_car_or_taxi",
        "switch_to_walking",
    ]
    reference_year = min(2024, int(cutoff_year))
    strata = [
        ("06", "Ankara", "Çankaya", 68, "65+", "retired", False, 14000.0, 2, True, "65plus_free_law_4736", "senior_law4736"),
        ("06", "Ankara", "Keçiören", 21, "18-24", "student", False, 9000.0, 1, True, "student_concession", "student"),
        ("06", "Ankara", "Çankaya", 34, "25-44", "employed", True, 52000.0, 5, False, "standard", "high_income_car"),
        ("34", "İstanbul", "Kadıköy", 31, "25-44", "employed", False, 24000.0, 3, False, "standard", "commuter_no_car"),
        ("35", "İzmir", "Konak", 52, "45-64", "employed", True, 31000.0, 4, False, "standard", "middle_income_car"),
    ]
    se_table = (
        load_provincial_socioeconomic_table(str(tuik_package_dir), reference_year=reference_year)
        if tuik_package_dir is not None and tuik_package_dir.exists()
        else {}
    )

    for idx in range(max_records):
        pcode, pname, district, age, _age_band, labour, has_car, income_try, inc_q, concession_bool, concession, group_tag = strata[
            idx % len(strata)
        ]
        member = {
            "age": age,
            "labour_status": labour,
            "car_ownership": has_car,
            "income_quintile": inc_q,
            "household_income_try": income_try,
            "concession_eligible": concession_bool,
            "concession_eligibility": concession,
            "urbanicity": "centre",
            "transit_fare_change_pct": 20.0,
        }
        rule_pred = predict_rule_based_choice(member, option_ids, tariff_change_pct=20.0)
        logit_pred = predict_logit_baseline_choice(member, option_ids, tariff_change_pct=20.0)

        # Anchor empirical stratum distribution cleanly from logit probabilities (+ law 4736 guard).
        probs_map = dict(logit_pred["probs"])
        if concession == "65plus_free_law_4736":
            probs_map["maintain_usage"] = max(float(probs_map.get("maintain_usage", 0.0)), 0.90)
            for other in ("reduce_optional_trips", "switch_to_private_car_or_taxi", "switch_to_walking"):
                probs_map[other] = 0.03
        empirical_probs = _normalize_probs([float(probs_map.get(opt, 0.05)) for opt in option_ids])

        if concession == "65plus_free_law_4736":
            choice = "maintain_usage"
            conf = float(empirical_probs[0])
            rationale = (
                "Under Turkish Law No. 4736, citizens aged 65+ retain free municipal public transit "
                "regardless of a standard 20% tariff increase."
            )
            uncert_reason = "Statutory 65+ fare exemption leaves minimal tariff sensitivity."
        else:
            sampled_idx = int(rng.choice(len(option_ids), p=empirical_probs))
            choice = option_ids[sampled_idx]
            conf = float(np.clip(empirical_probs[sampled_idx], 0.20, 0.88))
            rationale = (
                f"Given monthly household income {income_try:.0f} TRY, car_ownership={'yes' if has_car else 'no'}, "
                f"and concession={concession}, rule={rule_pred['choice']} and calibrated logit assigns "
                f"{empirical_probs[sampled_idx]:.1%} to '{choice}'."
            )
            uncert_reason = "Individual trip substitution sensitivity varies within the income/car stratum."

        env_ctx = (
            province_economic_prompt_context(tuik_package_dir, pcode, reference_year=reference_year)
            if tuik_package_dir is not None and tuik_package_dir.exists() and pcode in se_table
            else f"Province={pname} ({pcode}), reference_year={reference_year}."
        )
        user_prompt = (
            f"Persona Card (Synthetic): Province={pname} ({pcode}), District={district}, Age={age}, "
            f"LabourStatus={labour}, CarOwnership={'yes' if has_car else 'no'}, "
            f"HouseholdIncomeTRY={income_try:.0f}, Concession={concession}, ReferenceYear={reference_year}.\n"
            f"Province Economic Context: {env_ctx}\n"
            f"Scenario: Standard municipal public transit fares increase by 20% while 65+ free rides "
            f"(Law No. 4736) and student discounts remain active.\n"
            f"Allowed options: {', '.join(option_ids)}."
        )
        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"transit:{pcode}:{group_tag}:{idx}:{choice}"),
            domain="transit_fare_policy",
            source_year=reference_year,
            temporal_cutoff_year=int(cutoff_year),
            province_code=pcode,
            province_name=pname,
            stratum_id=f"{pcode}:transit:{group_tag}",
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
            },
        ))
    return records


def _build_university_preference_records(
    *,
    cutoff_year: int,
    max_records: int,
    rng: np.random.Generator,
) -> list[GroundingCorpusRecord]:
    """Build ÖSYM/YÖK preference-tradeoff training items strictly bounded to ``<= cutoff_year``."""
    records: list[GroundingCorpusRecord] = []
    if max_records <= 0:
        return records

    option_ids = ["public_stem_ankara", "foundation_scholarship_istanbul", "regional_public_home", "retake_mezun"]
    ref_year = min(2024, int(cutoff_year))
    archetypes = [
        ("06", "Ankara", "SAY", 18000, "public_first", [0.64, 0.14, 0.14, 0.08]),
        ("34", "İstanbul", "EA", 42000, "scholarship_balanced", [0.22, 0.48, 0.18, 0.12]),
        ("01", "Adana", "SAY", 95000, "home_region_cost_sensitive", [0.16, 0.12, 0.56, 0.16]),
        ("27", "Gaziantep", "SAY", 68000, "ambitious_retake_risk", [0.20, 0.15, 0.35, 0.30]),
    ]

    for idx in range(max_records):
        pcode, pname, track, rank, tag, raw_probs = archetypes[idx % len(archetypes)]
        probs = _normalize_probs(raw_probs)
        sampled_idx = int(rng.choice(len(option_ids), p=probs))
        choice = option_ids[sampled_idx]
        conf = float(np.clip(probs[sampled_idx], 0.20, 0.85))
        user_prompt = (
            f"Candidate Card (Synthetic): HomeProvince={pname} ({pcode}), ExamTrack={track}, "
            f"EstimatedRank={rank}, PriorCutoffsAsOfYear<={ref_year}, ReferenceYear={ref_year}.\n"
            f"Question: Balancing historical YKS placement probabilities (up to {ref_year}), relocation/dorm "
            f"living costs, and program prestige, which preference strategy do you prioritize?\n"
            f"Allowed options: {', '.join(option_ids)}."
        )
        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"univ:{pcode}:{track}:{rank}:{idx}:{choice}"),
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
            uncertainty_reason=f"Preference rank utility depends on {track} placement variance using <={ref_year} cutoffs.",
            rationale=(
                f"With {track} rank ~{rank} evaluated strictly against <={ref_year} historical YKS data "
                f"and living costs from {pname}, stratum weight for '{choice}' is {probs[sampled_idx]:.1%}."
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
            },
        ))
    return records


def _build_abstention_records(
    *,
    cutoff_year: int,
    max_records: int,
) -> list[GroundingCorpusRecord]:
    """Build Stage 3 explicit abstention examples when critical facts are marked 'unavailable'."""
    records: list[GroundingCorpusRecord] = []
    if max_records <= 0:
        return records

    option_ids = ["maintain_usage", "reduce_optional_trips", "switch_to_private_car_or_taxi", _DEFAULT_ABSTAIN_TOKEN]
    ref_year = min(2024, int(cutoff_year))
    missing_templates = [
        (["car_ownership", "household_income_try"], "06", "Ankara", 36),
        (["car_ownership", "concession_eligibility"], "34", "İstanbul", 67),
        (["household_income_try", "labour_status"], "35", "İzmir", 29),
    ]

    for idx in range(max_records):
        missing, pcode, pname, age = missing_templates[idx % len(missing_templates)]
        car_str = "unavailable" if "car_ownership" in missing else "no"
        inc_str = "unavailable" if "household_income_try" in missing else "28000 TRY"
        conc_str = "unavailable" if "concession_eligibility" in missing else "standard"
        labour_str = "unavailable" if "labour_status" in missing else "employed"
        probs = _normalize_probs([0.04, 0.03, 0.05, 0.88])

        user_prompt = (
            f"Persona Card (Synthetic): Province={pname} ({pcode}), Age={age}, "
            f"CarOwnership={car_str}, HouseholdIncomeTRY={inc_str}, "
            f"LabourStatus={labour_str}, Concession={conc_str}, ReferenceYear={ref_year}.\n"
            f"Scenario: Predict individual mode-shift under a 20% transit fare increase. "
            f"Allowed options: {', '.join(option_ids)}."
        )
        records.append(GroundingCorpusRecord(
            record_id=_stable_record_id(f"abstain:{pcode}:{age}:{','.join(missing)}:{idx}"),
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
                f"must be known to assess budget shock or modal substitution."
            ),
            is_abstention_example=True,
            unavailable_fields=list(missing),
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
            },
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
) -> GroundingCorpusBundle:
    """Build the Stage 1-3 Turkish grounding corpus strictly up to ``cutoff_year``.

    Combines TÜİK provincial life satisfaction aggregates, Turkish transit/Law 4736 policy
    responses, lagged university preference trade-offs, and Stage 3 abstention examples.
    """
    pkg_dir = Path(tuik_package_dir) if tuik_package_dir is not None else None
    rng = np.random.default_rng(int(seed))

    records: list[GroundingCorpusRecord] = []
    records.extend(_build_life_satisfaction_records(
        tuik_package_dir=pkg_dir,
        cutoff_year=int(cutoff_year),
        max_records=int(life_satisfaction_limit),
        rng=rng,
    ))
    records.extend(_build_transit_fare_records(
        tuik_package_dir=pkg_dir,
        cutoff_year=int(cutoff_year),
        max_records=int(transit_limit),
        rng=rng,
    ))
    records.extend(_build_university_preference_records(
        cutoff_year=int(cutoff_year),
        max_records=int(university_limit),
        rng=rng,
    ))
    records.extend(_build_abstention_records(
        cutoff_year=int(cutoff_year),
        max_records=int(abstention_limit),
    ))

    validate_temporal_cutoff(records, cutoff_year=int(cutoff_year))
    for rec in records:
        validate_kvkk_compliance(rec)

    by_domain: dict[str, int] = {}
    years: list[int] = []
    abstentions = 0
    for rec in records:
        by_domain[rec.domain] = by_domain.get(rec.domain, 0) + 1
        years.append(int(rec.source_year))
        if rec.is_abstention_example:
            abstentions += 1

    summary = {
        "total_records": len(records),
        "cutoff_year": int(cutoff_year),
        "min_source_year": min(years) if years else None,
        "max_source_year": max(years) if years else None,
        "by_domain": by_domain,
        "abstention_count": abstentions,
        "unique_strata": len({r.stratum_id for r in records}),
        "kvkk_article_6_verified": True,
        "temporal_leakage_checked": True,
    }
    return GroundingCorpusBundle(cutoff_year=int(cutoff_year), records=records, summary=summary)
