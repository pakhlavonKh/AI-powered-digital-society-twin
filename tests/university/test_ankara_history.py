"""Historical replay and leakage barriers, independent of synthetic response models."""
import json

import pandas as pd
import pytest

pytest.importorskip("sklearn")
from societytwin.forecasting import ankara_history as h


@pytest.fixture(scope="module")
def sample():
    guide, history = h.guide_data(), h.outcomes()
    return h.training_data(guide, history), h.features(guide, history, [2024])


def test_actual_split_and_overlap(sample):
    train, future = sample
    assert train.year.value_counts().to_dict() == {2019: 1022, 2020: 1207, 2021: 1303, 2023: 1437}
    assert len(future) == 1810 and set(future.year) == {2024}
    assert h.TARGET not in future
    assert 2022 in set(train.lag_outcome_year.dropna())
    assert h.POLICY["prospective"] is False
    assert h.POLICY["simulation"].startswith("blocked")
    assert h.POLICY["selection"] == "none"


def test_clock_and_schema_rejections(sample):
    train, future = sample
    with pytest.raises(ValueError, match="chronological"):
        h.fit(train[train.year == 2023].assign(year=2024))
    with pytest.raises(ValueError, match="schema"):
        h.fit(train.assign(placed_students=0))
    with pytest.raises(ValueError, match="duplicate"):
        h.validate(pd.concat([future, future.iloc[:1]]), False)
    with pytest.raises(ValueError, match="lag"):
        h.validate(future.assign(lag_outcome_year=2024), False)
    with pytest.raises(ValueError, match="forbidden"):
        h.features(h.guide_data(), {(2024, "code"): (100, 95)}, [2024])
    with pytest.raises(ValueError, match="non-lagged"):
        h.features(h.guide_data().assign(prior_year_ref="2024"), {}, [2024])


def test_outcome_columns_never_used(sample):
    _, future = sample
    guide = h.guide_data().assign(placed_students=999, success_rank=1, target_placed=999)
    pd.testing.assert_frame_equal(h.features(guide, h.outcomes(), [2024]), future)
    with pytest.raises(ValueError, match="schema"):
        h.validate(future.assign(target_placed=999), False)


def test_training_only_reproducible_and_unseen_categories(sample):
    train, future = sample
    first, rate = h.fit(train)
    second, rate2 = h.fit(train)
    frozen = h.parameters(first, rate)
    assert frozen == h.parameters(second, rate2)
    assert frozen["median"] == train[h.NUM].median().tolist()
    assert rate == pytest.approx(train.target_placed.sum()/train.general_quota.sum())
    pred = h.predict(first, rate, future)
    pd.testing.assert_frame_equal(pred, h.predict(second, rate2, future))
    unknown = future[future.prior_outcome_available == 0].assign(university="unseen campus")
    result = h.predict(first, rate, unknown)
    assert len(result) > 0
    assert (result.lag_baseline == result.historical_mean_baseline).all()
    assert (result.ridge >= 0).all() and h.parameters(first, rate) == frozen


def test_metric_units_and_zero_denominator():
    df = pd.DataFrame({"target_placed": [2, 4], "m": [0, 5]})
    assert h.metrics(df, "m") == dict(n=2, mae=1.5, rmse=pytest.approx(2.5**.5),
                                     bias=-.5, wape_pct=50, observed=6, predicted=5)
    assert h.metrics(df.assign(target_placed=0), "m")["wape_pct"] is None


def test_freeze_precedes_scoring_and_reproduces_reference(tmp_path, monkeypatch):
    saved = h.outcomes
    reads = []

    def monitored(*, scoring=False):
        reads.append(scoring)
        return saved(scoring=scoring)

    monkeypatch.setattr(h, "outcomes", monitored)
    path = tmp_path / "locked"
    receipt = h.freeze(path)
    assert reads == [False]
    with pytest.raises(ValueError, match="receipt"):
        h.score(path, "invalid")
    assert reads == [False]
    result = h.score(path, receipt)
    assert reads == [False, True]
    assert [round(result[k]["mae"], 4) for k in h.MODELS] == [0.9334, 1.5389, 0.7858, 1.5526]
    report = json.loads((path / "evaluation/metrics.json").read_text(encoding="utf8"))
    assert report["seen"]["ridge"]["n"] == 1445
    assert report["new"]["ridge"]["n"] == 86
    assert report["unmatched"] == 279
    assert report["all_programs"]["ridge"]["observed"] == 57750
    for name in ("parameters.json", "train.csv", "predictions.csv", "freeze.json"):
        file = path / name
        raw = file.read_bytes()
        file.write_bytes(raw + b" ")
        with pytest.raises(ValueError, match="changed"):
            h.score(path, receipt)
        file.write_bytes(raw)
    assert reads == [False, True]
