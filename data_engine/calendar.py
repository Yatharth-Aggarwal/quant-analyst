"""Trading calendar helpers.

The authoritative session list is derived from data: the dates on which the Nifty 50
benchmark printed (stored in benchmark_prices). A failed bhavcopy download (404) for
a weekday is treated as a market holiday. No hand-maintained holiday table is needed.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
BHAVCOPY_READY = time(18, 30)  # NSE usually publishes the CM bhavcopy by early evening IST


def previous_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def latest_expected_session(now: datetime | None = None) -> date:
    """Most recent weekday whose bhavcopy should already be published."""
    now = (now or datetime.now(IST)).astimezone(IST)
    d = now.date()
    if now.time() < BHAVCOPY_READY:
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def weekdays_between(start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out
