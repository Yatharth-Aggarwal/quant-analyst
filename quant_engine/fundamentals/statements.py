"""Helpers over long-format financial statements for ONE instrument.

Expected columns: period_end, period_type ('Q' | 'A' | 'S' snapshot), line_item, value,
published_date. Callers must already have applied the point-in-time filter
(published_date <= as_of). Quarterly, annual and TTM figures are kept separate
(doc §9); TTM is derived here, never stored as if it were reported.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from quant_engine.utils import NAN

_EMPTY = pd.Series(dtype=float)


@dataclass(frozen=True)
class Value:
    value: float
    period_end: pd.Timestamp | None
    basis: str  # 'ttm' | 'annual' | 'latest' | 'missing'


MISSING = Value(NAN, None, "missing")


class StatementBook:
    """One instrument's statements, indexed once by (line_item, period_type)."""

    def __init__(self, f: pd.DataFrame):
        self._series: dict[tuple[str, str | None], pd.Series] = {}
        if f is None or f.empty:
            return
        df = f.dropna(subset=["value"]).copy()
        df["period_end"] = pd.to_datetime(df["period_end"])
        df["published_date"] = pd.to_datetime(df["published_date"])
        # Restatements: the latest *published* value for a period wins.
        df = df.sort_values(["line_item", "period_type", "period_end", "published_date"])
        for (item, ptype), g in df.groupby(["line_item", "period_type"], sort=False):
            g = g.drop_duplicates("period_end", keep="last")
            self._series[(item, ptype)] = pd.Series(g["value"].astype(float).values,
                                                    index=pd.DatetimeIndex(g["period_end"]))
        for item in df["line_item"].unique():
            parts = [s for (i, _), s in self._series.items() if i == item]
            combined = pd.concat(parts).sort_index()
            self._series[(item, None)] = combined[~combined.index.duplicated(keep="last")]

    def series(self, item: str, period_type: str | None = None) -> pd.Series:
        return self._series.get((item, period_type), _EMPTY)

    def annual(self, item: str) -> pd.Series:
        return self.series(item, "A")

    def quarterly(self, item: str) -> pd.Series:
        return self.series(item, "Q")

    def latest_balance(self, item: str) -> Value:
        """Most recent balance-sheet value across quarterly / annual / snapshot rows."""
        s = self.series(item)
        if s.empty:
            return MISSING
        return Value(float(s.iloc[-1]), s.index[-1], "latest")

    def flow(self, item: str) -> Value:
        """Trailing-twelve-month value of a flow item (income / cash-flow line).

        Sum of the last 4 consecutive quarters when they are newer than the latest
        annual report, otherwise the latest annual figure.
        """
        annual = self.annual(item)
        quarters = self.quarterly(item)
        last_annual = annual.index[-1] if not annual.empty else None
        if len(quarters) >= 4:
            q4 = quarters.iloc[-4:]
            if _consecutive_quarters(q4.index) and (last_annual is None or q4.index[-1] > last_annual):
                return Value(float(q4.sum()), q4.index[-1], "ttm")
        if not annual.empty:
            return Value(float(annual.iloc[-1]), last_annual, "annual")
        return MISSING


def _consecutive_quarters(idx: pd.DatetimeIndex) -> bool:
    gaps = pd.Series(idx).diff().dropna().dt.days
    return len(idx) == 4 and bool(((gaps >= 80) & (gaps <= 100)).all())


def value_years_back(series: pd.Series, years: int, tolerance_days: int = 75) -> tuple[float, float]:
    """(latest value, value ~``years`` years earlier) from an annual series, else NaNs."""
    if len(series) < 2:
        return NAN, NAN
    end_date = series.index[-1]
    target = end_date - pd.DateOffset(years=years)
    diffs = abs((series.index - target).days)
    pos = int(diffs.argmin())
    if diffs[pos] > tolerance_days or series.index[pos] >= end_date:
        return float(series.iloc[-1]), NAN
    return float(series.iloc[-1]), float(series.iloc[pos])
