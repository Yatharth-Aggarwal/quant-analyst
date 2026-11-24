"""System endpoints: data freshness, ingestion runs, open data-quality issues."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import DataQualityIssue, Instrument
from database.repositories.system import freshness, list_ingestion_runs

from ..deps import envelope, get_session

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/freshness")
def data_freshness(session: Session = Depends(get_session)):
    f = freshness(session)
    return envelope(f, as_of=f["latest_price_date"], data_freshness=f)


@router.get("/ingestion-runs")
def ingestion_runs(limit: int = Query(50, le=500), session: Session = Depends(get_session)):
    return envelope(list_ingestion_runs(session, limit))


@router.get("/data-quality")
def data_quality(severity: str | None = Query(None, pattern="^(info|warning|critical)$"),
                 check: str | None = None, limit: int = Query(200, le=2000),
                 session: Session = Depends(get_session)):
    stmt = (select(DataQualityIssue, Instrument.nse_symbol)
            .outerjoin(Instrument, Instrument.id == DataQualityIssue.instrument_id)
            .where(DataQualityIssue.status == "open"))
    if severity:
        stmt = stmt.where(DataQualityIssue.severity == severity)
    if check:
        stmt = stmt.where(DataQualityIssue.check_name == check)
    rows = session.execute(stmt.order_by(DataQualityIssue.created_at.desc()).limit(limit)).all()
    return envelope([{"id": i.id, "symbol": sym, "trade_date": i.trade_date, "check": i.check_name,
                      "severity": i.severity, "detail": i.detail, "created_at": i.created_at} for i, sym in rows])
