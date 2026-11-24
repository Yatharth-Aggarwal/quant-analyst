"""NSE capital-market bhavcopy: authoritative raw end-of-day prices.

NSE switched to the UDiFF format on 2024-07-08; older dates use the legacy file.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pandas as pd

from data_engine.providers.base import PRICE_COLUMNS
from data_engine.providers.http import ArchiveClient

UDIFF_URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
LEGACY_URL = "https://nsearchives.nseindia.com/content/historical/EQUITIES/{d:%Y}/{mon}/cm{d:%d}{mon}{d:%Y}bhav.csv.zip"
UDIFF_START = date(2024, 7, 8)
EQUITY_SERIES = {"EQ", "BE", "BZ"}  # SME (SM/ST) boards excluded


def _read_zip_csv(raw: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
        return pd.read_csv(zf.open(name), dtype=str)


def parse_udiff(df: pd.DataFrame, series: set[str] = EQUITY_SERIES) -> pd.DataFrame:
    df = df[df["SctySrs"].str.strip().isin(series) & (df["FinInstrmTp"].str.strip() == "STK")]
    num = lambda c: pd.to_numeric(df[c], errors="coerce")  # noqa: E731
    out = pd.DataFrame({
        "symbol": df["TckrSymb"].str.strip(),
        "isin": df["ISIN"].str.strip(),
        "series": df["SctySrs"].str.strip(),
        "name": df["FinInstrmNm"].str.strip(),
        "date": pd.to_datetime(df["TradDt"]).dt.date,
        "open": num("OpnPric"), "high": num("HghPric"), "low": num("LwPric"), "close": num("ClsPric"),
        "prev_close": num("PrvsClsgPric"), "volume": num("TtlTradgVol"), "traded_value": num("TtlTrfVal"),
        "num_trades": num("TtlNbOfTxsExctd"),
    })
    return _prefer_eq(out)


def parse_legacy(df: pd.DataFrame, series: set[str] = EQUITY_SERIES) -> pd.DataFrame:
    df = df.rename(columns=lambda c: c.strip())
    df = df[df["SERIES"].str.strip().isin(series)]
    num = lambda c: pd.to_numeric(df[c], errors="coerce")  # noqa: E731
    out = pd.DataFrame({
        "symbol": df["SYMBOL"].str.strip(),
        "isin": df["ISIN"].str.strip(),
        "series": df["SERIES"].str.strip(),
        "name": None,
        "date": _legacy_dates(df["TIMESTAMP"]),
        "open": num("OPEN"), "high": num("HIGH"), "low": num("LOW"), "close": num("CLOSE"),
        "prev_close": num("PREVCLOSE"), "volume": num("TOTTRDQTY"), "traded_value": num("TOTTRDVAL"),
        "num_trades": num("TOTALTRADES") if "TOTALTRADES" in df else pd.NA,
    })
    return _prefer_eq(out)


def _legacy_dates(col: pd.Series) -> pd.Series:
    """Legacy bhavcopies use '01-JAN-2024' but some files use a 2-digit year ('13-Jul-20')."""
    raw = col.str.strip()
    d = pd.to_datetime(raw, format="%d-%b-%Y", errors="coerce")
    d = d.fillna(pd.to_datetime(raw, format="%d-%b-%y", errors="coerce"))
    if d.isna().any():
        d = d.fillna(pd.to_datetime(raw, dayfirst=True, errors="coerce"))
    return d.dt.date


def _prefer_eq(out: pd.DataFrame) -> pd.DataFrame:
    """One row per ISIN: prefer the EQ series over BE/BZ etc."""
    out = out.assign(_pri=(out["series"] != "EQ").astype(int)).sort_values(["isin", "_pri"])
    out = out.drop_duplicates("isin", keep="first").drop(columns=["_pri"])
    return out.dropna(subset=["close"]).reset_index(drop=True)[PRICE_COLUMNS + ["series", "name"]]


class NseBhavcopyProvider:
    name = "nse_bhavcopy"

    def __init__(self, client: ArchiveClient | None = None):
        self.client = client or ArchiveClient()

    def fetch_day(self, trade_date: date) -> pd.DataFrame:
        """Raises NotAvailable when no file exists (holiday / not yet published)."""
        if trade_date >= UDIFF_START:
            url = UDIFF_URL.format(d=trade_date)
            raw = self.client.get(url, cache_key=f"bhavcopy/{trade_date:%Y}/udiff_{trade_date:%Y%m%d}.zip")
            return parse_udiff(_read_zip_csv(raw))
        mon = trade_date.strftime("%b").upper()
        url = LEGACY_URL.format(d=trade_date, mon=mon)
        raw = self.client.get(url, cache_key=f"bhavcopy/{trade_date:%Y}/legacy_{trade_date:%Y%m%d}.zip")
        return parse_legacy(_read_zip_csv(raw))
