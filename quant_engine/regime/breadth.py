"""Market breadth and sector performance from universe prices."""

from __future__ import annotations

import pandas as pd

from quant_engine.utils import NAN


def market_breadth(prices: pd.DataFrame, sectors: pd.Series) -> dict:
    """``prices``: long frame (instrument_id, date, close), adjusted, >= ~210 sessions.

    ``sectors``: Series instrument_id -> sector.
    """
    if prices.empty:
        return {}
    wide = prices.pivot_table(index="date", columns="instrument_id", values="close").sort_index()
    if len(wide) < 2:
        return {}
    last_date = wide.index[-1]
    ret_1d = wide.iloc[-1] / wide.iloc[-2] - 1
    ret_1m = wide.iloc[-1] / wide.iloc[-22] - 1 if len(wide) > 21 else pd.Series(NAN, index=wide.columns)
    has_last = wide.iloc[-1].notna()

    adv = int((ret_1d[has_last] > 0).sum())
    dec = int((ret_1d[has_last] < 0).sum())
    unch = int((ret_1d[has_last] == 0).sum())

    sma200 = wide.rolling(200, min_periods=200).mean().iloc[-1]
    valid200 = sma200.notna() & has_last
    pct_above_200 = float((wide.iloc[-1][valid200] > sma200[valid200]).mean()) if valid200.any() else NAN

    sec = sectors.reindex(wide.columns)
    perf = pd.DataFrame({"sector": sec, "ret_1d": ret_1d, "ret_1m": ret_1m}).dropna(subset=["sector"])
    sector_perf = (
        perf.groupby("sector")
        .agg(ret_1d=("ret_1d", "median"), ret_1m=("ret_1m", "median"), constituents=("ret_1d", "size"))
        .sort_values("ret_1d", ascending=False)
        .reset_index()
    )
    return {
        "date": last_date.date().isoformat(),
        "advancers": adv,
        "decliners": dec,
        "unchanged": unch,
        "advance_decline_ratio": adv / dec if dec else NAN,
        "pct_above_200dma": pct_above_200,
        "sector_performance": sector_perf.to_dict(orient="records"),
    }
