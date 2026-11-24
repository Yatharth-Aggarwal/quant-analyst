"""Infer corporate actions from overnight price gaps (pure).

Neither NSE bhavcopy format adjusts PREVCLOSE on ex-dates, and free split data
(yfinance) exists only for stocks listed today. For everything else, including
delisted stocks, an *overnight* gap (open vs previous close) is the tell-tale:
daily price bands make gaps of this size practically impossible without a
corporate action, whereas genuine crashes usually happen intraday.

  * gap >= min_split_gap matching a standard split/bonus ratio (within tolerance)
      -> 'split' with that exact ratio
  * any other gap >= min_demerger_gap (price falls)
      -> 'demerger' with ratio = prev_close / open (value-preserving approximation)

Guards against data noise:
  * the open may differ from the exact ratio because the stock also moved overnight, so
    standard ratios are matched within ``tolerance`` (5%) and the EXACT ratio is used
  * gaps after a suspension longer than ``max_gap_days`` are real re-pricings, not actions
  * stocks below ``min_price`` are ignored (a single INR 0.05 tick looks like a 1.5x "split")
  * a gap reversed by an opposite gap within ``round_trip_days`` (product of ratios ~1) is a
    suspected bad tick, not a corporate action: it is returned as a data-quality suspect instead
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# Shares-per-old-share multipliers for common Indian splits / bonus issues.
STANDARD_RATIOS = np.array([4 / 3, 1.5, 5 / 3, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 10.0, 20.0])


def infer_gap_events(raw: pd.DataFrame, known: pd.DataFrame | None = None, min_split_gap: float = 0.25,
                     min_demerger_gap: float = 0.35, tolerance: float = 0.05,
                     exclusion_days: int = 5, min_price: float = 5.0, round_trip_days: int = 14,
                     round_trip_tol: float = 0.08, max_gap_days: int = 30, return_suspects: bool = False):
    """raw: [instrument_id, date, open, close] RAW prices.
    known: existing actions [instrument_id, ex_date] (events near these are not re-inferred).

    Returns [instrument_id, ex_date, action_type, ratio, gap].
    """
    cols = ["instrument_id", "ex_date", "action_type", "ratio", "gap"]
    empty = pd.DataFrame(columns=cols)
    if raw is None or raw.empty:
        return (empty, []) if return_suspects else empty
    px = raw[["instrument_id", "date", "open", "close"]].copy()
    px["date"] = pd.to_datetime(px["date"])
    px = px.sort_values(["instrument_id", "date"])
    px["prev_close"] = px.groupby("instrument_id")["close"].shift(1)
    px["prev_date"] = px.groupby("instrument_id")["date"].shift(1)
    px = px.dropna(subset=["prev_close", "open"])
    # a gap after a long suspension is a genuine re-pricing, not a corporate action
    px = px[(px["date"] - px["prev_date"]).dt.days <= max_gap_days]
    px = px[(px["prev_close"] >= min_price) & (px["open"] > 0)]
    px["ratio_price"] = px["open"] / px["prev_close"]
    cand = px[(px["ratio_price"] <= 1 - min_split_gap) | (px["ratio_price"] >= 1 / (1 - min_split_gap))]
    if cand.empty:
        return (empty, []) if return_suspects else empty

    # Round trips: an up-gap and a down-gap that cancel within a few days are bad ticks.
    suspects, bad = [], set()
    cand = cand.reset_index(drop=True)
    for iid, g in cand.groupby("instrument_id"):
        items = list(g.itertuples())
        for a in items:
            for b in items:
                if b.Index <= a.Index or (b.date - a.date).days > round_trip_days:
                    continue
                if abs(a.ratio_price * b.ratio_price - 1) <= round_trip_tol:
                    bad.update({a.Index, b.Index})
                    suspects.append({
                        "instrument_id": int(iid), "trade_date": a.date.date(), "check_name": "bad_tick_suspect",
                        "severity": "warning",
                        "detail": {"first": a.date.date().isoformat(), "second": b.date.date().isoformat(),
                                   "gap_first": round(float(a.ratio_price - 1), 4),
                                   "gap_second": round(float(b.ratio_price - 1), 4)}})
    cand = cand.drop(index=list(bad))

    known_by = {}
    if known is not None and not known.empty:
        k = known.assign(ex_date=pd.to_datetime(known["ex_date"]))
        known_by = {i: g["ex_date"].values for i, g in k.groupby("instrument_id")}

    rows = []
    window = np.timedelta64(exclusion_days, "D")
    for r in cand.itertuples(index=False):
        near = known_by.get(r.instrument_id)
        if near is not None and np.any(np.abs(near - np.datetime64(r.date)) <= window):
            continue
        mult = 1.0 / r.ratio_price if r.ratio_price < 1 else r.ratio_price  # magnitude of the move
        rel = np.abs(STANDARD_RATIOS - mult) / STANDARD_RATIOS
        best = int(rel.argmin())
        if rel[best] <= tolerance:
            ratio = float(STANDARD_RATIOS[best]) if r.ratio_price < 1 else 1.0 / float(STANDARD_RATIOS[best])
            rows.append((r.instrument_id, r.date.date(), "split", ratio, r.ratio_price - 1))
        elif r.ratio_price <= 1 - min_demerger_gap:
            rows.append((r.instrument_id, r.date.date(), "demerger", float(1.0 / r.ratio_price), r.ratio_price - 1))
    events = pd.DataFrame(rows, columns=cols)
    return (events, suspects) if return_suspects else events
