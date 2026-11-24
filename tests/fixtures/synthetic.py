"""Deterministic synthetic market data for tests (no network, no DB)."""

from __future__ import annotations

import numpy as np
import pandas as pd

SECTORS = ["Information Technology", "Financial Services", "Fast Moving Consumer Goods"]


def make_universe(n: int = 30) -> pd.DataFrame:
    rows = []
    for i in range(n):
        sector = SECTORS[i % len(SECTORS)]
        rows.append({
            "instrument_id": i + 1,
            "symbol": f"SYM{i + 1:03d}",
            "name": f"Synthetic Co {i + 1}",
            "sector": sector,
            "industry": f"{sector} - {'A' if i % 2 else 'B'}",
        })
    return pd.DataFrame(rows)


def business_days(end: str = "2025-11-21", n: int = 600) -> pd.DatetimeIndex:
    return pd.bdate_range(end=end, periods=n)


def make_benchmark(dates: pd.DatetimeIndex, drift: float = 0.0004, vol: float = 0.01,
                   seed: int = 7) -> pd.Series:
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, vol, len(dates))
    return pd.Series(20000 * np.cumprod(1 + rets), index=dates, name="close")


def make_prices(universe: pd.DataFrame, dates: pd.DatetimeIndex, bench: pd.Series,
                seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    bench_rets = bench.pct_change().fillna(0).values
    frames = []
    for _, u in universe.iterrows():
        iid = int(u["instrument_id"])
        beta = 0.6 + 0.05 * (iid % 12)
        drift = -0.0006 + 0.00008 * iid
        rets = drift + beta * bench_rets + rng.normal(0, 0.012 + 0.0005 * (iid % 7), len(dates))
        close = 100 * (1 + iid / 10) * np.cumprod(1 + rets)
        open_ = close * (1 + rng.normal(0, 0.004, len(dates)))
        high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, len(dates))))
        low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, len(dates))))
        volume = rng.integers(200_000, 2_000_000, len(dates)).astype(float) * (1 + iid / 5)
        frames.append(pd.DataFrame({
            "instrument_id": iid, "date": dates, "open": open_, "high": high, "low": low,
            "close": close, "volume": volume, "raw_close": close, "traded_value": close * volume,
        }))
    return pd.concat(frames, ignore_index=True)


def make_fundamentals(universe: pd.DataFrame, last_fy_end: str = "2025-03-31", years: int = 6,
                      seed: int = 3) -> pd.DataFrame:
    """Annual statements, published 60 days after fiscal year end (pit_quality=estimated)."""
    rng = np.random.default_rng(seed)
    rows = []
    fy_ends = [pd.Timestamp(last_fy_end) - pd.DateOffset(years=k) for k in range(years)][::-1]
    for _, u in universe.iterrows():
        iid = int(u["instrument_id"])
        base_rev = 1e10 * (1 + iid / 3)
        growth = 0.02 + 0.01 * (iid % 10)
        margin = 0.05 + 0.01 * (iid % 15)
        for k, pe in enumerate(fy_ends):
            rev = base_rev * (1 + growth) ** k * (1 + rng.normal(0, 0.02))
            ni = rev * margin
            equity = rev * 0.6
            items = {
                "revenue": rev,
                "operating_income": rev * (margin + 0.04),
                "ebit": rev * (margin + 0.05),
                "ebitda": rev * (margin + 0.08),
                "net_income": ni,
                "eps_diluted": ni / 1e8,
                "interest_expense": rev * 0.005 * (1 + iid % 4),
                "operating_cash_flow": ni * (0.8 + 0.05 * (iid % 6)),
                "capex": -rev * 0.04,
                "free_cash_flow": ni * (0.8 + 0.05 * (iid % 6)) - rev * 0.04,
                "total_assets": rev * 1.4,
                "total_equity": equity,
                "total_debt": equity * (0.1 * (iid % 8)),
                "current_assets": rev * 0.5,
                "current_liabilities": rev * 0.3,
                "cash": rev * 0.08,
                "shares_outstanding": 1e8,
            }
            for item, value in items.items():
                rows.append({
                    "instrument_id": iid, "period_end": pe, "period_type": "A", "line_item": item,
                    "value": float(value), "published_date": pe + pd.Timedelta(days=60),
                    "pit_quality": "estimated",
                })
    return pd.DataFrame(rows)


def empty_actions() -> pd.DataFrame:
    return pd.DataFrame(columns=["instrument_id", "ex_date", "action_type", "ratio", "amount"])
