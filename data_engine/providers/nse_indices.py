"""NSE's official daily index file: closing levels of every Nifty index.

Backup for the yfinance index history, which can publish a session's close many hours late. The
benchmark defines the session list, so a missing close would stop that session from being scored.
"""

from __future__ import annotations

import io
from datetime import date

import pandas as pd

from data_engine.providers.base import BENCHMARK_COLUMNS, ProviderError
from data_engine.providers.http import ArchiveClient

INDEX_CLOSE_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{d:%d%m%Y}.csv"
INDEX_NAMES = {"NIFTY_50": "nifty 50", "NIFTY_500": "nifty 500"}


def parse_index_close(raw: bytes, index_code: str, trade_date: date) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(raw), dtype=str)
    df.columns = [c.strip() for c in df.columns]
    row = df[df["Index Name"].str.strip().str.lower() == INDEX_NAMES[index_code]]
    if len(row) != 1:
        raise ProviderError(f"{index_code}: {len(row)} rows in the NSE index file for {trade_date}")
    row = row.iloc[0]
    found = pd.to_datetime(row["Index Date"].strip(), format="%d-%m-%Y").date()
    if found != trade_date:
        raise ProviderError(f"NSE index file for {trade_date} holds {found}")
    num = {k: pd.to_numeric(row[c], errors="coerce") for k, c in (
        ("open", "Open Index Value"), ("high", "High Index Value"), ("low", "Low Index Value"),
        ("close", "Closing Index Value"))}
    if pd.isna(num["close"]) or num["close"] <= 0:
        raise ProviderError(f"{index_code}: no closing value in the NSE index file for {trade_date}")
    # Volume is left empty: NSE counts shares in other units than yfinance.
    return pd.DataFrame([{"date": trade_date, **num, "volume": None}])[BENCHMARK_COLUMNS]


class NseIndexCloseProvider:
    name = "nse_indices"

    def __init__(self, client: ArchiveClient | None = None):
        self.client = client or ArchiveClient()

    def fetch_day(self, index_code: str, trade_date: date) -> pd.DataFrame:
        """Raises NotAvailable when no file exists (holiday / not yet published)."""
        raw = self.client.get(INDEX_CLOSE_URL.format(d=trade_date),
                              cache_key=f"index_close/{trade_date:%Y}/ind_close_all_{trade_date:%Y%m%d}.csv")
        return parse_index_close(raw, index_code, trade_date)
