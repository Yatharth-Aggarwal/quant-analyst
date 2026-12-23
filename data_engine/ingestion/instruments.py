"""Instrument master and index constituent synchronisation."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from data_engine.providers.base import IndexConstituentsProvider, InstrumentMasterProvider
from database.models import IndexConstituent, Instrument, InstrumentAlias, InstrumentSymbolHistory


def _clean(v):
    return None if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NaT else v


def _open_symbol(session: Session, inst: Instrument, symbol: str, on: date) -> None:
    session.add(InstrumentSymbolHistory(instrument_id=inst.id, exchange="NSE", symbol=symbol, valid_from=on))


def known_isins(session: Session) -> dict[str, Instrument]:
    """Every ISIN ever seen -> its instrument. A split or bonus with a new face value changes the ISIN,
    so looking only at the current one would create the same company a second time."""
    insts = {i.id: i for i in session.scalars(select(Instrument))}
    out = {isin: insts[iid] for isin, iid in session.execute(select(InstrumentAlias.isin, InstrumentAlias.instrument_id))
           if iid in insts}
    out.update({i.isin: i for i in insts.values()})
    return out


def _same_company(isin: str, symbol: str, by_symbol: dict[str, list[Instrument]], listed: set[str]) -> Instrument | None:
    """The instrument whose ISIN was replaced by ``isin``: same symbol, same issuer code (first seven
    characters), and its own ISIN is no longer listed. Anything less certain is a new instrument."""
    match = [i for i in by_symbol.get(symbol, []) if i.isin[:7] == isin[:7] and i.isin not in listed]
    return match[0] if len(match) == 1 else None


def _change_isin(session: Session, inst: Instrument, isin: str, symbol: str, on: date) -> None:
    for known, method in ((inst.isin, "master"), (isin, "isin_change")):
        session.execute(pg_insert(InstrumentAlias).values(
            isin=known, instrument_id=inst.id, symbol=symbol, first_seen=on, last_seen=on, link_method=method)
            .on_conflict_do_nothing(index_elements=["isin"]))
    inst.isin = isin


def sync_instruments(session: Session, provider: InstrumentMasterProvider, on: date | None = None) -> dict:
    """Upsert the NSE equity list keyed by ISIN; track symbol changes; mark vanished ISINs inactive."""
    on = on or date.today()
    eq = provider.fetch_equity_list()
    listed = set(eq["isin"])
    existing = {i.isin: i for i in session.scalars(select(Instrument))}
    known = known_isins(session)
    by_symbol: dict[str, list[Instrument]] = {}
    for i in existing.values():
        by_symbol.setdefault(i.nse_symbol, []).append(i)
    stats = {"listed": len(eq), "new": 0, "renamed": 0, "isin_changed": 0, "deactivated": 0}

    for r in eq.itertuples(index=False):
        inst = existing.get(r.isin)
        if inst is None:
            old = known.get(r.isin) or _same_company(r.isin, r.symbol, by_symbol, listed)
            if old is not None and old.isin not in listed:
                existing.pop(old.isin, None)
                _change_isin(session, old, r.isin, r.symbol, on)
                existing[r.isin] = inst = old
                stats["isin_changed"] += 1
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
    by_isin = known_isins(session)      # the index file can still carry an ISIN from before a split
    stats = {"members": len(cons), "created_instruments": 0, "added": 0, "removed": 0}

    member_ids = set()
    for r in cons.itertuples(index=False):
        inst = by_isin.get(r.isin)
        if inst is None:
            inst = Instrument(isin=r.isin, nse_symbol=r.symbol, name=r.name, series=r.series, status="active")
            session.add(inst)
            session.flush()
            _open_symbol(session, inst, r.symbol, on)
            by_isin[r.isin] = inst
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
