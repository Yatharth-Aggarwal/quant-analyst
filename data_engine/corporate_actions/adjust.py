"""Corporate-action adjustment (pure functions).

Raw prices are stored untouched. An adjustment factor applies to every raw price dated
strictly BEFORE the action's ex-date:
  * split / bonus / demerger (kind='price'): factor = 1 / ratio  (2.0 ratio -> halve old prices)
  * dividend      (kind='dividend'): factor = 1 - dividend / prior raw close (total-return series)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

FACTOR_COLUMNS = ["instrument_id", "ex_date", "kind", "factor"]


def compute_adjustment_factors(actions: pd.DataFrame, raw_prices: pd.DataFrame) -> pd.DataFrame:
    """actions: [instrument_id, ex_date, action_type, ratio, amount];
    raw_prices: [instrument_id, date, close] (needed for dividend factors)."""
    if actions is None or actions.empty:
        return pd.DataFrame(columns=FACTOR_COLUMNS)
    acts = actions.copy()
    acts["ex_date"] = pd.to_datetime(acts["ex_date"])
    rows = []

    price_acts = acts[acts["action_type"].isin(["split", "bonus", "demerger"]) & (acts["ratio"] > 0)]
    for (iid, ex), g in price_acts.groupby(["instrument_id", "ex_date"]):
        rows.append((iid, ex, "price", float(np.prod(1.0 / g["ratio"].astype(float)))))

    divs = acts[(acts["action_type"] == "dividend") & (acts["amount"] > 0)]
    if not divs.empty and raw_prices is not None and not raw_prices.empty:
        px = raw_prices[["instrument_id", "date", "close"]].copy()
        px["date"] = pd.to_datetime(px["date"])
        px = px.sort_values("date")
        by_inst = {k: g for k, g in px.groupby("instrument_id")}
        for (iid, ex), g in divs.groupby(["instrument_id", "ex_date"]):
            p = by_inst.get(iid)
            if p is None:
                continue
            prior = p[p["date"] < ex]
            if prior.empty:
                continue
            prev_close = float(prior["close"].iloc[-1])
            factor = 1.0 - float(g["amount"].sum()) / prev_close
            if 0 < factor < 1:
                rows.append((iid, ex, "dividend", factor))

    out = pd.DataFrame(rows, columns=FACTOR_COLUMNS)
    out["ex_date"] = pd.to_datetime(out["ex_date"]).dt.date
    return out


def _cumulative_factor(dates: np.ndarray, ex_dates: np.ndarray, factors: np.ndarray) -> np.ndarray:
    """For each date: product of factors whose ex_date > date."""
    if len(ex_dates) == 0:
        return np.ones(len(dates))
    order = np.argsort(ex_dates)
    ex_sorted, f_sorted = ex_dates[order], factors[order]
    suffix = np.append(np.cumprod(f_sorted[::-1])[::-1], 1.0)
    idx = np.searchsorted(ex_sorted, dates, side="right")
    return suffix[idx]


def apply_adjustments(prices: pd.DataFrame, factors: pd.DataFrame) -> pd.DataFrame:
    """prices: raw [instrument_id, date, open, high, low, close, volume, ...].

    Returns prices with adjusted open/high/low/close/volume, plus raw_close and tr_close.
    """
    out = prices.copy()
    out["date"] = pd.to_datetime(out["date"])
    out["raw_close"] = out["close"]
    pf = np.ones(len(out))
    df = np.ones(len(out))
    if factors is not None and not factors.empty:
        f = factors.copy()
        f["ex_date"] = pd.to_datetime(f["ex_date"])
        f_groups = {k: g for k, g in f.groupby("instrument_id")}
        positions = {k: v for k, v in out.groupby("instrument_id").indices.items()}
        dates = out["date"].values
        for iid, pos in positions.items():
            g = f_groups.get(iid)
            if g is None:
                continue
            for kind, target in (("price", pf), ("dividend", df)):
                k = g[g["kind"] == kind]
                if not k.empty:
                    target[pos] = _cumulative_factor(dates[pos], k["ex_date"].values, k["factor"].values)
    for col in ("open", "high", "low", "close"):
        out[col] = out[col] * pf
    out["volume"] = out["volume"] / pf
    out["tr_close"] = out["close"] * df
    return out
