"""Walk-forward / out-of-sample validation of sub-score weightings.

The objective is ROBUSTNESS, not maximum historical return. Candidates are deliberately
simple and constrained:
  * doc       - the platform plan's fixed weights
  * equal     - all sub-scores equally weighted
  * ic_robust - weights proportional to positive trailing ICIR estimated on the TRAIN
                window only, capped per sub-score and shrunk toward equal weights
Weights chosen for a test window never use forward returns that end on or after the
start of that window (label-leakage guard).
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from backtesting.research.factor_ic import exit_date
from backtesting.strategies.spec import resolve_weights


@dataclass(frozen=True)
class Window:
    train_start: pd.Timestamp
    train_end: pd.Timestamp
    test_start: pd.Timestamp
    test_end: pd.Timestamp


def make_windows(dates: list, train_months: int = 36, test_months: int = 12, step_months: int | None = None,
                 min_train_months: int | None = None, start=None) -> list[Window]:
    """Rolling windows over snapshot dates. Training uses [test_start - train_months, test_start)."""
    dates = sorted(pd.Timestamp(d) for d in dates)
    if not dates:
        return []
    step = step_months or test_months
    first = pd.Timestamp(start) if start else dates[0]
    test_start = first + pd.DateOffset(months=min_train_months or train_months)
    out = []
    while test_start <= dates[-1]:
        test_end = min(test_start + pd.DateOffset(months=test_months) - pd.Timedelta(days=1), dates[-1])
        train_start = max(first, test_start - pd.DateOffset(months=train_months))
        out.append(Window(train_start, test_start - pd.Timedelta(days=1), test_start, test_end))
        test_start = test_start + pd.DateOffset(months=step)
    return out


def leakage_safe_train_dates(ic: pd.DataFrame, window: Window, tr_index: pd.DatetimeIndex, horizon: int,
                             lag: int = 1) -> pd.DatetimeIndex:
    """IC dates inside the train window whose forward-return window closes BEFORE test start."""
    cand = ic.index[(ic.index >= window.train_start) & (ic.index <= window.train_end)]
    keep = [d for d in cand if (e := exit_date(tr_index, d, horizon, lag)) is not None and e < window.test_start]
    return pd.DatetimeIndex(keep)


def cap_and_normalise(w: pd.Series, cap: float, max_iter: int = 50) -> pd.Series:
    w = w.clip(lower=0)
    if w.sum() <= 0:
        return w
    w = w / w.sum()
    if cap * len(w[w > 0]) < 1:
        return w
    for _ in range(max_iter):
        over = w > cap + 1e-12
        if not over.any():
            break
        excess = (w[over] - cap).sum()
        w[over] = cap
        free = (w < cap) & (w > 0)
        if not free.any():
            break
        w[free] += excess * w[free] / w[free].sum()
    return w


def ic_robust_weights(ic: pd.DataFrame, train_dates: pd.DatetimeIndex, subscores: list[str], cap: float = 0.35,
                      shrink: float = 0.5, min_dates: int = 12) -> dict[str, float]:
    """ICIR-proportional (positive only), capped, shrunk toward equal. Falls back to equal."""
    avail = [g for g in subscores if g in ic.columns and ic.loc[train_dates, g].notna().sum() >= min_dates]
    if not avail:
        return resolve_weights("equal", subscores)
    sub = ic.loc[train_dates, avail]
    # std floor: a perfectly consistent IC deserves the cap, not a division-by-zero NaN
    icir = (sub.mean() / sub.std(ddof=1).clip(lower=1e-6)).fillna(0)
    raw = cap_and_normalise(icir.clip(lower=0), cap)
    equal = pd.Series(1.0 / len(avail), index=avail)
    w = equal if raw.sum() <= 0 else shrink * equal + (1 - shrink) * raw
    w = cap_and_normalise(w, cap) if len(avail) * cap >= 1 else w
    return {g: float(w.get(g, 0.0)) for g in subscores}


def window_weights(ic: pd.DataFrame, windows: list[Window], tr_index: pd.DatetimeIndex, horizon: int,
                   subscores: list[str], **kw) -> list[dict]:
    out = []
    for w in windows:
        train = leakage_safe_train_dates(ic, w, tr_index, horizon)
        out.append({"window": w, "train_dates": len(train),
                    "weights": ic_robust_weights(ic, train, subscores, **kw)})
    return out


def weights_lookup(schedule: list[dict]):
    """date -> weights for the test window containing that date."""
    def f(d):
        d = pd.Timestamp(d)
        for item in schedule:
            w = item["window"]
            if w.test_start <= d <= w.test_end:
                return item["weights"]
        return None
    return f
