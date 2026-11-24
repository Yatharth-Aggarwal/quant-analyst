"""Survivorship-free price history: every NSE stock from every daily bhavcopy."""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from data_engine.calendar import weekdays_between
from data_engine.corporate_actions import infer_gap_events
from data_engine.normalization.identity import InstrumentResolver
from data_engine.providers.base import NotAvailable, ProviderError
from database.models import CorporateAction, DailyPrice, Instrument, InstrumentAlias
from database.repositories import prices as price_repo
from database.repositories.system import RunHandle

log = logging.getLogger(__name__)
MIN_ROWS_LOADED = 500  # a session counts as loaded once this many bhavcopy rows exist


def load_resolver(session: Session, symbol_changes: dict[str, str] | None = None) -> InstrumentResolver:
    alias = dict(session.execute(select(InstrumentAlias.isin, InstrumentAlias.instrument_id)).all())
    for isin, iid in session.execute(select(Instrument.isin, Instrument.id)).all():
        alias.setdefault(isin, iid)
    by_symbol = dict(session.execute(select(Instrument.nse_symbol, Instrument.id)
                                     .where(Instrument.status == "active", Instrument.nse_symbol.is_not(None))).all())

    def create(isin: str, symbol: str, name: str | None) -> int:
        inst = Instrument(isin=isin, nse_symbol=symbol, name=name or symbol, series="EQ", status="inactive")
        session.add(inst)
        session.flush()
        return inst.id

    return InstrumentResolver(alias=alias, by_symbol=by_symbol, symbol_changes=symbol_changes or {}, create=create)


def persist_aliases(session: Session, resolver: InstrumentResolver) -> int:
    rows = [{"isin": a.isin, "instrument_id": a.instrument_id, "symbol": a.symbol, "first_seen": a.first_seen,
             "last_seen": a.first_seen, "link_method": a.link_method} for a in resolver.new_aliases]
    if rows:
        session.execute(pg_insert(InstrumentAlias).values(rows).on_conflict_do_nothing(index_elements=["isin"]))
    n = len(rows)
    resolver.new_aliases.clear()
    return n


def loaded_sessions(session: Session, start: date, end: date) -> set[date]:
    rows = session.execute(
        select(DailyPrice.trade_date).where(DailyPrice.source == "nse_bhavcopy", DailyPrice.trade_date >= start,
                                            DailyPrice.trade_date <= end)
        .group_by(DailyPrice.trade_date).having(func.count() >= MIN_ROWS_LOADED)
    ).scalars()
    return set(rows)


def backfill_bhavcopy(session: Session, provider, resolver: InstrumentResolver, start: date, end: date,
                      handle: RunHandle, commit_every: int = 10) -> dict:
    """Load bhavcopies chronologically (so ISIN links follow time). Resumable."""
    done = loaded_sessions(session, start, end)
    days = [d for d in weekdays_between(start, end) if d not in done]
    stats = {"weekdays": len(days), "skipped_loaded": len(done), "loaded": 0, "holidays": 0, "failed": 0,
             "new_aliases": 0, "rows": 0}
    for k, d in enumerate(days, 1):
        try:
            df = provider.fetch_day(d)
        except NotAvailable:
            stats["holidays"] += 1
            continue
        except (ProviderError, ValueError, KeyError) as exc:  # unreachable or unparseable file
            stats["failed"] += 1
            handle.error(f"bhavcopy {d}: {exc.__class__.__name__}: {str(exc)[:200]}")
            continue
        resolver.start_day(d)
        df = df.assign(instrument_id=resolver.resolve_frame(df))
        n = price_repo.upsert_prices(session, df, provider.name)
        stats["rows"] += n
        stats["loaded"] += 1
        handle.add(n)
        if k % commit_every == 0 or k == len(days):
            stats["new_aliases"] += persist_aliases(session, resolver)
            session.commit()
            log.info("bhavcopy %s (%d/%d) rows=%d holidays=%d", d, k, len(days), stats["rows"], stats["holidays"])
    stats["new_aliases"] += persist_aliases(session, resolver)
    session.commit()
    return stats


def drop_superseded_yfinance_rows(session: Session) -> int:
    """Remove yfinance rows on sessions for which an official bhavcopy exists."""
    res = session.execute(text("""
        DELETE FROM daily_prices p
        WHERE p.source = 'yfinance'
          AND p.trade_date IN (SELECT trade_date FROM daily_prices WHERE source = 'nse_bhavcopy'
                               GROUP BY trade_date HAVING count(*) >= :n)
    """), {"n": MIN_ROWS_LOADED})
    session.commit()
    return res.rowcount or 0


def reinfer_gap_actions(session: Session, instrument_ids: list[int], batch: int = 200) -> int:
    """Replace inferred split/demerger actions for these instruments from raw overnight gaps."""
    total = 0
    for i in range(0, len(instrument_ids), batch):
        ids = instrument_ids[i:i + batch]
        session.execute(delete(CorporateAction).where(CorporateAction.instrument_id.in_(ids),
                                                      CorporateAction.source == "inferred_gap"))
        known = price_repo.load_actions(session, ids)
        known = known[known["action_type"] != "dividend"]
        raw = price_repo.load_raw_prices(session, ids, None, None)
        events = infer_gap_events(raw, known)
        if not events.empty:
            total += price_repo.upsert_actions(session, events.drop(columns=["gap"]).assign(amount=None),
                                               "inferred_gap")
        session.commit()
    return total
