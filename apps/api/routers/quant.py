"""Quant Score endpoints: per-stock score with factor breakdown, history, rankings."""

from __future__ import annotations

from datetime import date

import pandas as pd
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from database.repositories import scores as score_repo
from quant_engine.scoring import SUBSCORES, load_scoring_config

from .. import dashboard as dash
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
            "regime": (run.diagnostics or {}).get("regime"), "vol_state": (run.diagnostics or {}).get("vol_state"),
            "scored_late": (run.diagnostics or {}).get("scored_late")}


@router.get("/models")
def models(session: Session = Depends(get_session)):
    """Scoring models tracked nightly: the default (first) and forward-tracked candidates."""
    rows = dash.tracked_models(session)
    return envelope(rows, as_of=max((r["latest_run"] or {}).get("as_of_date") or "" for r in rows) or None,
                    count=len(rows))


@router.get("/rankings")
def rankings(model: str = "multi_factor_v1", as_of: date | None = None, universe: str | None = None,
             sector: str | None = None, industry: str | None = None,
             q: str | None = Query(None, description="symbol or company name contains"),
             min_overall: float | None = Query(None, ge=0, le=100),
             min_quality: float | None = None, min_growth: float | None = None, min_momentum: float | None = None,
             min_technical: float | None = None, min_valuation: float | None = None,
             min_risk: float | None = None, min_mcap_cr: float | None = None, eligible_only: bool = True,
             sort: str = Query("rank", description="rank | overall | <sub-score> | market_cap_cr | ret_1m | ..."),
             descending: bool | None = None, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500),
             session: Session = Depends(get_session)):
    """Screener over the latest scoring run (default universe: the nightly NIFTY_500 run)."""
    run = _run_or_404(session, model, as_of, universe)
    table = dash.ranking_table(session, run)
    mins = {"quality": min_quality, "growth": min_growth, "momentum": min_momentum, "technical": min_technical,
            "valuation": min_valuation, "risk": min_risk}
    res = dash.screen(table, sector=sector, industry=industry, q=q, min_overall=min_overall, min_sub=mins,
                      min_mcap_cr=min_mcap_cr, eligible_only=eligible_only, sort=sort, descending=descending,
                      offset=offset, limit=limit)
    config = load_scoring_config(model)
    return envelope(res["rows"], as_of=run.as_of_date, model_version=run.model_version,
                    data_freshness={"scored_at": run.finished_at}, total=res["total"], offset=offset, limit=limit,
                    n_scored=int(len(table)), n_eligible=int(table["eligible"].fillna(False).sum()),
                    weights=config.weights, sectors=sorted(table["sector"].dropna().unique().tolist()),
                    **_run_meta(run))


@router.get("/sectors")
def sectors(model: str = "multi_factor_v1", as_of: date | None = None, universe: str | None = None,
            top_k: int = Query(5, ge=1, le=20), session: Session = Depends(get_session)):
    """Sector comparison on the latest run: median sub-scores and returns, top names, share of the top 50."""
    run = _run_or_404(session, model, as_of, universe)
    rows = dash.sector_summary(dash.ranking_table(session, run), top_k=top_k)
    return envelope(rows, as_of=run.as_of_date, model_version=run.model_version,
                    data_freshness={"scored_at": run.finished_at}, top_n=50, **_run_meta(run))


@router.get("/sectors/history")
def sectors_history(model: str = "multi_factor_v1", start: date | None = None):
    """Weekly median overall score per sector from the LIQUID_500 research snapshots."""
    rows, meta = dash.sector_history(model, start)
    return envelope(rows, as_of=rows[-1]["date"] if rows else None, model_version=model, snapshot=meta,
                    note="weekly research snapshots on the LIQUID_500 universe (survivorship-free proxy)")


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


@router.get("/{symbol}/history")
def stock_history(symbol: str, model: str = "multi_factor_v1", start: date | None = None,
                  factors: str | None = Query(None, description="comma-separated raw factors, or 'all'"),
                  session: Session = Depends(get_session)):
    """Weekly score / rank / sub-score history since 2017 and 'what changed' over 1/3/6/12 months.

    Source: LIQUID_500 research snapshots (the Phase 4 universe). Factor series are raw values.
    """
    inst = instrument_or_404(session, symbol)
    config = load_scoring_config(model)
    if factors == "all":
        names = [f for g in SUBSCORES for f in config.factors_in(g)]
    else:
        names = [f.strip() for f in (factors or "").split(",") if f.strip()]
    h = dash.stock_history(inst.id, model, names or None, start)
    return envelope({"symbol": inst.nse_symbol, "name": inst.name, **h}, as_of=h.get("last"), model_version=model,
                    note="weekly research snapshots on the LIQUID_500 universe; peer groups differ slightly from "
                         "the nightly NIFTY_500 ranking")


@router.get("/{symbol}/peers")
def stock_peers(symbol: str, model: str = "multi_factor_v1", as_of: date | None = None,
                universe: str | None = None, limit: int = Query(15, ge=1, le=100),
                session: Session = Depends(get_session)):
    """Industry peers (sector if the industry has fewer than 4 names) from the latest run."""
    inst = instrument_or_404(session, symbol)
    run = _run_or_404(session, model, as_of, universe)
    res = dash.peers(dash.ranking_table(session, run), inst.id, limit)
    return envelope({"symbol": inst.nse_symbol, **res}, as_of=run.as_of_date, model_version=run.model_version,
                    **_run_meta(run))
