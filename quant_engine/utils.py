"""Shared helpers: point-in-time filters and safe arithmetic."""

from __future__ import annotations

import math
from datetime import date, datetime

import numpy as np
import pandas as pd

TRADING_DAYS = 252
NAN = float("nan")


def to_ts(value: date | datetime | str | pd.Timestamp) -> pd.Timestamp:
    return pd.Timestamp(value).normalize()


def pit_prices(prices: pd.DataFrame, as_of, date_col: str = "date") -> pd.DataFrame:
    """Drop every price row dated after ``as_of`` (no look-ahead)."""
    if prices.empty:
        return prices
    return prices[pd.to_datetime(prices[date_col]) <= to_ts(as_of)]


def pit_fundamentals(fundamentals: pd.DataFrame, as_of) -> pd.DataFrame:
    """Keep only statements that had been *published* on or before ``as_of``.

    The doc's example: results announced 15 Aug must not influence a 10 Aug decision.
    """
    if fundamentals.empty:
        return fundamentals
    published = pd.to_datetime(fundamentals["published_date"])
    return fundamentals[published <= to_ts(as_of)]


def is_missing(x) -> bool:
    return x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x)))


def safe_div(numerator, denominator, positive_denominator: bool = False) -> float:
    """Return numerator / denominator or NaN when undefined."""
    if is_missing(numerator) or is_missing(denominator):
        return NAN
    if denominator == 0 or (positive_denominator and denominator <= 0):
        return NAN
    return float(numerator) / float(denominator)


def finite_or_nan(x) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return NAN
    return x if np.isfinite(x) else NAN


def trailing_return(close: pd.Series, periods: int, skip: int = 0) -> float:
    """Return over ``periods`` bars ending ``skip`` bars before the last bar."""
    close = close.dropna()
    if len(close) <= periods + skip:
        return NAN
    end = close.iloc[-1 - skip]
    start = close.iloc[-1 - skip - periods]
    return safe_div(end, start, positive_denominator=True) - 1 if start > 0 else NAN
