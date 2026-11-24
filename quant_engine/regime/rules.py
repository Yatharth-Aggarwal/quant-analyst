"""Deterministic market-regime rules (doc §4.5). HMMs etc. can replace this later.

Trend state:  bullish  - index > 200DMA * (1 + band) and 50DMA rising
              bearish  - index < 200DMA * (1 - band) and 50DMA falling
              sideways - otherwise
Vol state:    percentile of current 20-day realized vol within the trailing
              ~3-year distribution: >= 0.8 high, <= 0.2 low, else normal.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_engine.utils import NAN, TRADING_DAYS, finite_or_nan

REGIME_MODEL_VERSION = "regime_rules_v1"

EMPHASIS = {
    "bullish": "momentum and trend strength",
    "bearish": "capital preservation and risk",
    "sideways": "relative strength and mean reversion",
}
VOL_EMPHASIS = {"high": "tighten risk filters", "low": "watch for emerging breakouts", "normal": ""}


def classify_regime(bench_close: pd.Series, as_of=None, band: float = 0.02, slope_lookback: int = 20,
                    vol_window: int = 20, vol_history: int = 3 * TRADING_DAYS) -> dict:
    close = bench_close.dropna().sort_index()
    if as_of is not None:
        close = close[close.index <= pd.Timestamp(as_of)]
    if len(close) < 200 + slope_lookback:
        return {"regime": "unknown", "vol_state": "unknown", "inputs": {"observations": len(close)}}

    sma200 = close.rolling(200).mean()
    sma50 = close.rolling(50).mean()
    last, ma200 = float(close.iloc[-1]), float(sma200.iloc[-1])
    slope = float(sma50.iloc[-1] / sma50.iloc[-1 - slope_lookback] - 1)

    if last > ma200 * (1 + band) and slope > 0:
        regime = "bullish"
    elif last < ma200 * (1 - band) and slope < 0:
        regime = "bearish"
    else:
        regime = "sideways"

    rv = close.pct_change().rolling(vol_window).std() * np.sqrt(TRADING_DAYS)
    hist = rv.dropna().iloc[-vol_history:]
    current_vol = float(hist.iloc[-1]) if len(hist) else NAN
    pct = float((hist <= current_vol).mean()) if len(hist) >= 120 else NAN
    if np.isnan(pct):
        vol_state = "unknown"
    elif pct >= 0.8:
        vol_state = "high"
    elif pct <= 0.2:
        vol_state = "low"
    else:
        vol_state = "normal"

    return {
        "regime": regime,
        "vol_state": vol_state,
        "as_of": close.index[-1].date().isoformat(),
        "emphasis": EMPHASIS[regime] + (f"; {VOL_EMPHASIS[vol_state]}" if VOL_EMPHASIS.get(vol_state) else ""),
        "inputs": {
            "index_close": last,
            "sma_200": ma200,
            "sma_50": float(sma50.iloc[-1]),
            "pct_vs_sma200": last / ma200 - 1,
            "sma50_slope_20d": slope,
            "realized_vol_20d": finite_or_nan(current_vol),
            "vol_percentile_3y": pct,
            "band": band,
        },
    }
