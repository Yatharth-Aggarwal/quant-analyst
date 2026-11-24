"""Quant Analyst API (FastAPI). Run: uvicorn apps.api.main:app --port 8001"""

from __future__ import annotations

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse

from .deps import require_api_key
from .routers import backtests, market, quant, screener, stocks, system

API_PREFIX = "/api/v1"

app = FastAPI(
    title="Quant Analyst – Indian Equity Intelligence Platform",
    version="0.1.0",
    description="Research and analytics only. Outputs are quantitative research, not investment advice.",
)

for r in (stocks.router, quant.router, screener.router, market.router, system.router, backtests.router):
    app.include_router(r, prefix=API_PREFIX, dependencies=[Depends(require_api_key)])


@app.get("/health", tags=["system"])
def health():
    return JSONResponse({"status": "ok"})
