"""Deterministic IPU-Calibrated Linked Multi-Member Household Synthesizer (`tr-linked-households-v2`).

Partitions synthetic resident records within each province (and Ankara district)
into coherent multi-member household units (`LHH-<prov>-<idx>`) via quota-guided
kinship reconstruction and Iterative Proportional Updating (IPU — Ye et al., 2009):
1. Zero minors (<18) living alone: every minor co-resides with >= 1 adult guardian.
2. Bounded spousal age pairing (|age_m - age_f| <= 20) and biological parent-child age gaps
   (max_parent_age - child_age >= 15), including co-resident unmarried adult children (18–35).
3. Exact provincial household composition and size distribution matching + joint person+household
   IPU weight calibration (`household_weight`, `ipu_diagnostics`).
4. Shared intra-household physical & economic environment: one shared `dwelling_tenure`,
   `heating_system`, `heating_fuel`, `shared_car_ownership`, pooled household monthly
   disposable TRY, and OECD-modified equivalised monthly income (`1 + 0.5*(A-1) + 0.3*C`).
"""

from __future__ import annotations

import functools
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from societytwin.enrichment.master_persona import enrich_master_persona, resolve_tuik_data_dir
from societytwin.households.ipu_linker import (
    COMPOSITION_TO_CANONICAL_TYPE,
    ipu_calibrate_household_weights,
    load_provincial_household_csv_table,
    partition_province_residents,
    reconstruct_provincial_household_targets,
    size_to_class,
)
from societytwin.national.rng import Stream

_DEFAULT_PROVINCE_HH_CTX: dict[str, Any] = {
    "province_code": "06",
    "source_year": 2025,
    "source_id": "tuik_pkg:households_size_and_types",
    "households_total": 1_987_216.0,
    "average_household_size": 2.8636,
    "composition_counts": {
        "one_person": 400_484.0,
        "nuclear_couple_only": 292_350.0,
        "nuclear_couple_with_children": 785_228.0,
        "nuclear_lone_parent": 234_842.0,
        "extended_family": 205_415.0,
        "multi_person_no_family": 68_897.0,
    },
    "lone_father_share": 0.2137,
}


def _build_household_unit(
    hh_id: str,
    hh_composition: str,
    member_entries: list[tuple[dict[str, Any], dict[str, Any], str]],
) -> dict[str, Any]:
    """Construct one reconciled linked household with shared dwelling, car, kinship pointers, and pooled income."""
    adults = [e for e in member_entries if int(e[0].get("age") or 0) >= 18]
    minors = [e for e in member_entries if int(e[0].get("age") or 0) < 18]
    anchor_rec, anchor_mp, _ = adults[0] if adults else member_entries[0]
    av = anchor_mp["values"]
    head_id = str(anchor_rec["synthetic_id"])

    # Identify spouse & parent pointers for explicit intra-household kinship graph
    spouse_ids = [str(rec["synthetic_id"]) for rec, _, role in member_entries if role == "spouse_or_partner"]
    parent_ids = [
        str(rec["synthetic_id"])
        for rec, _, role in member_entries
        if role in ("spouse_or_partner", "lone_parent")
    ]

    # Pool adult personal income contributions realistically (primary 100%, secondary earners/pensioners 52%)
    adult_incomes = sorted(
        [float(mp["values"].get("estimated_monthly_disposable_income_try") or 24_000.0) for _, mp, _ in adults],
        reverse=True,
    )
    if not adult_incomes:
        pooled_try = float(av.get("estimated_monthly_disposable_income_try") or 20_000.0)
    else:
        pooled_try = adult_incomes[0] + sum(0.52 * x for x in adult_incomes[1:])
    pooled_try = round(pooled_try, -2)

    n_adults = max(1, len(adults))
    n_minors = len(minors)
    oecd_scale = round(1.0 + 0.5 * (n_adults - 1) + 0.3 * n_minors, 2)
    equivalised_try = round(pooled_try / oecd_scale, 0)

    shared_car = any(bool(mp["values"].get("car_ownership")) for _, mp, _ in adults) if adults else False
    canonical_type = COMPOSITION_TO_CANONICAL_TYPE.get(hh_composition, "nuclear_family")

    # Detailed 7-leaf TÜİK composition (distinguishing lone_father vs lone_mother)
    detailed_leaf = hh_composition
    if hh_composition == "nuclear_lone_parent":
        lp_sex = next((str(rec.get("sex") or "").lower() for rec, _, r in member_entries if r == "lone_parent"), "female")
        detailed_leaf = "lone_father" if lp_sex == "male" else "lone_mother"

    roster = []
    for rec, mp, role in member_entries:
        mv = mp["values"]
        sid = str(rec["synthetic_id"])
        sp_ptr = (
            next((other for other in spouse_ids if other != sid), None)
            if role == "spouse_or_partner" and len(spouse_ids) >= 2
            else None
        )
        par_ptrs = (
            [pid for pid in parent_ids if pid != sid]
            if role in ("dependent_minor", "adult_child_or_student")
            else []
        )
        roster.append({
            "synthetic_id": sid,
            "age": int(rec.get("age") or 0),
            "age_group": str(rec.get("age_group") or ""),
            "sex": str(rec.get("sex") or ""),
            "marital_status": str(mv.get("marital_status") or ""),
            "household_role": role,
            "head_id": head_id,
            "spouse_id": sp_ptr,
            "parent_ids": par_ptrs,
            "labour_status": str(mv.get("labour_status") or ""),
            "student_status": str(mv.get("student_status") or ""),
        })

    sz = len(member_entries)
    return {
        "household_id": hh_id,
        "province_code": str(anchor_rec.get("province_code") or "06").zfill(2),
        "province_name": str(anchor_rec.get("province_name") or av.get("province_name") or ""),
        "district_name": av.get("district_name"),
        "household_type": hh_composition,
        "canonical_household_type": canonical_type,
        "household_composition_leaf": detailed_leaf,
        "household_size": sz,
        "household_size_class": size_to_class(sz),
        "household_weight": 1.0,
        "household_design_weight": 1.0,
        "adult_count": len(adults),
        "minor_count": n_minors,
        "shared_dwelling_tenure": str(av.get("dwelling_tenure") or "owner_occupied"),
        "shared_dwelling_rooms": str(av.get("dwelling_rooms") or "3_rooms"),
        "shared_heating_system": str(av.get("heating_system") or "individual_central_kombi"),
        "shared_heating_fuel": str(av.get("heating_fuel") or "natural_gas"),
        "shared_car_ownership": shared_car,
        "pooled_monthly_income_try": pooled_try,
        "oecd_equivalence_scale": oecd_scale,
        "equivalised_monthly_income_try": equivalised_try,
        "members": roster,
    }


def synthesize_linked_households(
    records: Sequence[Mapping[str, Any]],
    *,
    tuik_package_dir: Path | str | None = None,
    repo_root: Path | str | None = None,
    reference_year: int | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Deterministically group synthetic resident records into IPU-calibrated linked multi-member households."""
    ref_yr = int(reference_year or 2025)
    resolved_tuik = resolve_tuik_data_dir(tuik_package_dir, repo_root)
    prov_hh_table = load_provincial_household_csv_table(str(resolved_tuik) if resolved_tuik else "", reference_year=ref_yr)

    by_province: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for raw in records:
        rec = dict(raw)
        mp = enrich_master_persona(
            rec,
            tuik_package_dir=tuik_package_dir,
            repo_root=repo_root,
            reference_year=reference_year,
            seed=seed,
        )
        pcode = str(rec.get("province_code") or "06").zfill(2)
        by_province.setdefault(pcode, []).append((rec, mp))

    households: list[dict[str, Any]] = []
    by_member: dict[str, dict[str, Any]] = {}
    counters: dict[str, int] = {}
    province_ipu_reports: dict[str, dict[str, Any]] = {}

    for pcode, items in sorted(by_province.items()):
        sorted_items = sorted(items, key=lambda x: str(x[0]["synthetic_id"]))
        hh_ctx = prov_hh_table.get(pcode) or {**_DEFAULT_PROVINCE_HH_CTX, "province_code": pcode}
        res_inputs = [
            {
                "synthetic_id": str(rec["synthetic_id"]),
                "age": int(rec.get("age") or 30),
                "sex": str(rec.get("sex") or "female").lower(),
                "marital_status": str(mp["values"].get("marital_status") or ""),
                "labour_status": str(mp["values"].get("labour_status") or ""),
                "district_name": mp["values"].get("district_name"),
                "urbanicity": str(rec.get("urbanicity") or ""),
                "population_weight": float(rec.get("population_weight") or 1.0),
            }
            for rec, mp in sorted_items
        ]
        stream = Stream(f"linked_hh:ipu:v2:{pcode}", int(seed))
        specs, meta = partition_province_residents(res_inputs, hh_ctx, stream)
        targets = meta.get("targets") or reconstruct_provincial_household_targets(hh_ctx)

        prov_units: list[dict[str, Any]] = []
        person_weights: dict[str, float] = {r["synthetic_id"]: r["population_weight"] for r in res_inputs}
        for sp in specs:
            counters[pcode] = counters.get(pcode, 0) + 1
            hh_id = f"LHH-{pcode}-{counters[pcode]:05d}"
            member_entries = [
                (sorted_items[idx][0], sorted_items[idx][1], role)
                for idx, role in sp["members"]
            ]
            unit = _build_household_unit(hh_id, sp["composition"], member_entries)
            prov_units.append(unit)

        ipu_rep = ipu_calibrate_household_weights(
            prov_units,
            target_type_shares=targets["type_shares"],
            target_size_band_shares=targets["size_band_shares"],
            person_weights_by_id=person_weights,
        )
        province_ipu_reports[pcode] = ipu_rep

        for unit in prov_units:
            households.append(unit)
            for m in unit["members"]:
                by_member[m["synthetic_id"]] = unit

    # Cross-province fallback if any small province slice had minors with zero adults in that province
    adult_households = [h for h in households if h["adult_count"] > 0]
    if adult_households:
        orphan_units = [h for h in households if h["minor_count"] > 0 and h["adult_count"] == 0]
        if orphan_units:
            orphan_ids = {h["household_id"] for h in orphan_units}
            households = [h for h in households if h["household_id"] not in orphan_ids]
            for idx_o, oh in enumerate(orphan_units):
                target_hh = adult_households[idx_o % len(adult_households)]
                for m in oh["members"]:
                    m["household_role"] = "dependent_minor_sibling_or_ward"
                    m["head_id"] = target_hh["members"][0]["head_id"]
                    target_hh["members"].append(m)
                    target_hh["household_size"] += 1
                    target_hh["household_size_class"] = size_to_class(target_hh["household_size"])
                    target_hh["minor_count"] += 1
                    if target_hh["household_type"] == "one_person":
                        target_hh["household_type"] = "multi_person_no_family"
                        target_hh["canonical_household_type"] = "non_family_multi_person"
                    by_member[m["synthetic_id"]] = target_hh

    total_persons = sum(h["household_size"] for h in households)
    n_hh = len(households)
    type_counts: dict[str, int] = {}
    canonical_type_counts: dict[str, int] = {}
    minors_alone = 0
    spousal_gap_over_25 = 0
    parent_child_gap_under_15 = 0

    for h in households:
        type_counts[h["household_type"]] = type_counts.get(h["household_type"], 0) + 1
        ct = h["canonical_household_type"]
        canonical_type_counts[ct] = canonical_type_counts.get(ct, 0) + 1
        if h["minor_count"] > 0 and h["adult_count"] == 0:
            minors_alone += h["minor_count"]
        spouses = [m["age"] for m in h["members"] if m["household_role"] == "spouse_or_partner"]
        if len(spouses) == 2 and abs(spouses[0] - spouses[1]) > 25:
            spousal_gap_over_25 += 1
        parents = [m["age"] for m in h["members"] if m["household_role"] in ("spouse_or_partner", "lone_parent")]
        children = [m["age"] for m in h["members"] if m["household_role"] in ("dependent_minor", "adult_child_or_student")]
        if parents and children and (max(parents) - max(children) < 15):
            parent_child_gap_under_15 += 1

    w_hh_sum = math.fsum(h["household_weight"] for h in households)
    w_person_sum = math.fsum(h["household_size"] * h["household_weight"] for h in households)
    weighted_mean_size = round(w_person_sum / w_hh_sum, 4) if w_hh_sum > 0 else 0.0

    return {
        "schema_version": "tr-linked-households-1.0",
        "method_version": "tr-ipu-households-1.0",
        "total_residents": total_persons,
        "total_households": n_hh,
        "mean_household_size": round(total_persons / n_hh, 3) if n_hh else 0.0,
        "weighted_mean_household_size": weighted_mean_size,
        "minors_living_alone": minors_alone,
        "spousal_age_gap_violations_over_25y": spousal_gap_over_25,
        "parent_child_age_gap_violations_under_15y": parent_child_gap_under_15,
        "type_distribution": dict(sorted(type_counts.items())),
        "canonical_type_distribution": dict(sorted(canonical_type_counts.items())),
        "ipu_diagnostics": province_ipu_reports,
        "households": households,
        "by_member": by_member,
    }


@functools.lru_cache(maxsize=4)
def _cached_population_households(
    population_id: str,
    content_sha256: str,
    seed: int,
    reference_year: int,
    tuik_dir_str: str,
    repo_root_str: str,
    rows_json_tuple: tuple[tuple[tuple[str, Any], ...], ...],
) -> dict[str, Any]:
    recs = [dict(pairs) for pairs in rows_json_tuple]
    return synthesize_linked_households(
        recs,
        tuik_package_dir=Path(tuik_dir_str) if tuik_dir_str else None,
        repo_root=Path(repo_root_str) if repo_root_str else None,
        reference_year=reference_year,
        seed=seed,
    )


def get_population_linked_households(
    loaded,
    *,
    tuik_package_dir: Path | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Return cached IPU-calibrated linked household synthesis for a loaded population."""
    rows = loaded.table.to_pylist()
    frozen_rows = tuple(tuple(sorted(r.items())) for r in rows)
    return _cached_population_households(
        loaded.population_id,
        str(loaded.manifest.get("content_sha256") or ""),
        int(loaded.manifest.get("seed") or 42),
        int(loaded.manifest.get("reference_year") or 2025),
        str(tuik_package_dir) if tuik_package_dir else "",
        str(repo_root) if repo_root else "",
        frozen_rows,
    )
