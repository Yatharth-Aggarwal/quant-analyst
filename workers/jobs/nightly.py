"""The nightly run for a single machine, started by Windows Task Scheduler (scripts/nightly.ps1).

Same steps as the Celery pipeline: bhavcopy + index levels + validation, catch-up scoring, then the
weekly universe and fundamentals refresh when it is due. The difference is the ending: every run
checks its own result and writes data/logs/nightly/status.json, so a run that finished without doing
its work is reported as a problem and not as a success.

``problems`` make the run fail (exit 1) and raise an alert. ``notes`` are only written down.
Scoring comes before the weekly refresh so that the refresh cannot push it past the market open.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from common.settings import PROJECT_ROOT
from data_engine import calendar

log = logging.getLogger(__name__)

STATUS_PATH = PROJECT_ROOT / "data" / "logs" / "nightly" / "status.json"
FORWARD_FROM = date(2026, 11, 26)     # start of the forward record; 23-25 Nov were never backfilled
GAP_LOOKBACK_DAYS = 90                # report holes older than the catch-up window, up to this age
MAX_WEEKDAYS_BEHIND = 2               # NSE is rarely closed for more than two weekdays in a row
MIN_STOCKS_PER_DAY = 2000             # a normal bhavcopy holds about 3,000
REFRESH_DAYS = 7
MAX_REFRESH_ERRORS = 0.1              # share of stocks whose weekly refresh may fail before it is a problem
WEEKLY_JOBS = {"sync_universe": "sync_universe", "ingest_fundamentals": "refresh_fundamentals"}
WEEKLY_LABELS = {"sync_universe": "The weekly Nifty 500 list update",
                 "ingest_fundamentals": "The weekly company results update"}


def read_status(path: Path = STATUS_PATH) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_status(status: dict, path: Path = STATUS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def is_needed(status: dict, now: datetime | None = None) -> bool:
    """False when the last good run already covers the latest expected session and the weekly refresh
    is not due. Needs no database, so the task can stop before it starts Docker."""
    today = (now or datetime.now(UTC)).astimezone(calendar.IST).date()
    if not status.get("ok") or not status.get("scored_through"):
        return True
    if date.fromisoformat(status["scored_through"]) < calendar.latest_expected_session(now):
        return True
    return date.fromisoformat(status.get("refresh_due") or "2000-01-01") <= today


def assess(today: date, expected: date, latest_price: date | None, n_stocks: int, gaps: dict[str, list[date]],
           failed: list[dict], late: list[date], errors: list[str]) -> tuple[list[str], list[str]]:
    """(problems, notes) in plain words, from what the database holds after the run (pure)."""
    problems, notes = list(errors), []
    for f in failed:
        problems.append(f"Scoring {f['model']} for {f['as_of']} failed: {f['error'][:200]}")
    if latest_price is None:
        problems.append("There are no share prices in the database.")
    else:
        behind = len(calendar.weekdays_between(latest_price + timedelta(days=1), expected))
        if behind > MAX_WEEKDAYS_BEHIND:
            problems.append(f"No new share prices since {latest_price:%d %b}.")
        elif behind:
            notes.append(f"No price file yet for {expected:%d %b}: a holiday, or not published yet.")
        if n_stocks < MIN_STOCKS_PER_DAY:
            problems.append(f"The price file for {latest_price:%d %b} looks incomplete ({n_stocks} stocks).")
    failed_keys = {(f["model"], str(f["as_of"])) for f in failed}
    for model, days in gaps.items():
        days = [d for d in days if (model, d.isoformat()) not in failed_keys]
        if days:
            problems.append(f"{model} has no score for {', '.join(f'{d:%d %b}' for d in days)}.")
    if late:
        notes.append(f"Scored late: {', '.join(f'{d:%d %b}' for d in late)}.")
    return problems, notes


def _gaps(today: date) -> dict[str, list[date]]:
    """Priced sessions since FORWARD_FROM without a score, per model. A session is any date with a
    bhavcopy, so a missing index level shows up here instead of hiding the session."""
    from sqlalchemy import select

    from database.models import DailyPrice
    from database.session import session_scope
    from workers.jobs.catch_up import _model_state, plan
    from workers.jobs.common import default_index

    start = max(FORWARD_FROM, today - timedelta(days=GAP_LOOKBACK_DAYS))
    p = plan(days=(today - start).days, today=today)
    out: dict[str, list[date]] = {}
    with session_scope() as s:
        priced = set(s.scalars(select(DailyPrice.trade_date).where(
            DailyPrice.source == "nse_bhavcopy", DailyPrice.trade_date >= start).distinct()))
        for m in p["models"]:
            out[m] = sorted(priced - _model_state(s, m, default_index())[1])
    for m, info in p["shadow"].items():
        if info.get("error"):
            raise RuntimeError(info["error"])
        out[m] = [date.fromisoformat(d) for d in info["missing"]]
    return out


def refresh_worked(status: str, summary: dict | None) -> bool:
    """True if a weekly job did its work. One that failed for most stocks is stored as "partial" and
    must not count as this week's refresh. A few stocks without data on Yahoo are normal."""
    if status == "success":
        return True
    s = summary or {}
    n, bad = s.get("instruments"), int(s.get("error_count") or 0)
    return status == "partial" and isinstance(n, int) and n > 0 and bad <= n * MAX_REFRESH_ERRORS


def _refresh_due() -> dict[str, date]:
    """Next due date of each weekly job, from its last run that worked."""
    from sqlalchemy import select

    from database.models import IngestionRun
    from database.session import session_scope

    out = {}
    with session_scope() as s:
        for job in WEEKLY_JOBS:
            runs = s.execute(select(IngestionRun.started_at, IngestionRun.status, IngestionRun.summary)
                             .where(IngestionRun.job == job).order_by(IngestionRun.started_at.desc()).limit(50))
            last = next((at for at, status, summary in runs if refresh_worked(status, summary)), None)
            out[job] = last.astimezone(calendar.IST).date() + timedelta(days=REFRESH_DAYS) if last else date.min
    return out


def _step(errors: list[str], label: str, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - reported in the status, later steps still run
        log.exception("%s failed", label)
        errors.append(f"{label} failed: {str(exc)[:300]}")
        return None


def run(status_path: Path = STATUS_PATH, now: datetime | None = None) -> dict:
    from sqlalchemy import func, select

    from database.models import DailyPrice
    from database.session import session_scope
    from workers.jobs import catch_up, data_jobs

    now = (now or datetime.now(UTC)).astimezone(calendar.IST)
    today, expected = now.date(), calendar.latest_expected_session(now)
    errors: list[str] = []

    # Every step needs the database: check it once instead of waiting for a timeout in each of them.
    try:
        with session_scope() as s:
            s.execute(select(1))
    except Exception:
        log.exception("database check failed")
        status = {"ok": False, "started_at": now.isoformat(timespec="seconds"), "scored_through": None,
                  "problems": ["The database could not be reached."], "notes": []}
        write_status(status, status_path)
        return status

    _step(errors, "Loading prices", data_jobs.daily_eod, catch_up_days=10)
    res = _step(errors, "Scoring", catch_up.run, today=today, actor="nightly") or {"scored": [], "failed": []}

    with session_scope() as s:
        latest = s.scalar(select(func.max(DailyPrice.trade_date)).where(DailyPrice.source == "nse_bhavcopy"))
        n = s.scalar(select(func.count()).where(DailyPrice.trade_date == latest,
                                                DailyPrice.source == "nse_bhavcopy")) if latest else 0
    gaps = _step(errors, "Checking for missed days", _gaps, today) or {}
    scored = sorted({date.fromisoformat(x["as_of"]) for x in res["scored"]})
    late = [d for d in scored if calendar.scored_late(d, now)]

    # Weekly refresh last, and never while a score is still missing.
    if not errors and not res["failed"]:
        for job, due in _refresh_due().items():
            if due <= today:
                out = _step(errors, WEEKLY_LABELS[job], getattr(data_jobs, WEEKLY_JOBS[job])) or {}
                bad, total = int(out.get("errors") or 0), int(out.get("instruments") or 0) if "errors" in out else 0
                if total and bad > total * MAX_REFRESH_ERRORS:
                    errors.append(f"{WEEKLY_LABELS[job]} failed for {bad} of {total} stocks.")

    problems, notes = assess(today, expected, latest, int(n or 0), gaps, res["failed"], late, errors)
    status = {"ok": not problems, "started_at": now.isoformat(timespec="seconds"),
              "finished_at": datetime.now(calendar.IST).isoformat(timespec="seconds"),
              "scored_through": latest.isoformat() if latest and not any(gaps.values()) and gaps else None,
              "refresh_due": min(_refresh_due().values()).isoformat(),
              "scored_now": [d.isoformat() for d in scored], "problems": problems, "notes": notes}
    write_status(status, status_path)
    return status
