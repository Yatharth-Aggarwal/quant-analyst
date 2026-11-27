"""Walk-forward fitting and the pre-registered residual-IC evaluation."""

from __future__ import annotations

import numpy as np
import pandas as pd

from backtesting.ml import protocol as P
from backtesting.ml.dataset import fitted_target
from backtesting.ml.folds import Fold, month_end_dates, purged_train_dates
from backtesting.ml.stats import holm, midrank_pct, newey_west_t, ols_residual, one_sided_p, spearman


def make_model(kind: str):
    if kind == "GB":
        from sklearn.ensemble import HistGradientBoostingRegressor

        return HistGradientBoostingRegressor(**P.GB_PARAMS)
    if kind == "RL":
        from sklearn.linear_model import Ridge

        return Ridge(**P.RIDGE_PARAMS)
    raise ValueError(kind)


def feature_columns(kind: str) -> list[str]:
    return P.STOCK_FEATURES + P.REGIME_FEATURES if kind == "GB" else list(P.STOCK_FEATURES)


def design(data: pd.DataFrame, kind: str) -> np.ndarray:
    X = data[feature_columns(kind)]
    if kind == "RL":
        X = X.fillna(P.RIDGE_FILL)
    return X.to_numpy(dtype=float)


def walk_forward(data: pd.DataFrame, kind: str, horizon: int, folds: list[Fold], tr_index: pd.DatetimeIndex,
                 keep_models: bool = False) -> tuple[pd.DataFrame, list[dict]]:
    """Predictions for every row dated inside a test fold, each from the model of its fold, fitted
    on all purged earlier dates. Returns (predictions, per-fold training info)."""
    y_fit = fitted_target(data, horizon)
    dates = sorted(data["date"].unique())
    preds, info = [], []
    for fold in folds:
        train_dates = purged_train_dates(dates, fold, tr_index, horizon)
        train = data["date"].isin(train_dates) & y_fit.notna()
        test = (data["date"] >= fold.test_start) & (data["date"] <= fold.test_end)
        rec = {"fold": fold.id, "test_start": fold.test_start, "test_end": fold.test_end,
               "train_start": min(train_dates) if train_dates else None,
               "train_end": max(train_dates) if train_dates else None,
               "train_dates": len(train_dates), "train_rows": int(train.sum()), "test_rows": int(test.sum())}
        if not train.any() or not test.any():
            info.append(rec)
            continue
        model = make_model(kind)
        model.fit(design(data.loc[train], kind), y_fit.loc[train].to_numpy(dtype=float))
        part = data.loc[test, ["date", "instrument_id"]].copy()
        part["fold"] = fold.id
        part["prediction"] = model.predict(design(data.loc[test], kind))
        preds.append(part)
        if keep_models:
            rec["model"] = model
        info.append(rec)
    out = pd.concat(preds, ignore_index=True) if preds else pd.DataFrame(
        columns=["date", "instrument_id", "fold", "prediction"])
    return out, info


def evaluate_dates(data: pd.DataFrame, preds: pd.DataFrame, horizon: int, folds: list[Fold]) -> pd.DataFrame:
    """Per month-end evaluation date: residual IC and the reported (not decisive) diagnostics.

    The sample at t is the eligible-in-both stocks with a defined target; p, q1, q2 are their
    percentiles within it; e is the residual of OLS p ~ 1 + q1 + q2; residual IC = Spearman(e, y).
    """
    y = f"y{horizon}"
    merged = data.merge(preds[["date", "instrument_id", "fold", "prediction"]], on=["date", "instrument_id"])
    rows = []
    for d in month_end_dates(data["date"].unique()):
        fold = next((f for f in folds if f.contains(d)), None)
        if fold is None:
            continue
        g = merged[(merged["date"] == d) & merged[y].notna()]
        rec = {"date": d, "fold": fold.id, "n": len(g)}
        if len(g) >= P.MIN_STOCKS:
            p, q1, q2 = midrank_pct(g["prediction"]), midrank_pct(g["q1"]), midrank_pct(g["q2"])
            e = ols_residual(p, pd.DataFrame({"q1": q1, "q2": q2}))
            rec.update({"residual_ic": spearman(e, g[y]), "ic_p": spearman(p, g[y]), "ic_q1": spearman(q1, g[y]),
                        "ic_q2": spearman(q2, g[y]), "corr_p_q1": spearman(p, q1), "corr_p_q2": spearman(p, q2)})
        rows.append(rec)
    return pd.DataFrame(rows)


def summarize(per_date: pd.DataFrame, horizon: int, folds: list[Fold]) -> dict:
    """Valid folds, then the pooled Newey-West test on the residual IC of the valid folds' dates."""
    lags = P.nw_lags(horizon)
    usable = per_date[per_date["n"] >= P.MIN_STOCKS] if len(per_date) else per_date
    per_fold = {}
    for f in folds:
        u = usable[usable["fold"] == f.id] if len(usable) else usable
        per_fold[f.id] = {"usable_dates": len(u), "valid": len(u) >= P.MIN_EVAL_DATES,
                          "residual_ic_mean": float(u["residual_ic"].mean()) if len(u) else None}
    valid = [k for k, v in per_fold.items() if v["valid"]]
    pooled = usable[usable["fold"].isin(valid)].sort_values("date") if len(usable) else usable
    test = newey_west_t(pooled["residual_ic"] if len(pooled) else [], lags)
    out = {"horizon": horizon, "nw_lags": lags, "valid_folds": len(valid), "valid_fold_ids": valid,
           "enough_folds": len(valid) >= P.MIN_VALID_FOLDS, "n_dates": test["n"],
           "residual_ic": test, "p_one_sided": one_sided_p(test["t"]), "per_fold": per_fold}
    for col in ("ic_p", "ic_q1", "ic_q2"):
        out[col] = newey_west_t(pooled[col], lags) if len(pooled) else None
    for col in ("corr_p_q1", "corr_p_q2"):
        out[f"mean_{col}"] = float(pooled[col].mean()) if len(pooled) else None
    out["mostly_reproduces_quant"] = bool(out["mean_corr_p_q1"] is not None and out["mean_corr_p_q1"] > P.REPRODUCE_FLAG)
    return out


def decide_tests(summaries: dict[str, dict]) -> dict:
    """Holm across the four tests; a test passes with enough valid folds, t >= 2 and adjusted p < alpha.
    The candidate is the first passing test in the fixed priority order."""
    adj = holm({k: s["p_one_sided"] for k, s in summaries.items()})
    out = {}
    for k, s in summaries.items():
        t = s["residual_ic"]["t"]
        passed = bool(s["enough_folds"] and t is not None and np.isfinite(t) and t >= P.T_MIN and adj[k] < P.ALPHA)
        out[k] = {"t": t, "p_one_sided": s["p_one_sided"], "p_holm": adj[k], "valid_folds": s["valid_folds"],
                  "enough_folds": s["enough_folds"], "passes": passed}
    order = [f"{m}-{h}" for m, h in P.TESTS]
    candidate = next((k for k in order if out.get(k, {}).get("passes")), None)
    return {"tests": out, "candidate": candidate}
