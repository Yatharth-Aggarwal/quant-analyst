"""NSE public archive files: equity master list and index constituent lists."""

from __future__ import annotations

import io
from datetime import date

import pandas as pd

from common.settings import universe_config
from data_engine.providers.base import CONSTITUENT_COLUMNS, INSTRUMENT_COLUMNS, ProviderError
from data_engine.providers.http import ArchiveClient

EQUITY_LIST_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
INDEX_LIST_URL = "https://archives.nseindia.com/content/indices/{file}"
SYMBOL_CHANGE_URL = "https://archives.nseindia.com/content/equities/symbolchange.csv"


def parse_equity_list(raw: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(raw), dtype=str)
    df.columns = [c.strip().upper() for c in df.columns]
    out = pd.DataFrame({
        "symbol": df["SYMBOL"].str.strip(),
        "name": df["NAME OF COMPANY"].str.strip(),
        "series": df["SERIES"].str.strip(),
        "listing_date": pd.to_datetime(df["DATE OF LISTING"].str.strip(), format="%d-%b-%Y",
                                       errors="coerce").dt.date,
        "isin": df["ISIN NUMBER"].str.strip(),
        "face_value": pd.to_numeric(df["FACE VALUE"], errors="coerce"),
    })
    return out.dropna(subset=["isin", "symbol"])[INSTRUMENT_COLUMNS]


def parse_index_list(raw: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(raw), dtype=str)
    df.columns = [c.strip() for c in df.columns]
    out = pd.DataFrame({
        "symbol": df["Symbol"].str.strip(),
        "name": df["Company Name"].str.strip(),
        "sector": df["Industry"].str.strip(),
        "series": df["Series"].str.strip(),
        "isin": df["ISIN Code"].str.strip(),
    })
    return out.dropna(subset=["isin"])[CONSTITUENT_COLUMNS]


class NseArchivesProvider:
    name = "nse_archives"

    def __init__(self, client: ArchiveClient | None = None):
        self.client = client or ArchiveClient()

    def fetch_equity_list(self) -> pd.DataFrame:
        key = f"equity_list/EQUITY_L_{date.today():%Y%m%d}.csv"
        return parse_equity_list(self.client.get(EQUITY_LIST_URL, cache_key=key))

    def fetch_constituents(self, index_code: str) -> pd.DataFrame:
        files = universe_config()["index_files"]
        if index_code not in files:
            raise ProviderError(f"unsupported index {index_code}; known: {sorted(files)}")
        key = f"indices/{index_code}_{date.today():%Y%m%d}.csv"
        return parse_index_list(self.client.get(INDEX_LIST_URL.format(file=files[index_code]), cache_key=key))

    def fetch_symbol_changes(self) -> dict[str, str]:
        """{old symbol: new symbol} from NSE's symbol-change history."""
        from data_engine.normalization.identity import parse_symbol_changes

        key = f"equity_list/symbolchange_{date.today():%Y%m%d}.csv"
        raw = self.client.get(SYMBOL_CHANGE_URL, cache_key=key)
        return parse_symbol_changes(pd.read_csv(io.BytesIO(raw), dtype=str, encoding="latin-1"))
