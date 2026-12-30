"""Company announcements as stored from the exchange feed (for stock research, not used in scores)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from data_engine.normalization.announcement_kind import describe
from database.models import CompanyAnnouncement as A
from database.models import Instrument


def _like(text: str) -> str:
    for c in "\\%_":
        text = text.replace(c, "\\" + c)
    return f"%{text}%"


def search(session: Session, *, symbol: str | None = None, since: date | None = None, until: date | None = None,
           kind: str | None = None, text: str | None = None, routine: bool | None = None,
           limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
    """(newest rows, total) with every filter optional. ``since`` and ``until`` are IST dates, both included.

    Rows: symbol, company, announced_at (IST), kind, routine, text (shortened), subject and detail (as
    filed), url, first_saved_at (when this computer first had it, for point-in-time work)."""
    where = []
    if symbol:
        where.append(func.upper(Instrument.nse_symbol) == symbol.upper())
    if since:
        where.append(A.announced_at >= datetime.combine(since, time.min))
    if until:
        where.append(A.announced_at < datetime.combine(until + timedelta(days=1), time.min))
    if kind:
        where.append(A.kind.ilike(_like(kind)))
    if text:
        p = _like(text)
        where.append(or_(A.subject.ilike(p), A.detail.ilike(p), A.company_name.ilike(p)))
    if routine is not None:
        where.append(A.routine.is_(routine))
    base = select(A, Instrument.nse_symbol).outerjoin(Instrument, Instrument.id == A.instrument_id).where(*where)
    total = session.scalar(select(func.count()).select_from(base.subquery()))
    rows = session.execute(base.order_by(A.announced_at.desc(), A.id.desc()).limit(limit).offset(offset))
    return [{"symbol": sym, "company": a.company_name, "announced_at": a.announced_at, "kind": a.kind,
             "routine": a.routine, "text": describe(a.subject, a.detail)["text"], "subject": a.subject,
             "detail": a.detail, "url": a.url, "first_saved_at": a.ingested_at} for a, sym in rows], int(total or 0)


def kinds(session: Session, since: date | None = None) -> list[dict]:
    """How many announcements of each kind, most common first."""
    q = select(A.kind, A.routine, func.count().label("n")).group_by(A.kind, A.routine).order_by(func.count().desc())
    if since:
        q = q.where(A.announced_at >= datetime.combine(since, time.min))
    return [dict(r) for r in session.execute(q).mappings()]


def collected_range(session: Session) -> tuple[datetime | None, datetime | None]:
    """First and latest announcement time over all companies."""
    return tuple(session.execute(select(func.min(A.announced_at), func.max(A.announced_at))).one())
