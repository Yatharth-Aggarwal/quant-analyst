"""Technical-strength factors for one instrument (doc §4.2)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_engine.technicals import indicators as ind
from quant_engine.utils import NAN, finite_or_nan, safe_div, trailing_return


def technical_series(ohlcv: pd.DataFrame) -> pd.DataFrame:
    """Full indicator time series (for charts and the research API).

    ``ohlcv`` is indexed by date with columns open, high, low, close, volume (adjusted).
    """
    c, h, lo, v = ohlcv["close"], ohlcv["high"], ohlcv["low"], ohlcv["volume"]
    out = pd.DataFrame(index=ohlcv.index)
    out["close"] = c
    for n in (20, 50, 100, 200):
        out[f"sma_{n}"] = ind.sma(c, n)
    out["rsi_14"] = ind.rsi(c, 14)
    out = out.join(ind.macd(c))
    out["roc_20"] = ind.roc(c, 20)
    out["atr_14"] = ind.atr(h, lo, c, 14)
    bb = ind.bollinger(c, 20, 2.0).add_prefix("bb_")
    out = out.join(bb)
    out["obv"] = ind.obv(c, v)
    out = out.join(ind.adx(h, lo, c, 14))
    out["rel_volume"] = ind.relative_volume(v, 20, 120)
    return out


def technical_snapshot(ohlcv: pd.DataFrame, bench_close: pd.Series | None = None) -> dict[str, float]:
    """Technical factors measured on the last bar of ``ohlcv``."""
    ohlcv = ohlcv.sort_index()
    if len(ohlcv) < 2:
        return {}
    s = technical_series(ohlcv)
    last = s.iloc[-1]
    close = float(last["close"])

    smas = [last["sma_20"], last["sma_50"], last["sma_100"], last["sma_200"]]
    if any(pd.isna(x) for x in smas):
        ma_alignment = NAN
    else:
        checks = [close > smas[0], smas[0] > smas[1], smas[1] > smas[2], smas[2] > smas[3]]
        ma_alignment = float(np.mean(checks))

    adx_val, pdi, mdi = last["adx"], last["plus_di"], last["minus_di"]
    adx_trend = NAN if pd.isna(adx_val) else float(adx_val) * float(np.sign(pdi - mdi))

    window = ohlcv["high"].iloc[-252:]
    high_52w = float(window.max()) if len(ohlcv) >= 252 else NAN
    prior_60_high = ohlcv["high"].iloc[-61:-1].max() if len(ohlcv) > 60 else NAN

    rs_3m = NAN
    if bench_close is not None and not bench_close.empty:
        bench = bench_close[bench_close.index <= ohlcv.index[-1]]
        rs_3m = trailing_return(ohlcv["close"], 63) - trailing_return(bench, 63)

    bb_width = last["bb_upper"] - last["bb_lower"]
    vol_63 = ohlcv["volume"].iloc[-63:].sum()
    obv_change = (s["obv"].iloc[-1] - s["obv"].iloc[-64]) / vol_63 if len(s) > 63 and vol_63 > 0 else NAN

    return {
        "sma_20": finite_or_nan(last["sma_20"]),
        "sma_50": finite_or_nan(last["sma_50"]),
        "sma_200": finite_or_nan(last["sma_200"]),
        "ma_alignment": ma_alignment,
        "price_vs_sma50": safe_div(close, last["sma_50"], True) - 1,
        "price_vs_sma200": safe_div(close, last["sma_200"], True) - 1,
        "adx_14": finite_or_nan(adx_val),
        "adx_trend": adx_trend,
        "dist_52w_high": safe_div(close, high_52w, True) - 1,
        "range_breakout": NAN if pd.isna(prior_60_high) else float(close > prior_60_high),
        "rs_vs_nifty_3m": finite_or_nan(rs_3m),
        "rel_volume": finite_or_nan(last["rel_volume"]),
        "macd_hist_norm": safe_div(last["hist"], close, True),
        "rsi_14": finite_or_nan(last["rsi_14"]),
        "roc_20": finite_or_nan(last["roc_20"]),
        "atr_pct": safe_div(last["atr_14"], close, True),
        "bb_position": safe_div(close - last["bb_lower"], bb_width, True),
        "obv_change_3m": finite_or_nan(obv_change),
    }
