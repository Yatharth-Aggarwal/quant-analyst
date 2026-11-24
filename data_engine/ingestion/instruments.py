"""Instrument master and index constituent synchronisation."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from data_engine.providers.base import IndexConstituentsProvider, InstrumentMasterProvider
from database.models import IndexConstituent, Instrument, InstrumentSymbolHistory


def _clean(v):
    return None if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NaT else v


def _open_symbol(session: Session, inst: Instrument, symbol: str, on: date) -> None:
    session.add(InstrumentSymbolHistory(instrument_id=inst.id, exchange="NSE", symbol=symbol, valid_from=on))


def sync_instruments(session: Session, provider: InstrumentMasterProvider, on: date | None = None) -> dict:
    """Upsert the NSE equity list keyed by ISIN; track symbol changes; mark vanished ISINs inactive."""
    on = on or date.today()
    eq = provider.fetch_equity_list()
    existing = {i.isin: i for i in session.scalars(select(Instrument))}
    stats = {"listed": len(eq), "new": 0, "renamed": 0, "deactivated": 0}

    for r in eq.itertuples(index=False):
        inst = existing.get(r.isin)
        if inst is None:
            inst = Instrument(isin=r.isin, nse_symbol=r.symbol, name=r.name, series=r.series,
                              listing_date=_clean(r.listing_date), face_value=_clean(r.face_value), status="active")
            session.add(inst)
            session.flush()
            _open_symbol(session, inst, r.symbol, on)
            existing[r.isin] = inst
            stats["new"] += 1
            continue
        if inst.nse_symbol != r.symbol:
            for h in session.scalars(select(InstrumentSymbolHistory).where(
                    InstrumentSymbolHistory.instrument_id == inst.id, InstrumentSymbolHistory.valid_to.is_(None))):
                h.valid_to = on - timedelta(days=1)
            _open_symbol(session, inst, r.symbol, on)
            inst.nse_symbol = r.symbol
            stats["renamed"] += 1
        inst.name, inst.series = r.name, r.series
        inst.listing_date = _clean(r.listing_date) or inst.listing_date
        inst.face_value = _clean(r.face_value)
        inst.status = "active"

    listed = set(eq["isin"])
    for isin, inst in existing.items():
        if isin not in listed and inst.status == "active":
            inst.status = "inactive"
            stats["deactivated"] += 1
    session.flush()
    return stats


def sync_constituents(session: Session, provider: IndexConstituentsProvider, index_code: str,
                      on: date | None = None) -> dict:
    """Snapshot today's index membership into valid_from / valid_to ranges.

    History accumulates from the first snapshot onward, which progressively removes
    survivorship bias from historical universes.
    """
    on = on or date.today()
    cons = provider.fetch_constituents(index_code)
    by_isin = {i.isin: i for i in session.scalars(select(Instrument).where(Instrument.isin.in_(list(cons["isin"]))))}
    stats = {"members": len(cons), "created_instruments": 0, "added": 0, "removed": 0}

    member_ids = set()
    for r in cons.itertuples(index=False):
        inst = by_isin.get(r.isin)
        if inst is None:
            inst = Instrument(isin=r.isin, nse_symbol=r.symbol, name=r.name, series=r.series, status="active")
            session.add(inst)
            session.flush()
            _open_symbol(session, inst, r.symbol, on)
            stats["created_instruments"] += 1
        inst.sector = r.sector  # NSE's own industry classification is the canonical sector
        member_ids.add(inst.id)

    open_rows = list(session.scalars(select(IndexConstituent).where(
        IndexConstituent.index_code == index_code, IndexConstituent.valid_to.is_(None))))
    open_ids = {r.instrument_id for r in open_rows}
    for row in open_rows:
        if row.instrument_id not in member_ids:
            row.valid_to = on - timedelta(days=1)
            stats["removed"] += 1
    for iid in member_ids - open_ids:
        session.add(IndexConstituent(index_code=index_code, instrument_id=iid, valid_from=on, source=provider.name))
        stats["added"] += 1
    session.flush()
    return stats
