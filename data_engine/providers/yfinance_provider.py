"""Yahoo Finance via yfinance: historical prices, corporate actions, fundamentals, benchmarks.

Research / development source only (unofficial). Important behaviours handled here:
  * Yahoo's "Close" is SPLIT-adjusted (even with auto_adjust=False). We convert back to
    raw prices so the database only ever stores raw prices; adjustments are re-applied
    from our own corporate-action table.
  * Yahoo reports bonuses as splits (a 1:1 bonus appears as a 2.0 split).
  * Statements have no filing date: published_date is ESTIMATED from SEBI LODR deadlines
    (45 days after quarter end, 60 days after fiscal year end) -> pit_quality='estimated'.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd

from data_engine.calendar import latest_expected_session
from data_engine.normalization.line_items import YAHOO_LINE_ITEMS
from data_engine.providers.base import (
    ACTION_COLUMNS,
    BENCHMARK_COLUMNS,
    PRICE_COLUMNS,
    STATEMENT_COLUMNS,
    ProviderError,
)

log = logging.getLogger(__name__)

QUARTERLY_LAG_DAYS = 45
ANNUAL_LAG_DAYS = 60


def nse_ticker(symbol: str) -> str:
    return f"{symbol}.NS"


def _naive_dates(idx: pd.Index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(idx)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    return idx.normalize()


def unadjust_splits(frame: pd.DataFrame, splits: pd.Series) -> pd.DataFrame:
    """Undo Yahoo's split adjustment. ``frame`` is date-indexed OHLCV; ``splits`` date->ratio.

    raw_price(d) = adjusted_price(d) * prod(ratio for splits with ex_date > d)
    raw_volume(d) = adjusted_volume(d) / that product
    """
    splits = splits[splits > 0]
    if splits.empty or frame.empty:
        return frame
    out = frame.copy()
    mult = pd.Series(1.0, index=out.index)
    for ex_date, ratio in splits.items():
        mult[out.index < ex_date] *= float(ratio)
    for col in ("open", "high", "low", "close"):
        out[col] = out[col] * mult
    out["volume"] = (out["volume"] / mult).round()
    return out


def actions_to_rows(symbol: str, acts: pd.DataFrame) -> list[dict]:
    """Yahoo ``Ticker.actions`` (Dividends / Stock Splits columns) -> raw action rows."""
    acts = acts.copy()
    acts.index = _naive_dates(acts.index)
    if "Stock Splits" in acts:
        splits = acts["Stock Splits"][acts["Stock Splits"].fillna(0) > 0]
    else:
        splits = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    rows = [{"symbol": symbol, "ex_date": ex.date(), "action_type": "split", "ratio": float(r), "amount": None}
            for ex, r in splits.items()]
    if "Dividends" in acts:
        for ex, amt in acts["Dividends"][acts["Dividends"].fillna(0) > 0].items():
            # Yahoo dividends are split-adjusted too -> convert to raw per-share INR.
            later = splits[splits.index > ex]
            raw_amt = float(amt) * float(np.prod(later.values)) if len(later) else float(amt)
            rows.append({"symbol": symbol, "ex_date": ex.date(), "action_type": "dividend", "ratio": None,
                         "amount": raw_amt})
    return rows


def statements_to_long(frame: pd.DataFrame, period_type: str, statement: str) -> list[dict]:
    """Yahoo statement (rows=line items, cols=period ends) -> canonical long rows."""
    if frame is None or frame.empty:
        return []
    lag = QUARTERLY_LAG_DAYS if period_type == "Q" else ANNUAL_LAG_DAYS
    rows = []
    for canonical, (stmt, candidates) in YAHOO_LINE_ITEMS.items():
        if stmt != statement:
            continue
        name = next((c for c in candidates if c in frame.index), None)
        if name is None:
            continue
        for period_end, value in frame.loc[name].items():
            if pd.isna(value):
                continue
            pe = pd.Timestamp(period_end).date()
            rows.append({
                "period_end": pe, "period_type": period_type, "statement": statement,
                "line_item": canonical, "value": float(value),
                "published_date": pe + timedelta(days=lag), "pit_quality": "estimated",
            })
    return rows


class YFinanceProvider:
    name = "yfinance"

    def __init__(self, batch_size: int = 40):
        import yfinance as yf  # imported lazily so the engine/tests don't need network libs

        self.yf = yf
        self.batch_size = batch_size

    # ----------------------------------------------------------- prices

    def _download(self, tickers: list[str], start: date, end: date) -> pd.DataFrame:
        return self.yf.download(tickers=tickers, start=start, end=end + timedelta(days=1),
                                auto_adjust=False, actions=True, group_by="ticker",
                                progress=False, threads=True)

    def fetch_history(self, symbols: list[str], start: date, end: date) -> pd.DataFrame:
        """Raw daily OHLCV. Always downloads through today so every later split is known.

        Bars after the latest *completed* session are dropped (no partial intraday bars).
        """
        today = date.today()
        end = min(end, latest_expected_session())
        frames = []
        for i in range(0, len(symbols), self.batch_size):
            batch = symbols[i:i + self.batch_size]
            data = self._download([nse_ticker(s) for s in batch], start, today)
            if data is None or data.empty:
                continue
            for sym in batch:
                t = nse_ticker(sym)
                if isinstance(data.columns, pd.MultiIndex):
                    if t not in data.columns.get_level_values(0):
                        continue
                    d = data[t]
                else:
                    d = data
                d = d.dropna(subset=["Close"])
                if d.empty:
                    continue
                d.index = _naive_dates(d.index)
                f = pd.DataFrame({"open": d["Open"], "high": d["High"], "low": d["Low"],
                                  "close": d["Close"], "volume": d["Volume"].fillna(0)})
                splits = d["Stock Splits"] if "Stock Splits" in d else pd.Series(dtype=float)
                f = unadjust_splits(f, splits[splits.fillna(0) > 0])
                f = f[(f.index.date >= start) & (f.index.date <= end)]
                f["symbol"], f["isin"] = sym, None
                f["date"] = f.index.date
                f["prev_close"] = np.nan
                f["traded_value"] = f["close"] * f["volume"]
                f["num_trades"] = np.nan
                frames.append(f.reset_index(drop=True))
        if not frames:
            return pd.DataFrame(columns=PRICE_COLUMNS)
        return pd.concat(frames, ignore_index=True)[PRICE_COLUMNS]

    def fetch_index_history(self, index_code: str, start: date, end: date, ticker: str | None = None) -> pd.DataFrame:
        if ticker is None:
            from common.settings import universe_config

            ticker = universe_config()["benchmark_tickers"].get(index_code)
            if not ticker:
                raise ProviderError(f"no yfinance ticker configured for {index_code}")
        d = self.yf.download(ticker, start=start, end=end + timedelta(days=1), auto_adjust=False,
                             progress=False)
        if d is None or d.empty:
            return pd.DataFrame(columns=BENCHMARK_COLUMNS)
        if isinstance(d.columns, pd.MultiIndex):
            d.columns = d.columns.get_level_values(0)
        d = d.dropna(subset=["Close"])
        d = d[_naive_dates(d.index).date <= min(end, latest_expected_session())]
        return pd.DataFrame({
            "date": _naive_dates(d.index).date, "open": d["Open"].values, "high": d["High"].values,
            "low": d["Low"].values, "close": d["Close"].values, "volume": d["Volume"].values,
        })[BENCHMARK_COLUMNS]

    # ----------------------------------------------------------- corporate actions

    def fetch_actions(self, symbols: list[str]) -> pd.DataFrame:
        rows = []
        for sym in symbols:
            try:
                acts = self.yf.Ticker(nse_ticker(sym)).actions
            except Exception as exc:  # network / parsing errors from yfinance
                log.warning("actions failed for %s: %s", sym, exc)
                continue
            if acts is None or acts.empty:
                continue
            try:
                rows += actions_to_rows(sym, acts)
            except Exception as exc:
                log.warning("could not parse actions for %s: %s", sym, exc)
        return pd.DataFrame(rows, columns=ACTION_COLUMNS)

    # ----------------------------------------------------------- fundamentals

    def fetch_statements(self, symbol: str) -> pd.DataFrame:
        t = self.yf.Ticker(nse_ticker(symbol))
        rows: list[dict] = []
        for attr, ptype, stmt in [
            ("income_stmt", "A", "income"), ("quarterly_income_stmt", "Q", "income"),
            ("balance_sheet", "A", "balance"), ("quarterly_balance_sheet", "Q", "balance"),
            ("cashflow", "A", "cashflow"), ("quarterly_cashflow", "Q", "cashflow"),
        ]:
            try:
                rows += statements_to_long(getattr(t, attr), ptype, stmt)
            except Exception as exc:
                log.warning("%s.%s failed: %s", symbol, attr, exc)
        return pd.DataFrame(rows, columns=STATEMENT_COLUMNS)

    def fetch_profile(self, symbol: str) -> dict:
        try:
            info = self.yf.Ticker(nse_ticker(symbol)).info or {}
        except Exception as exc:
            log.warning("profile failed for %s: %s", symbol, exc)
            return {}
        return {k: info.get(k) for k in ("sector", "industry", "sharesOutstanding", "financialCurrency")}
