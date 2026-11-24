"""Risk metrics (doc §4.4). Returns are simple daily returns of adjusted closes."""

from __future__ import annotations

import numpy as np
import pandas as pd

from quant_engine.utils import NAN, TRADING_DAYS, finite_or_nan, safe_div


def daily_returns(close: pd.Series) -> pd.Series:
    return close.sort_index().pct_change().dropna()


def annualized_vol(returns: pd.Series) -> float:
    if len(returns) < 2:
        return NAN
    return float(returns.std(ddof=1) * np.sqrt(TRADING_DAYS))


def downside_deviation(returns: pd.Series, mar: float = 0.0) -> float:
    if len(returns) < 2:
        return NAN
    downside = np.minimum(returns - mar, 0.0)
    return float(np.sqrt(np.mean(downside**2)) * np.sqrt(TRADING_DAYS))


def sharpe_ratio(returns: pd.Series, risk_free: float = 0.0) -> float:
    vol = annualized_vol(returns)
    if not vol or np.isnan(vol) or vol < 1e-12:
        return NAN
    return (float(returns.mean()) * TRADING_DAYS - risk_free) / vol


def sortino_ratio(returns: pd.Series, risk_free: float = 0.0) -> float:
    dd = downside_deviation(returns)
    if not dd or np.isnan(dd) or dd < 1e-12:
        return NAN
    return (float(returns.mean()) * TRADING_DAYS - risk_free) / dd


def max_drawdown(close: pd.Series) -> float:
    """Worst peak-to-trough decline, as a negative fraction (e.g. -0.35)."""
    close = close.dropna()
    if close.empty:
        return NAN
    return float((close / close.cummax() - 1).min())


def beta(returns: pd.Series, bench_returns: pd.Series) -> float:
    joined = pd.concat([returns, bench_returns], axis=1, join="inner").dropna()
    if len(joined) < 60:
        return NAN
    var = joined.iloc[:, 1].var(ddof=1)
    if var <= 0:
        return NAN
    return float(joined.iloc[:, 0].cov(joined.iloc[:, 1]) / var)


def historical_var(returns: pd.Series, level: float = 0.95) -> float:
    """Daily historical VaR as a (negative) return quantile."""
    if len(returns) < 60:
        return NAN
    return float(returns.quantile(1 - level))


def gap_risk(open_: pd.Series, close: pd.Series) -> float:
    """Mean absolute overnight gap (open vs prior close)."""
    gaps = (open_ / close.shift(1) - 1).dropna()
    return float(gaps.abs().mean()) if len(gaps) >= 20 else NAN


def cagr(start_value: float, end_value: float, years: float) -> float:
    if years <= 0 or start_value is None or end_value is None or start_value <= 0 or end_value <= 0:
        return NAN
    return (end_value / start_value) ** (1 / years) - 1


def avg_traded_value(ohlcv: pd.DataFrame, n: int = 20) -> float:
    tail = ohlcv.iloc[-n:]
    if "traded_value" in tail and tail["traded_value"].notna().all():
        value = tail["traded_value"]
    else:
        value = tail["close"] * tail["volume"]
    return float(value.mean()) if len(value) else NAN


def risk_snapshot(ohlcv: pd.DataFrame, bench_close: pd.Series | None = None,
                  risk_free: float = 0.065, window: int = TRADING_DAYS) -> dict[str, float]:
    ohlcv = ohlcv.sort_index()
    tail = ohlcv.iloc[-(window + 1):]
    rets = daily_returns(tail["close"])
    enough = len(rets) >= 120

    bench_rets = None
    if bench_close is not None and not bench_close.empty:
        bench_rets = daily_returns(bench_close[bench_close.index <= ohlcv.index[-1]].iloc[-(window + 1):])

    adv = avg_traded_value(ohlcv, 20)
    return {
        "volatility_1y": annualized_vol(rets) if enough else NAN,
        "downside_dev_1y": downside_deviation(rets) if enough else NAN,
        "beta_1y": beta(rets, bench_rets) if bench_rets is not None and enough else NAN,
        "max_drawdown_1y": max_drawdown(tail["close"]) if enough else NAN,
        "sharpe_1y": sharpe_ratio(rets, risk_free) if enough else NAN,
        "sortino_1y": sortino_ratio(rets, risk_free) if enough else NAN,
        "var_95": historical_var(rets) if enough else NAN,
        "gap_risk": gap_risk(tail["open"], tail["close"]),
        "adv_value_20": finite_or_nan(adv),
        "liquidity": float(np.log10(adv)) if adv and adv > 0 else NAN,
        "return_1y": safe_div(tail["close"].iloc[-1], tail["close"].iloc[0], True) - 1 if enough else NAN,
    }
