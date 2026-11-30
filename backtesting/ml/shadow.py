"""Phase 5b: shadow forward-tracking of the frozen ml_price_v1 (docs/plans/phase-5b-ml-shadow.md).

Pure functions only. The shadow model is the Phase 5a protocol fitted once, on the frozen
baseline, for the block that starts the day after the data cutoff; it is never refitted. Nightly
frames are built with the Phase 5a feature code from the nightly v1 and v2 runs. Nothing here
changes the registered Phase 5a modules or results.
"""

from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

from backtesting.ml import protocol as P
from backtesting.ml.dataset import date_frame, fitted_target
from backtesting.ml.folds import Fold, month_end_dates, purged_train_dates
from backtesting.ml.stats import midrank_pct, newey_west_t, ols_residual, spearman
from backtesting.ml.walkforward import design, make_model

SHADOW_VERSION = "ml_price_v1_shadow"
HEADS = (("GB", 21), ("GB", 63))     # GB-21 is the ml_price_v1 score; GB-63 only for the 63-day residual IC
PRIMARY = "GB-21"
TOP_N = 20
QUANT_COLUMNS = ["symbol", "sector", "v1_eligible", "v1_overall", "v1_rank", "v2_eligible", "v2_rank"]


def head_name(kind: str, horizon: int) -> str:
    return f"{kind}-{horizon}"


def freeze_block_start() -> pd.Timestamp:
    """The shadow block starts the day after the Phase 5a data cutoff."""
    return pd.Timestamp(P.DATA_CUTOFF) + pd.Timedelta(days=1)


def final_train_dates(dates, tr_index: pd.DatetimeIndex, horizon: int) -> list[pd.Timestamp]:
    """Phase 5a's walk-forward rule for a block starting after the cutoff: every snapshot date whose
    target window closes on or before the cutoff (``tr_index`` must itself end at the cutoff)."""
    start = freeze_block_start()
    return purged_train_dates(dates, Fold(0, start, start), tr_index, horizon)


def fit_head(data: pd.DataFrame, kind: str, horizon: int, train_dates) -> tuple[object, dict]:
    """One fit with the registered settings on the given dates (rows with a defined target)."""
    y_fit = fitted_target(data, horizon)
    rows = data["date"].isin(list(train_dates)) & y_fit.notna()
    model = make_model(kind)
    model.fit(design(data.loc[rows], kind), y_fit.loc[rows].to_numpy(dtype=float))
    used = data.loc[rows, "date"]
    return model, {"train_rows": int(rows.sum()), "train_dates": int(used.nunique()),
                   "train_start": str(used.min().date()), "train_end": str(used.max().date())}


def prediction_digest(pred) -> str:
    return hashlib.sha256(np.ascontiguousarray(np.asarray(pred, dtype="<f8")).tobytes()).hexdigest()


# ------------------------------------------------------------------ nightly frame


def shadow_frame(d, run1: pd.DataFrame, run2: pd.DataFrame, regime: str, vol_state: str,
                 models: dict) -> pd.DataFrame:
    """One scored date. ``run1``/``run2``: nightly v1/v2 run tables indexed by instrument_id (scores,
    rank, eligible, sector, symbol and the raw factor columns). ``models``: {head name: fitted model}.

    Rows: every stock in either run. Trade-set rows (eligible in both) carry the Phase 5a features,
    q1, q2, one prediction per head, ``ml`` (percentile of the GB-21 prediction within the trade
    set), ``ml_rank`` (1 = best) and ``combined`` (the Phase 5a 0.5 q1 + 0.5 ml blend, research only).
    """
    d = pd.Timestamp(d)
    trade = date_frame(d, run1, run2, regime, vol_state, {}).set_index("instrument_id")
    for kind, h in HEADS:
        name = head_name(kind, h)
        trade[f"pred_{h}"] = models[name].predict(design(trade, kind)) if len(trade) else np.array([])
    trade["ml"] = midrank_pct(trade["pred_21"])
    trade["ml_rank"] = trade["ml"].rank(ascending=False, method="first")
    trade["combined"] = (1 - P.BLEND_ML) * trade["q1"] + P.BLEND_ML * trade["ml"]
    trade = trade.drop(columns=["sector", "date"])

    ids = run1.index.union(run2.index).sort_values()
    out = pd.DataFrame(index=ids)
    out.index.name = "instrument_id"
    out["symbol"] = run1["symbol"].reindex(ids).fillna(run2["symbol"].reindex(ids)) if "symbol" in run1 else None
    out["sector"] = run1["sector"].reindex(ids).fillna(run2["sector"].reindex(ids))
    out["v1_eligible"] = run1["eligible"].reindex(ids).astype("boolean").fillna(False).astype(bool)
    out["v1_overall"] = run1["overall"].reindex(ids).astype(float)
    out["v1_rank"] = run1["rank"].reindex(ids).astype(float)
    out["v2_eligible"] = run2["eligible"].reindex(ids).astype("boolean").fillna(False).astype(bool)
    out["v2_rank"] = run2["rank"].reindex(ids).astype(float)
    out["in_trade_set"] = out.index.isin(trade.index)
    out = out.join(trade)
    out["date"] = d
    return out


# ------------------------------------------------------------------ tracking metrics


def date_metrics(g: pd.DataFrame, pred_col: str, y_col: str) -> dict:
    """The Phase 5a per-date evaluation (``walkforward.evaluate_dates``) on one sample: trade-set
    stocks with a defined target. p, q1, q2 are percentiles within the sample; e is the residual
    of OLS p ~ 1 + q1 + q2; residual IC = Spearman(e, y)."""
    p, q1, q2 = midrank_pct(g[pred_col]), midrank_pct(g["q1"]), midrank_pct(g["q2"])
    e = ols_residual(p, pd.DataFrame({"q1": q1, "q2": q2}))
    y = g[y_col]
    return {"residual_ic": spearman(e, y), "ic_p": spearman(p, y), "ic_q1": spearman(q1, y),
            "ic_q2": spearman(q2, y), "corr_p_q1": spearman(p, q1), "corr_p_q2": spearman(p, q2)}


def regime_label(frame: pd.DataFrame) -> str:
    for lbl in P.REGIME_LABELS:
        col = f"regime_{lbl}"
        if col in frame and frame[col].max() == 1.0:
            return lbl
    return "unknown"


def weekly_dates(dates) -> list[pd.Timestamp]:
    """Last scored date of each week (weeks end on Friday, as the snapshot grid)."""
    s = pd.Series(sorted(pd.Timestamp(d) for d in dates))
    if s.empty:
        return []
    return list(s.groupby(s.dt.to_period("W-FRI")).max())


def ic_table(frames: dict, fwd: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Per scored date: sample size and, when it has >= MIN_STOCKS stocks with a closed window,
    the residual IC of the head for ``horizon`` against its own horizon's return."""
    rows = []
    for d in sorted(frames):
        f = frames[d]
        t = f[f["in_trade_set"]].copy()
        rec = {"date": d, "regime": regime_label(t), "n": 0}
        if d in fwd.index:
            t["y"] = fwd.loc[d].reindex(t.index).astype(float)
            g = t[t["y"].notna()]
            rec["n"] = len(g)
            if len(g) >= P.MIN_STOCKS:
                rec.update(date_metrics(g, f"pred_{horizon}", "y"))
        rows.append(rec)
    return pd.DataFrame(rows)


def ic_summary(table: pd.DataFrame, horizon: int, dates: list) -> dict:
    """Pooled mean and Newey-West t (L = ceil(h/21)) of the residual IC over ``dates``, plus the
    raw ICs and the residual IC by regime. Dates without a usable sample are skipped (and counted)."""
    lags = P.nw_lags(horizon)
    sub = table[table["date"].isin(dates)] if len(table) else table
    usable = sub[sub["n"] >= P.MIN_STOCKS].sort_values("date") if "residual_ic" in sub else sub.iloc[0:0]
    out = {"horizon": horizon, "nw_lags": lags, "dates_considered": len(sub), "dates_usable": len(usable),
           "first": str(usable["date"].min().date()) if len(usable) else None,
           "last": str(usable["date"].max().date()) if len(usable) else None}
    if not len(usable):
        return out | {"residual_ic": None}
    out["residual_ic"] = newey_west_t(usable["residual_ic"], lags)
    for col in ("ic_p", "ic_q1", "ic_q2"):
        out[col] = newey_west_t(usable[col], lags)
    out["mean_corr_p_q1"] = float(usable["corr_p_q1"].mean())
    out["mean_corr_p_q2"] = float(usable["corr_p_q2"].mean())
    out["by_regime"] = {r: {"n": len(g), "mean": float(g["residual_ic"].mean())}
                        for r, g in usable.groupby("regime")}
    return out


def top_ids(frame: pd.DataFrame, column: str, n: int = TOP_N, higher_is_better: bool = True,
            mask: str | None = None) -> set:
    f = frame[frame[mask]] if mask else frame
    s = f[column].dropna()
    s = s.sort_values(ascending=not higher_is_better, kind="mergesort")
    return set(s.index[:n])


def stability(frames: dict, dates: list) -> pd.DataFrame:
    """Between consecutive dates in ``dates``: Spearman of the GB-21 prediction over the stocks in
    both trade sets, and the share of the ML top 20 that is still in the top 20."""
    rows = []
    ds = sorted(pd.Timestamp(d) for d in dates)
    for a, b in zip(ds, ds[1:], strict=False):
        fa, fb = frames[a], frames[b]
        common = fa.index[fa["in_trade_set"]].intersection(fb.index[fb["in_trade_set"]])
        ta, tb = top_ids(fa, "ml", mask="in_trade_set"), top_ids(fb, "ml", mask="in_trade_set")
        rows.append({"date": b, "previous": a, "n_common": len(common),
                     "pred_spearman": spearman(fa.loc[common, "pred_21"], fb.loc[common, "pred_21"]),
                     "top20_retention": len(ta & tb) / TOP_N if ta else float("nan")})
    return pd.DataFrame(rows)


def agreement(frames: dict) -> pd.DataFrame:
    """Per date: rank correlation of the ML percentile with each quant model (trade set) and the
    overlap of the ML top 20 with the v1 and v2 top 20 (each by its own rank among its eligible)."""
    rows = []
    for d in sorted(frames):
        f = frames[d]
        t = f[f["in_trade_set"]]
        ml = top_ids(f, "ml", mask="in_trade_set")
        v1 = top_ids(f, "v1_rank", higher_is_better=False, mask="v1_eligible")
        v2 = top_ids(f, "v2_rank", higher_is_better=False, mask="v2_eligible")
        rows.append({"date": d, "n_trade_set": len(t),
                     "spearman_ml_q1": spearman(t["ml"], t["q1"]), "spearman_ml_q2": spearman(t["ml"], t["q2"]),
                     "top20_overlap_v1": len(ml & v1) / TOP_N if ml else float("nan"),
                     "top20_overlap_v2": len(ml & v2) / TOP_N if ml else float("nan")})
    return pd.DataFrame(rows)


def portfolio_panels(frames: dict) -> dict:
    """{name: {date: snapshot}} in the shape the backtest simulator reads, one per tracked model:
    v1 (overall among v1-eligible), v2 (rank among v2-eligible), ml (ml and combined in the trade set)."""
    v1, v2, ml = {}, {}, {}
    for d, f in frames.items():
        v1[d] = pd.DataFrame({"overall": f["v1_overall"], "rank": f["v1_rank"], "eligible": f["v1_eligible"],
                              "sector": f["sector"]})
        v2[d] = pd.DataFrame({"rank": f["v2_rank"], "eligible": f["v2_eligible"], "sector": f["sector"]})
        t = f[f["in_trade_set"]]
        ml[d] = pd.DataFrame({"ml": t["ml"], "combined": t["combined"], "eligible": True, "sector": t["sector"]})
    return {"v1": v1, "v2": v2, "ml": ml}


__all__ = ["HEADS", "PRIMARY", "SHADOW_VERSION", "TOP_N", "QUANT_COLUMNS", "agreement", "date_metrics",
           "final_train_dates", "fit_head", "freeze_block_start", "head_name", "ic_summary", "ic_table",
           "month_end_dates", "portfolio_panels", "prediction_digest", "regime_label", "shadow_frame",
           "stability", "top_ids", "weekly_dates"]
