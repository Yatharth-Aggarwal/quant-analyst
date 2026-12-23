"""Point-in-time liquidity universe (survivorship-free proxy for the Nifty 500).

True historical Nifty 500 membership is not freely available. LIQUID_N selects, on each
date, the N stocks with the highest median daily traded value over the trailing window,
among stocks that traded that day and have enough history. Stocks that later delisted
are included while they were liquid, which removes survivorship bias.
"""

from __future__ import annotations

import pandas as pd

from quant_engine.utils import to_ts


def is_ordinary_share(isin: str | None) -> bool:
    """True for a company's ordinary shares: ISIN issuer prefix INE or IN9 and security type 01.

    Fund units (INF...), rights entitlements (type 20), REIT/InvIT units (25, 23) and exchange test
    symbols fail. ``LIQUID_500_EQ`` uses it; the original ``LIQUID_500`` had no such check."""
    return isinstance(isin, str) and len(isin) == 12 and isin[:3] in ("INE", "IN9") and isin[7:9] == "01"


def liquid_universe(traded_value: pd.DataFrame, close: pd.DataFrame, as_of, size: int = 500,
                    window: int = 126, min_history: int = 252) -> pd.Index:
    """Wide frames indexed by session (rows) x instrument_id (columns); NaN = no trade.

    Returns instrument_ids, most liquid first. Uses only rows dated <= as_of.
    """
    as_of = to_ts(as_of)
    tv = traded_value.loc[:as_of]
    cl = close.loc[:as_of]
    if tv.empty:
        return pd.Index([], name="instrument_id")
    traded_today = cl.iloc[-1].notna() if cl.index[-1] == as_of else pd.Series(False, index=cl.columns)
    history = cl.notna().sum()
    median_tv = tv.iloc[-window:].median(skipna=True)
    ok = traded_today & (history >= min_history) & median_tv.notna() & (median_tv > 0)
    return median_tv[ok].sort_values(ascending=False).index[:size]
