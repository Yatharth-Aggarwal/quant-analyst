"""Multi-factor screener (doc §10 example request shape)."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.repositories import scores as score_repo
from quant_engine.ranking import FILTERS, screen
from quant_engine.scoring import SUBSCORES

from ..deps import envelope, get_session, not_found

router = APIRouter(prefix="/screener", tags=["screener"])

KEY_METRICS = ["market_cap_cr", "roe", "roce", "revenue_cagr_3y", "profit_cagr_3y", "debt_to_equity", "pe", "pb",
               "ret_6m", "volatility_1y", "adv_value_20"]


class Ranking(BaseModel):
    model: str = "multi_factor_v1"
    sort: Literal["descending", "ascending"] = "descending"
    sort_by: str = "overall"


class ScreenerRequest(BaseModel):
    universe: str = "NIFTY_500"
    filters: dict[str, float | None] = Field(default_factory=dict, description=(
        "Units: market cap in INR crore; ratios and growth in percent (min_roe=15 means 15%); "
        "scores 0-100. min_revenue_growth uses 3-year revenue CAGR."))
    sectors: list[str] | None = None
    ranking: Ranking = Field(default_factory=Ranking)
    as_of_date: date | None = None
    include_ineligible: bool = False
    limit: int = Field(50, le=500)

    model_config = {"json_schema_extra": {"example": {
        "universe": "NIFTY_500",
        "filters": {"min_market_cap": 1000, "min_roe": 15, "min_revenue_growth": 10, "max_debt_to_equity": 1},
        "ranking": {"model": "multi_factor_v1", "sort": "descending"},
        "as_of_date": "2026-11-23",
    }}}


@router.get("/filters")
def list_filters():
    return envelope({name: {"field": spec.field, "op": spec.op, "unit_scale": spec.scale}
                     for name, spec in FILTERS.items()})


@router.post("/run")
def run_screener(req: ScreenerRequest, session: Session = Depends(get_session)):
    run = score_repo.latest_run(session, req.ranking.model, req.as_of_date, req.universe)
    if run is None:
        raise not_found(f"scoring run for {req.ranking.model} / {req.universe} on/before {req.as_of_date}")
    table = score_repo.run_table(session, run.id)
    if table.empty:
        raise not_found("scores for run")
    try:
        matched, report = screen(table, req.filters, sectors=req.sectors, sort_by=req.ranking.sort_by,
                                 descending=req.ranking.sort == "descending",
                                 eligible_only=not req.include_ineligible, limit=req.limit)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    results = []
    for _, r in matched.iterrows():
        metrics = {m: r.get(m) for m in KEY_METRICS}
        na = r["not_applicable"] or set()
        results.append({
            "symbol": r["symbol"], "name": r["name"], "sector": r["sector"], "industry": r["industry"],
            "rank": r["rank"], "overall": r["overall"], "scores": {g: r[g] for g in SUBSCORES},
            "metrics": metrics, "eligible": r["eligible"],
            "unavailable_metrics": sorted(k for k, v in metrics.items() if (v is None or v != v) and k not in na),
            "not_applicable_metrics": sorted(k for k in KEY_METRICS if k in na),
        })
    diag = run.diagnostics or {}
    return envelope(
        {"results": results, "summary": report},
        as_of=run.as_of_date, model_version=run.model_version,
        data_freshness={"scored_at": run.finished_at, "requested_as_of": req.as_of_date},
        unavailable_metrics=[k for k, v in report["excluded_missing_metric"].items() if v],
        run_id=run.id, config_hash=run.config_hash, universe=run.universe,
        survivorship_fallback=diag.get("universe", {}).get("survivorship_fallback"),
        note="Screening output is quantitative research, not investment advice.",
    )
