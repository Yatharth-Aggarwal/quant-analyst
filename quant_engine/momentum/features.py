"""Momentum factors (doc §4.3).

12-1 momentum skips the most recent month so short-term spikes and reversals
are not mistaken for durable momentum.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_engine.utils import NAN, TRADING_DAYS, safe_div, trailing_return

WINDOWS = {"ret_1m": 21, "ret_3m": 63, "ret_6m": 126, "ret_12m": 252}


def momentum_snapshot(close: pd.Series, bench_close: pd.Series | None = None) -> dict[str, float]:
    close = close.dropna().sort_index()
    out = {name: trailing_return(close, n) for name, n in WINDOWS.items()}
    out["mom_12_1"] = trailing_return(close, 231, skip=21)

    rets = close.pct_change().dropna().iloc[-TRADING_DAYS:]
    vol = float(rets.std(ddof=1) * np.sqrt(TRADING_DAYS)) if len(rets) >= 60 else NAN
    out["vol_adj_mom"] = safe_div(out["mom_12_1"], vol, positive_denominator=True)

    if bench_close is not None and not bench_close.empty and len(close):
        bench = bench_close.dropna().sort_index()
        bench = bench[bench.index <= close.index[-1]]
        out["market_relative_6m"] = out["ret_6m"] - trailing_return(bench, 126)
    else:
        out["market_relative_6m"] = NAN
    return out


def add_sector_relative(frame: pd.DataFrame, sector: pd.Series, col: str = "ret_6m",
                        out_col: str = "sector_relative_6m", min_peers: int = 3) -> pd.DataFrame:
    """Cross-sectional: return minus the median return of the instrument's sector."""
    frame = frame.copy()
    sec = sector.reindex(frame.index)
    median = frame[col].groupby(sec).transform("median")
    peers = frame[col].groupby(sec).transform("count")
    frame[out_col] = (frame[col] - median).where(peers >= min_peers)
    return frame
