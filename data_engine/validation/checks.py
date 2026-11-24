"""Data-quality checks (pure). Each returns a list of issue dicts:

    {instrument_id, trade_date, check_name, severity, detail}

severity: 'critical' blocks an instrument from ranking; 'warning' / 'info' are reported.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

Issue = dict


def _issue(iid, d, check, severity, **detail) -> Issue:
    if isinstance(d, pd.Timestamp):
        d = d.date()
    return {"instrument_id": None if iid is None else int(iid), "trade_date": d, "check_name": check,
            "severity": severity, "detail": detail}


def check_ohlc_sanity(prices: pd.DataFrame, rel_tol: float = 1e-3) -> list[Issue]:
    """Non-positive prices, high/low inconsistent with open/close, negative volume."""
    if prices.empty:
        return []
    p = prices
    hi_ok = p["high"] >= np.maximum(p["open"], p["close"]) * (1 - rel_tol)
    lo_ok = p["low"] <= np.minimum(p["open"], p["close"]) * (1 + rel_tol)
    pos_ok = (p[["open", "high", "low", "close"]] > 0).all(axis=1)
    vol_ok = p["volume"] >= 0
    bad = p[~(hi_ok & lo_ok & pos_ok & vol_ok)]
    return [
        _issue(r.instrument_id, r.date, "ohlc_sanity", "critical",
               open=float(r.open), high=float(r.high), low=float(r.low), close=float(r.close),
               volume=float(r.volume))
        for r in bad.itertuples()
    ]


def check_price_jumps(adjusted: pd.DataFrame, threshold: float = 0.30) -> list[Issue]:
    """Adjusted close-to-close moves beyond ``threshold``: usually a missing corporate action."""
    issues = []
    for iid, g in adjusted.sort_values("date").groupby("instrument_id"):
        ret = g["close"].pct_change()
        for r in g[ret.abs() > threshold].assign(ret=ret[ret.abs() > threshold]).itertuples():
            issues.append(_issue(iid, r.date, "price_jump", "warning", ret=round(float(r.ret), 4),
                                 hint="possible missing split/bonus or bad tick"))
    return issues


def check_missing_sessions(prices: pd.DataFrame, sessions: pd.DatetimeIndex,
                           min_missing: int = 1) -> list[Issue]:
    """Exchange sessions (from the benchmark calendar) absent for an instrument within its own range."""
    issues = []
    sessions = pd.DatetimeIndex(sessions)
    for iid, g in prices.groupby("instrument_id"):
        d = pd.DatetimeIndex(pd.to_datetime(g["date"]))
        expected = sessions[(sessions >= d.min()) & (sessions <= d.max())]
        missing = expected.difference(d)
        if len(missing) >= min_missing:
            sev = "warning" if len(missing) > 5 else "info"
            issues.append(_issue(iid, None, "missing_sessions", sev, count=int(len(missing)),
                                 sample=[x.date().isoformat() for x in missing[:5]]))
    return issues


def check_staleness(last_dates: pd.Series, expected: date, max_lag_sessions: int,
                    sessions: pd.DatetimeIndex) -> list[Issue]:
    """Instruments whose latest price is more than ``max_lag_sessions`` sessions behind ``expected``."""
    sessions = pd.DatetimeIndex(sessions).sort_values()
    issues = []
    exp = pd.Timestamp(expected)
    for iid, last in last_dates.items():
        last = pd.Timestamp(last)
        lag = int(((sessions > last) & (sessions <= exp)).sum())
        if lag > max_lag_sessions:
            issues.append(_issue(iid, None, "stale_price", "warning", last_date=last.date().isoformat(),
                                 sessions_behind=lag))
    return issues


def reconcile_closes(primary: pd.DataFrame, secondary: pd.DataFrame, tolerance: float = 0.01,
                     primary_name: str = "primary", secondary_name: str = "secondary") -> list[Issue]:
    """Compare raw closes from two sources on overlapping (instrument, date)."""
    m = primary[["instrument_id", "date", "close"]].merge(
        secondary[["instrument_id", "date", "close"]], on=["instrument_id", "date"], suffixes=("_a", "_b"))
    if m.empty:
        return []
    diff = (m["close_a"] / m["close_b"] - 1).abs()
    return [
        _issue(r.instrument_id, r.date, "source_reconciliation", "warning",
               **{primary_name: float(r.close_a), secondary_name: float(r.close_b)},
               rel_diff=round(float(d), 5))
        for r, d in zip(m[diff > tolerance].itertuples(), diff[diff > tolerance], strict=True)
    ]


def check_fundamentals(statements: pd.DataFrame) -> list[Issue]:
    """Basic sanity on long-format statements."""
    if statements.empty:
        return []
    issues = []
    bad = statements[
        statements["line_item"].isin(["total_assets", "revenue", "shares_outstanding"]) & (statements["value"] < 0)
    ]
    for r in bad.itertuples():
        issues.append(_issue(r.instrument_id, None, "fundamentals_negative", "warning", line_item=r.line_item,
                             period_end=str(r.period_end), value=float(r.value)))
    return issues
