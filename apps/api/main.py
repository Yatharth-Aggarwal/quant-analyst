"""Quant Analyst API (FastAPI). Run: uvicorn apps.api.main:app --port 8001"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse

from .deps import require_api_key
from .routers import announcements, backtests, market, quant, screener, stocks, system

API_PREFIX = "/api/v1"
log = logging.getLogger(__name__)


def _warm_caches() -> None:
    """Load the weekly research snapshots in the background so the first history request is fast."""
    try:
        from . import dashboard

        dashboard.snapshot_panel()
        dashboard.snapshot_panel(full=True)
    except Exception as exc:  # no snapshots yet, or DB down: requests will report it
        log.info("dashboard cache warm-up skipped: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    threading.Thread(target=_warm_caches, daemon=True, name="warm-caches").start()
    yield


app = FastAPI(
    lifespan=lifespan,
    title="Quant Analyst – Indian Equity Intelligence Platform",
    version="0.1.0",
    description="Research and analytics only. Outputs are quantitative research, not investment advice.",
)

for r in (stocks.router, announcements.router, quant.router, screener.router, market.router, system.router, backtests.router):
    app.include_router(r, prefix=API_PREFIX, dependencies=[Depends(require_api_key)])


@app.get("/health", tags=["system"])
def health():
    return JSONResponse({"status": "ok"})
