"""Instrument master and index membership (point-in-time universe)."""

from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from database.models import IndexConstituent, Instrument


def isin_map(session: Session) -> dict[str, int]:
    return dict(session.execute(select(Instrument.isin, Instrument.id)).all())


def symbol_map(session: Session) -> dict[str, int]:
    rows = session.execute(select(Instrument.nse_symbol, Instrument.id).where(Instrument.nse_symbol.is_not(None)))
    return dict(rows.all())


def get_by_symbol(session: Session, symbol: str) -> Instrument | None:
    return session.scalar(select(Instrument).where(func.upper(Instrument.nse_symbol) == symbol.upper()))


def search(session: Session, q: str, limit: int = 20) -> list[Instrument]:
    pattern = f"%{q}%"
    stmt = (
        select(Instrument)
        .where(or_(Instrument.nse_symbol.ilike(pattern), Instrument.name.ilike(pattern),
                   Instrument.isin == q.upper()))
        .order_by(func.length(Instrument.nse_symbol), Instrument.nse_symbol)
        .limit(limit)
    )
    return list(session.scalars(stmt))


def instruments_frame(session: Session, ids: list[int] | None = None) -> pd.DataFrame:
    stmt = select(Instrument.id.label("instrument_id"), Instrument.nse_symbol.label("symbol"), Instrument.name,
                  Instrument.isin, Instrument.sector, Instrument.industry, Instrument.status)
    if ids is not None:
        stmt = stmt.where(Instrument.id.in_(ids))
    return pd.DataFrame(session.execute(stmt).mappings().all(),
                        columns=["instrument_id", "symbol", "name", "isin", "sector", "industry", "status"])


def universe_asof(session: Session, index_code: str, as_of: date,
                  fallback_earliest: bool = True) -> tuple[pd.DataFrame, dict]:
    """Members of ``index_code`` on ``as_of`` -> ([instrument_id, symbol, name, sector, industry], info).

    Membership history only exists from the first snapshot we took. For earlier dates,
    ``fallback_earliest`` uses the earliest snapshot and reports it (survivorship bias!).
    """
    def members(on: date):
        stmt = (
            select(Instrument.id.label("instrument_id"), Instrument.nse_symbol.label("symbol"), Instrument.name,
                   Instrument.sector, Instrument.industry)
            .join(IndexConstituent, IndexConstituent.instrument_id == Instrument.id)
            .where(and_(IndexConstituent.index_code == index_code, IndexConstituent.valid_from <= on,
                        or_(IndexConstituent.valid_to.is_(None), IndexConstituent.valid_to >= on)))
            .order_by(Instrument.nse_symbol)
        )
        return pd.DataFrame(session.execute(stmt).mappings().all(),
                            columns=["instrument_id", "symbol", "name", "sector", "industry"])

    df = members(as_of)
    info = {"index_code": index_code, "membership_date": as_of.isoformat(), "survivorship_fallback": False}
    if df.empty and fallback_earliest:
        first = session.scalar(select(func.min(IndexConstituent.valid_from))
                               .where(IndexConstituent.index_code == index_code))
        if first is not None and first > as_of:
            df = members(first)
            info.update(membership_date=first.isoformat(), survivorship_fallback=True,
                        warning="No membership snapshot covers as_of; using the earliest snapshot "
                                "(results are subject to survivorship bias).")
    return df, info
