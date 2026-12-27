"""Accuracy and validation report: population fidelity, survey-response accuracy, baselines and the hybrid estimator.

``build_report`` regenerates populations in memory with the production generator (flat seed = former behaviour, and
national age seeds = current behaviour), evaluates them under identical conditions, and returns one JSON document with
an explicit evidence label on every block:

* ``measured``: computed here from official data and the production code;
* ``hypothetical_simulation``: persona responses simulated from a stated assumption (e.g. an oracle that answers from
  the true distribution); shows what an estimator COULD achieve, never what AI personas DO achieve;
* ``stub_placeholder``: the offline stub backend (a hash, not a model);
* ``unavailable``: not measurable with the data or resources present (stated with the reason).

Data roles (no leakage): the age seed uses calibration year 2023 only; Eurostat 2024 is development; Eurostat 2025 and
the TÜİK province indicators (mean age at first marriage, mean years of schooling) are final evaluation. The survey
benchmark keeps 2013 service items for development, 2013 happiness for final test, and 2015 items reserved untouched.
"""

from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from societytwin.common import utc_now
from societytwin.national import age_seeds as seeds_mod
from societytwin.national.cohorts import CohortSampleRequest, draw
from societytwin.national.generator import GenerationConfig, generate
from societytwin.national.vocab import AGE_GROUPS
from societytwin.survey import benchmarks as bm
from societytwin.survey import estimator as est
from societytwin.survey.metrics import METRIC_DEFINITIONS, cramers_v, distribution_metrics, pearson, spearman

REPORT_VERSION = "accuracy-report-1"
MARITAL = ("never_married", "married", "divorced", "widowed")
LABOUR = ("employed", "unemployed", "not_in_labour_force")
ISCED = ("ED0-2", "ED3_4", "ED5-8")
EVAL_DATASETS = ("demo_pjanmarsta", "edat_lfse_03", "lfsa_pganws", "lfsa_egaed", "lfsa_agaed")
EDU_AGE = {"20-24": ["20-24"], "25-29": ["25-29"], "30-34": ["30-34"], "35-44": ["35-39", "40-44"],
           "45-54": ["45-49", "50-54"], "55-64": ["55-59", "60-64"]}
YEARS_OF_SCHOOLING = {"illiterate": 0, "literate_no_diploma": 2, "primary": 5, "basic_8yr": 8, "lower_secondary": 8,
                      "upper_secondary": 12, "higher_education": 15, "masters": 17.5, "doctorate": 21}
TARGETS = {"marital_tvd": 0.05, "education_tvd": 0.05, "labour_tvd": 0.05, "impossible_personas": 0, "survey_mae_pp": 3.0,
           "province_survey_tvd": 0.05}


# ------------------------------------------------------------------------------------------------ evaluation data
def download_evaluation_data(raw_dir: Path) -> dict:
    """Public Eurostat tables used ONLY for evaluation (development 2024, final 2025)."""
    import hashlib
    import urllib.request

    raw_dir.mkdir(parents=True, exist_ok=True)
    out = {}
    for ds in EVAL_DATASETS:
        req = urllib.request.Request(seeds_mod.EUROSTAT_API.format(dataset=ds, since=2018), headers={"User-Agent": "societytwin"})
        with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - fixed https host
            body = r.read()
        (raw_dir / f"{ds}_TR.json").write_bytes(body)
        out[ds] = hashlib.sha256(body).hexdigest()
    return out


def _load(raw_dir: Path, ds: str):
    path = raw_dir / f"{ds}_TR.json"
    if not path.is_file():
        return None
    return seeds_mod._jsonstat(json.loads(path.read_bytes()))


def eurostat_marital_bands(raw_dir: Path, year: str) -> dict | None:
    got = _load(raw_dir, "demo_pjanmarsta")
    if got is None:
        return None
    dims, vals = got
    pos = {k: i for i, k in enumerate(dims)}
    code = {"SIN": "never_married", "MAR": "married", "DIV": "divorced", "WID": "widowed"}
    out: dict = defaultdict(lambda: dict.fromkeys(MARITAL, 0.0))
    single: dict = defaultdict(lambda: dict.fromkeys(MARITAL, 0.0))
    for key, v in vals.items():
        if key[pos["time"]] != year or key[pos["sex"]] not in ("M", "F") or key[pos["marsta"]] not in code:
            continue
        a = key[pos["age"]]
        age = 90 if a == "Y_OPEN" else (int(a[1:]) if a[1:].isdigit() else None)
        if age is None or age < 15:
            continue
        age = min(age, 90)
        band = "90+" if age >= 90 else f"{age // 5 * 5}-{age // 5 * 5 + 4}"
        sex = {"M": "male", "F": "female"}[key[pos["sex"]]]
        out[(sex, band)][code[key[pos["marsta"]]]] += v
        single[(sex, age)][code[key[pos["marsta"]]]] += v
    return {"bands": dict(out), "single": dict(single)}


def eurostat_education(raw_dir: Path, year: str) -> dict | None:
    got = _load(raw_dir, "edat_lfse_03")
    if got is None:
        return None
    dims, vals = got
    pos = {k: i for i, k in enumerate(dims)}
    out: dict = defaultdict(dict)
    for key, v in vals.items():
        if key[pos["time"]] != year or key[pos["sex"]] not in ("M", "F") or key[pos["isced11"]] not in ISCED:
            continue
        out[({"M": "male", "F": "female"}[key[pos["sex"]]], key[pos["age"]][1:])][key[pos["isced11"]]] = v
    return dict(out)


def eurostat_labour(raw_dir: Path, year: str) -> dict | None:
    """Held-out Eurostat/TÜİK HLFS 3-way (sex × age_band) and 4-way (sex × age_band × ISCED) labour distributions."""
    got_w = _load(raw_dir, "lfsa_pganws")
    if got_w is None:
        return None
    dims_w, vals_w = got_w

    def _ws(sex: str, age_code: str, ws: str) -> float:
        key = {"freq": "A", "unit": "THS_PER", "sex": sex, "citizen": "TOTAL", "age": age_code, "wstatus": ws,
               "geo": "TR", "time": year}
        v = vals_w.get(tuple(key[d] for d in dims_w))
        return max(float(v), 0.0) if v is not None else 0.0

    by_sex_age: dict[tuple[str, str], dict[str, float]] = {}
    for code, sex in seeds_mod.SEX_CODES.items():
        for band in seeds_mod.LABOUR_BANDS:
            age_code = "Y_GE75" if band == "75+" else f"Y{band}"
            pop = _ws(code, age_code, "POP")
            emp = min(pop, _ws(code, age_code, "EMP"))
            ina = min(max(pop - emp, 0.0), _ws(code, age_code, "INAC"))
            une_obs = _ws(code, age_code, "UNE")
            une = une_obs if une_obs > 0 else max(pop - emp - ina, 0.0)
            if emp + une + ina > 0:
                by_sex_age[(sex, band)] = {"employed": emp, "unemployed": une, "not_in_labour_force": ina}

    by_sex_age_isced: dict[tuple[str, str, str], dict[str, float]] = {}
    got_p = _load(raw_dir, "lfsa_pgaed")
    got_e = _load(raw_dir, "lfsa_egaed")
    got_a = _load(raw_dir, "lfsa_agaed")
    if got_p and got_e and got_a:
        dims_p, vals_p = got_p
        dims_e, vals_e = got_e
        dims_a, vals_a = got_a

        def _ea(vals: dict, dims: list[str], sex: str, age_code: str, isced: str) -> float:
            key = {"freq": "A", "unit": "THS_PER", "sex": sex, "age": age_code, "isced11": isced, "geo": "TR", "time": year}
            v = vals.get(tuple(key[d] for d in dims))
            return max(float(v), 0.0) if v is not None else 0.0

        for code, sex in seeds_mod.SEX_CODES.items():
            for band in seeds_mod.LFS_BANDS:
                for g in ISCED:
                    pop = _ea(vals_p, dims_p, code, f"Y{band}", g)
                    act = min(pop, _ea(vals_a, dims_a, code, f"Y{band}", g))
                    emp = min(act, _ea(vals_e, dims_e, code, f"Y{band}", g))
                    une = max(act - emp, 0.0)
                    ina = max(pop - act, 0.0)
                    if emp + une + ina > 0:
                        by_sex_age_isced[(sex, band, g)] = {"employed": emp, "unemployed": une, "not_in_labour_force": ina}

    return {"by_sex_age": by_sex_age, "by_sex_age_isced": by_sex_age_isced}


# ------------------------------------------------------------------------------------------------ population metrics
def _ipf_rows_cols(table: np.ndarray, rows: np.ndarray, cols: np.ndarray, iters: int = 200) -> np.ndarray:
    t = table.astype(float).copy()
    for _ in range(iters):
        t *= (rows / np.where(t.sum(1) > 0, t.sum(1), 1))[:, None]
        t *= (cols / np.where(t.sum(0) > 0, t.sum(0), 1))[None, :]
    return t


def population_metrics(cols: dict, raw_dir: Path, tuik_indicators: dict, year: str) -> dict:
    out: dict = {"eval_year": year}
    w = cols["population_weight"]
    # held-out marital × age × sex (Eurostat/TÜİK register)
    ref = eurostat_marital_bands(raw_dir, year)
    if ref is None:
        out["marital_by_age"] = {"status": "unavailable", "reason": "demo_pjanmarsta not downloaded (build-age-seeds --download)"}
    else:
        syn: dict = defaultdict(lambda: dict.fromkeys(MARITAL, 0.0))
        for s, b, m, wi in zip(cols["sex"], cols["age_group"], cols["marital_status"], w):
            if m in MARITAL:
                syn[(s, b)][m] += wi
        cells, tot, acc = [], 0.0, defaultdict(float)
        for (s, b), r in sorted(ref["bands"].items(), key=lambda kv: (kv[0][0], AGE_GROUPS.index(kv[0][1]))):
            sv = syn.get((s, b))
            if not sv or sum(sv.values()) <= 0:
                continue
            rv = [r[m] for m in MARITAL]
            met = distribution_metrics(rv, [sv[m] for m in MARITAL])
            n = sum(rv)
            tot += n
            for k, v in met.items():
                acc[k] += n * v
            cells.append({"sex": s, "band": b, "reference": dict(zip(MARITAL, np.round(np.array(rv) / n, 4).tolist())),
                          "synthetic": dict(zip(MARITAL, np.round(np.array([sv[m] for m in MARITAL]) / sum(sv.values()), 4).tolist())),
                          "tvd": met["tvd"]})
        cv = {}
        for sex in ("male", "female"):
            bands = [b for b in AGE_GROUPS[3:] if (sex, b) in ref["bands"]]
            cv[sex] = {"reference": cramers_v([[ref["bands"][(sex, b)][m] for m in MARITAL] for b in bands]),
                       "synthetic": cramers_v([[syn[(sex, b)][m] for m in MARITAL] for b in bands])}
        out["marital_by_age"] = {"status": "measured", "source": f"Eurostat demo_pjanmarsta {year} (TÜİK ADNKS)",
                                 **{f"weighted_{k}": v / tot for k, v in acc.items()}, "cramers_v_age_marital": cv,
                                 "cells": cells}
        # implausible / impossible persona cards (adults)
        adults = zero = low1 = low01 = 0
        for s, a, m in zip(cols["sex"], cols["age"], cols["marital_status"]):
            if a < 18 or m not in MARITAL:
                continue
            c = ref["single"].get((s, min(a, 90)))
            if not c:
                continue
            share = c[m] / sum(c.values())
            adults += 1
            zero += share == 0
            low1 += share < 0.01
            low01 += share < 0.001
        out["persona_plausibility"] = {"status": "measured", "adult_records": adults,
                                       "impossible_register_zero_cells": zero, "share_below_1pct": low1 / max(adults, 1),
                                       "share_below_0_1pct": low01 / max(adults, 1),
                                       "definition": "A card is impossible if its (sex, exact age, marital status) cell is empty "
                                                     "in the national register; implausible if it holds < 1% / < 0.1% of that age."}
    # held-out education × age × sex (Eurostat/TÜİK LFS)
    eref = eurostat_education(raw_dir, year)
    if eref is None:
        out["education_by_age"] = {"status": "unavailable", "reason": "edat_lfse_03 not downloaded"}
    else:
        b2g = {b: g for g, bs in EDU_AGE.items() for b in bs}
        syn = defaultdict(lambda: dict.fromkeys(ISCED, 0.0))
        for s, b, e, wi in zip(cols["sex"], cols["age_group"], cols["education_level"], w):
            if b in b2g and e in seeds_mod.EDUCATION_TO_ISCED:
                syn[(s, b2g[b])][seeds_mod.EDUCATION_TO_ISCED[e]] += wi
        raw_cells, adj_cells, source_gap = [], [], {}
        empty_cells = []
        for sex in ("male", "female"):
            ages = [g for g in EDU_AGE if (sex, g) in eref and len(eref[(sex, g)]) == 3]
            # Very small builds can leave an age × sex cell without any record: it cannot be compared and is counted.
            empty_cells += [f"{sex} {g}" for g in ages if sum(syn[(sex, g)].values()) <= 0]
            ages = [g for g in ages if sum(syn[(sex, g)].values()) > 0]
            if not ages:
                continue
            R = np.array([[eref[(sex, g)][i] for i in ISCED] for g in ages], float)
            R = R / R.sum(1, keepdims=True)
            S = np.array([[syn[(sex, g)][i] for i in ISCED] for g in ages], float)
            pop = S.sum(1)
            Rc = R * pop[:, None]                       # reference shares on synthetic age weights
            # level adjustment: give the reference the synthetic (register) group totals, keep its age structure
            Ra = _ipf_rows_cols(Rc, pop, S.sum(0))
            for g, r, ra, s in zip(ages, Rc, Ra, S):
                raw_cells.append({"sex": sex, "age": g, "reference_pct": np.round(100 * r / r.sum(), 1).tolist(),
                                  "synthetic_pct": np.round(100 * s / s.sum(), 1).tolist(),
                                  **distribution_metrics(r, s, ordinal=True)})
                adj_cells.append(distribution_metrics(ra, s, ordinal=True)["tvd"])
            source_gap[sex] = {"lfs_group_shares_pct": np.round(100 * Rc.sum(0) / Rc.sum(), 1).tolist(),
                               "register_group_shares_pct": np.round(100 * S.sum(0) / S.sum(), 1).tolist()}
        if not raw_cells:
            out["education_by_age"] = {"status": "unavailable", "reason": "No age × sex cell has records at this size.",
                                       "cells_without_records": empty_cells}
            return out | _independent(cols, tuik_indicators)
        out["education_by_age"] = {
            "status": "measured", "source": f"Eurostat edat_lfse_03 {year} (TÜİK LFS)", "groups": list(ISCED),
            "cells_without_records": empty_cells,
            "mean_tvd": float(np.mean([c["tvd"] for c in raw_cells])), "max_tvd": float(np.max([c["tvd"] for c in raw_cells])),
            "mean_wasserstein": float(np.mean([c["wasserstein"] for c in raw_cells])),
            "level_adjusted_mean_tvd": float(np.mean(adj_cells)),
            "level_adjustment": ("The LFS (survey, private households) and the TÜİK education register used as province margins "
                                 "disagree on attainment LEVELS at ages 20–64. The adjusted TVD rescales the LFS table to the "
                                 "register's group totals (IPF), isolating the age structure; the raw TVD includes the source gap."),
            "source_gap_20_64": source_gap, "cells": raw_cells}
    # held-out labour_status × age × sex and 4-way labour_status × age × sex × ISCED (Eurostat/TÜİK HLFS)
    lref = eurostat_labour(raw_dir, year)
    has_synth_labour = any(x in LABOUR for x in cols.get("labour_status", ()))
    if lref is None:
        out["labour_by_age"] = {"status": "unavailable", "reason": "lfsa_pganws not downloaded"}
    elif not has_synth_labour:
        out["labour_by_age"] = {"status": "unavailable", "reason": "Population has no synthesized labour_status (unseeded flat build)."}
    else:
        syn_sa: dict = defaultdict(lambda: dict.fromkeys(LABOUR, 0.0))
        syn_sai: dict = defaultdict(lambda: dict.fromkeys(LABOUR, 0.0))
        for s, a, e, ls, wi in zip(cols["sex"], cols["age"], cols["education_level"], cols["labour_status"], w):
            if ls not in LABOUR or a < 15:
                continue
            lband = "75+" if a >= 75 else f"{(a // 5) * 5}-{(a // 5) * 5 + 4}"
            syn_sa[(s, lband)][ls] += wi
            grp = seeds_mod.EDUCATION_TO_ISCED.get(str(e or ""))
            if grp in ISCED and lband in seeds_mod.LFS_BANDS:
                syn_sai[(s, lband, grp)][ls] += wi
        sa_cells, sa_tot, sa_tvd = [], 0.0, 0.0
        for (s, b), r in sorted(lref["by_sex_age"].items()):
            sv = syn_sa.get((s, b))
            if not sv or sum(sv.values()) <= 0:
                continue
            rv = [r[k] for k in LABOUR]
            met = distribution_metrics(rv, [sv[k] for k in LABOUR])
            rn = sum(rv)
            sa_tot += rn
            sa_tvd += rn * met["tvd"]
            sa_cells.append({"sex": s, "band": b, "tvd": met["tvd"]})
        sai_tvds, sai_tot, sai_wt_tvd = [], 0.0, 0.0
        for (s, b, g), r in sorted(lref["by_sex_age_isced"].items()):
            sv = syn_sai.get((s, b, g))
            if not sv or sum(sv.values()) <= 0:
                continue
            rv = [r[k] for k in LABOUR]
            met = distribution_metrics(rv, [sv[k] for k in LABOUR])
            rn = sum(rv)
            sai_tot += rn
            sai_wt_tvd += rn * met["tvd"]
            sai_tvds.append(met["tvd"])
        out["labour_by_age"] = {
            "status": "measured",
            "source": f"Eurostat lfsa_pganws + lfsa_egaed/agaed {year} (TÜİK HLFS, held-out from 2023 seed)",
            "weighted_tvd_3way_age_sex_labour": (sa_tvd / sa_tot) if sa_tot > 0 else None,
            "weighted_tvd_4way_age_sex_isced_labour": (sai_wt_tvd / sai_tot) if sai_tot > 0 else None,
            "mean_tvd_4way_cells": float(np.mean(sai_tvds)) if sai_tvds else None,
            "cells_3way": len(sa_cells),
            "cells_4way": len(sai_tvds),
        }
    return out | _independent(cols, tuik_indicators)


def _independent(cols: dict, tuik_indicators: dict) -> dict:
    w = cols["population_weight"]
    out: dict = {}
    # independent province-level checks (TÜİK; never used in generation)
    acc = defaultdict(lambda: defaultdict(float))
    for p, s, a, b, m, e, wi in zip(cols["province_code"], cols["sex"], cols["age"], cols["age_group"], cols["marital_status"],
                                    cols["education_level"], w):
        d = acc[(p, s)]
        if m in MARITAL and 15 <= a <= 54:
            d[f"n_{b}"] += wi
            d[f"s_{b}"] += wi * (m == "never_married")
        if a >= 25 and e in YEARS_OF_SCHOOLING:
            d["edu_n"] += wi
            d["edu_y"] += wi * YEARS_OF_SCHOOLING[e]
    bands = ["15-19", "20-24", "25-29", "30-34", "35-39", "40-44", "45-49", "50-54"]
    indep = {}
    for sex in ("male", "female"):
        sm, ref_m, ys, ref_y = [], [], [], []
        for (p, s), d in sorted(acc.items()):
            if s != sex or any(d[f"n_{b}"] <= 0 for b in bands):
                continue
            S = {b: d[f"s_{b}"] / d[f"n_{b}"] for b in bands}
            s50 = (S["45-49"] + S["50-54"]) / 2
            mafm = tuik_indicators.get(("mean_age_first_marriage_" + sex, "2025"), {}).get(p)
            if s50 < 1 and mafm is not None:
                sm.append((5 * sum(S[b] for b in bands[:7]) + 15 - 50 * s50) / (1 - s50))
                ref_m.append(mafm)
            mys = tuik_indicators.get(("mean_years_of_schooling_" + sex, "2025"), {}).get(p)
            if d["edu_n"] > 0 and mys is not None:
                ys.append(d["edu_y"] / d["edu_n"])
                ref_y.append(mys)
        sm, ref_m = np.array(sm), np.array(ref_m)
        indep[sex] = {
            "age_at_first_marriage": {"provinces": len(sm), "pearson": pearson(sm, ref_m), "spearman": spearman(sm, ref_m),
                                      "mean_bias_years": float((sm - ref_m).mean()) if len(sm) else None,
                                      "mae_years": float(np.abs(sm - ref_m).mean()) if len(sm) else None},
            "years_of_schooling_25plus": {"provinces": len(ys), "pearson": pearson(ys, ref_y), "spearman": spearman(ys, ref_y)}}
    out["independent_province_checks"] = {
        "status": "measured", "data": indep,
        "method": ("Hajnal singulate mean age at marriage from synthetic never-married shares (15–54) vs TÜİK registered mean "
                   "age at first marriage 2025 (vital statistics; not used in generation). Mean years of schooling (25+) "
                   "uses ASSUMED completion years per level: correlation only. Both by province × sex."),
        "caveat": "SMAM (stock-based, cohort-like) and registered period mean age differ conceptually; level bias is expected."}
    return out


# ------------------------------------------------------------------------------------------------ hybrid evaluation
def _stub_answers(records: list[dict], manifest: dict, option_ids: list[str], seed: int) -> list[str]:
    """Answers of the offline stub backend (hash of the rendered prompt), exactly as the production runner computes them."""
    from societytwin.national.experiments import ExperimentDefinition, render_prompts
    from societytwin.national.personas import build_persona
    from societytwin.national.runner import CallRequest, StubBackend

    d = ExperimentDefinition(**{
        "title": "benchmark", "scenario": {"title": "General life satisfaction", "description": "A general wellbeing question.",
                                           "parameters": [], "hypothetical": False, "source_note": "TÜİK LSS 2013 item"},
        "task": {"instruction": "Thinking about your life as a whole, how happy would you say you are?",
                 "options": [{"id": o, "label": o.replace("_", " ")} for o in option_ids], "ask_rationale": False},
        "cohort": {"cohort_id": "benchmark", "sample_size": max(1, min(len(records), 1000)), "seed": seed},
        "model": {"backend": "stub", "seed": seed}, "execution": {"max_calls": 5000}})
    reqs = []
    for i, rec in enumerate(records):
        persona = build_persona(rec, manifest)
        system, user = render_prompts(d, persona, [], rec["province_name"])
        reqs.append(CallRequest(f"{persona['persona_id']}:1", persona, 1, 1, system, user))
    return [json.loads(r.text)["choice"] for r in StubBackend(d).run(reqs)]


def hybrid_evaluation(cols: dict, manifest: dict, truth: dict, nuts1: dict, weights: dict, feats: dict, *,
                      sizes=(1000, 5000), n_splits: int = 10, n_boot: int = 60) -> dict:
    option_ids = list(bm.HAPPINESS)
    cells = est.population_cells(cols)
    adult = [i for i in range(len(cols["synthetic_id"])) if cols["age"][i] >= 18]
    ids = [cols["synthetic_id"][i] for i in adult]
    wts = [cols["population_weight"][i] for i in adult]
    strata = [cols["province_code"][i] for i in adult]
    pos = {cols["synthetic_id"][i]: i for i in adult}
    stub_opts = ["very_happy", "happy", "neither", "unhappy", "very_unhappy"]
    collapse = {"very_happy": "happy", "happy": "happy", "neither": "neutral", "unhappy": "unhappy", "very_unhappy": "unhappy"}
    results: dict = {}
    for n in sizes:
        sample = draw(ids, wts, CohortSampleRequest(size=n, method="stratified", seed=7, strata_field="province_code"), strata)
        members = sample["members"]
        recs = []
        for m in members:
            i = pos[m["synthetic_id"]]
            rec = {k: cols[k][i] for k in cols}
            rec["weight"] = m["analysis_weight"]
            recs.append(rec)
        rng = np.random.default_rng(n)
        stub = [collapse[a] for a in _stub_answers(recs, manifest, stub_opts, seed=7)]
        oracle = [option_ids[rng.choice(3, p=truth[(r["province_code"], r["sex"])])] for r in recs]
        sources = {"stub_placeholder": stub, "hypothetical_oracle": oracle}
        per_split: dict = defaultdict(lambda: defaultdict(list))
        coverage: dict = defaultdict(list)
        adoption: dict = defaultdict(list)
        for sd in range(n_splits):
            train, test = bm.province_split(sorted({c[0] for c in truth}), nuts1, sd)
            base = bm.baseline_predictions(train, test, truth, feats, weights)
            # M2 trained on train provinces, applied everywhere as the persona-model prior
            tr_cells = [(p, s) for p in train for s in bm.SEXES]
            X, Y = bm._design(tr_cells, feats), bm.alr(np.array([truth[c] for c in tr_cells]))
            m2 = bm.ridge_fit(X, Y, bm.loo_lambda(X, Y))
            all_cells = [(p, s) for p in sorted({c[0] for c in truth}) for s in bm.SEXES if (p, s) in feats]
            m2_all = dict(zip(all_cells, bm.alr_inv(m2(bm._design(all_cells, feats)))))
            # stacking a demographic-only "AI" (answers drawn from M2): the null for "does AI add value beyond M2"
            demo = [option_ids[rng.choice(3, p=m2_all[(r["province_code"], r["sex"])])] for r in recs]
            srcs = dict(sources, hypothetical_demographic_only=demo)
            te_cells = [(p, s) for p in test for s in bm.SEXES]
            per_split["M2_demographic"]["tvd"].append(
                np.mean([distribution_metrics(truth[c], base["M2_demographic"][c])["tvd"] for c in te_cells]))
            for label, answers in srcs.items():
                rows = [{"synthetic_id": r["synthetic_id"], "choice": a, "weight": r["weight"], **r} for r, a in zip(recs, answers)]
                personas = est.persona_outcomes(rows, option_ids)
                gated = est.gated_estimates(personas, cells, option_ids, prior=lambda p, s, _m2=m2_all: _m2[(p, s)],
                                            dev_truth={c: truth[c] for c in tr_cells}, n_boot=500, seed=sd)
                adoption[label].append(gated["source"])
                estimates = {"direct": est.direct_estimates(personas, 3),
                             "hybrid": est.hybrid_estimates(personas, cells, option_ids),
                             "hybrid_plus_M2": est.hybrid_estimates(personas, cells, option_ids, prior=lambda p, s, _m2=m2_all: _m2[(p, s)]),
                             "gated": gated["estimates"]}
                for e_name, e in estimates.items():
                    got = [c for c in te_cells if c in e]
                    tv = [distribution_metrics(truth[c], e[c])["tvd"] for c in got]
                    mae = [distribution_metrics(truth[c], e[c])["mae_pp"] for c in got]
                    per_split[f"{label}|{e_name}"]["tvd"].append(float(np.mean(tv)))
                    per_split[f"{label}|{e_name}"]["mae_pp"].append(float(np.mean(mae)))
                    per_split[f"{label}|{e_name}"]["coverage"].append(len(got) / len(te_cells))
                if sd == 0 and label == "hypothetical_oracle":
                    bt = est.bootstrap_hybrid(personas, cells, option_ids, n_boot=n_boot, seed=1,
                                              prior=lambda p, s, _m2=m2_all: _m2[(p, s)])
                    for c in te_cells:
                        iv = bt["intervals"].get(c)
                        if iv is not None:
                            coverage["hybrid_plus_M2"].append(bool(np.all((truth[c] >= iv["lower"] - 1e-12) & (truth[c] <= iv["upper"] + 1e-12))))
                            coverage["hybrid_first_option"].append(bool(iv["lower"][0] - 1e-12 <= truth[c][0] <= iv["upper"][0] + 1e-12))
                            coverage["width_first_option_pp"].append(float(100 * (iv["upper"][0] - iv["lower"][0])))
        summary = {}
        for k, d in per_split.items():
            summary[k] = {m: {"mean": float(np.mean(v)), "split_p2.5": float(np.quantile(v, .025)),
                              "split_p97.5": float(np.quantile(v, .975))} for m, v in d.items()}
        results[str(n)] = {
            "personas": n, "splits": n_splits, "summary": summary,
            "gate_adoption": {k: {"hybrid": v.count("hybrid"), "baseline": v.count("baseline")} for k, v in adoption.items()},
            "bootstrap_interval_check_split0": {
                "evidence": "hypothetical_simulation",
                "estimator": "hybrid_plus_M2",
                "joint_coverage_all_options": float(np.mean(coverage["hybrid_plus_M2"])) if coverage["hybrid_plus_M2"] else None,
                "coverage_first_option": float(np.mean(coverage["hybrid_first_option"])) if coverage["hybrid_first_option"] else None,
                "mean_width_first_option_pp": float(np.mean(coverage["width_first_option_pp"])) if coverage["width_first_option_pp"] else None,
                "n_boot": n_boot, "note": "Nominal 95% per option; joint coverage over 3 options is expected to be lower."}}
    return {"evidence_labels": {"stub_placeholder": "stub_placeholder (hash, not a model)",
                                "hypothetical_oracle": "hypothetical_simulation: personas answer from the TRUE distribution",
                                "hypothetical_demographic_only": "hypothetical_simulation: personas answer from M2 (no extra signal)"},
            "question": "Do persona responses add value beyond M2, and how well does the estimator recover truth?",
            "results": results}


# ------------------------------------------------------------------------------------------------ driver
def build_report(settings, store, registry, *, sizes=(10000, 100000), seeds=(1, 2, 3), hybrid_sizes=(1000, 5000),
                 n_splits: int = 50, log=print) -> dict:
    raw_dir = settings.repo_root / "data" / "raw" / "eurostat"
    age = seeds_mod.load(settings.age_seeds_path) if settings.age_seeds_enabled else None
    package = settings.tuik_package_dir
    gt = bm.load_ground_truth(package)
    weights = bm.adult_weights(package)
    tuik_ind = {}
    for f in ("marriage_and_divorce_indicators.csv", "education_duration_and_schooling_expectancy.csv"):
        for r in bm._rows(package, f):
            try:
                tuik_ind.setdefault((r["indicator"], r["year"]), {})[r["province_code"]] = float(r["value"])
            except ValueError:
                pass
    configs = [("before_flat_seed", None)] + ([("after_age_seeds", age)] if age else [])
    population: dict = {}
    feats_for: dict = {}
    keep: dict = {}
    t0 = time.perf_counter()
    for label, seed_obj in configs:
        runs = []
        for size in sizes:
            for s in seeds:
                pop = generate(store, GenerationConfig(synthetic_size=size, seed=s), registry=registry, age_seeds=seed_obj)
                runs.append({"size": size, "seed": s, "population_id": pop.manifest["population_id"],
                             "dev_2024": population_metrics(pop.columns, raw_dir, tuik_ind, "2024"),
                             "final_2025": population_metrics(pop.columns, raw_dir, tuik_ind, "2025")})
                if size == max(sizes) and s == seeds[0]:
                    feats_for[label] = bm.population_features(pop.columns)
                    keep[label] = pop
                log(f"population {label} n={size} seed={s} done ({time.perf_counter() - t0:.0f}s)")
        population[label] = {"age_seed": None if seed_obj is None else seed_obj.provenance("marital_status"), "runs": runs}
    survey = {"final_test_lss2013_happiness": {}, "development_lss2013_services": {}}
    for label, feats in feats_for.items():
        survey["final_test_lss2013_happiness"][label] = bm.run_benchmark(gt["happiness"], gt["nuts1"], weights, feats,
                                                                       n_splits=n_splits)
        survey["development_lss2013_services"][label] = bm.service_items_benchmark(gt["services"], gt["nuts1"], weights, feats,
                                                                                  n_splits=n_splits)
        log(f"survey benchmark {label} done ({time.perf_counter() - t0:.0f}s)")
    hybrid = None
    target = "after_age_seeds" if "after_age_seeds" in keep else "before_flat_seed"
    if hybrid_sizes:
        pop = keep[target]
        hybrid = hybrid_evaluation(pop.columns, pop.manifest, gt["happiness"], gt["nuts1"], weights, feats_for[target],
                                   sizes=hybrid_sizes)
        hybrid["population"] = target
        log(f"hybrid evaluation done ({time.perf_counter() - t0:.0f}s)")
    return {
        "report_version": REPORT_VERSION, "generated_at": utc_now(), "runtime_seconds": round(time.perf_counter() - t0, 1),
        "evidence_vocabulary": {"measured": "computed from official data and production code",
                                "estimated": "model-based or assumption-based figure (assumption stated)",
                                "hypothetical_simulation": "simulated under a stated assumption; never AI performance",
                                "stub_placeholder": "offline stub backend; not a model",
                                "unavailable": "cannot be measured with present data/resources"},
        "data_roles": {"calibration": ["TÜİK province control tables 2025 (margins)", "Eurostat demo_pjanmarsta & lfsa_pgaed 2023 (age seed)"],
                       "development": ["Eurostat 2024 (demo_pjanmarsta, edat_lfse_03)", "TÜİK LSS 2013 service-satisfaction items"],
                       "final_evaluation": ["Eurostat 2025 (demo_pjanmarsta, edat_lfse_03)",
                                            "TÜİK 2025 mean age at first marriage and mean years of schooling (province × sex)",
                                            "TÜİK LSS 2013 happiness (province × sex), held-out provinces"],
                       "reserved_untouched": ["TÜİK 2015 Provincial Well-being Index survey items (pre-registration)"]},
        "targets": TARGETS, "metric_definitions": METRIC_DEFINITIONS,
        "configuration": {"sizes": list(sizes), "seeds": list(seeds), "n_splits": n_splits, "hybrid_sizes": list(hybrid_sizes)},
        "population": population, "survey": survey, "hybrid": hybrid,
        "unavailable": [
            {"item": "AI (LLM) persona survey accuracy", "reason": "No approved real-model run; only stub responses exist."},
            {"item": "Employment, income, household attributes", "reason": "Not person attributes in the population (see docs)."},
            {"item": "Province-specific age patterns of marriage/education", "reason": "Not published by province; national seed used."},
        ],
    }


def write_report(report: dict, state_dir: Path) -> Path:
    out = Path(state_dir) / "benchmarks"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"accuracy-{report['generated_at'].replace(':', '').replace('-', '')}.json"
    path.write_text(json.dumps(report, indent=1, default=_json_default), encoding="utf-8")
    (out / "latest.json").write_text(json.dumps(report, indent=1, default=_json_default), encoding="utf-8")
    return path


def _json_default(o):
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, float) and math.isnan(o):
        return None
    raise TypeError(type(o))


# ------------------------------------------------------------------------------------------------ UI summary
def _agg(values):
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return {"mean": float(np.mean(vals)), "min": float(np.min(vals)), "max": float(np.max(vals)), "n": len(vals)}


def summarize_for_ui(report: dict) -> dict:
    """Condensed, label-carrying view of a report for the Validation page (no per-record data)."""
    pop = {}
    for label, block in report["population"].items():
        by_size = defaultdict(list)
        for r in block["runs"]:
            by_size[r["size"]].append(r)
        sizes = {}
        for size, runs in sorted(by_size.items()):
            row = {}
            for role in ("dev_2024", "final_2025"):
                m = [r[role] for r in runs]
                row[role] = {
                    "marital_tvd": _agg([x["marital_by_age"].get("weighted_tvd") for x in m]),
                    "marital_jsd": _agg([x["marital_by_age"].get("weighted_jsd") for x in m]),
                    "marital_mae_pp": _agg([x["marital_by_age"].get("weighted_mae_pp") for x in m]),
                    "marital_overlap": _agg([x["marital_by_age"].get("weighted_overlap") for x in m]),
                    "cramers_v_female": _agg([x["marital_by_age"].get("cramers_v_age_marital", {}).get("female", {}).get("synthetic") for x in m]),
                    "cramers_v_male": _agg([x["marital_by_age"].get("cramers_v_age_marital", {}).get("male", {}).get("synthetic") for x in m]),
                    "education_tvd": _agg([x["education_by_age"].get("mean_tvd") for x in m]),
                    "education_tvd_level_adjusted": _agg([x["education_by_age"].get("level_adjusted_mean_tvd") for x in m]),
                    "education_wasserstein": _agg([x["education_by_age"].get("mean_wasserstein") for x in m]),
                    "impossible_personas": _agg([x.get("persona_plausibility", {}).get("impossible_register_zero_cells") for x in m]),
                    "implausible_share_0_1pct": _agg([x.get("persona_plausibility", {}).get("share_below_0_1pct") for x in m]),
                    "first_marriage_r_female": _agg([x["independent_province_checks"]["data"]["female"]["age_at_first_marriage"]["pearson"] for x in m]),
                    "first_marriage_r_male": _agg([x["independent_province_checks"]["data"]["male"]["age_at_first_marriage"]["pearson"] for x in m]),
                    "first_marriage_bias_female": _agg([x["independent_province_checks"]["data"]["female"]["age_at_first_marriage"]["mean_bias_years"] for x in m]),
                    "first_marriage_bias_male": _agg([x["independent_province_checks"]["data"]["male"]["age_at_first_marriage"]["mean_bias_years"] for x in m]),
                    "schooling_r_female": _agg([x["independent_province_checks"]["data"]["female"]["years_of_schooling_25plus"]["pearson"] for x in m]),
                }
            sizes[str(size)] = {"seeds": len(runs), **row}
        largest = max(by_size)
        rep = by_size[largest][0]["final_2025"]
        pop[label] = {"age_seed": block["age_seed"], "by_size": sizes,
                      "reference_cramers_v": rep["marital_by_age"].get("cramers_v_age_marital"),
                      "example_marital_cells": [c for c in rep["marital_by_age"].get("cells", [])
                                                if c["band"] in ("15-19", "20-24", "40-44", "75-79", "90+")],
                      "example_education_cells": rep["education_by_age"].get("cells", []),
                      "education_source_gap": rep["education_by_age"].get("source_gap_20_64")}
    survey = {}
    for label, b in report["survey"]["final_test_lss2013_happiness"].items():
        survey[label] = {"summary": b["summary"], "paired": b["paired_tvd_difference_vs_reference_split0"],
                         "conformal": b.get("conformal_intervals_M2"), "n_splits": b["n_splits"], "reference": b["reference"]}
    dev = {label: b["summary"] for label, b in report["survey"]["development_lss2013_services"].items()}
    return {"status": "available", "report_version": report["report_version"], "generated_at": report["generated_at"],
            "configuration": report["configuration"], "evidence_vocabulary": report["evidence_vocabulary"],
            "data_roles": report["data_roles"], "targets": report["targets"], "metric_definitions": report["metric_definitions"],
            "population": pop, "survey_final": survey, "survey_development": dev, "hybrid": report.get("hybrid"),
            "unavailable": report["unavailable"]}
