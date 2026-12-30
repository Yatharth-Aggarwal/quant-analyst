"""Nightly saving of company announcements (`qa news`), started by scripts/nightly.ps1.

It runs beside the scoring job, never inside it: its errors end here and it does not touch
status.json, so a failed or slow download cannot stop, delay or fail the nightly scores.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from data_engine.calendar import IST
from data_engine.ingestion import announcements as A

log = logging.getLogger(__name__)

STALE_AFTER = timedelta(days=3)      # lost days cannot be fetched again, so say something after three


def run(fetch_only: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now(IST)
    out: dict = {"at": now.isoformat(timespec="seconds"), "problems": []}
    try:
        out["fetch"] = A.save_feed(now)
    except Exception as exc:  # noqa: BLE001 - reported, and tried again by the next run
        log.exception("saving announcements failed")
        out["problems"].append(f"Saving failed: {str(exc)[:300]}")
    if not fetch_only:
        try:
            out["load"] = A.load_pending()
            out["problems"] += out["load"]["errors"]
        except Exception as exc:  # noqa: BLE001 - files stay pending
            log.exception("loading announcements failed")
            out["problems"].append(f"Loading failed: {str(exc)[:300]}")
    last = A.last_saved()
    out["last_saved"] = last.isoformat(timespec="seconds") if last else None
    out["stale"] = bool(last and now - last > STALE_AFTER)
    return out
