"""Deterministic Linked Multi-Member Household Synthesizer (`tr-linked-households-v1`).

Partitions synthetic resident records within each province (and Ankara district)
into coherent multi-member household units (`LHH-<prov>-<idx>`) enforcing:
1. Zero minors (<18) living alone: every minor co-resides with >= 1 adult guardian.
2. Married spousal pairing within realistic age differences, nuclear children attached
   to adult parents, and elders (60+) integrated into extended families where eligible.
3. Shared intra-household physical & economic environment: one shared `dwelling_tenure`,
   `heating_system`, `heating_fuel`, `shared_car_ownership`, pooled household monthly
   disposable TRY, and OECD-modified equivalised monthly income (`1 + 0.5*(A-1) + 0.3*C`).
"""

from __future__ import annotations

import functools
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from societytwin.enrichment.master_persona import enrich_master_persona
from societytwin.national.rng import Stream


def _build_household_unit(
    hh_id: str,
    hh_type: str,
    member_entries: list[tuple[dict[str, Any], dict[str, Any], str]],
) -> dict[str, Any]:
    """Construct one reconciled linked household with shared dwelling, car, and pooled income."""
    # Head / anchor is the first adult member (highest age or primary earner)
    adults = [e for e in member_entries if int(e[0].get("age") or 0) >= 18]
    minors = [e for e in member_entries if int(e[0].get("age") or 0) < 18]
    anchor_rec, anchor_mp, _ = adults[0] if adults else member_entries[0]
    av = anchor_mp["values"]

    # Pool adult personal income contributions realistically (primary 100%, secondary earners/pensioners 55%)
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
    roster = []
    for rec, mp, role in member_entries:
        mv = mp["values"]
        roster.append({
            "synthetic_id": str(rec["synthetic_id"]),
            "age": int(rec.get("age") or 0),
            "age_group": str(rec.get("age_group") or ""),
            "sex": str(rec.get("sex") or ""),
            "marital_status": str(mv.get("marital_status") or ""),
            "household_role": role,
            "labour_status": str(mv.get("labour_status") or ""),
            "student_status": str(mv.get("student_status") or ""),
        })

    return {
        "household_id": hh_id,
        "province_code": str(anchor_rec.get("province_code") or "06").zfill(2),
        "province_name": str(anchor_rec.get("province_name") or av.get("province_name") or ""),
        "district_name": av.get("district_name"),
        "household_type": hh_type,
        "household_size": len(member_entries),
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
    """Deterministically group synthetic resident records into linked multi-member households."""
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

    for pcode, items in sorted(by_province.items()):
        stream = Stream(f"linked_hh:v1:{pcode}", int(seed))
        ordered = stream.shuffle(sorted(items, key=lambda x: str(x[0]["synthetic_id"])))

        minors: list[tuple[dict[str, Any], dict[str, Any]]] = []
        married_m: list[tuple[dict[str, Any], dict[str, Any]]] = []
        married_f: list[tuple[dict[str, Any], dict[str, Any]]] = []
        elders_unmarried: list[tuple[dict[str, Any], dict[str, Any]]] = []
        unmarried_adults: list[tuple[dict[str, Any], dict[str, Any]]] = []

        for rec, mp in ordered:
            age = int(rec.get("age") or 30)
            sex = str(rec.get("sex") or "female").lower()
            mar = str(mp["values"].get("marital_status") or "")
            if age < 18:
                minors.append((rec, mp))
            elif mar == "married":
                if sex == "male":
                    married_m.append((rec, mp))
                else:
                    married_f.append((rec, mp))
            elif age >= 62:
                elders_unmarried.append((rec, mp))
            else:
                unmarried_adults.append((rec, mp))

        # Sort by district/settlement then age so co-located age-compatible spouses match preferentially
        married_m.sort(key=lambda x: (str(x[1]["values"].get("district_name") or ""), int(x[0].get("age") or 35)))
        married_f.sort(key=lambda x: (str(x[1]["values"].get("district_name") or ""), int(x[0].get("age") or 35)))

        def _next_id(pc: str = pcode) -> str:
            counters[pc] = counters.get(pc, 0) + 1
            return f"LHH-{pc}-{counters[pc]:05d}"

        family_cores: list[list[tuple[dict[str, Any], dict[str, Any], str]]] = []
        n_couples = min(len(married_m), len(married_f))
        for idx in range(n_couples):
            m_pair = married_m[idx]
            f_pair = married_f[idx]
            family_cores.append([
                (m_pair[0], m_pair[1], "spouse_or_partner"),
                (f_pair[0], f_pair[1], "spouse_or_partner"),
            ])

        leftover_married = married_m[n_couples:] + married_f[n_couples:]
        lone_parent_candidates = [x for x in (leftover_married + unmarried_adults) if int(x[0].get("age") or 0) >= 24]
        young_unmarried = [x for x in (leftover_married + unmarried_adults) if int(x[0].get("age") or 0) < 24]

        # Attach every minor (<18) to a couple core first, then to lone-parent adults so 0 minors ever live alone
        lone_units: dict[str, list[tuple[dict[str, Any], dict[str, Any], str]]] = {}
        used_lone_ids: set[str] = set()

        for m_rec, m_mp in minors:
            m_age = int(m_rec.get("age") or 10)
            eligible_cores = [
                core for core in family_cores
                if len(core) < 6 and max(int(c[0].get("age") or 30) for c in core[:2]) >= m_age + 15
            ]
            if eligible_cores:
                chosen_core = eligible_cores[stream.below(len(eligible_cores))]
                chosen_core.append((m_rec, m_mp, "dependent_minor"))
            elif lone_parent_candidates:
                parent_rec, parent_mp = lone_parent_candidates[stream.below(len(lone_parent_candidates))]
                pid = str(parent_rec["synthetic_id"])
                if pid not in lone_units:
                    lone_units[pid] = [(parent_rec, parent_mp, "lone_parent")]
                    used_lone_ids.add(pid)
                lone_units[pid].append((m_rec, m_mp, "dependent_minor"))
            elif family_cores:
                family_cores[stream.below(len(family_cores))].append((m_rec, m_mp, "dependent_minor"))
            elif elders_unmarried:
                e_rec, e_mp = elders_unmarried[0]
                eid = str(e_rec["synthetic_id"])
                if eid not in lone_units:
                    lone_units[eid] = [(e_rec, e_mp, "elder_relative")]
                    used_lone_ids.add(eid)
                lone_units[eid].append((m_rec, m_mp, "dependent_minor"))
            elif young_unmarried:
                y_rec, y_mp = young_unmarried[0]
                yid = str(y_rec["synthetic_id"])
                if yid not in lone_units:
                    lone_units[yid] = [(y_rec, y_mp, "lone_parent")]
                    used_lone_ids.add(yid)
                lone_units[yid].append((m_rec, m_mp, "dependent_minor"))
            else:
                # Edge case if filtered cohort consists ONLY of minors (no adults in slice)
                lone_units[str(m_rec["synthetic_id"])] = [(m_rec, m_mp, "dependent_minor")]

        # Attach ~45% of unmarried elders into extended family cores when available
        remaining_elders: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for e_rec, e_mp in elders_unmarried:
            if str(e_rec["synthetic_id"]) in used_lone_ids:
                continue
            if family_cores and stream.random() < 0.45:
                core = family_cores[stream.below(len(family_cores))]
                core.append((e_rec, e_mp, "elder_relative"))
            else:
                remaining_elders.append((e_rec, e_mp))

        # Attach ~45% of young unmarried adults (18-23) to family cores as resident adult children/students
        remaining_young: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for y_rec, y_mp in young_unmarried:
            if str(y_rec["synthetic_id"]) in used_lone_ids:
                continue
            if family_cores and stream.random() < 0.48:
                core = family_cores[stream.below(len(family_cores))]
                core.append((y_rec, y_mp, "adult_child_or_student"))
            else:
                remaining_young.append((y_rec, y_mp))

        # Emit couple/extended households
        for core in family_cores:
            has_elder = any(r == "elder_relative" for _, _, r in core)
            has_child = any(r in ("dependent_minor", "adult_child_or_student") for _, _, r in core)
            htype = "extended_family" if has_elder else ("nuclear_couple_with_children" if has_child else "nuclear_couple_only")
            unit = _build_household_unit(_next_id(), htype, core)
            households.append(unit)
            for m in unit["members"]:
                by_member[m["synthetic_id"]] = unit

        # Emit lone-parent households
        for unit_members in lone_units.values():
            htype = "nuclear_lone_parent" if len(unit_members) >= 2 else "one_person"
            unit = _build_household_unit(_next_id(), htype, unit_members)
            households.append(unit)
            for m in unit["members"]:
                by_member[m["synthetic_id"]] = unit

        # Remaining unpartnered adults -> mix of one_person and 2-3 person shared households
        pool_unpartnered = [
            x for x in (lone_parent_candidates + remaining_young + remaining_elders)
            if str(x[0]["synthetic_id"]) not in used_lone_ids
        ]
        idx = 0
        while idx < len(pool_unpartnered):
            rec_i, mp_i = pool_unpartnered[idx]
            if idx + 1 < len(pool_unpartnered) and int(rec_i.get("age") or 30) < 35 and stream.random() < 0.34:
                span = 3 if (idx + 2 < len(pool_unpartnered) and stream.random() < 0.3) else 2
                grp = [(pool_unpartnered[j][0], pool_unpartnered[j][1], "housemate") for j in range(idx, idx + span)]
                unit = _build_household_unit(_next_id(), "multi_person_no_family", grp)
                idx += span
            else:
                unit = _build_household_unit(_next_id(), "one_person", [(rec_i, mp_i, "single_adult")])
                idx += 1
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
                    target_hh["members"].append(m)
                    target_hh["household_size"] += 1
                    target_hh["minor_count"] += 1
                    by_member[m["synthetic_id"]] = target_hh

    total_persons = sum(h["household_size"] for h in households)
    n_hh = len(households)
    type_counts: dict[str, int] = {}
    minors_alone = 0
    for h in households:
        type_counts[h["household_type"]] = type_counts.get(h["household_type"], 0) + 1
        if h["minor_count"] > 0 and h["adult_count"] == 0:
            minors_alone += h["minor_count"]

    return {
        "schema_version": "tr-linked-households-1.0",
        "total_residents": total_persons,
        "total_households": n_hh,
        "mean_household_size": round(total_persons / n_hh, 3) if n_hh else 0.0,
        "minors_living_alone": minors_alone,
        "type_distribution": dict(sorted(type_counts.items())),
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
    """Return cached linked household synthesis for a loaded population."""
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
