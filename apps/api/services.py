"""Thin read services shared by routers (data access + quant_engine calls, no maths here)."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.models import DailyPrice, Instrument
from database.repositories import prices as price_repo
from database.repositories.instruments import get_by_symbol
from workers.jobs.common import benchmark_index

from .deps import not_found

LOOKBACK_DAYS = 600


def instrument_or_404(session: Session, symbol: str) -> Instrument:
    inst = get_by_symbol(session, symbol)
    if inst is None:
        raise not_found(f"symbol {symbol}")
    return inst


def latest_session(session: Session) -> date | None:
    return session.scalar(select(func.max(DailyPrice.trade_date)))


def instrument_freshness(session: Session, instrument_id: int) -> dict:
    last = session.scalar(select(func.max(DailyPrice.trade_date)).where(DailyPrice.instrument_id == instrument_id))
    market_last = latest_session(session)
    return {
        "instrument_last_price_date": last,
        "market_last_price_date": market_last,
        "is_current": bool(last and market_last and last >= market_last),
    }


def ohlcv_asof(session: Session, instrument_id: int, as_of: date | None,
               lookback_days: int = LOOKBACK_DAYS) -> tuple[pd.DataFrame, pd.Series, date | None]:
    """(date-indexed adjusted OHLCV, benchmark close, effective as_of)."""
    as_of = as_of or latest_session(session)
    if as_of is None:
        return pd.DataFrame(), pd.Series(dtype=float), None
    px = price_repo.load_adjusted_prices(session, [instrument_id], as_of - timedelta(days=lookback_days), as_of)
    bench = price_repo.load_benchmark(session, benchmark_index(), as_of - timedelta(days=lookback_days), as_of)
    if px.empty:
        return pd.DataFrame(), bench, as_of
    ohlcv = px.drop(columns=["instrument_id"]).set_index("date").sort_index()
    return ohlcv, bench, as_of


def nan_keys(d: dict) -> list[str]:
    return [k for k, v in d.items() if v is None or (isinstance(v, float) and pd.isna(v))]
