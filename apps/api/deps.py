"""API dependencies: DB session, API-key auth, response envelope."""

from __future__ import annotations

import hmac
from collections.abc import Iterator
from datetime import date

from fastapi import Header, HTTPException, status
from sqlalchemy.orm import Session

from common.settings import get_settings
from database.repositories.common import to_jsonable
from database.session import session_factory

_factory = None


def get_session() -> Iterator[Session]:
    global _factory
    if _factory is None:
        _factory = session_factory()
    session = _factory()
    try:
        yield session
    finally:
        session.close()


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    s = get_settings()
    if s.api_auth_disabled:
        return
    if not s.api_key:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "API_KEY is not configured on the server")
    if not x_api_key or not hmac.compare_digest(x_api_key, s.api_key):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or missing X-API-Key header")


def envelope(data, *, as_of: date | str | None = None, model_version: str | None = None,
             data_freshness: dict | None = None, unavailable_metrics: list[str] | None = None,
             **extra_meta) -> dict:
    """Every response carries as_of, data freshness, model version and unavailable metrics."""
    meta = {
        "as_of": as_of,
        "model_version": model_version,
        "data_freshness": data_freshness or {},
        "unavailable_metrics": sorted(set(unavailable_metrics or [])),
        **extra_meta,
    }
    return to_jsonable({"data": data, "meta": meta})


def not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")
