"""Performance and risk statistics for a backtest (doc §6.2 metrics)."""

from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 252
NAN = float("nan")


def _f(x) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return NAN
    return x if np.isfinite(x) else NAN


def cagr(nav: pd.Series) -> float:
    nav = nav.dropna()
    if len(nav) < 2 or nav.iloc[0] <= 0:
        return NAN
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    return _f((nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1) if years > 0 else NAN


def max_drawdown(nav: pd.Series) -> float:
    nav = nav.dropna()
    return _f((nav / nav.cummax() - 1).min()) if len(nav) else NAN


def drawdown_duration_days(nav: pd.Series) -> int:
    """Longest time (calendar days) spent below a previous peak."""
    nav = nav.dropna()
    longest, peak_val, peak_date = 0, -np.inf, None
    for d, v in nav.items():
        if v >= peak_val:
            peak_val, peak_date = v, d
        else:
            longest = max(longest, (d - peak_date).days)
    return int(longest)


def return_stats(daily: pd.Series, rf: float = 0.0) -> dict:
    daily = daily.dropna()
    if len(daily) < 20:
        return {"volatility": NAN, "sharpe": NAN, "sortino": NAN, "downside_dev": NAN}
    vol = daily.std(ddof=1) * np.sqrt(TRADING_DAYS)
    ann = daily.mean() * TRADING_DAYS
    dd = np.sqrt(np.mean(np.minimum(daily, 0) ** 2)) * np.sqrt(TRADING_DAYS)
    return {"volatility": _f(vol), "sharpe": _f((ann - rf) / vol) if vol > 0 else NAN,
            "sortino": _f((ann - rf) / dd) if dd > 0 else NAN, "downside_dev": _f(dd)}


def relative_stats(daily: pd.Series, bench_daily: pd.Series, rf: float = 0.0) -> dict:
    j = pd.concat([daily, bench_daily], axis=1, join="inner").dropna()
    if len(j) < 60:
        return {k: NAN for k in ("alpha", "beta", "information_ratio", "tracking_error", "active_return",
                                 "correlation", "up_capture", "down_capture")}
    s, b = j.iloc[:, 0], j.iloc[:, 1]
    rf_d = rf / TRADING_DAYS
    xs, xb = s - rf_d, b - rf_d
    beta = xs.cov(xb) / xb.var(ddof=1) if xb.var(ddof=1) > 0 else NAN
    alpha = (xs.mean() - beta * xb.mean()) * TRADING_DAYS
    active = s - b
    te = active.std(ddof=1) * np.sqrt(TRADING_DAYS)
    up, down = b > 0, b < 0
    return {
        "alpha": _f(alpha), "beta": _f(beta),
        "information_ratio": _f(active.mean() * TRADING_DAYS / te) if te > 0 else NAN,
        "tracking_error": _f(te), "active_return": _f(active.mean() * TRADING_DAYS),
        "correlation": _f(s.corr(b)),
        "up_capture": _f(s[up].mean() / b[up].mean()) if up.any() else NAN,
        "down_capture": _f(s[down].mean() / b[down].mean()) if down.any() else NAN,
    }


def monthly_returns(nav: pd.Series) -> pd.Series:
    nav = nav.dropna()
    if nav.empty:
        return nav
    m = nav.resample("ME").last()
    base = pd.concat([pd.Series([nav.iloc[0]], index=[nav.index[0] - pd.Timedelta(days=1)]), m])
    return base.pct_change().dropna()


def calendar_year_returns(nav: pd.Series, bench: pd.Series | None = None) -> list[dict]:
    out = []
    for y, g in nav.groupby(nav.index.year):
        row = {"year": int(y), "return": _f(g.iloc[-1] / nav[nav.index < g.index[0]].iloc[-1] - 1)
               if (nav.index < g.index[0]).any() else _f(g.iloc[-1] / g.iloc[0] - 1)}
        if bench is not None:
            bg = bench[bench.index.year == y].dropna()
            prev = bench[bench.index < g.index[0]].dropna()
            if len(bg):
                base = prev.iloc[-1] if len(prev) else bg.iloc[0]
                row["benchmark"] = _f(bg.iloc[-1] / base - 1)
                row["excess"] = _f(row["return"] - row["benchmark"])
        row["max_drawdown"] = max_drawdown(g)
        out.append(row)
    return out


def regime_breakdown(daily: pd.Series, regimes: pd.Series, bench_daily: pd.Series | None = None) -> list[dict]:
    """Annualised return / vol by market regime label (daily labels, forward-filled)."""
    lab = regimes.reindex(daily.index, method="ffill")
    out = []
    for name, g in daily.groupby(lab):
        if len(g) < 20:
            continue
        row = {"regime": name, "days": int(len(g)), "ann_return": _f(g.mean() * TRADING_DAYS),
               "volatility": _f(g.std(ddof=1) * np.sqrt(TRADING_DAYS))}
        if bench_daily is not None:
            b = bench_daily.reindex(g.index).dropna()
            row["benchmark_ann_return"] = _f(b.mean() * TRADING_DAYS) if len(b) else NAN
            row["excess_ann_return"] = _f(row["ann_return"] - row["benchmark_ann_return"])
        out.append(row)
    return out


def trade_stats(stints: pd.DataFrame, trades: pd.DataFrame, turnover: pd.Series, costs: pd.Series,
                nav: pd.Series) -> dict:
    years = max((nav.index[-1] - nav.index[0]).days / 365.25, 1e-9) if len(nav) > 1 else NAN
    closed = stints[stints["exit"].notna()] if not stints.empty and "exit" in stints else pd.DataFrame()
    pnl = closed["pnl"] if not closed.empty else pd.Series(dtype=float)
    gains, losses = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    return {
        "positions_closed": int(len(pnl)),
        "win_rate": _f((pnl > 0).mean()) if len(pnl) else NAN,
        "profit_factor": _f(gains / losses) if losses > 0 else NAN,
        "avg_holding_days": _f((pd.to_datetime(closed["exit"]) - pd.to_datetime(closed["entry"])).dt.days.mean())
        if len(closed) else NAN,
        "annual_turnover": _f(turnover.sum() / years) if years == years else NAN,
        "rebalances": int(len(turnover)),
        "total_costs_inr": _f(costs.sum()),
        "cost_drag_annual": _f((costs / nav.reindex(costs.index)).sum() / years) if len(costs) else 0.0,
        "trades": int(len(trades)),
        "delisted_exits": int((trades["reason"] == "delisted").sum()) if not trades.empty else 0,
    }


def summarize(nav: pd.Series, bench_nav: pd.Series | None = None, rf: float = 0.065, stints=None, trades=None,
              turnover=None, costs=None, regimes: pd.Series | None = None, n_holdings: pd.Series | None = None,
              cash: pd.Series | None = None) -> dict:
    nav = nav.dropna()
    daily = nav.pct_change().dropna()
    m = {"start": nav.index[0].date().isoformat(), "end": nav.index[-1].date().isoformat(),
         "years": round((nav.index[-1] - nav.index[0]).days / 365.25, 2),
         "cagr": cagr(nav), "total_return": _f(nav.iloc[-1] / nav.iloc[0] - 1),
         "max_drawdown": max_drawdown(nav), "max_drawdown_days": drawdown_duration_days(nav),
         **return_stats(daily, rf)}
    m["calmar"] = _f(m["cagr"] / abs(m["max_drawdown"])) if m["max_drawdown"] and m["max_drawdown"] < 0 else NAN
    mr = monthly_returns(nav)
    m["positive_months"] = _f((mr > 0).mean()) if len(mr) else NAN
    if n_holdings is not None and len(n_holdings):
        m["avg_holdings"] = _f(n_holdings[n_holdings > 0].mean())
    if cash is not None and len(cash):
        m["avg_cash_weight"] = _f(cash.mean())
    if trades is not None:
        m.update(trade_stats(stints if stints is not None else pd.DataFrame(), trades,
                             turnover if turnover is not None else pd.Series(dtype=float),
                             costs if costs is not None else pd.Series(dtype=float), nav))
    bench_daily = None
    if bench_nav is not None:
        b = bench_nav.reindex(nav.index).ffill().dropna()
        bench_daily = b.pct_change().dropna()
        m.update(relative_stats(daily, bench_daily, rf))
        bm = monthly_returns(b) if len(b) else pd.Series(dtype=float)
        j = pd.concat([mr, bm], axis=1, join="inner").dropna()
        m["monthly_hit_rate"] = _f((j.iloc[:, 0] > j.iloc[:, 1]).mean()) if len(j) else NAN
    m["by_year"] = calendar_year_returns(nav, bench_nav.reindex(nav.index).ffill() if bench_nav is not None else None)
    if regimes is not None and len(regimes):
        m["by_regime"] = regime_breakdown(daily, regimes, bench_daily)
    return m
