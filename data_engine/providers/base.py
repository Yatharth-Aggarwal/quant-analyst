"""Provider contracts. Swap free sources for a licensed vendor by implementing these.

All frames use plain columns (no index semantics) and dates as ``datetime.date`` or
pandas Timestamps. Prices are RAW (unadjusted) unless a column says otherwise.
"""

from __future__ import annotations

from datetime import date
from typing import Protocol, runtime_checkable

import pandas as pd

INSTRUMENT_COLUMNS = ["symbol", "name", "series", "listing_date", "isin", "face_value"]
CONSTITUENT_COLUMNS = ["symbol", "name", "sector", "series", "isin"]
PRICE_COLUMNS = ["symbol", "isin", "date", "open", "high", "low", "close", "prev_close", "volume",
                 "traded_value", "num_trades"]
ACTION_COLUMNS = ["symbol", "ex_date", "action_type", "ratio", "amount"]
STATEMENT_COLUMNS = ["period_end", "period_type", "statement", "line_item", "value", "published_date",
                     "pit_quality"]
BENCHMARK_COLUMNS = ["date", "open", "high", "low", "close", "volume"]


@runtime_checkable
class InstrumentMasterProvider(Protocol):
    name: str

    def fetch_equity_list(self) -> pd.DataFrame: ...


@runtime_checkable
class IndexConstituentsProvider(Protocol):
    name: str

    def fetch_constituents(self, index_code: str) -> pd.DataFrame: ...


@runtime_checkable
class EodPriceProvider(Protocol):
    """One full trading day for the whole exchange (e.g. a bhavcopy)."""

    name: str

    def fetch_day(self, trade_date: date) -> pd.DataFrame: ...


@runtime_checkable
class HistoricalPriceProvider(Protocol):
    name: str

    def fetch_history(self, symbols: list[str], start: date, end: date) -> pd.DataFrame: ...


@runtime_checkable
class CorporateActionsProvider(Protocol):
    name: str

    def fetch_actions(self, symbols: list[str]) -> pd.DataFrame: ...


@runtime_checkable
class FundamentalsProvider(Protocol):
    name: str

    def fetch_statements(self, symbol: str) -> pd.DataFrame: ...

    def fetch_profile(self, symbol: str) -> dict: ...


@runtime_checkable
class BenchmarkProvider(Protocol):
    name: str

    def fetch_index_history(self, index_code: str, start: date, end: date) -> pd.DataFrame: ...


class ProviderError(RuntimeError):
    pass


class NotAvailable(ProviderError):
    """Data does not exist for the request (e.g. bhavcopy for a market holiday)."""
