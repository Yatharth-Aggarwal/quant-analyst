"""HTTP client for NSE archives: browser UA, polite delay, retries, raw-file cache."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import httpx

from common.settings import get_settings
from data_engine.providers.base import NotAvailable, ProviderError

log = logging.getLogger(__name__)


class ArchiveClient:
    def __init__(self, user_agent: str | None = None, delay: float | None = None,
                 cache_dir: Path | None = None, retries: int = 3, timeout: float = 30.0):
        s = get_settings()
        self.delay = s.request_delay_seconds if delay is None else delay
        self.cache_dir = cache_dir or s.raw_dir()
        self.retries = retries
        self._last = 0.0
        self.client = httpx.Client(
            headers={"User-Agent": user_agent or s.nse_user_agent, "Accept": "*/*",
                     "Accept-Language": "en-US,en;q=0.9"},
            timeout=timeout, follow_redirects=True,
        )

    def _throttle(self) -> None:
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def get(self, url: str, cache_key: str | None = None, use_cache: bool = True) -> bytes:
        """GET with retries. 404 raises NotAvailable. Optionally cache the raw bytes on disk."""
        path = self.cache_dir / cache_key if cache_key else None
        if path and use_cache and path.exists():
            return path.read_bytes()
        last_err: Exception | None = None
        for attempt in range(1, self.retries + 1):
            self._throttle()
            try:
                resp = self.client.get(url)
                if resp.status_code == 404:
                    raise NotAvailable(f"404 {url}")
                resp.raise_for_status()
                if path:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(resp.content)
                return resp.content
            except NotAvailable:
                raise
            except (httpx.HTTPError, httpx.TransportError) as exc:
                last_err = exc
                log.warning("GET %s failed (attempt %d/%d): %s", url, attempt, self.retries, exc)
                time.sleep(2 ** attempt)
        raise ProviderError(f"GET {url} failed after {self.retries} attempts: {last_err}")
