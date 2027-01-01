"""Save NSE company announcements: first the raw feed as a file, then its rows into the database.

The two halves are separate on purpose. Saving needs no database, so a night when Docker is off still
keeps its announcements; files wait as ``*.pending.xml.gz`` and are loaded by the next run.
Nothing here is read by scoring.
"""

from __future__ import annotations

import gzip
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.settings import get_settings
from data_engine.calendar import IST
from data_engine.normalization.announcement_kind import describe
from data_engine.providers.nse_announcements import NseAnnouncementsProvider, parse_announcements
from database.models import CompanyAnnouncement, Instrument
from database.repositories.common import upsert

log = logging.getLogger(__name__)

PENDING = ".pending.xml.gz"
MIN_GAP = timedelta(minutes=40)      # the task runs every 25 minutes: this makes it about two requests a night
_STAMP = re.compile(r"announcements_(\d{8}_\d{6})")
_FILE_SYMBOL = re.compile(r"/corporate/([A-Z0-9&\-]+)_\d{14}_")   # NSE names uploads SYMBOL_ddmmyyyyHHMMSS_...
_DROP = re.compile(r"\b(limited|ltd|the)\b")


def raw_dir() -> Path:
    return get_settings().raw_dir() / "nse_announcements"


def saved_at(path: Path) -> datetime | None:
    m = _STAMP.match(path.name)
    return datetime.strptime(m[1], "%Y%m%d_%H%M%S").replace(tzinfo=IST) if m else None


def last_saved(folder: Path | None = None) -> datetime | None:
    return max((t for p in (folder or raw_dir()).glob("*/*.xml.gz") if (t := saved_at(p))), default=None)


def save_feed(now: datetime | None = None, folder: Path | None = None, provider=None) -> dict:
    """Download the feed into a file, unless one was saved in the last 40 minutes."""
    now, folder = (now or datetime.now(IST)).astimezone(IST), folder or raw_dir()
    last = last_saved(folder)
    if last and timedelta(0) <= now - last < MIN_GAP:
        return {"saved": False, "reason": "saved recently"}
    raw = (provider or NseAnnouncementsProvider()).fetch_raw()
    n = len(parse_announcements(raw))     # never keep something that cannot be read back
    if not n:
        return {"saved": False, "reason": "the feed is empty"}
    path = folder / f"{now:%Y}" / f"announcements_{now:%Y%m%d_%H%M%S}{PENDING}"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(raw))
    os.replace(tmp, path)
    return {"saved": True, "announcements": n, "file": path.name}


def norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _DROP.sub("", name.lower().replace("&", " and ")))


class Matcher:
    """Company name (or the symbol in NSE's file name) -> instrument id.

    Input: (id, symbol, name, active). A name shared with an inactive entry, such as an old rights issue,
    means the active stock. A name shared by two active stocks matches nothing."""

    def __init__(self, instruments: list[tuple[int, str | None, str, bool]]):
        self.symbols = {s.upper(): i for i, s, _, _ in instruments if s}
        self.names: dict[str, int | None] = {}
        for active in (False, True):
            group: dict[str, int | None] = {}
            for i, _, name, is_active in instruments:
                if is_active == active:
                    k = norm_name(name)
                    group[k] = i if group.get(k, i) == i else None
            self.names.update(group)

    def __call__(self, name: str, url: str | None) -> int | None:
        found = self.names.get(norm_name(name))
        if found is None and url and (m := _FILE_SYMBOL.search(url)):
            found = self.symbols.get(m[1])
        return found


def _matcher(session: Session) -> Matcher:
    rows = session.execute(select(Instrument.id, Instrument.nse_symbol, Instrument.name, Instrument.status))
    return Matcher([(i, sym, name, status == "active") for i, sym, name, status in rows])


def _labels(row: dict) -> dict:
    d = describe(row["subject"], row["detail"])
    return {"kind": d["kind"][:256], "routine": d["routine"]}


def relabel(session: Session) -> int:
    """Apply today's rules to stored rows: kind and routine, and a stock for rows that have none yet."""
    changed, match = 0, _matcher(session)
    for a in session.scalars(select(CompanyAnnouncement)):
        new = _labels({"subject": a.subject, "detail": a.detail})
        if (a.kind, a.routine) != (new["kind"], new["routine"]):
            a.kind, a.routine = new["kind"], new["routine"]
            changed += 1
        if a.instrument_id is None and (found := match(a.company_name, a.url)):
            a.instrument_id = found
            changed += 1
    return changed


def store(session: Session, rows: list[dict], match: Matcher) -> int:
    """Insert new announcements; ones already stored are left as they are. Returns how many were new."""
    rows = [{**r, "instrument_id": match(r["company_name"], r["url"]), "source": "nse_rss", **_labels(r)}
            for r in rows]
    have = select(func.count()).select_from(CompanyAnnouncement)
    before = session.scalar(have)
    upsert(session, CompanyAnnouncement, rows, ["content_hash"], update_cols=[])
    return session.scalar(have) - before


def load_pending(folder: Path | None = None) -> dict:
    """Load every waiting file. A file that cannot be read is reported and does not hold up the others."""
    from database.session import session_scope

    files, new, errors = sorted((folder or raw_dir()).glob(f"*/*{PENDING}")), 0, []
    if not files:
        return {"files": 0, "new": 0, "errors": []}
    with session_scope() as s:
        match = _matcher(s)
    done = 0
    for path in files:
        try:
            rows = parse_announcements(gzip.decompress(path.read_bytes()))
            with session_scope() as s:
                new += store(s, rows, match)
            os.replace(path, path.with_name(path.name.replace(PENDING, ".xml.gz")))
            done += 1
        except Exception as exc:  # noqa: BLE001 - kept as pending and reported
            log.exception("loading %s failed", path.name)
            errors.append(f"{path.name}: {str(exc)[:200]}")
    return {"files": done, "new": new, "errors": errors}
