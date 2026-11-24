"""Technical indicators implemented in pandas (no TA-Lib dependency).

Wilder smoothing (RSI, ATR, ADX) uses an EWM with alpha = 1/n, matching the
standard definitions used by most charting platforms.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def sma(close: pd.Series, n: int) -> pd.Series:
    return close.rolling(n, min_periods=n).mean()


def ema(close: pd.Series, n: int) -> pd.Series:
    return close.ewm(span=n, adjust=False, min_periods=n).mean()


def _wilder(series: pd.Series, n: int) -> pd.Series:
    """Wilder smoothing: seed with the simple mean of the first n values, then
    avg_t = (avg_{t-1} * (n - 1) + x_t) / n. Leading NaNs are skipped."""
    values = series.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    valid = np.flatnonzero(~np.isnan(values))
    if len(valid) < n:
        return pd.Series(out, index=series.index)
    start = valid[0]
    seed_end = start + n  # assumes no interior gaps, which holds for price-derived series
    if np.isnan(values[start:seed_end]).any():
        return series.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    avg = values[start:seed_end].mean()
    out[seed_end - 1] = avg
    for i in range(seed_end, len(values)):
        x = values[i]
        if not np.isnan(x):
            avg = (avg * (n - 1) + x) / n
        out[i] = avg
    return pd.Series(out, index=series.index)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = _wilder(gain, n)
    avg_loss = _wilder(loss, n)
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    # No losses in the window -> RSI 100; no movement at all -> 50.
    out = out.where(avg_loss != 0, 100.0)
    out = out.where(~((avg_gain == 0) & (avg_loss == 0)), 50.0)
    return out.where(avg_gain.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def roc(close: pd.Series, n: int = 20) -> pd.Series:
    return close / close.shift(n) - 1


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    ranges = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1)
    return ranges.max(axis=1, skipna=True)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    return _wilder(true_range(high, low, close), n)


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(close, n)
    std = close.rolling(n, min_periods=n).std(ddof=0)
    return pd.DataFrame({"mid": mid, "upper": mid + k * std, "lower": mid - k * std})


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff()).fillna(0)
    return (direction * volume.fillna(0)).cumsum()


def adx(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.DataFrame:
    up = high.diff()
    down = -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=high.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=high.index)
    atr_ = atr(high, low, close, n)
    plus_di = 100 * _wilder(plus_dm, n) / atr_.replace(0, np.nan)
    minus_di = 100 * _wilder(minus_dm, n) / atr_.replace(0, np.nan)
    di_sum = (plus_di + minus_di).replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / di_sum
    return pd.DataFrame({"adx": _wilder(dx, n), "plus_di": plus_di, "minus_di": minus_di})


def relative_volume(volume: pd.Series, short: int = 20, long: int = 120) -> pd.Series:
    return volume.rolling(short, min_periods=short).mean() / volume.rolling(long, min_periods=long).mean()
