"""Strategy lab endpoints: strategies, backtests, comparisons, research results."""

from __future__ import annotations

from datetime import date
from typing import Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backtesting.strategies.spec import list_strategies, load_strategy
from database.repositories import backtests as bt_repo

from .. import dashboard as dash
from ..deps import envelope, get_session, not_found

router = APIRouter(tags=["strategy lab"])

HEADLINE = ["cagr", "volatility", "sharpe", "sortino", "max_drawdown", "alpha", "beta", "information_ratio",
            "monthly_hit_rate", "annual_turnover", "cost_drag_annual", "win_rate", "profit_factor"]


def _run_summary(r) -> dict:
    m = r.metrics or {}
    return {"run_id": r.id, "strategy": r.strategy_name, "experiment": r.experiment,
            "rebalance": (r.spec or {}).get("rebalance"), "top_n": ((r.spec or {}).get("portfolio") or {}).get("top_n"),
            "weighting": ((r.spec or {}).get("portfolio") or {}).get("weighting"),
            "start": r.start_date, "end": r.end_date, "benchmark": r.benchmark,
            **{k: m.get(k) for k in HEADLINE},
            "classification": (r.data_quality or {}).get("classification"), "created_at": r.created_at}


@router.get("/strategies")
def strategies(session: Session = Depends(get_session)):
    out = []
    for s in list_strategies():
        latest = bt_repo.list_runs(session, strategy=s.name, limit=1)
        out.append({"name": s.name, "priority": s.priority, "role": s.role, "description": s.description,
                    "spec_hash": s.hash, "rebalance": s.rebalance, "signal": s.signal.__dict__,
                    "portfolio": s.portfolio.__dict__, "filters": s.filters,
                    "uses_fundamentals": s.uses_fundamentals if s.signal.weights != "walk_forward" else True,
                    "latest_run": _run_summary(latest[0]) if latest else None})
    return envelope(out, count=len(out))


@router.get("/strategies/performance")
def strategies_performance(session: Session = Depends(get_session)):
    """Phase 4 headline results (long + fundamental windows) with growth-of-1 / drawdown curves,
    plus the latest walk-forward and factor-IC summaries. Read-only: nothing is re-run."""
    head = dash.latest_headline(session)
    if not head:
        raise not_found("headline backtests (run `python -m workers.jobs.phase4_report`)")
    research = dash.research_summary(session)
    ends = [w["runs"][0]["end"] for w in head.values() if w["runs"]]
    return envelope({"headline": head, **research}, as_of=max(ends) if ends else None,
                    model_version="multi_factor_v1",
                    caveat="Research results, not recommendations. Fundamental-factor results are exploratory "
                           "(about 3.5 years of data; no fundamentals for delisted companies).")


class BacktestRequest(BaseModel):
    strategy: str
    rebalance: Literal["W", "M", "Q"] | None = None
    top_n: int | None = Field(None, ge=1, le=500)
    weighting: Literal["equal", "inverse_vol"] | None = None
    start: date | None = None
    end: date | None = None
    cost_model: str = "india_delivery_v1"
    capital: float = Field(1e7, gt=0)

    model_config = {"json_schema_extra": {"example": {"strategy": "momentum_only", "rebalance": "M", "top_n": 20}}}


@router.post("/backtests/run")
def run_backtest(req: BacktestRequest):
    from workers.jobs.backtest_jobs import headline, run_strategy

    try:
        spec = load_strategy(req.strategy)
        over = {k: v for k, v in {"rebalance": req.rebalance, "top_n": req.top_n, "weighting": req.weighting}.items()
                if v is not None}
        r = run_strategy(spec.variant(**over), req.start, req.end, req.cost_model, req.capital, experiment="api")
    except KeyError as exc:
        raise not_found(str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return envelope({**headline(r), "metrics": r["metrics"], "benchmark_metrics": r["benchmark_metrics"]},
                    as_of=r["metrics"]["end"], model_version=r["result"].spec.name,
                    data_quality=r["data_quality"], benchmark=r["benchmark"])


@router.get("/backtests")
def list_backtests(strategy: str | None = None, experiment: str | None = None, limit: int = Query(100, le=1000),
                   session: Session = Depends(get_session)):
    runs = bt_repo.list_runs(session, strategy, experiment, limit)
    return envelope([_run_summary(r) for r in runs], count=len(runs))


@router.get("/backtests/compare")
def compare(ids: str = Query(..., description="comma-separated run ids"), session: Session = Depends(get_session)):
    rows, navs = [], {}
    for rid in [x.strip() for x in ids.split(",") if x.strip()]:
        r = bt_repo.get_run(session, rid)
        if r is None:
            raise not_found(f"backtest {rid}")
        rows.append(_run_summary(r))
        nav = bt_repo.nav_frame(session, rid).set_index("date")["nav"]
        if len(nav):
            m = nav.groupby(pd.to_datetime(nav.index).to_period("M")).last()
            navs[f"{r.strategy_name}:{rid[:8]}"] = (m / m.iloc[0]).round(4)
    starts = {r["start"] for r in rows}
    curve = pd.DataFrame(navs)
    curve.index = curve.index.astype(str)
    return envelope({"runs": rows, "monthly_growth_of_1": curve.reset_index(names="month").to_dict(orient="records")},
                    same_window=len(starts) == 1,
                    warning=None if len(starts) == 1 else "runs cover different periods; compare with care")


@router.get("/backtests/{run_id}")
def get_backtest(run_id: str, nav: Literal["none", "weekly", "daily"] = "weekly",
                 session: Session = Depends(get_session)):
    r = bt_repo.get_run(session, run_id)
    if r is None:
        raise not_found(f"backtest {run_id}")
    data = {**_run_summary(r), "metrics": r.metrics, "benchmark_metrics": r.benchmark_metrics, "spec": r.spec,
            "cost_model": r.cost_model, "dataset_fingerprint": r.dataset_fingerprint, "code_version": r.code_version}
    if nav != "none":
        frame = bt_repo.nav_frame(session, run_id)
        if nav == "weekly" and len(frame):
            frame = frame.groupby(pd.to_datetime(frame["date"]).dt.to_period("W")).last()
        data["nav"] = frame.to_dict(orient="records")
    h = bt_repo.latest_holdings(session, run_id)
    data["latest_holdings"] = h.to_dict(orient="records")
    return envelope(data, as_of=r.end_date, model_version=r.strategy_name, data_quality=r.data_quality)


@router.get("/backtests/{run_id}/trades")
def get_trades(run_id: str, limit: int = Query(1000, le=20000), session: Session = Depends(get_session)):
    if bt_repo.get_run(session, run_id) is None:
        raise not_found(f"backtest {run_id}")
    t = bt_repo.trades_frame(session, run_id, limit)
    return envelope(t.to_dict(orient="records"), count=len(t))


@router.get("/research/factor-ic")
def research_factor_ic(session: Session = Depends(get_session)):
    r = bt_repo.latest_research(session, "factor_ic")
    if r is None:
        raise not_found("factor research (run `qa factor-research`)")
    return envelope(r.results, as_of=r.created_at, data_quality=r.data_quality, code_version=r.code_version)


@router.get("/research/v2-study")
def research_v2_study(session: Session = Depends(get_session)):
    """The pre-registered multi_factor_v2 study: every variant, the mechanical decisions and the
    acceptance test (docs/plans/multi-factor-v2.md)."""
    r = bt_repo.latest_research(session, "v2_study")
    if r is None:
        raise not_found("v2 study (run `python -m workers.jobs.v2_study`)")
    post = bt_repo.latest_research(session, "v2_posthoc")
    data = {**r.results, "posthoc": post.results if post else None}
    return envelope(data, as_of=r.created_at, data_quality=r.data_quality, code_version=r.code_version)


@router.get("/research/walk-forward")
def research_walk_forward(variant: Literal["price_only", "full"] = "price_only",
                          session: Session = Depends(get_session)):
    r = bt_repo.latest_research(session, f"walk_forward_{variant}")
    if r is None:
        raise not_found(f"walk-forward results for {variant} (run `qa walk-forward --variant {variant}`)")
    return envelope(r.results, as_of=r.created_at, data_quality=r.data_quality, code_version=r.code_version)
