"""Multi-wave KVKK-safe empirical microdata corpus builder (WVS Wave 7 2018 & EBRD LiTS IV 2022–2023)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from societytwin.empirical.kvkk import EBRD_KVKK_DENYLIST, WVS_KVKK_ART6_DENYLIST
from societytwin.empirical.microdata import load_ebrd_lits4_tr_personas, load_wvs_tr_personas
from societytwin.population.canonical import CanonicalPersona
from societytwin.training.corpus import (
    OUT_OF_TEMPLATE_FAMILIES,
    TEMPLATE_FAMILIES,
    GroundingCorpusBundle,
    GroundingCorpusRecord,
    build_turkish_grounding_corpus,
    validate_kvkk_compliance,
    validate_temporal_cutoff,
)

_EMP_SYSTEM_PROMPT = (
    "You simulate an observed respondent profile from Türkiye strictly based on the stated attributes. "
    "Respond ONLY with valid JSON containing keys: choice, answer, rationale, confidence, uncertainty_reason. "
    "Use ABSTAIN when the survey item was refused/unknown or essential attributes are unavailable."
)


def _load_tuik_macro_context_by_year(tuik_package_dir: Path | str | None) -> dict[int, str]:
    """Load strictly ex-ante annual TÜİK macroeconomic context strings indexed by year."""
    if tuik_package_dir is None:
        return {}
    pkg = Path(tuik_package_dir)
    if not pkg.is_dir():
        return {}
    import csv
    from collections import defaultdict

    gdp_try: dict[int, list[float]] = defaultdict(list)
    gdp_usd: dict[int, list[float]] = defaultdict(list)
    unemp: dict[int, list[float]] = defaultdict(list)

    gdp_csv = pkg / "gdp_and_economy_by_sector.csv"
    if gdp_csv.is_file():
        with gdp_csv.open("r", encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                try:
                    yr = int(r["year"])
                    val = float(r["value"])
                except (KeyError, ValueError, TypeError):
                    continue
                if r.get("indicator") == "gdp_per_capita_try":
                    gdp_try[yr].append(val)
                elif r.get("indicator") == "gdp_per_capita_usd":
                    gdp_usd[yr].append(val)

    lf_csv = pkg / "labor_force_indicators.csv"
    if lf_csv.is_file():
        with lf_csv.open("r", encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                if r.get("indicator") != "unemployment_rate":
                    continue
                try:
                    unemp[int(r["year"])].append(float(r["value"]))
                except (KeyError, ValueError, TypeError):
                    continue

    out: dict[int, str] = {}
    years = sorted(set(gdp_try) | set(gdp_usd) | set(unemp))
    base_try = sum(gdp_try[2018]) / len(gdp_try[2018]) if gdp_try.get(2018) else None
    for yr in years:
        parts = [f"SurveyYear={yr}"]
        t_mean = sum(gdp_try[yr]) / len(gdp_try[yr]) if gdp_try.get(yr) else None
        u_mean = sum(gdp_usd[yr]) / len(gdp_usd[yr]) if gdp_usd.get(yr) else None
        if t_mean is not None:
            parts.append(f"national_mean_GDP_per_capita={t_mean:,.0f} TRY")
            if base_try and base_try > 0 and yr >= 2018:
                parts.append(f"nominal_TRY_index_vs_2018={t_mean / base_try:.2f}x")
        if u_mean is not None and t_mean is not None and u_mean > 0:
            parts.append(f"implied_TRY_per_USD={t_mean / u_mean:.2f}")
        if unemp.get(yr):
            parts.append(f"national_mean_unemployment={sum(unemp[yr]) / len(unemp[yr]):.2f}%")
        out[yr] = "Macro Context (" + str(yr) + "): " + ", ".join(parts) + "."
    return out


def _format_empirical_card(
    p: CanonicalPersona,
    *,
    family: str,
    question_text: str,
    options: list[str],
    macro_ctx: str | None = None,
) -> tuple[str, str]:
    d = p.demographics
    s = p.socioeconomics
    attrs = [
        ("Region", d.region or "Türkiye"),
        ("Province", d.province_name or "NUTS_regional_aggregate"),
        ("Age", str(d.age) if d.age is not None else "unspecified"),
        ("Sex", d.sex or "unspecified"),
        ("Education", d.education_level or "unspecified"),
        ("Employment", s.employment or "unspecified"),
        ("Income Band", s.income_band or "unspecified"),
        ("Urbanicity", s.urbanicity or "unspecified"),
    ]
    macro_line = f"{macro_ctx}\n" if macro_ctx else ""
    if family == "structured_card_v1":
        card = "\n".join(f"- {k}: {v}" for k, v in attrs)
        full = f"[Empirical Profile | {p.source.dataset_name}]\n{card}\n{macro_line}\nQuestion: {question_text}\nOptions: {', '.join(options)}"
    elif family == "narrative_vignette_v2":
        full = (
            f"Consider a survey respondent residing in {d.province_name or d.region or 'Türkiye'} "
            f"(age={d.age or 'unspecified'}, sex={d.sex or 'unspecified'}, education={d.education_level or 'unspecified'}, "
            f"employment={s.employment or 'unspecified'}, income_band={s.income_band or 'unspecified'}, settlement={s.urbanicity or 'unspecified'}). "
            f"{macro_line}{question_text} Choose one of: {', '.join(options)}."
        )
    else:
        bullets = "; ".join(f"{k}={v}" for k, v in attrs if v != "unspecified")
        macro_b = f"• {macro_ctx}\n" if macro_ctx else ""
        full = f"• Profile summary: {bullets}\n{macro_b}• Policy/Survey Item: {question_text}\n• Allowed answers: {', '.join(options)}"
    # Region/district ablated variant strips specific geographic tokens
    ablated = full.replace(d.province_name or "__NONE__", "Türkiye_Unspecified").replace(d.region or "__NONE__", "TR_Unspecified")
    return full, ablated


def _build_empirical_record(
    p: CanonicalPersona,
    *,
    family: str,
    cutoff_year: int,
    source_year: int,
    item_tag: str,
    question_text: str,
    opt_ids: list[str],
    choice: str,
    probs: list[float],
    is_abs: bool,
    raw_value: Any,
    denylist: frozenset[str] | set[str],
    uncertainty_reason: str,
    rationale: str,
    macro_ctx: str | None = None,
) -> GroundingCorpusRecord:
    u_prompt, ablated = _format_empirical_card(
        p, family=family, question_text=question_text, options=opt_ids, macro_ctx=macro_ctx
    )
    rec = GroundingCorpusRecord(
        record_id=hashlib.sha256(f"emp:{item_tag}:{p.persona_id}:{family}".encode("utf-8")).hexdigest()[:16],
        domain="life_satisfaction",
        source_year=source_year,
        temporal_cutoff_year=int(cutoff_year),
        province_code=p.demographics.province_code or "00",
        province_name=p.demographics.province_name or (p.demographics.region or "Türkiye"),
        stratum_id=f"{p.demographics.province_code or p.demographics.region or 'TR'}:{p.demographics.sex or 'unk'}:{item_tag}",
        system_prompt=_EMP_SYSTEM_PROMPT,
        user_prompt=u_prompt,
        district_ablated_prompt=ablated,
        option_ids=opt_ids,
        empirical_option_probs=probs,
        target_choice=choice,
        target_confidence=0.82 if not is_abs else 0.90,
        uncertainty_reason=uncertainty_reason,
        rationale=rationale,
        is_abstention_example=is_abs,
        unavailable_fields=list(p.missing_attributes) if is_abs else [],
        persona_attributes={
            k: v for k, v in p.flat_agent_attributes().items()
            if k not in denylist
        },
        provenance={
            "synthetic": False,
            "empirical_kvkk_safe": True,
            "pii_scrubbed": True,
            "kvkk_article_6_compliant": True,
            "source_dataset": p.source.dataset_name,
            "source_year": source_year,
            "item_tag": item_tag,
            "template_family": family,
        },
        template_family=family,
    )
    validate_kvkk_compliance(rec)
    return rec


def _map_wvs_happiness_record(
    p: CanonicalPersona, *, family: str, cutoff_year: int, macro_ctx: str | None = None
) -> GroundingCorpusRecord:
    raw = (p.unmapped_fields.get("observed_outcomes") or {}).get("wvs_q46_happiness")
    opt_ids = ["happy", "neutral", "unhappy", "ABSTAIN"]
    if isinstance(raw, (int, float)) and 1 <= int(raw) <= 4:
        code = int(raw)
        if code in (1, 2):
            choice, probs, is_abs = "happy", [0.86, 0.08, 0.04, 0.02], False
        elif code == 3:
            choice, probs, is_abs = "neutral", [0.10, 0.80, 0.08, 0.02], False
        else:
            choice, probs, is_abs = "unhappy", [0.05, 0.12, 0.80, 0.03], False
    else:
        choice, probs, is_abs = "ABSTAIN", [0.04, 0.04, 0.04, 0.88], True

    return _build_empirical_record(
        p,
        family=family,
        cutoff_year=cutoff_year,
        source_year=2018,
        item_tag="wvs_q46",
        question_text="Taking all things together, how happy would you say you are?",
        opt_ids=opt_ids,
        choice=choice,
        probs=probs,
        is_abs=is_abs,
        raw_value=raw,
        denylist=WVS_KVKK_ART6_DENYLIST,
        uncertainty_reason=(
            "Real human WVS Wave 7 respondent answer; preserves genuine missing/refusal rate as ABSTAIN."
            if is_abs else "Observed WVS Wave 7 Türkiye respondent answer."
        ),
        rationale=f"Observed WVS Wave 7 Türkiye record ({p.persona_id}, Q46={raw}).",
        macro_ctx=macro_ctx,
    )


def _map_wvs_q49_satisfaction_record(
    p: CanonicalPersona, *, family: str, cutoff_year: int, macro_ctx: str | None = None
) -> GroundingCorpusRecord:
    """Map WVS Wave 7 Q49 (1-10 life satisfaction) onto Likert agreement options for cross-wave transfer."""
    raw = (p.unmapped_fields.get("observed_outcomes") or {}).get("wvs_q49_life_satisfaction")
    opt_ids = ["agree", "neither", "disagree", "ABSTAIN"]
    if isinstance(raw, (int, float)) and 1 <= int(raw) <= 10:
        score = int(raw)
        if score >= 7:
            choice, probs, is_abs = "agree", [0.85, 0.08, 0.05, 0.02], False
        elif score >= 5:
            choice, probs, is_abs = "neither", [0.12, 0.76, 0.10, 0.02], False
        else:
            choice, probs, is_abs = "disagree", [0.05, 0.10, 0.83, 0.02], False
    else:
        choice, probs, is_abs = "ABSTAIN", [0.04, 0.04, 0.04, 0.88], True

    return _build_empirical_record(
        p,
        family=family,
        cutoff_year=cutoff_year,
        source_year=2018,
        item_tag="wvs_q49",
        question_text="Are you satisfied with your life as a whole these days (WVS Q49 -> agree/neither/disagree)?",
        opt_ids=opt_ids,
        choice=choice,
        probs=probs,
        is_abs=is_abs,
        raw_value=raw,
        denylist=WVS_KVKK_ART6_DENYLIST,
        uncertainty_reason=(
            "Real human WVS Wave 7 Q49 refusal/missing preserved as ABSTAIN."
            if is_abs else "Observed WVS Wave 7 Türkiye (2018) Q49 respondent life-satisfaction answer."
        ),
        rationale=f"Observed WVS Wave 7 Türkiye record ({p.persona_id}, Q49={raw}).",
        macro_ctx=macro_ctx,
    )


def _map_ebrd_life_sat_record(
    p: CanonicalPersona, *, family: str, cutoff_year: int, macro_ctx: str | None = None
) -> GroundingCorpusRecord:
    raw = str((p.unmapped_fields.get("observed_outcomes") or {}).get("ebrd_q401c") or "")
    low = raw.strip().lower()
    opt_ids = ["agree", "neither", "disagree", "ABSTAIN"]
    if low in ("strongly agree", "agree"):
        choice, probs, is_abs = "agree", [0.85, 0.08, 0.05, 0.02], False
    elif low == "neither agree nor disagree":
        choice, probs, is_abs = "neither", [0.12, 0.76, 0.10, 0.02], False
    elif low in ("disagree", "strongly disagree"):
        choice, probs, is_abs = "disagree", [0.05, 0.10, 0.83, 0.02], False
    else:
        choice, probs, is_abs = "ABSTAIN", [0.04, 0.04, 0.04, 0.88], True

    return _build_empirical_record(
        p,
        family=family,
        cutoff_year=cutoff_year,
        source_year=2023,
        item_tag="ebrd_q401c",
        question_text="Are you satisfied with your life (EBRD LiTS IV Q401c)?",
        opt_ids=opt_ids,
        choice=choice,
        probs=probs,
        is_abs=is_abs,
        raw_value=raw,
        denylist=EBRD_KVKK_DENYLIST,
        uncertainty_reason=(
            "Real human EBRD LiTS IV refusal/don't-know preserved as ABSTAIN."
            if is_abs else "Observed EBRD LiTS IV Türkiye (2022-2023) respondent answer."
        ),
        rationale=f"Observed EBRD LiTS IV Türkiye record ({p.persona_id}, q401c={raw}).",
        macro_ctx=macro_ctx,
    )


def _attach_empirical_stratum_probs(
    records: list[GroundingCorpusRecord],
    *,
    min_stratum_support: int = 5,
    laplace_alpha: float = 0.5,
) -> list[GroundingCorpusRecord]:
    """Populate ``empirical_option_probs`` on non-abstention microdata from observed stratum marginals."""
    from dataclasses import replace

    counts_by_stratum: dict[tuple[str, tuple[str, ...]], dict[str, float]] = {}
    totals_by_stratum: dict[tuple[str, tuple[str, ...]], int] = {}
    seen_personas: set[tuple[str, str]] = set()
    for rec in records:
        if rec.is_abstention_example:
            continue
        p_id = str(rec.persona_attributes.get("persona_id") or rec.record_id)
        item_tag = str(rec.provenance.get("item_tag") or "")
        dedup_key = (p_id, item_tag)
        if dedup_key in seen_personas:
            continue
        seen_personas.add(dedup_key)
        s_key = (rec.stratum_id, tuple(rec.option_ids))
        w = float(rec.persona_attributes.get("survey_weight") or 1.0)
        if w <= 0.0:
            w = 1.0
        bucket = counts_by_stratum.setdefault(s_key, {opt: 0.0 for opt in rec.option_ids})
        bucket[rec.target_choice] = bucket.get(rec.target_choice, 0.0) + w
        totals_by_stratum[s_key] = totals_by_stratum.get(s_key, 0) + 1

    updated: list[GroundingCorpusRecord] = []
    for rec in records:
        s_key = (rec.stratum_id, tuple(rec.option_ids))
        if not rec.is_abstention_example and totals_by_stratum.get(s_key, 0) >= min_stratum_support:
            bucket = counts_by_stratum[s_key]
            raw_vals = [bucket.get(opt, 0.0) + laplace_alpha for opt in rec.option_ids]
            denom = sum(raw_vals)
            probs = [round(v / denom, 6) for v in raw_vals]
            probs[-1] = round(max(0.0, 1.0 - sum(probs[:-1])), 6)
            updated.append(replace(rec, empirical_option_probs=probs))
        else:
            updated.append(rec)
    return updated


def _stratified_round_robin_select(
    records: list[GroundingCorpusRecord],
    limit: int,
    *,
    max_abstain_share: float = 0.05,
) -> list[GroundingCorpusRecord]:
    """Select up to ``limit`` records balanced across substantive classes without oversampling random refusals."""
    if limit <= 0:
        return []
    if len(records) <= limit:
        return list(records)
    buckets: dict[tuple[str, str], list[GroundingCorpusRecord]] = {}
    for rec in records:
        buckets.setdefault((rec.target_choice, rec.template_family), []).append(rec)

    abstain_cap = max(1, int(round(limit * max_abstain_share)))
    abstain_keys = [k for k in sorted(buckets) if k[0] == "ABSTAIN"]
    substantive_keys = [k for k in sorted(buckets) if k[0] != "ABSTAIN"]

    selected: list[GroundingCorpusRecord] = []
    # 1. Include up to abstain_cap genuine survey refusals (matching natural ~4-5% refusal rates)
    depth = 0
    while abstain_keys and len(selected) < min(abstain_cap, limit):
        added = False
        for k in abstain_keys:
            bucket = buckets[k]
            if depth < len(bucket):
                selected.append(bucket[depth])
                added = True
                if len(selected) >= min(abstain_cap, limit):
                    break
        if not added:
            break
        depth += 1

    # 2. Fill remaining budget evenly across (target_choice, template_family) substantive classes
    depth = 0
    while substantive_keys and len(selected) < limit:
        added = False
        for k in substantive_keys:
            bucket = buckets[k]
            if depth < len(bucket):
                selected.append(bucket[depth])
                added = True
                if len(selected) >= limit:
                    break
        if not added:
            break
        depth += 1

    # Fallback if only ABSTAIN records exist
    if len(selected) < limit and abstain_keys:
        seen = {id(r) for r in selected}
        for k in abstain_keys:
            for r in buckets[k]:
                if id(r) not in seen:
                    selected.append(r)
                    seen.add(id(r))
                    if len(selected) >= limit:
                        return selected
    return selected


def build_empirical_human_corpus_split(
    *,
    wvs_csv: str | Path | None = None,
    ebrd_csv: str | Path | None = None,
    train_cutoff_year: int = 2020,
    max_train_records: int = 1200,
    max_oot_records: int = 600,
    train_template_families: Sequence[str] = TEMPLATE_FAMILIES,
    oot_template_families: Sequence[str] = OUT_OF_TEMPLATE_FAMILIES,
    wvs_items: Sequence[str] = ("q46",),
    stratify_by_choice: bool = True,
    tuik_package_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Build leak-free train (WVS 2018 <= cutoff_year) & external OOT test (EBRD 2022–2023) corpora."""
    macro_by_year = _load_tuik_macro_context_by_year(tuik_package_dir)
    wvs_macro = macro_by_year.get(2018)
    ebrd_macro = macro_by_year.get(2023) or macro_by_year.get(2022)

    train_candidates: list[GroundingCorpusRecord] = []
    if wvs_csv is not None and Path(wvs_csv).is_file():
        wvs_personas = load_wvs_tr_personas(wvs_csv)
        for p in wvs_personas:
            for item_code in wvs_items:
                for fam in train_template_families:
                    if item_code == "q49":
                        train_candidates.append(
                            _map_wvs_q49_satisfaction_record(
                                p, family=fam, cutoff_year=train_cutoff_year, macro_ctx=wvs_macro
                            )
                        )
                    else:
                        train_candidates.append(
                            _map_wvs_happiness_record(
                                p, family=fam, cutoff_year=train_cutoff_year, macro_ctx=wvs_macro
                            )
                        )
                    if not stratify_by_choice and len(train_candidates) >= max_train_records:
                        break
                if not stratify_by_choice and len(train_candidates) >= max_train_records:
                    break
            if not stratify_by_choice and len(train_candidates) >= max_train_records:
                break
        validate_temporal_cutoff(train_candidates, cutoff_year=train_cutoff_year)
        train_candidates = _attach_empirical_stratum_probs(train_candidates)
    train_records = (
        _stratified_round_robin_select(train_candidates, max_train_records)
        if stratify_by_choice
        else train_candidates[:max_train_records]
    )

    oot_candidates: list[GroundingCorpusRecord] = []
    if ebrd_csv is not None and Path(ebrd_csv).is_file():
        ebrd_personas = load_ebrd_lits4_tr_personas(ebrd_csv)
        for p in ebrd_personas:
            for fam in oot_template_families:
                oot_candidates.append(
                    _map_ebrd_life_sat_record(p, family=fam, cutoff_year=2025, macro_ctx=ebrd_macro)
                )
                if not stratify_by_choice and len(oot_candidates) >= max_oot_records:
                    break
            if not stratify_by_choice and len(oot_candidates) >= max_oot_records:
                break
        validate_temporal_cutoff(oot_candidates, cutoff_year=2025)
        oot_candidates = _attach_empirical_stratum_probs(oot_candidates)
    oot_records = (
        _stratified_round_robin_select(oot_candidates, max_oot_records)
        if stratify_by_choice
        else oot_candidates[:max_oot_records]
    )

    return {
        "train_records": train_records,
        "external_oot_records": oot_records,
        "summary": {
            "train_count": len(train_records),
            "train_source": "WVS_Wave_7_Turkey_2018" if train_records else None,
            "train_abstention_count": sum(1 for r in train_records if r.is_abstention_example),
            "train_wvs_items": list(wvs_items),
            "external_oot_count": len(oot_records),
            "external_oot_source": "EBRD_LiTS_IV_Turkey_2022_2023" if oot_records else None,
            "external_oot_abstention_count": sum(1 for r in oot_records if r.is_abstention_example),
        },
    }


def build_mixed_turkish_empirical_bundles(
    *,
    tuik_package_dir: Path | str | None = "data/raw/tuik_package",
    wvs_csv: str | Path | None = None,
    ebrd_csv: str | Path | None = None,
    cutoff_year: int = 2024,
    life_satisfaction_limit: int = 120,
    transit_limit: int = 60,
    university_limit: int = 40,
    abstention_limit: int = 30,
    wvs_limit: int = 180,
    ebrd_oot_limit: int = 120,
    seed: int = 42,
    train_template_families: Sequence[str] = TEMPLATE_FAMILIES,
    wvs_items: Sequence[str] = ("q46",),
) -> dict[str, Any]:
    """Build combined ``GroundingCorpusBundle`` (TÜİK + WVS 2018 train) and disjoint EBRD 2022–2023 OOT bundle."""
    base_bundle = build_turkish_grounding_corpus(
        tuik_package_dir=tuik_package_dir,
        cutoff_year=int(cutoff_year),
        life_satisfaction_limit=int(life_satisfaction_limit),
        transit_limit=int(transit_limit),
        university_limit=int(university_limit),
        abstention_limit=int(abstention_limit),
        seed=seed,
        template_families=train_template_families,
    )
    emp = build_empirical_human_corpus_split(
        wvs_csv=wvs_csv,
        ebrd_csv=ebrd_csv,
        train_cutoff_year=min(int(cutoff_year), 2020),
        max_train_records=max(0, int(wvs_limit)),
        max_oot_records=max(0, int(ebrd_oot_limit)),
        train_template_families=train_template_families,
        oot_template_families=OUT_OF_TEMPLATE_FAMILIES,
        wvs_items=wvs_items,
        stratify_by_choice=True,
        tuik_package_dir=tuik_package_dir,
    )
    mixed_records = list(base_bundle.records) + list(emp["train_records"])
    validate_temporal_cutoff(mixed_records, cutoff_year=int(cutoff_year))

    by_domain = dict(base_bundle.summary.get("by_domain") or {})
    for rec in emp["train_records"]:
        by_domain[rec.domain] = by_domain.get(rec.domain, 0) + 1
    mixed_summary = {
        **base_bundle.summary,
        "total_records": len(mixed_records),
        "by_domain": by_domain,
        "empirical_wvs_added": len(emp["train_records"]),
        "abstention_count": sum(1 for r in mixed_records if r.is_abstention_example),
    }
    mixed_bundle = GroundingCorpusBundle(
        cutoff_year=int(cutoff_year),
        records=mixed_records,
        summary=mixed_summary,
    )
    oot_bundle = GroundingCorpusBundle(
        cutoff_year=max(2025, int(cutoff_year)),
        records=list(emp["external_oot_records"]),
        summary={
            "total_records": len(emp["external_oot_records"]),
            "source": emp["summary"]["external_oot_source"],
            "abstention_count": emp["summary"]["external_oot_abstention_count"],
        },
    )
    return {
        "train_bundle": mixed_bundle,
        "external_oot_bundle": oot_bundle,
        "empirical_summary": emp["summary"],
    }


def evaluate_qlora_cross_wave_empirical_oot(
    *,
    wvs_csv: str | Path,
    ebrd_csv: str | Path,
    adapter_dirs: dict[str, str | Path],
    base_model: str = "Qwen/Qwen2.5-1.5B-Instruct",
    eval_limit: int = 120,
    max_seq_len: int = 768,
    tuik_package_dir: Path | str | None = "data/raw/tuik_package",
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate base 4-bit model vs QLoRA adapters cleanly on stratified WVS 2018 & EBRD 2022–2023."""
    import json

    from peft import PeftModel  # type: ignore[import-not-found]

    from societytwin.training.qlora_trainer import (
        QLoRATrainingConfig,
        _prepare_qlora_model_and_tokenizer,
        score_causal_lm_choices,
    )

    split = build_empirical_human_corpus_split(
        wvs_csv=wvs_csv,
        ebrd_csv=ebrd_csv,
        train_cutoff_year=2020,
        max_train_records=eval_limit,
        max_oot_records=eval_limit,
        train_template_families=TEMPLATE_FAMILIES,
        oot_template_families=OUT_OF_TEMPLATE_FAMILIES,
        wvs_items=("q46", "q49"),
        stratify_by_choice=True,
        tuik_package_dir=tuik_package_dir,
    )
    wvs_eval = split["train_records"][:eval_limit]
    ebrd_eval = split["external_oot_records"][:eval_limit]

    cfg = QLoRATrainingConfig(base_model=base_model, load_in_4bit=True, max_seq_len=max_seq_len)
    base, tok, _ = _prepare_qlora_model_and_tokenizer(cfg)

    def _summarize(raw: dict[str, Any]) -> dict[str, Any]:
        return {
            k: raw.get(k)
            for k in ("accuracy", "balanced_accuracy", "macro_f1", "nll", "brier", "ece")
        }

    # Evaluate unmutated base_4bit BEFORE attaching any PEFT adapter
    results: dict[str, Any] = {
        "base_model": base_model,
        "wvs_count": len(wvs_eval),
        "ebrd_count": len(ebrd_eval),
        "models": {
            "base_4bit": {
                "wvs": _summarize(score_causal_lm_choices(base, tok, wvs_eval, max_seq_len=max_seq_len)),
                "ebrd_oot": _summarize(score_causal_lm_choices(base, tok, ebrd_eval, max_seq_len=max_seq_len)),
            }
        },
    }
    for name, ad_dir in adapter_dirs.items():
        peft_model = PeftModel.from_pretrained(base, str(ad_dir), local_files_only=True)
        results["models"][name] = {
            "adapter_dir": str(ad_dir),
            "wvs": _summarize(score_causal_lm_choices(peft_model, tok, wvs_eval, max_seq_len=max_seq_len)),
            "ebrd_oot": _summarize(score_causal_lm_choices(peft_model, tok, ebrd_eval, max_seq_len=max_seq_len)),
        }
        peft_model.unload()

    if output_path is not None:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results
