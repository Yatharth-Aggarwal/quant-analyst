"""Ingestion runs, data-quality issues, freshness and audit log."""

from __future__ import annotations

import logging
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from database.models import (
    AuditLog,
    BenchmarkPrice,
    DailyPrice,
    DataQualityIssue,
    FinancialStatement,
    IngestionRun,
    ScoringRun,
)
from database.repositories.common import to_jsonable

log = logging.getLogger(__name__)


@dataclass
class RunHandle:
    id: int
    rows_written: int = 0
    summary: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def add(self, n: int) -> None:
        self.rows_written += int(n or 0)

    def error(self, msg: str) -> None:
        log.warning(msg)
        self.errors.append(msg)


@contextmanager
def ingestion_run(session: Session, job: str, params: dict | None = None) -> Iterator[RunHandle]:
    """Records a job in ingestion_runs. Partial failures -> 'partial'; exceptions -> 'failed'."""
    run = IngestionRun(job=job, params=to_jsonable(params or {}), status="running")
    session.add(run)
    session.commit()
    handle = RunHandle(run.id)
    try:
        yield handle
        session.commit()
        run.status = "partial" if handle.errors else "success"
    except Exception as exc:
        session.rollback()
        run = session.get(IngestionRun, handle.id)
        run.status = "failed"
        run.error = f"{exc}\n{traceback.format_exc()[-4000:]}"
        raise
    finally:
        run.rows_written = handle.rows_written
        run.summary = to_jsonable({**handle.summary, "errors": handle.errors[:50],
                                   "error_count": len(handle.errors)})
        run.finished_at = datetime.now(UTC)
        session.commit()


def replace_open_issues(session: Session, check_name: str, instrument_ids: list[int] | None,
                        issues: list[dict], run_id: int | None = None) -> int:
    """Resolve the previous open issues of this check for the scope, then record the new ones."""
    stmt = update(DataQualityIssue).where(DataQualityIssue.check_name == check_name,
                                          DataQualityIssue.status == "open")
    if instrument_ids is not None:
        stmt = stmt.where(DataQualityIssue.instrument_id.in_(instrument_ids))
    session.execute(stmt.values(status="resolved", resolved_at=datetime.now(UTC)))
    for i in issues:
        session.add(DataQualityIssue(
            instrument_id=i.get("instrument_id"), trade_date=i.get("trade_date"), check_name=i["check_name"],
            severity=i["severity"], detail=to_jsonable(i.get("detail") or {}),
            ingestion_run_id=run_id))
    return len(issues)


def open_critical_instruments(session: Session, as_of: date, lookback_days: int = 30) -> set[int]:
    since = as_of - timedelta(days=lookback_days)
    stmt = select(DataQualityIssue.instrument_id).where(
        DataQualityIssue.status == "open", DataQualityIssue.severity == "critical",
        DataQualityIssue.instrument_id.is_not(None),
        or_(DataQualityIssue.trade_date.is_(None),
            (DataQualityIssue.trade_date >= since) & (DataQualityIssue.trade_date <= as_of)),
    )
    return {int(x) for x in session.scalars(stmt)}


def issue_counts(session: Session) -> dict:
    rows = session.execute(select(DataQualityIssue.severity, DataQualityIssue.check_name, func.count())
                           .where(DataQualityIssue.status == "open")
                           .group_by(DataQualityIssue.severity, DataQualityIssue.check_name)).all()
    out: dict = {}
    for sev, check, n in rows:
        out.setdefault(sev, {})[check] = n
    return out


def freshness(session: Session) -> dict:
    latest_price = session.scalar(select(func.max(DailyPrice.trade_date)))
    n_latest = (session.scalar(select(func.count()).where(DailyPrice.trade_date == latest_price))
                if latest_price else 0)
    bench = dict(session.execute(select(BenchmarkPrice.index_code, func.max(BenchmarkPrice.trade_date))
                                 .group_by(BenchmarkPrice.index_code)).all())
    latest_fund = session.scalar(select(func.max(FinancialStatement.ingested_at)))
    run = session.scalar(select(ScoringRun).where(ScoringRun.status == "success")
                         .order_by(ScoringRun.finished_at.desc()).limit(1))
    last_jobs = {}
    for job, status, finished in session.execute(
        select(IngestionRun.job, IngestionRun.status, IngestionRun.finished_at)
        .order_by(IngestionRun.started_at.desc()).limit(50)
    ).all():
        last_jobs.setdefault(job, {"status": status, "finished_at": finished.isoformat() if finished else None})
    return {
        "latest_price_date": latest_price.isoformat() if latest_price else None,
        "instruments_on_latest_date": int(n_latest or 0),
        "benchmarks": {k: v.isoformat() for k, v in bench.items()},
        "fundamentals_last_ingested_at": latest_fund.isoformat() if latest_fund else None,
        "latest_scoring_run": None if run is None else {
            "run_id": run.id, "as_of_date": run.as_of_date.isoformat(), "model_version": run.model_version,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        },
        "last_jobs": last_jobs,
        "open_issues": issue_counts(session),
    }


def list_ingestion_runs(session: Session, limit: int = 50) -> list[dict]:
    runs = session.scalars(select(IngestionRun).order_by(IngestionRun.started_at.desc()).limit(limit))
    return [{"id": r.id, "job": r.job, "status": r.status, "rows_written": r.rows_written, "params": r.params,
             "summary": r.summary, "error": (r.error or "")[:500] or None,
             "started_at": r.started_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None}
            for r in runs]


def audit(session: Session, actor: str, action: str, entity: str | None = None, entity_id: str | None = None,
          detail: dict | None = None) -> None:
    session.add(AuditLog(actor=actor, action=action, entity=entity, entity_id=entity_id, detail=detail))
