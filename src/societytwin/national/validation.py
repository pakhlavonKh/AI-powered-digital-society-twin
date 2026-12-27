"""Source-fit validation of a generated population (evidence type A in docs/validation-strategy.md).

This compares the synthetic population with the official tables it was generated from. It is an
implementation check of the generator and the weights. It says nothing about whether AI responses
resemble human behaviour (behavioural validation is a separate question, never inferred from this).

Two different comparisons are reported for every table, because they answer different questions:

* **Weighted counts** (the default for population estimates). Tables used as raking margins should
  match by construction; their tolerance is numerical (``calibration_relative``). A miss means unreachable
  cells (no record at this size) or non-convergence, and is reported as such.
* **Record shares** (unweighted). These show how faithfully the records themselves (which become
  personas) follow the source. The tolerance is the sampling noise of a sample of that size: a cell
  fails when its share deviates by more than ``z`` binomial standard errors, with ``z`` chosen so that
  the probability of any false failure across the table's cells is ``familywise_alpha`` (Bonferroni).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from statistics import NormalDist

from societytwin.national import geography as geo
from societytwin.national.constraints import check_records
from societytwin.national.controls import TABLE_KINDS, ControlStore
from societytwin.national.vocab import NOT_APPLICABLE, VOCABULARIES, ValueStatus
from societytwin.uncertainty.calibration import jensen_shannon_divergence

METHOD_VERSION = "national-source-fit-1.0"


@dataclass(frozen=True)
class ValidationTolerances:
    calibration_relative: float = 1e-6
    familywise_alpha: float = 0.01
    min_group_records_for_noise_test: int = 30

    def justification(self) -> dict:
        return {
            "calibration_relative": "Raked margins are matched numerically (the raking stops at 1e-10); 1e-6 allows for "
                                    "floating-point summation. A larger gap means unreachable cells or non-convergence.",
            "familywise_alpha": "Record-share deviations are judged against binomial sampling noise. The per-cell z threshold "
                                "is Bonferroni-adjusted over the table's cells so that a correct generator fails a table with "
                                "probability at most this value.",
            "min_group_records_for_noise_test": "Below this many records in a group the normal approximation is unreliable; "
                                                "the noise test is reported as not assessed rather than passed.",
        }


def _z_threshold(cells: int, alpha: float) -> float:
    return NormalDist().inv_cdf(1 - alpha / (2 * max(cells, 1)))


def _jsd(p: list[float], q: list[float]) -> float:
    return jensen_shannon_divergence(p, q)


def _compare(table_id: str, source: dict, synth_w: dict, synth_n: dict, group_dims: list[int], calibrated: bool,
             tol: ValidationTolerances, scale: float = 1.0) -> dict:
    """Compare per cell. Shares are within the parent group (e.g. marital status within sex)."""
    keys = sorted(set(source) | set(synth_w))
    def group(k):
        return tuple(k[i] for i in group_dims)
    src_tot, w_tot, n_tot = {}, {}, {}
    for k in keys:
        g = group(k)
        src_tot[g] = src_tot.get(g, 0.0) + source.get(k, 0.0)
        w_tot[g] = w_tot.get(g, 0.0) + synth_w.get(k, 0.0)
        n_tot[g] = n_tot.get(g, 0) + synth_n.get(k, 0)
    z = _z_threshold(len(keys), tol.familywise_alpha)
    cells, worst_rel, worst_pp_w, worst_pp_n, worst_z = [], 0.0, 0.0, 0.0, 0.0
    tvd_w, tvd_n, sq = 0.0, 0.0, 0.0
    noise_assessed = True
    for k in keys:
        g = group(k)
        s = source.get(k, 0.0) * scale
        w = synth_w.get(k, 0.0)
        n = synth_n.get(k, 0)
        p = source.get(k, 0.0) / src_tot[g] if src_tot[g] else None
        qw = w / w_tot[g] if w_tot[g] else None
        qn = n / n_tot[g] if n_tot[g] else None
        rel = (w - s) / s if s else (None if w == 0 else math.inf)
        pp_w = 100 * (qw - p) if p is not None and qw is not None else None
        pp_n = 100 * (qn - p) if p is not None and qn is not None else None
        cell_z = None
        if p is not None and qn is not None and n_tot[g] >= tol.min_group_records_for_noise_test and 0 < p < 1:
            cell_z = (qn - p) / math.sqrt(p * (1 - p) / n_tot[g])
            worst_z = max(worst_z, abs(cell_z))
        elif n_tot[g] < tol.min_group_records_for_noise_test:
            noise_assessed = False
        if rel is not None and math.isfinite(rel):
            worst_rel = max(worst_rel, abs(rel))
        elif rel is not None:
            worst_rel = math.inf
        if pp_w is not None:
            worst_pp_w = max(worst_pp_w, abs(pp_w))
            tvd_w += abs(pp_w) / 100
        if pp_n is not None:
            worst_pp_n = max(worst_pp_n, abs(pp_n))
            tvd_n += abs(pp_n) / 100
        sq += (w - s) ** 2
        cells.append({"cell": list(k), "source_count": s, "synthetic_weighted_count": w, "synthetic_records": n,
                      "source_share": p, "synthetic_share": qw, "record_share": qn,
                      "absolute_error": w - s, "relative_error": rel, "pp_error": pp_w, "record_pp_error": pp_n,
                      "record_z": cell_z})
    groups = max(len(src_tot), 1)
    mean_cell = math.fsum(source.get(k, 0.0) * scale for k in keys) / max(len(keys), 1)
    srmse = math.sqrt(sq / max(len(keys), 1)) / mean_cell if mean_cell else None
    p_all = [source.get(k, 0.0) for k in keys]
    q_all = [synth_w.get(k, 0.0) for k in keys]
    ps, qs = math.fsum(p_all), math.fsum(q_all)
    jsd = _jsd([x / ps for x in p_all], [x / qs for x in q_all]) if ps and qs else None
    if calibrated:
        weighted_status = "fit_by_construction" if worst_rel <= tol.calibration_relative else "calibration_gap"
    else:
        weighted_status = "not_calibrated"
    if not noise_assessed and worst_z == 0.0:
        record_status = "not_assessed_small_sample"
    else:
        record_status = "within_sampling_noise" if worst_z <= z else "outside_sampling_noise"
    return {
        "table_id": table_id, "cells": cells, "cell_count": len(keys), "groups": groups,
        "summary": {"max_relative_error": worst_rel if math.isfinite(worst_rel) else None,
                    "max_abs_pp_error_weighted": worst_pp_w, "max_abs_pp_error_records": worst_pp_n,
                    "tvd_weighted": tvd_w / groups, "tvd_records": tvd_n / groups, "jsd_weighted": jsd, "srmse_weighted": srmse,
                    "max_abs_record_z": worst_z, "record_z_threshold": z},
        "calibrated": calibrated, "weighted_status": weighted_status, "record_status": record_status,
    }


def validate(columns: dict, manifest: dict, store: ControlStore, tol: ValidationTolerances | None = None) -> dict:
    tol = tol or ValidationTolerances()
    profiles = manifest["profiles"]
    # Design weights alone reproduce the root table; raking adds every other margin it was given.
    calibrated_tables = {c["province_code"]: set(c["margins"]) if c.get("calibrated") else {"population_age_sex"}
                         for c in manifest["calibration"]}
    dropped = {c["province_code"]: {d["margin"]: d for d in c.get("margins_not_calibrated", [])} for c in manifest["calibration"]}
    collapsed = {a["province_code"]: a.get("collapsed_cells") or [] for a in manifest["allocation"]["provinces"]}
    by_province: dict[str, list[int]] = {}
    for i, code in enumerate(columns["province_code"]):
        by_province.setdefault(code, []).append(i)
    scopes, national_acc = [], {}
    for code, idx in sorted(by_province.items()):
        p = geo.province(code)
        prof = profiles[f"prov-{code}"]
        tables = []
        root_sel = store.best("population_age_sex", p, manifest["reference_year"])
        root_fit = _table_fit("population_age_sex", root_sel, columns, idx, None,
                              "population_age_sex" in calibrated_tables.get(code, set()), tol, national_acc, prof)
        if collapsed.get(code):
            merged = collapsed[code]
            root_fit["notes"].append(
                f"{len(merged)} age × sex cell(s) received no record at this size and their population was merged into the nearest "
                f"band of the same sex (e.g. {', '.join(' '.join(c['cell']) for c in merged[:3])}); those cells cannot match TÜİK, "
                "the province total does.")
        tables.append(root_fit)
        for field_name, field in prof["fields"].items():
            tid = field.get("table_id")
            if not tid or tid == "population_age_sex" or field.get("evidence") == "UNAVAILABLE":
                continue
            sel = store.best(tid, p, manifest["reference_year"])
            if sel is None:
                continue
            if sel.geo_level != "province":
                tables.append({"table_id": tid, "attribute": field_name, "status": "not_validated_regional_source",
                               "detail": f"Source is published for {sel.geo_level} {sel.geo_code}; no province-level control exists."})
                continue
            fit = _table_fit(tid, sel, columns, idx, field_name, tid in calibrated_tables.get(code, set()), tol, national_acc, prof)
            if tid in dropped.get(code, {}):
                fit["calibration_note"] = dropped[code][tid]["reason"]
                fit["notes"].insert(0, dropped[code][tid]["reason"])
                national_acc[tid]["dropped"].append(code)
            tables.append(fit)
        unavailable = [{"field": f, "reason": v.get("reason")} for f, v in prof["fields"].items() if v.get("evidence") == "UNAVAILABLE"]
        consistency = _cross_source(store, p, manifest["reference_year"], root_sel)
        scopes.append({"scope": "province", "province_code": code, "province_name": p.name, "records": len(idx),
                       "tables": tables, "fields_without_source": unavailable, "cross_source_checks": consistency})
    national = []
    for tid, acc in sorted(national_acc.items()):
        n_prov, n_cal = len(acc["provinces"]), acc["calibrated_count"]
        fit = _compare(tid, acc["source"], acc["w"], acc["n"], acc["group_dims"], n_cal == n_prov, tol)
        if 0 < n_cal < n_prov:
            fit["weighted_status"] = "partially_calibrated"
        notes = []
        if acc["dropped"]:
            names = ", ".join(f"{geo.province(c).name} ({c})" for c in sorted(acc["dropped"]))
            notes.append(f"Not imposed on the weights in {len(acc['dropped'])} of {n_prov} provinces ({names}): with their few records "
                         "raking did not converge, or only with weights outside the accepted range, so their weighted counts follow "
                         "the drawn records only (see each province).")
        if acc["empty"]:
            notes.append(f"{len(acc['empty'])} of {n_prov} provinces have cells that received no record at this size; their population "
                         "is redistributed within the parent group (root table: merged into the nearest age band), so those cells "
                         "cannot match the source.")
        # Zero scales mark a province with no record of a sex in the universe (small builds): excluded from the range.
        positive = [x for x in acc["scales"] if x > 0]
        if positive:
            lo, hi = min(positive), max(positive)
            if max(abs(lo - 1), abs(hi - 1)) > 1e-6:
                notes.append(f"The source table's universe differs from the root population: per province and sex its total is "
                             f"{100 * (1 / hi - 1):+.2f}% to {100 * (1 / lo - 1):+.2f}% of the root's {acc['min_age']}+ population. "
                             "Source counts are scaled to the root population per province and sex (as in generation), so this "
                             "table checks the shares within sex, not the source's absolute counts.")
        if len(positive) < len(acc["scales"]):
            notes.append(f"{len(acc['scales']) - len(positive)} province × sex group(s) have no record in this table's universe at "
                         "this size; the source/root difference is undefined there and is not reported.")
        fit.update(attribute=acc["attribute"], provinces=sorted(acc["provinces"]), provinces_not_calibrated=sorted(acc["dropped"]),
                   notes=notes, note=f"Sum over the {n_prov} province(s) that have this table at province level.")
        national.append(fit)
    constraint_results = check_records(columns, profiles)
    return {
        "method_version": METHOD_VERSION,
        "population_id": manifest["population_id"],
        "evidence_type": "source_fit",
        "statement": "Source-fit validation: does the synthetic population reproduce the official tables it was built from? "
                     "Passing it does not show that AI personas behave like real people; behavioural validation is separate.",
        "tolerances": asdict(tol), "tolerance_justification": tol.justification(),
        "national": {"scope": "covered_provinces", "province_count": len(by_province),
                     "province_reference_count": len(geo.PROVINCES), "tables": national,
                     "note": ("Records were oversampled in small provinces (min_records_per_province = "
                              f"{manifest['config'].get('min_records_per_province')}), so national RECORD shares are not "
                              "expected to follow the source; judge national fit by the weighted counts."
                              if manifest["config"].get("min_records_per_province") else None)},
        "provinces": scopes,
        "constraints": constraint_results,
        "constraint_violations": sum(c["violations"] for c in constraint_results),
        "weights": manifest["weights"],
        "calibration": manifest["calibration"],
        "not_validated": ["Held-out tables (none is selected or loaded).",
                          "Behavioural realism of AI responses (outside source-fit validation)."],
    }


def _table_fit(tid, sel, columns, idx, attribute, calibrated, tol, national_acc, profile) -> dict:
    kind = TABLE_KINDS[sel.meta.kind]
    dims = kind.dims
    min_age = sel.meta.universe_min_age
    source = sel.counts()
    synth_w, synth_n = {}, {}
    excluded_unavailable = 0
    for i in idx:
        if columns["age"][i] < min_age:
            continue
        value = columns[attribute][i] if attribute else None
        if attribute and value in (None, NOT_APPLICABLE):
            excluded_unavailable += 1
            continue
        parts = {"age_group": columns["age_group"][i], "sex": columns["sex"][i], "category": value}
        key = tuple(parts[d] for d in dims)
        synth_w[key] = synth_w.get(key, 0.0) + columns["population_weight"][i]
        synth_n[key] = synth_n.get(key, 0) + 1
    group_dims = [j for j, d in enumerate(dims) if d != "category"] if attribute else []
    # The source universe may differ from the root's (it may start inside a band, e.g. 6+, or cover a different
    # population, e.g. education excluding most foreign nationals): weighted synthetic counts are compared with the table
    # scaled to the root's universe population, per sex where the table has a sex dimension, exactly as in calibration.
    # Within-sex shares are unchanged by the scale; the scales are reported.
    scale, by_sex = 1.0, None
    if attribute:
        in_universe = [i for i in idx if columns["age"][i] >= min_age]
        root_universe = math.fsum(columns["population_weight"][i] for i in in_universe)
        total = math.fsum(source.values())
        scale = root_universe / total if total else 1.0
        if "sex" in dims:
            k_sex = dims.index("sex")
            by_sex = {}
            for sex in VOCABULARIES["sex"].codes:
                root_s = math.fsum(columns["population_weight"][i] for i in in_universe if columns["sex"][i] == sex)
                total_s = math.fsum(v for k, v in source.items() if k[k_sex] == sex)
                by_sex[sex] = root_s / total_s if total_s else 1.0
            source = {k: v * by_sex[k[k_sex]] for k, v in source.items()}
        else:
            source = {k: v * scale for k, v in source.items()}
    fit = _compare(tid, source, synth_w, synth_n, group_dims, calibrated, tol)
    fit.update(attribute=attribute, source={"geo_level": sel.geo_level, "geo_code": sel.geo_code, "year": sel.year,
                                            "source_ids": sel.source_ids, "universe_min_age": min_age,
                                            "universe_note": sel.meta.universe_note},
               source_to_population_scale=scale, source_to_population_scale_by_sex=by_sex,
               records_without_value=excluded_unavailable,
               non_observed_cells=[{"cell": [r.sex, r.age_group, r.category], "value_status": r.value_status}
                                   for r in sel.rows if r.value_status != ValueStatus.OBSERVED])
    notes = []
    empty = [c for c in fit["cells"] if c["synthetic_records"] == 0 and c["source_count"] > 0]
    if empty and attribute:
        notes.append(f"{len(empty)} cell(s) received no record at this size (e.g. {', '.join(' '.join(c['cell']) for c in empty[:3])}); "
                     "their population is redistributed within the parent group, so these cells cannot match the source.")
    scales = list(by_sex.values()) if by_sex else ([scale] if attribute else [])

    def _diff(x: float) -> str:
        # A zero scale means the province has no record of that sex in the table's universe at this size (small builds):
        # the source/root difference is undefined there, so it is stated instead of divided by zero.
        return f"{100 * (1 / x - 1):+.2f}%" if x > 0 else "no records at this size"

    if any(abs(x - 1) > 1e-6 for x in scales):
        parts = ", ".join(f"{s} {_diff(x)}" for s, x in by_sex.items()) if by_sex else _diff(scale)
        notes.append(f"The source total differs from the root's {min_age}+ population ({parts}; universe: {sel.meta.universe_note}). "
                     "The source distribution is scaled to the root population per sex, as in generation, so this table checks "
                     "shares within sex, not the source's absolute counts.")
    fit["notes"] = notes
    if attribute:
        fit["evidence"] = (
            profile.get("fields", {}).get(attribute, {}).get("evidence", "HELD_OUT")
            if isinstance(profile, dict)
            else "HELD_OUT"
        )
    acc = national_acc.setdefault(tid, {"source": {}, "w": {}, "n": {}, "group_dims": group_dims, "calibrated_count": 0,
                                        "attribute": attribute, "provinces": set(), "dropped": [], "empty": [], "scales": [],
                                        "min_age": min_age})
    acc["calibrated_count"] += 1 if calibrated else 0
    acc["provinces"].add(sel.geo_code)
    if empty:
        acc["empty"].append(sel.geo_code)
    acc["scales"].extend(scales)
    for k, v in source.items():  # already scaled to the root universe
        acc["source"][k] = acc["source"].get(k, 0.0) + v
    for k, v in synth_w.items():
        acc["w"][k] = acc["w"].get(k, 0.0) + v
    for k, v in synth_n.items():
        acc["n"][k] = acc["n"].get(k, 0) + v
    return fit


def _cross_source(store: ControlStore, p: geo.Province, year: int, root_sel) -> list[dict]:
    checks = []
    if root_sel is None:
        return checks
    root_total = math.fsum(root_sel.counts().values())
    by_sex = {s: math.fsum(v for k, v in root_sel.counts().items() if k[1] == s) for s in VOCABULARIES["sex"].codes}
    expected_by_id = {"total_population": root_total, "female_population": by_sex["female"], "male_population": by_sex["male"],
                      # the package's own totals: T30 total population and the T16 aggregate rows (never summed into cells)
                      "population_total_and_growth_total_population": root_total,
                      "population_by_age_sex_pop_age_total_total": root_total,
                      "population_by_age_sex_pop_age_total_female": by_sex["female"],
                      "population_by_age_sex_pop_age_total_male": by_sex["male"]}
    for row in store.context_for(p):
        if row.geo_level != "province" or row.year != root_sel.year or row.value is None or row.is_projection:
            continue
        expected = expected_by_id.get(row.indicator_id)
        if expected is None:
            continue
        checks.append({"name": f"root_vs_{row.indicator_id}", "year": row.year, "root_table": expected, "context": row.value,
                       "difference": expected - row.value, "passed": abs(expected - row.value) < 0.5,
                       "detail": f"Age × sex table total vs {row.label_en} from {row.source_ref}"})
    return checks


def validate_heldout_tables(
    columns: dict,
    manifest: dict,
    store: ControlStore,
    tol: ValidationTolerances | None = None,
    *,
    target_reference_year: int | None = None,
    province_codes: list[str] | None = None,
) -> dict:
    """Validate synthetic records against genuinely uncalibrated or cross-year held-out control tables."""
    tol = tol or ValidationTolerances()
    profiles = manifest.get("profiles", {})
    base_ref_year = manifest["reference_year"]
    eval_year = target_reference_year if target_reference_year is not None else base_ref_year
    cross_year = eval_year != base_ref_year

    calibrated_tables = {
        c["province_code"]: set(c.get("margins", [])) if c.get("calibrated") else {"population_age_sex"}
        for c in manifest.get("calibration", [])
    }
    dropped = {
        c["province_code"]: {d["margin"]: d for d in c.get("margins_not_calibrated", [])}
        for c in manifest.get("calibration", [])
    }

    by_province: dict[str, list[int]] = {}
    for i, code in enumerate(columns["province_code"]):
        if province_codes and code not in province_codes:
            continue
        by_province.setdefault(code, []).append(i)

    scopes, heldout_acc = [], {}
    for code, idx in sorted(by_province.items()):
        p = geo.province(code)
        prof = profiles.get(f"prov-{code}", {})
        cal_for_prov = set() if cross_year else calibrated_tables.get(code, set())
        dropped_for_prov = dropped.get(code, {})
        tables = []

        for tid, meta in sorted(store.tables.items()):
            # Only tables excluded from raking (or from a held-out future year) qualify
            is_dropped = tid in dropped_for_prov
            if tid in cal_for_prov and not is_dropped:
                continue
            sel = store.best(tid, p, eval_year)
            if sel is None or sel.geo_level != "province":
                continue
            if target_reference_year is not None and sel.year != eval_year:
                continue
            kind = TABLE_KINDS.get(meta.kind)
            if kind is None:
                continue
            fit = _table_fit(tid, sel, columns, idx, kind.attribute, False, tol, heldout_acc, prof)
            fit["heldout_reason"] = (
                f"cross_year_evaluation ({base_ref_year}->{eval_year})"
                if cross_year
                else ("dropped_from_raking" if is_dropped else "excluded_from_calibration_margins")
            )
            tables.append(fit)

        scopes.append({
            "scope": "province",
            "province_code": code,
            "province_name": p.name,
            "records": len(idx),
            "tables": tables,
        })

    national = []
    tvd_vals: list[float] = []
    jsd_vals: list[float] = []
    srmse_vals: list[float] = []
    for tid, acc in sorted(heldout_acc.items()):
        fit = _compare(tid, acc["source"], acc["w"], acc["n"], acc["group_dims"], False, tol)
        fit.update(
            attribute=acc["attribute"],
            provinces=sorted(acc["provinces"]),
            heldout_mode="cross_year_heldout" if cross_year else "uncalibrated_margins_heldout",
        )
        summary_s = fit["summary"]
        if summary_s.get("tvd_weighted") is not None:
            tvd_vals.append(float(summary_s["tvd_weighted"]))
        if summary_s.get("jsd_weighted") is not None:
            jsd_vals.append(float(summary_s["jsd_weighted"]))
        if summary_s.get("srmse_weighted") is not None:
            srmse_vals.append(float(summary_s["srmse_weighted"]))
        national.append(fit)

    return {
        "population_id": manifest.get("population_id"),
        "base_reference_year": base_ref_year,
        "evaluation_year": eval_year,
        "evaluation_mode": "cross_year_heldout" if cross_year else "uncalibrated_margins_heldout",
        "heldout_table_count": len(national),
        "summary": {
            "mean_tvd_weighted": round(math.fsum(tvd_vals) / len(tvd_vals), 6) if tvd_vals else None,
            "mean_jsd_weighted": round(math.fsum(jsd_vals) / len(jsd_vals), 6) if jsd_vals else None,
            "mean_srmse_weighted": round(math.fsum(srmse_vals) / len(srmse_vals), 6) if srmse_vals else None,
        },
        "national_tables": national,
        "provinces": scopes,
    }


def summarize(report: dict) -> dict:
    """Small summary for listings and the dashboard."""
    statuses = {}
    for scope in report["provinces"]:
        for t in scope["tables"]:
            for key in ("weighted_status", "record_status", "status"):
                if key in t:
                    statuses[t[key]] = statuses.get(t[key], 0) + 1
    return {"constraint_violations": report["constraint_violations"], "status_counts": statuses,
            "provinces": len(report["provinces"]),
            "margins_not_calibrated": sum(len(c.get("margins_not_calibrated", [])) for c in report.get("calibration", []))}


def validate_socioeconomic_and_household_joints(
    columns: dict[str, list],
    manifest: dict,
    *,
    store: ControlStore | None = None,
    tuik_package_dir: str | None = None,
    eurostat_raw_dir: str | None = None,
    eval_year: int = 2025,
) -> dict:
    """Comprehensive joint-distribution, working-age employment, copula, and IPU household consistency validator.

    Evaluates:
    1. Held-out official 3-way ``age × sex × labour_status`` and 4-way ``age × sex × ISCED × labour_status`` TVDs
       against Eurostat/TÜİK HLFS (``eval_year``, strictly held out from calibration year 2023);
    2. Provincial HLFS 15+ employment & unemployment rate fit across all covered provinces in ``store``;
    3. Working-age (26–64) employment distribution & ``socioeconomic.py`` non-collapse verification;
    4. Multivariate Spearman rank-correlation recovery against empirical Turkish WVS Wave 7 + EBRD LiTS IV copula;
    5. Household ``type × size`` joint TVD, provincial composition/size TVDs, IPU convergence, and hard kinship
       invariants (0 minors alone, 0 spousal age gaps >25y, 0 parent-child age gaps <15y, 0 structural zeros).
    """
    from collections import Counter
    from pathlib import Path

    import numpy as np

    from societytwin.config import REPO_ROOT_DEFAULT
    from societytwin.empirical.copula_calibration import (
        _normal_score_age,
        _normal_score_education,
        _normal_score_employment,
        _normal_score_hh_size,
        _spearman_matrix,
        fit_socioeconomic_joint_copula,
    )
    from societytwin.enrichment.socioeconomic import enrich_population_socioeconomic
    from societytwin.households.linked_synthesis import synthesize_linked_households
    from societytwin.national.generator import _provincial_hlfs_rates
    from societytwin.survey.report import population_metrics
    from societytwin.validation.dependencies import NATIONAL_HOUSEHOLD_TYPE_SIZE_2025

    n = len(columns["synthetic_id"])
    seed = int(manifest.get("seed", 42))
    ref_year = int(manifest.get("reference_year", eval_year))
    t_dir = Path(tuik_package_dir) if tuik_package_dir else (REPO_ROOT_DEFAULT / "data" / "raw" / "tuik_package")
    if not t_dir.is_dir():
        t_dir = REPO_ROOT_DEFAULT / "tuik_province_data"
    e_dir = Path(eurostat_raw_dir) if eurostat_raw_dir else (REPO_ROOT_DEFAULT / "data" / "raw" / "eurostat")

    # 1. Held-out Eurostat 3-way & 4-way joints (marital, education, labour)
    heldout_eurostat = population_metrics(columns, e_dir, {}, str(eval_year)) if e_dir.is_dir() else {}

    # 2. Provincial HLFS rate recovery across covered provinces
    prov_hlfs_tvds: list[float] = []
    if store is not None and any(x is not None for x in columns["labour_status"]):
        by_prov: dict[str, list[int]] = {}
        for i, c in enumerate(columns["province_code"]):
            if columns["age"][i] >= 15 and columns["labour_status"][i] in ("employed", "unemployed", "not_in_labour_force"):
                by_prov.setdefault(c, []).append(i)
        for code, idxs in sorted(by_prov.items()):
            if len(idxs) < 25:
                continue
            ctx = _provincial_hlfs_rates(store, geo.province(code), ref_year)
            if ctx is None:
                continue
            w_tot = math.fsum(columns["population_weight"][i] for i in idxs)
            if w_tot <= 0:
                continue
            syn_s = tuple(
                math.fsum(columns["population_weight"][i] for i in idxs if columns["labour_status"][i] == k) / w_tot
                for k in ("employed", "unemployed", "not_in_labour_force")
            )
            ref_s = ctx["shares"]
            prov_hlfs_tvds.append(0.5 * sum(abs(a - b) for a, b in zip(syn_s, ref_s)))

    # 3. Working-age (26-64) employment & socioeconomic enrichment audit + Copula correlation recovery
    records = [{k: columns[k][i] for k in columns} for i in range(n)]
    enriched = enrich_population_socioeconomic(records, t_dir if t_dir.is_dir() else None, reference_year=ref_year, seed=seed)
    adults_26_64 = [r for r in enriched if 26 <= int(r["age"]) <= 64]
    occ_counts = Counter(r["occupation_or_student_status"] for r in adults_26_64)
    n_26_64 = max(1, len(adults_26_64))
    working_age_shares = {k: round(occ_counts[k] / n_26_64, 4) for k in ("employed", "unemployed", "not_in_labour_force")}

    adults_18 = [r for r in enriched if int(r["age"]) >= 18]
    copula_mae: float | None = None
    edu_inc_rho: float | None = None
    emp_inc_rho: float | None = None
    if len(adults_18) >= 50:
        sim_mat = np.asarray(
            [
                (
                    _normal_score_age(r["age"]),
                    _normal_score_education(r.get("education_level")),
                    _normal_score_employment(r.get("labour_status")),
                    _normal_score_hh_size(r.get("household_size")),
                    float(r["income_quintile"]),
                )
                for r in adults_18
            ],
            dtype=np.float64,
        )
        sim_sp = _spearman_matrix(sim_mat)
        ref_cop = fit_socioeconomic_joint_copula(str(REPO_ROOT_DEFAULT))
        ref_sp = np.asarray(ref_cop["spearman_matrix"], dtype=np.float64)
        inc_mae = float(np.mean(np.abs(sim_sp[4, :4] - ref_sp[4, :4])))
        copula_mae = round(inc_mae, 4)
        edu_inc_rho = round(float(sim_sp[1, 4]), 4)
        emp_inc_rho = round(float(sim_sp[2, 4]), 4)

    # 4. IPU Linked Household & Person-Household Consistency Audit
    hh_synth = synthesize_linked_households(records, tuik_package_dir=t_dir if t_dir.is_dir() else None, reference_year=ref_year, seed=seed)
    hhs = hh_synth["households"]
    member_ids = [m["synthetic_id"] for h in hhs for m in h["members"]]
    bijection_ok = len(member_ids) == n and set(member_ids) == set(columns["synthetic_id"])
    size_matches_roster = all(h["household_size"] == len(h["members"]) for h in hhs)

    # Structural zero check & 2D type × size conditional TVD against NATIONAL_HOUSEHOLD_TYPE_SIZE_2025
    structural_violations = 0
    by_type_sz: dict[str, dict[str, float]] = {t: {} for t in NATIONAL_HOUSEHOLD_TYPE_SIZE_2025}
    for h in hhs:
        ct = h["canonical_household_type"]
        sz = h["household_size"]
        sb = "7+" if sz >= 7 else str(sz)
        hw = float(h.get("household_weight", 1.0))
        if (ct == "one_person" and sz != 1) or (ct in ("nuclear_family", "non_family_multi_person") and sz < 2) or (ct == "extended_family" and sz < 3):
            structural_violations += 1
        if ct in by_type_sz:
            by_type_sz[ct][sb] = by_type_sz[ct].get(sb, 0.0) + hw

    type_cond_tvds: dict[str, float] = {}
    for ct, ref_d in NATIONAL_HOUSEHOLD_TYPE_SIZE_2025.items():
        tot_ct = sum(by_type_sz[ct].values())
        if tot_ct > 0:
            type_cond_tvds[ct] = round(
                0.5 * sum(abs((by_type_sz[ct].get(sb, 0.0) / tot_ct) - p_ref) for sb, p_ref in ref_d.items()),
                4,
            )

    ipu_type_tvds = [rep["household_type_tvd_weighted"] for rep in hh_synth["ipu_diagnostics"].values()]
    ipu_size_tvds = [rep["household_size_tvd_weighted"] for rep in hh_synth["ipu_diagnostics"].values()]
    ipu_person_tvds = [rep["person_age_sex_tvd_weighted"] for rep in hh_synth["ipu_diagnostics"].values()]

    return {
        "population_id": manifest.get("population_id"),
        "evaluation_year": eval_year,
        "heldout_eurostat_joints": {
            "marital_by_age_tvd": heldout_eurostat.get("marital_by_age", {}).get("weighted_tvd"),
            "education_by_age_tvd": heldout_eurostat.get("education_by_age", {}).get("mean_tvd"),
            "education_by_age_level_adjusted_tvd": heldout_eurostat.get("education_by_age", {}).get("level_adjusted_mean_tvd"),
            "labour_3way_age_sex_tvd": heldout_eurostat.get("labour_by_age", {}).get("weighted_tvd_3way_age_sex_labour"),
            "labour_4way_age_sex_isced_tvd": heldout_eurostat.get("labour_by_age", {}).get("weighted_tvd_4way_age_sex_isced_labour"),
        },
        "provincial_hlfs_fit": {
            "evaluated_provinces": len(prov_hlfs_tvds),
            "mean_tvd_weighted": round(float(np.mean(prov_hlfs_tvds)), 5) if prov_hlfs_tvds else None,
            "max_tvd_weighted": round(float(np.max(prov_hlfs_tvds)), 5) if prov_hlfs_tvds else None,
        },
        "working_age_26_64_audit": {
            "records_26_64": len(adults_26_64),
            "shares": working_age_shares,
            "misclassification_collapse_detected": working_age_shares["employed"] < 0.25,
        },
        "socioeconomic_copula_audit": {
            "income_predictor_spearman_mae": copula_mae,
            "education_income_spearman": edu_inc_rho,
            "employment_income_spearman": emp_inc_rho,
        },
        "ipu_household_consistency_audit": {
            "total_households": hh_synth["total_households"],
            "mean_household_size_records": hh_synth["mean_household_size"],
            "mean_household_size_weighted": hh_synth["weighted_mean_household_size"],
            "resident_roster_bijection": bijection_ok,
            "size_matches_roster_count": size_matches_roster,
            "minors_living_alone": hh_synth["minors_living_alone"],
            "spousal_age_gap_violations_over_25y": hh_synth["spousal_age_gap_violations_over_25y"],
            "parent_child_age_gap_violations_under_15y": hh_synth["parent_child_age_gap_violations_under_15y"],
            "structural_zero_violations": structural_violations,
            "mean_ipu_household_type_tvd_weighted": round(float(np.mean(ipu_type_tvds)), 5) if ipu_type_tvds else None,
            "mean_ipu_household_size_tvd_weighted": round(float(np.mean(ipu_size_tvds)), 5) if ipu_size_tvds else None,
            "mean_ipu_person_age_sex_tvd_weighted": round(float(np.mean(ipu_person_tvds)), 5) if ipu_person_tvds else None,
            "conditional_size_given_type_tvd_vs_national_2025": type_cond_tvds,
        },
    }
