"""Search company announcements over all stocks (for research; not used in the scores)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database.repositories import announcements as news_repo

from ..deps import envelope, get_session

router = APIRouter(prefix="/announcements", tags=["announcements"])


@router.get("")
def search_announcements(symbol: str | None = None, since: date | None = None, until: date | None = None,
                         kind: str | None = Query(None, description="part of a kind, e.g. 'order' (see /announcements/kinds)"),
                         q: str | None = Query(None, description="words in the company name, heading or text"),
                         routine: bool | None = Query(None, description="false leaves out routine paperwork"),
                         limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                         session: Session = Depends(get_session)):
    rows, total = news_repo.search(session, symbol=symbol, since=since, until=until, kind=kind, text=q,
                                   routine=routine, limit=limit, offset=offset)
    first, last = news_repo.collected_range(session)
    return envelope(rows, as_of=last, count=len(rows), total=total, collected_since=first)


@router.get("/kinds")
def announcement_kinds(since: date | None = None, session: Session = Depends(get_session)):
    rows = news_repo.kinds(session, since)
    return envelope(rows, count=len(rows))
