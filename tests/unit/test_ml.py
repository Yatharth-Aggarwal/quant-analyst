"""Phase 5a ML machinery: the statistics, folds, purge, dataset and decision rule are exactly as
pre-registered (docs/plans/phase-5-ml-preregistration.md)."""

import math

import numpy as np
import pandas as pd
import pytest

from backtesting.ml import protocol as P
from backtesting.ml.dataset import date_frame, shuffle_targets, trade_set
from backtesting.ml.folds import make_folds, month_end_dates, purged_train_dates
from backtesting.ml.stats import holm, midrank_pct, newey_west_t, ols_residual, one_sided_p, spearman
from backtesting.ml.walkforward import decide_tests, evaluate_dates, summarize, walk_forward
from backtesting.research.factor_ic import exit_date

# ------------------------------------------------------------------ statistics


def test_newey_west_hand_computed():
    # x = 1..4, L = 1: m 2.5; g0 1.25; g1 0.3125; S = 1.25 + 2 * 0.5 * 0.3125 = 1.5625; se = sqrt(S/4) = 0.625
    r = newey_west_t([1, 2, 3, 4], lags=1)
    assert r["mean"] == pytest.approx(2.5) and r["se"] == pytest.approx(0.625) and r["t"] == pytest.approx(4.0)
    r0 = newey_west_t([1, 2, 3, 4], lags=0)                       # L = 0: population-variance t
    assert r0["t"] == pytest.approx(2.5 / math.sqrt(1.25 / 4))


def test_nw_lags_and_one_sided_p():
    assert P.nw_lags(21) == 1 and P.nw_lags(63) == 3
    assert one_sided_p(2.0) == pytest.approx(0.0227501, abs=1e-6)
    assert math.isnan(one_sided_p(float("nan")))


def test_holm_adjustment():
    adj = holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.5})
    assert adj == pytest.approx({"a": 0.04, "c": 0.09, "b": 0.09, "d": 0.5})
    assert holm({"a": float("nan"), "b": 0.001})["a"] == 1.0


def test_midrank_and_residual():
    s = midrank_pct(pd.Series([10, 20, 20, np.nan]))
    assert list(s[:3]) == pytest.approx([0.5 / 3, 2 / 3, 2 / 3]) and np.isnan(s[3])
    x = pd.Series(np.arange(10.0))
    e = ols_residual(1 + 2 * x, pd.DataFrame({"x": x}))
    assert np.allclose(e, 0, atol=1e-10)
    assert spearman(x, -x) == pytest.approx(-1.0)


# ------------------------------------------------------------------ folds and purge


def test_twelve_folds_as_registered():
    folds = make_folds()
    assert len(folds) == P.N_FOLDS == 12
    assert (folds[0].test_start, folds[0].test_end) == (pd.Timestamp("2021-01-01"), pd.Timestamp("2021-06-30"))
    assert (folds[-1].test_start, folds[-1].test_end) == (pd.Timestamp("2026-07-01"), pd.Timestamp("2026-11-20"))
    assert all(a.test_end + pd.Timedelta(days=1) == b.test_start for a, b in zip(folds, folds[1:], strict=False))


def test_purge_keeps_only_closed_target_windows():
    sessions = pd.bdate_range("2020-06-01", "2021-03-31")
    weekly = list(pd.date_range("2020-06-05", "2021-03-26", freq="W-FRI"))
    fold = make_folds()[0]
    for h in (21, 63):
        keep = purged_train_dates(weekly, fold, sessions, h)
        assert keep and all(exit_date(sessions, d, h, 1) < fold.test_start for d in keep)
        dropped = [d for d in weekly if d < fold.test_start and d not in keep]
        assert dropped and all(exit_date(sessions, d, h, 1) >= fold.test_start for d in dropped)
        assert keep == sorted(keep) and max(keep) < min(dropped)    # expanding: everything earlier is kept
    assert len(purged_train_dates(weekly, fold, sessions, 63)) < len(purged_train_dates(weekly, fold, sessions, 21))


def test_month_end_dates():
    d = pd.to_datetime(["2021-01-01", "2021-01-29", "2021-02-05", "2021-02-26", "2021-03-05"])
    assert month_end_dates(d) == list(pd.to_datetime(["2021-01-29", "2021-02-26", "2021-03-05"]))


# ------------------------------------------------------------------ dataset


def _snap(n=6, seed=0):
    rng = np.random.default_rng(seed)
    s = pd.DataFrame(rng.normal(size=(n, len(P.STOCK_FEATURES))), columns=P.STOCK_FEATURES,
                     index=pd.Index(range(1, n + 1), name="instrument_id"))
    s["eligible"], s["overall"], s["rank"], s["sector"] = True, np.arange(n, 0, -1) * 10.0, np.arange(1.0, n + 1), "A"
    return s


def test_trade_set_and_quant_rank_orientation():
    s1, s2 = _snap(), _snap()
    s1.loc[2, "eligible"] = False
    s2.loc[3, "rank"] = np.nan
    assert list(trade_set(s1, s2)) == [1, 4, 5, 6]
    f = date_frame(pd.Timestamp("2024-01-05"), s1, s2, "bearish", "high", {21: pd.Series({1: 0.1, 4: 0.0})})
    by = f.set_index("instrument_id")
    assert by.loc[1, "q1"] == by["q1"].max() and by.loc[1, "q2"] == by["q2"].max()   # best overall / rank 1
    assert by["regime_bearish"].eq(1).all() and by["regime_bullish"].eq(0).all() and by["vol_high"].eq(1).all()
    assert by["y21"].isna().sum() == 2


def test_shuffle_permutes_within_date_only():
    data = pd.DataFrame({"date": pd.to_datetime(["2024-01-05"] * 4 + ["2024-01-12"] * 3),
                         "instrument_id": [1, 2, 3, 4, 1, 2, 3],
                         "y21": [1.0, 2.0, np.nan, 4.0, 5.0, 6.0, 7.0], "y63": [1.0] * 7})
    a, b = shuffle_targets(data), shuffle_targets(data)
    assert a.equals(b)                                                  # seeded
    for d, g in a.groupby("date"):
        assert sorted(g["y21"].dropna()) == sorted(data.loc[data["date"] == d, "y21"].dropna())
    assert np.isnan(a.loc[2, "y21"])


# ------------------------------------------------------------------ walk-forward and decision


def _synthetic(signal: float, seed=1):
    rng = np.random.default_rng(seed)
    dates = list(pd.date_range("2018-01-05", "2022-12-30", freq="W-FRI"))
    rows = []
    for d in dates:
        n = 120
        f = rng.uniform(size=(n, len(P.STOCK_FEATURES)))
        frame = pd.DataFrame(f, columns=P.STOCK_FEATURES)
        frame["instrument_id"], frame["date"] = range(n), d
        for c in P.REGIME_FEATURES:
            frame[c] = 0.0
        frame["q1"], frame["q2"] = rng.uniform(size=n), rng.uniform(size=n)
        noise = rng.normal(size=n)
        frame["y21"] = signal * (frame["ret_1m"] - 0.5) + noise
        frame["y63"] = frame["y21"]
        frame["sector"] = "A"
        rows.append(frame)
    return pd.concat(rows, ignore_index=True), pd.bdate_range("2018-01-01", "2023-06-30")


def test_walk_forward_predicts_only_test_dates_from_purged_training():
    data, sessions = _synthetic(signal=2.0)
    folds = make_folds(first_test="2021-01-01", end="2022-12-31")
    preds, info = walk_forward(data, "RL", 21, folds, sessions)
    assert set(preds["date"]) == {d for d in data["date"].unique() if d >= pd.Timestamp("2021-01-01")}
    for rec in info:
        assert rec["train_end"] < rec["test_start"]
        assert exit_date(sessions, rec["train_end"], 21, 1) < rec["test_start"]
    s = summarize(evaluate_dates(data, preds, 21, folds), 21, folds)
    assert s["valid_folds"] == 4 and s["residual_ic"]["t"] > 5       # a real signal beyond q1/q2 is found


def test_no_signal_gives_no_residual_ic():
    data, sessions = _synthetic(signal=0.0)
    folds = make_folds(first_test="2021-01-01", end="2022-12-31")
    preds, _ = walk_forward(data, "RL", 21, folds, sessions)
    s = summarize(evaluate_dates(data, preds, 21, folds), 21, folds)
    assert abs(s["residual_ic"]["t"]) < 3


def _summary(t, folds=11):
    return {"residual_ic": {"t": t}, "p_one_sided": one_sided_p(t), "enough_folds": folds >= 8, "valid_folds": folds}


def test_decision_priority_and_thresholds():
    d = decide_tests({"GB-21": _summary(1.0), "GB-63": _summary(3.5), "RL-21": _summary(4.0), "RL-63": _summary(0.0)})
    assert d["candidate"] == "GB-63"                                   # first passing in the fixed order
    d = decide_tests({"GB-21": _summary(3.0, folds=7), "GB-63": _summary(0.5), "RL-21": _summary(0.1),
                      "RL-63": _summary(0.2)})
    assert d["candidate"] is None and not d["tests"]["GB-21"]["passes"]   # too few valid folds
    d = decide_tests({"GB-21": _summary(2.05), "GB-63": _summary(0.5), "RL-21": _summary(0.1), "RL-63": _summary(0.2)})
    assert d["tests"]["GB-21"]["p_holm"] > 0.05 and d["candidate"] is None   # t >= 2 but fails Holm
