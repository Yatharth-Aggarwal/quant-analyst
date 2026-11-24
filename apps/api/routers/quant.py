"""Quant Score endpoints: per-stock score with factor breakdown, history, rankings."""

from __future__ import annotations

from datetime import date

import pandas as pd
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database.repositories import scores as score_repo
from quant_engine.scoring import SUBSCORES, load_scoring_config

from ..deps import envelope, get_session, not_found
from ..services import instrument_or_404

router = APIRouter(prefix="/quant", tags=["quant"])


def _run_or_404(session: Session, model: str, as_of: date | None, universe: str | None = None):
    from workers.jobs.common import default_index

    run = score_repo.latest_run(session, model, as_of, universe or default_index())
    if run is None:
        raise not_found(f"successful scoring run for {model} on/before {as_of or 'today'}")
    return run


def _run_meta(run) -> dict:
    return {"run_id": run.id, "config_hash": run.config_hash, "universe": run.universe,
            "survivorship_fallback": (run.diagnostics or {}).get("universe", {}).get("survivorship_fallback"),
            "regime": (run.diagnostics or {}).get("regime"), "vol_state": (run.diagnostics or {}).get("vol_state")}


@router.get("/rankings")
def rankings(model: str = "multi_factor_v1", as_of: date | None = None, sector: str | None = None,
             limit: int = Query(50, le=500), session: Session = Depends(get_session)):
    run = _run_or_404(session, model, as_of)
    table = score_repo.run_table(session, run.id, factors=["market_cap_cr"])
    table = table[table["eligible"]]
    if sector:
        table = table[table["sector"] == sector]
    table = table.sort_values("rank").head(limit)
    cols = ["symbol", "name", "sector", "rank", "overall", *SUBSCORES, "market_cap_cr"]
    rows = table.reset_index()[[c for c in cols if c in table.reset_index()]].to_dict(orient="records")
    return envelope(rows, as_of=run.as_of_date, model_version=run.model_version,
                    data_freshness={"scored_at": run.finished_at}, **_run_meta(run))


@router.get("/{symbol}/score")
def stock_score(symbol: str, model: str = "multi_factor_v1", as_of: date | None = None,
                session: Session = Depends(get_session)):
    inst = instrument_or_404(session, symbol)
    run = _run_or_404(session, model, as_of)
    qs = score_repo.score_for(session, run.id, inst.id)
    if qs is None:
        raise not_found(f"{symbol} in scoring run {run.id} (not a {run.universe} member?)")

    config = load_scoring_config(model)
    fv = score_repo.factor_values(session, run.id, instrument_id=inst.id)
    by_factor = fv.set_index("factor") if not fv.empty else pd.DataFrame()
    breakdown = {}
    for group in SUBSCORES:
        items = []
        for f in config.factors_in(group):
            if f not in by_factor.index:
                continue
            r = by_factor.loc[f]
            items.append({"factor": f, "raw": r["raw"], "percentile": r["normalized"], "flag": r["flag"],
                          "higher_is_better": config.factors[f].higher_is_better})
        breakdown[group] = {"score": getattr(qs, group), "weight": config.weights[group], "factors": items}
    info_rows = by_factor[by_factor["flag"] == "info"]["raw"].to_dict() if not by_factor.empty else {}

    missing = (qs.missing_factors or {}).get("factors", [])
    return envelope({
        "symbol": inst.nse_symbol, "name": inst.name, "sector": inst.sector, "industry": inst.industry,
        "overall": qs.overall, "rank": qs.rank, "eligible": qs.eligible,
        "eligibility_reasons": qs.eligibility_reasons, "subscores": breakdown,
        "diagnostics": qs.missing_factors, "context_metrics": info_rows,
    }, as_of=run.as_of_date, model_version=run.model_version, data_freshness={"scored_at": run.finished_at},
        unavailable_metrics=missing, **_run_meta(run))


@router.get("/{symbol}/score/history")
def stock_score_history(symbol: str, model: str = "multi_factor_v1", limit: int = Query(250, le=2000),
                        universe: str | None = Query(None, description="NIFTY_500 (nightly) or LIQUID_500 "
                                                                       "(historical snapshots); default both"),
                        session: Session = Depends(get_session)):
    inst = instrument_or_404(session, symbol)
    history = score_repo.score_history(session, inst.id, model, limit, universe)
    return envelope({"symbol": inst.nse_symbol, "history": history}, model_version=model,
                    as_of=history[0]["as_of_date"] if history else None, count=len(history))
