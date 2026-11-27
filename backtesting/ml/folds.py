"""Expanding walk-forward folds with the pre-registered purge."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from backtesting.ml import protocol as P
from backtesting.research.factor_ic import exit_date


@dataclass(frozen=True)
class Fold:
    id: int
    test_start: pd.Timestamp
    test_end: pd.Timestamp

    def contains(self, d) -> bool:
        return self.test_start <= pd.Timestamp(d) <= self.test_end


def make_folds(first_test: str = P.FIRST_TEST, end: str = P.DATA_CUTOFF, months: int = P.TEST_MONTHS) -> list[Fold]:
    """Six-month test blocks from ``first_test``; the last one ends at ``end``."""
    out, start, end_ts = [], pd.Timestamp(first_test), pd.Timestamp(end)
    while start <= end_ts:
        stop = min(start + pd.DateOffset(months=months) - pd.Timedelta(days=1), end_ts)
        out.append(Fold(len(out) + 1, start, stop))
        start = start + pd.DateOffset(months=months)
    return out


def purged_train_dates(dates, fold: Fold, tr_index: pd.DatetimeIndex, horizon: int,
                       lag: int = P.ENTRY_LAG) -> list[pd.Timestamp]:
    """Snapshot dates whose target window closes strictly before the fold's first test date
    (the rule of ``walk_forward.leakage_safe_train_dates``); expanding, so every earlier date counts."""
    keep = []
    for d in sorted(pd.Timestamp(x) for x in dates):
        if d >= fold.test_start:
            break
        e = exit_date(tr_index, d, horizon, lag)
        if e is not None and e < fold.test_start:
            keep.append(d)
    return keep


def month_end_dates(dates) -> list[pd.Timestamp]:
    """Last snapshot of each calendar month (the monthly backtest signal dates)."""
    s = pd.Series(sorted(pd.Timestamp(d) for d in dates))
    return list(s.groupby(s.dt.to_period("M")).max())


def fold_of(folds: list[Fold], d) -> Fold | None:
    return next((f for f in folds if f.contains(d)), None)
