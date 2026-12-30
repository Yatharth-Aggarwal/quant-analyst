"""NSE's public RSS feed of company announcements (https://www.nseindia.com/rss-feed).

The feed holds the current day only and empties at midnight IST, so a day that is not saved is gone.
Items name the company but carry no symbol: matching to instruments happens in ingestion.
For private research on this computer; the saved text is never committed or republished.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from urllib.parse import urlsplit

from data_engine.providers.base import ProviderError
from data_engine.providers.http import ArchiveClient

FEED_URL = "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"
_NSE_HOST = re.compile(r"(^|\.)nseindia\.(com|in)$")


def _clean(text: str | None) -> str:
    return " ".join((text or "").replace("\x00", "").split())


def safe_url(url: str) -> str | None:
    """Only https links to NSE are kept: they become clickable links in the dashboard."""
    try:
        parts = urlsplit(url)
        ok = parts.scheme == "https" and _NSE_HOST.search(parts.hostname or "")
    except ValueError:
        return None
    return url if ok else None


def parse_announcements(raw: bytes) -> list[dict]:
    """[company_name, announced_at (IST, naive), subject, detail, url, content_hash], without repeats.
    An empty list is normal just after midnight. Raises ProviderError when it is not the feed."""
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ProviderError("the announcements feed holds unexpected markup")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ProviderError(f"the announcements feed is not valid XML: {exc}") from exc
    if root.tag != "rss" or root.find("channel") is None:
        raise ProviderError("the announcements feed has an unexpected layout")
    items = root.findall("./channel/item")
    out: dict[str, dict] = {}
    for item in items:
        name, link = _clean(item.findtext("title")), _clean(item.findtext("link"))
        detail, _, subject = _clean(item.findtext("description")).rpartition("|SUBJECT:")
        if not detail:                      # no subject marker: rpartition puts everything last
            detail, subject = subject, ""
        try:
            at = datetime.strptime(_clean(item.findtext("pubDate")), "%d-%b-%Y %H:%M:%S")
        except ValueError:
            continue
        if not name:
            continue
        key = hashlib.sha256("\x1f".join([name, at.isoformat(), link, detail, subject]).encode()).hexdigest()
        out[key] = {"company_name": name[:256], "announced_at": at, "subject": subject.strip()[:256] or None,
                    "detail": detail.strip() or None, "url": safe_url(link), "content_hash": key}
    if items and len(out) < len(items) / 2:
        raise ProviderError(f"only {len(out)} of {len(items)} announcements could be read: did the feed change?")
    return list(out.values())


class NseAnnouncementsProvider:
    name = "nse_rss"

    def __init__(self, client: ArchiveClient | None = None):
        self.client = client or ArchiveClient(retries=2, timeout=20.0)

    def fetch_raw(self) -> bytes:
        return self.client.get(FEED_URL)
