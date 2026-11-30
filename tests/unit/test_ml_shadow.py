"""Phase 5b shadow tracking: pure functions."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backtesting.ml import protocol as P
from backtesting.ml import shadow as S
from backtesting.ml.folds import Fold
from backtesting.ml.walkforward import evaluate_dates


class SumModel:
    """Stand-in for a fitted head: prediction = sum of the stock features (+ an offset)."""

    def __init__(self, offset: float = 0.0):
        self.offset = offset

    def predict(self, X):
        return np.nansum(X[:, : len(P.STOCK_FEATURES)], axis=1) + self.offset


def run_table(ids, rng, overall=None, rank=None, eligible=None):
    t = pd.DataFrame(index=pd.Index(ids, name="instrument_id"))
    t["symbol"] = [f"S{i}" for i in ids]
    t["sector"] = ["A" if i % 2 else "B" for i in ids]
    t["eligible"] = True if eligible is None else eligible
    t["overall"] = rng.uniform(0, 100, len(ids)) if overall is None else overall
    t["rank"] = pd.array(t["overall"].rank(ascending=False).astype(int) if rank is None else rank, dtype="Int64")
    for f in P.STOCK_FEATURES:
        t[f] = rng.normal(size=len(ids))
    return t


def test_final_train_dates_respect_the_cutoff():
    sessions = pd.bdate_range("2026-01-01", P.DATA_CUTOFF)
    dates = list(sessions[::5])
    keep = S.final_train_dates(dates, sessions, 21)
    assert keep, "earlier dates must be kept"
    cutoff = pd.Timestamp(P.DATA_CUTOFF)
    for d in keep:   # entry = next session, exit 21 sessions later, inside the capped index
        pos = sessions.searchsorted(d, side="right") - 1 + P.ENTRY_LAG + 21
        assert pos < len(sessions) and sessions[pos] <= cutoff
    assert max(keep) < sessions[-22]
    assert dates[-1] not in keep


def test_shadow_frame_trade_set_predictions_and_blend():
    rng = np.random.default_rng(1)
    r1 = run_table(range(1, 13), rng)
    r2 = run_table(range(3, 15), rng)
    r1.loc[5, "eligible"] = False               # not in the trade set
    r2.loc[[13, 14], "eligible"] = False
    models = {"GB-21": SumModel(), "GB-63": SumModel(1.0)}
    f = S.shadow_frame("2026-11-26", r1, r2, "bullish", "normal", models)
    assert list(f.index) == list(range(1, 15))                       # union of both runs
    trade = f[f["in_trade_set"]]
    assert set(trade.index) == set(range(3, 13)) - {5}
    assert f.loc[[1, 2, 5, 13, 14], "ml"].isna().all()
    assert not f.loc[1, "v2_eligible"] and f.loc[14, "v2_rank"] == f.loc[14, "v2_rank"]
    # ml is the GB-21 percentile in the trade set, rank 1 = highest prediction
    best = trade["pred_21"].idxmax()
    assert trade.loc[best, "ml_rank"] == 1 and trade["ml"].max() == trade.loc[best, "ml"]
    assert np.allclose(trade["combined"], 0.5 * trade["q1"] + 0.5 * trade["ml"])
    assert np.allclose(trade["pred_63"] - trade["pred_21"], 1.0)
    assert (trade["regime_bullish"] == 1.0).all() and (trade["vol_normal"] == 1.0).all()
    assert S.regime_label(trade) == "bullish"


def test_date_metrics_match_the_phase_5a_evaluation():
    rng = np.random.default_rng(2)
    n = 150
    d = pd.Timestamp("2026-01-30")
    data = pd.DataFrame({"date": d, "instrument_id": range(n), "q1": rng.uniform(size=n), "q2": rng.uniform(size=n)})
    data["y21"] = rng.normal(size=n)
    data.loc[:9, "y21"] = np.nan
    preds = data[["date", "instrument_id"]].assign(fold=1, prediction=rng.normal(size=n))
    ref = evaluate_dates(data, preds, 21, [Fold(1, pd.Timestamp("2026-01-01"), pd.Timestamp("2026-06-30"))]).iloc[0]
    g = data.merge(preds, on=["date", "instrument_id"])
    g = g[g["y21"].notna()]
    got = S.date_metrics(g, "prediction", "y21")
    for k in ("residual_ic", "ic_p", "ic_q1", "ic_q2", "corr_p_q1", "corr_p_q2"):
        assert got[k] == pytest.approx(ref[k], abs=0, rel=0)


def _frames(n_dates=6, n=120, seed=3):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2026-12-01", periods=n_dates)
    frames = {}
    for d in dates:
        r1, r2 = run_table(range(n), rng), run_table(range(n), rng)
        frames[d] = S.shadow_frame(d, r1, r2, "sideways", "low", {"GB-21": SumModel(), "GB-63": SumModel()})
    return frames


def test_stability_agreement_and_ic_tables():
    frames = _frames()
    dates = sorted(frames)
    same = {dates[0]: frames[dates[0]], dates[1]: frames[dates[0]]}
    st = S.stability(same, list(same))
    assert st["pred_spearman"].iloc[0] == pytest.approx(1.0) and st["top20_retention"].iloc[0] == 1.0
    ag = S.agreement(frames)
    assert len(ag) == len(dates) and ag["top20_overlap_v1"].between(0, 1).all()
    # forward returns equal to the prediction -> residual IC close to 1 relative to independent q1, q2
    fwd = pd.DataFrame({d: f["pred_21"] for d, f in frames.items()}).T
    table = S.ic_table(frames, fwd, 21)
    assert (table["n"] == 120).all() and (table["residual_ic"] > 0.9).all()
    summ = S.ic_summary(table, 21, S.weekly_dates(dates))
    assert summ["dates_usable"] == len(S.weekly_dates(dates)) and summ["by_regime"]["sideways"]["n"] >= 1
    # too few stocks with a closed window -> no IC, counted but unusable
    empty = S.ic_summary(S.ic_table(frames, fwd.iloc[0:0], 21), 21, dates)
    assert empty["dates_usable"] == 0 and empty["residual_ic"] is None


def test_portfolio_panels_shape():
    frames = _frames(n_dates=2)
    panels = S.portfolio_panels(frames)
    d = sorted(frames)[0]
    assert set(panels) == {"v1", "v2", "ml"}
    assert {"overall", "eligible", "sector"} <= set(panels["v1"][d].columns)
    assert {"rank", "eligible", "sector"} <= set(panels["v2"][d].columns)
    assert panels["ml"][d]["eligible"].all() and len(panels["ml"][d]) == int(frames[d]["in_trade_set"].sum())


def test_weekly_dates_last_of_each_week():
    ds = pd.to_datetime(["2026-11-23", "2026-11-26", "2026-11-27", "2026-11-30", "2026-12-02"])
    assert S.weekly_dates(ds) == [pd.Timestamp("2026-11-27"), pd.Timestamp("2026-12-02")]


def test_write_frame_never_overwrites(tmp_path):
    from workers.jobs.ml_shadow_jobs import write_frame

    frames = _frames(n_dates=1)
    d, f = next(iter(frames.items()))
    assert write_frame(tmp_path, d.date(), f, {"x": 1}) == "written"
    assert write_frame(tmp_path, d.date(), f, {"x": 1}) == "unchanged"
    changed = f.copy()
    changed["ml"] = changed["ml"] * 0.5
    assert write_frame(tmp_path, d.date(), changed, {"x": 2}) == "kept_existing"
    kept = pd.read_parquet(tmp_path / f"{d.date()}.parquet")
    assert np.allclose(kept["ml"].dropna(), f["ml"].dropna())
