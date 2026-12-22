"""Previously examined temporal holdout. No candidate, survey or allocator fitting."""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

ROOT = Path("tuik_province_data/osym")
DB = Path("data/processed/university/university.sqlite3")
GUIDE = ROOT / "ankara_kilavuz_preplacement_2019_2026.csv"
SNAP = "sha256:e0e6cbb3e91e4a9dce26dde346f1d8af518cc97f682f65bb13887e96ac96aada"
DB_HASH = "737371158ae4d446b9fe0c98b63160d25f56d0cb8a72a7159e74cfb0f4a1f7cf"
GUIDE_HASH = "83aa00f32f485df03fa758e651651c4d0f18e5f35aa7f3d76805ee0655d4e2d6"
TRAIN = (2019, 2020, 2021, 2023)
TEST = 2024
NUM = ["general_quota", "log_prior_rank", "log_prior_placed", "prior_fill_ratio", "prior_outcome_available"]
CAT = ["university", "degree_level", "score_type"]
MODELS = ["quota_baseline", "historical_mean_baseline", "lag_baseline", "ridge"]
KEY = ["year", "program_code"]
TARGET = "target_placed"
COLUMNS = KEY + NUM + CAT + ["lag_outcome_year", "guide_source_file", "title"]
ALPHA = 10
POLICY = dict(train=list(TRAIN), test=TEST, lag_only=[2022], features=NUM + CAT,
              models=MODELS, alpha=ALPHA, solver="lsqr", snapshot=SNAP, seed=42,
              scope="previously examined retrospective registry holdout",
              simulation="blocked: no as-of origin/score/finance/choice frame",
              human_validation="unavailable", selection="none", prospective=False)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)


def check_sources():
    require(digest(DB) == DB_HASH, "registry snapshot bytes changed")
    require(sha256(GUIDE.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == GUIDE_HASH,
            "guide differs from pinned preplacement extract")


def outcomes(*, scoring=False):
    condition = "= ?" if scoring else "BETWEEN 2019 AND ?"
    with closing(sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        meta = db.execute("SELECT verification_status FROM source_snapshots WHERE snapshot_id=?", (SNAP,))
        require(meta.fetchone() == ("verified",), "unverified snapshot")
        rows = db.execute(f"""
            SELECT a.admission_year,p.program_code,a.quota,a.placed_students
            FROM annual_admissions a JOIN programs p
              ON p.snapshot_id=a.snapshot_id AND p.program_id=a.program_id
            WHERE a.snapshot_id=? AND a.admission_year {condition}
            ORDER BY 1,2""", (SNAP, TEST if scoring else TEST-1))
        data = {}
        for y, code, q, n in rows:
            require((y, code) not in data and code and isinstance(q, int) and q > 0
                    and isinstance(n, int) and n >= 0, "duplicate or invalid outcome")
            data[y, code] = (q, n)
    return data


def guide_data(path=GUIDE):
    g = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    g = g[g.kilavuz_year.isin(map(str, (*TRAIN, TEST)))].copy()
    require(not g.duplicated(["kilavuz_year", "program_code"]).any(), "duplicate guide key")
    require(g.program_code.str.fullmatch(r"\d{9}").all() and
            g.preplacement_genel_quota.str.isdigit().all(), "invalid code or quota")
    return g.sort_values(["kilavuz_year", "program_code"])


def features(guide, past, years):
    require(set(years) <= set((*TRAIN, TEST)) and all(2019 <= y < TEST for y, _ in past),
            "forbidden year in history")
    records = []
    for row in guide.itertuples(index=False):
        y, code = int(row.kilavuz_year), row.program_code
        q = int(row.preplacement_genel_quota)
        if y not in years or q <= 0:
            continue
        require(row.prior_year_ref == str(y-1), "non-lagged rank")
        rank = int(row.prior_year_success_rank or 0)
        prior = past.get((y-1, code))
        records.append(dict(year=y, program_code=code, general_quota=q,
            university=row.university_name_kilavuz, degree_level=row.degree_level, score_type=row.score_type,
            log_prior_rank=math.log1p(rank) if rank > 0 else None,
            log_prior_placed=math.log1p(prior[1]) if prior else None,
            prior_fill_ratio=prior[1]/prior[0] if prior else None, prior_outcome_available=int(bool(prior)),
            lag_outcome_year=y-1 if prior else None, guide_source_file=row.source_file,
            title=row.program_name_kilavuz))
    return pd.DataFrame(records, columns=COLUMNS)


def validate(frame, training):
    expected = COLUMNS + ([TARGET] if training else [])
    require(list(frame.columns) == expected and len(frame) and not frame.duplicated(KEY).any(),
            "unexpected schema or duplicate program-year")
    require(frame.year.isin(TRAIN if training else [TEST]).all(), "chronological split violation")
    require((frame.general_quota > 0).all() and frame[CAT].notna().all().all()
            and (frame[CAT] != "").all().all(), "invalid guide fields")
    present = frame.prior_outcome_available.eq(1)
    require(frame.prior_outcome_available.isin([0, 1]).all() and
            all(frame[k].notna().equals(present) for k in ["lag_outcome_year", "prior_fill_ratio", "log_prior_placed"])
            and (frame.loc[present, "lag_outcome_year"] == frame.loc[present, "year"]-1).all(),
            "missing or invalid lag provenance")
    if training:
        require((frame[TARGET] >= 0).all(), "invalid training label")


def training_data(guide, past):
    data = features(guide, past, TRAIN)
    data[TARGET] = [past.get((r.year, r.program_code), (None, None))[1] for r in data.itertuples()]
    return data.dropna(subset=[TARGET]).reset_index(drop=True)


def fit(train):
    validate(train, True)
    numeric = make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler())
    pre = ColumnTransformer([("n", numeric, NUM), ("c", OneHotEncoder(handle_unknown="ignore"), CAT)])
    model = make_pipeline(pre, Ridge(alpha=ALPHA, solver="lsqr"))
    model.fit(train[NUM + CAT], train[TARGET] / train.general_quota)
    return model, float(train[TARGET].sum()/train.general_quota.sum())


def parameters(model, ratio):
    pre, ridge = model.steps[0][1], model.steps[1][1]
    imputer, scaler = pre.named_transformers_["n"].steps
    return dict(global_ratio=ratio, median=imputer[1].statistics_.tolist(),
                indicators=imputer[1].indicator_.features_.tolist(), center=scaler[1].mean_.tolist(),
                scale=scaler[1].scale_.tolist(), categories=[v.tolist() for v in pre.named_transformers_["c"].categories_],
                coefficients=ridge.coef_.tolist(), intercept=float(ridge.intercept_),
                transformed_columns=pre.get_feature_names_out().tolist())


def predict(model, ratio, frame):
    validate(frame, False)
    q = frame.general_quota
    rates = [1, ratio, frame.prior_fill_ratio.fillna(ratio), np.maximum(0, model.predict(frame[NUM + CAT]))]
    out = frame.copy()
    for key, rate in zip(MODELS, rates, strict=True):
        out[key] = np.rint(q * rate).astype(int)
    return out


def freeze(folder):
    check_sources()
    guide, history = guide_data(), outcomes()
    train = training_data(guide, history)
    require(len(train) == 4969 and set(train.year) == set(TRAIN), "unexpected training membership")
    model, ratio = fit(train)
    pred = predict(model, ratio, features(guide, history, [TEST]))
    require(len(pred) == 1810, "unexpected prediction coverage")
    folder.mkdir(exist_ok=False)
    train.to_csv(folder / "train.csv", index=False)
    pred.to_csv(folder / "predictions.csv", index=False)
    write(folder / "parameters.json", parameters(model, ratio))
    files = {name: digest(folder / name) for name in ("train.csv", "predictions.csv", "parameters.json")}
    write(folder / "freeze.json", dict(policy=POLICY, files=files, registry=DB_HASH, guide=GUIDE_HASH,
          code=digest(Path(__file__)), sklearn=sklearn.__version__, numpy=np.__version__, pandas=pd.__version__))
    return digest(folder / "freeze.json")


def verify(folder, token):
    require(digest(folder / "freeze.json") == token, "freeze receipt changed")
    record = json.loads((folder / "freeze.json").read_text(encoding="utf8"))
    require(record["policy"] == POLICY and record["code"] == digest(Path(__file__))
            and record["registry"] == DB_HASH and record["guide"] == GUIDE_HASH, "protocol changed")
    for name in ("train.csv", "predictions.csv", "parameters.json"):
        require(record["files"][name] == digest(folder / name), "frozen artifact changed")


def metrics(frame, model):
    error = frame[model].to_numpy(dtype=float) - frame[TARGET].to_numpy(dtype=float)
    actual = int(frame[TARGET].sum())
    return dict(n=len(frame), mae=float(np.abs(error).mean()), rmse=float(np.sqrt(np.mean(error**2))),
                bias=float(error.mean()), wape_pct=float(100*np.abs(error).sum()/actual) if actual else None,
                predicted=int(frame[model].sum()), observed=actual)


def summarize(frame):
    return {name: metrics(frame, name) for name in MODELS}


def cluster_ranges(frame):
    # Resample entire guide institutions, retaining within-institution dependence.
    groups = frame.groupby("university")
    sizes = groups.size().to_numpy()
    draws = np.random.default_rng(42).integers(len(sizes), size=(2000, len(sizes)))
    counts = sizes[draws].sum(axis=1)
    result = {}
    for key in MODELS:
        sums = (frame[key]-frame[TARGET]).abs().groupby(frame.university).sum().to_numpy()
        result[key] = np.quantile(sums[draws].sum(axis=1)/counts, [.025, .975]).tolist()
    return result


def score(folder, token):
    verify(folder, token)
    check_sources()
    train, pred = [pd.read_csv(folder / name, dtype={"program_code": str})
                   for name in ("train.csv", "predictions.csv")]
    validate(train, True)
    validate(pred[COLUMNS], False)
    labels = outcomes(scoring=True)
    require(len(labels) == 1531, "unexpected label coverage")
    pred["seen"] = pred.program_code.isin(train.program_code)
    pred[TARGET] = [labels.get((r.year, r.program_code), (None, None))[1] for r in pred.itertuples()]
    matched = pred.dropna(subset=[TARGET]).copy()
    require(len(matched) == len(labels) and all(labels[r.year, r.program_code][0] == r.general_quota
            for r in matched.itertuples()), "unmatched registry rows or quota disagreement")
    # Post-scoring description only. Program titles never enter the model.
    from societytwin.candidates.method_a_engine import map_subject
    matched["field"] = matched.title.map(lambda title: map_subject(title)[0] or "unknown")
    output = folder / "evaluation"
    output.mkdir(exist_ok=False)
    pred[pred[TARGET].isna()].to_csv(output / "unmatched.csv", index=False)
    for key in MODELS:
        matched[key + "_error"] = matched[key] - matched[TARGET]
    matched.to_csv(output / "program_errors.csv", index=False)
    report = dict(all_programs=summarize(matched), seen=summarize(matched[matched.seen]),
                  new=summarize(matched[~matched.seen]), mae_cluster_range=cluster_ranges(matched),
                  above_quota=int((matched[TARGET] > matched.general_quota).sum()),
                  unmatched=len(pred)-len(matched), no_lag=int((matched.prior_outcome_available == 0).sum()))
    for col in ["university", "field"]:
        totals = matched.groupby(col)[[TARGET] + MODELS].sum()
        report[col + "_totals"] = summarize(totals)
        for key in MODELS:
            totals[key + "_error"] = totals[key] - totals[TARGET]
        totals.to_csv(output / f"{col}_errors.csv")
        pd.DataFrame([dict(group=value, model=k, **metrics(part, k))
                      for value, part in matched.groupby(col) for k in MODELS]).to_csv(
                          output / f"within_{col}.csv", index=False)
    write(output / "metrics.json", report)
    return report["all_programs"]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=["freeze", "score"])
    cli.add_argument("directory", type=Path)
    cli.add_argument("--receipt")
    args = cli.parse_args()
    if args.stage == "freeze":
        print(freeze(args.directory))
    else:
        print(json.dumps(score(args.directory, args.receipt), indent=2))
