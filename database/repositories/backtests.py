"""Backtest runs, NAV, holdings, trades and research runs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pandas as pd
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from database.models import (
    BacktestHolding,
    BacktestNav,
    BacktestRun,
    BacktestTrade,
    CorporateAction,
    DailyPrice,
    ResearchRun,
)
from database.repositories.common import clean_value, copy_rows, to_jsonable


def save_backtest(session: Session, *, result, metrics: dict, benchmark_metrics: dict | None, cost_model: dict,
                  start, end, universe: str, benchmark: str | None, benchmark_nav: pd.Series | None,
                  fingerprint: dict, code_version: str, data_quality: dict, experiment: str | None = None) -> str:
    run_id = str(uuid.uuid4())
    spec = result.spec
    session.add(BacktestRun(
        id=run_id, strategy_name=spec.name, experiment=experiment, spec=to_jsonable(spec.to_dict()),
        spec_hash=spec.hash, cost_model=to_jsonable(cost_model), start_date=pd.Timestamp(start).date(),
        end_date=pd.Timestamp(end).date(), universe=universe, benchmark=benchmark,
        dataset_fingerprint=to_jsonable(fingerprint), code_version=code_version, status="success",
        metrics=to_jsonable(metrics), benchmark_metrics=to_jsonable(benchmark_metrics),
        data_quality=to_jsonable(data_quality), finished_at=datetime.now(UTC)))
    session.flush()

    bench = benchmark_nav.reindex(result.nav.index).ffill() if benchmark_nav is not None else None
    nav_rows = [{"run_id": run_id, "trade_date": d.date(), "nav": float(v),
                 "benchmark_nav": clean_value(bench.get(d)) if bench is not None else None,
                 "cash_weight": clean_value(result.cash.get(d)), "n_holdings": int(result.n_holdings.get(d, 0)),
                 "turnover": clean_value(result.turnover.get(d)), "cost": clean_value(result.costs.get(d))}
                for d, v in result.nav.items()]
    _bulk(session, BacktestNav, nav_rows)
    if not result.holdings.empty:
        h = result.holdings.drop_duplicates(["rebalance_date", "instrument_id"])
        _bulk(session, BacktestHolding, [
            {"run_id": run_id, "rebalance_date": pd.Timestamp(r.rebalance_date).date(),
             "instrument_id": int(r.instrument_id), "target_weight": float(r.target_weight),
             "score": clean_value(r.score), "rank": None if pd.isna(r.rank) else int(r.rank),
             "sector": r.sector if isinstance(r.sector, str) else None}
            for r in h.itertuples(index=False)])
    if not result.trades.empty:
        _bulk(session, BacktestTrade, [
            {"run_id": run_id, "trade_date": pd.Timestamp(r.trade_date).date(), "instrument_id": int(r.instrument_id),
             "side": r.side, "weight_before": float(r.weight_before), "weight_after": float(r.weight_after),
             "trade_value": float(r.trade_value), "cost": float(r.cost), "reason": r.reason}
            for r in result.trades.itertuples(index=False)])
    return run_id


def _bulk(session: Session, model, rows: list[dict]) -> None:
    if not rows:
        return
    import json as _json

    cols = list(rows[0])
    json_cols = {c.name for c in model.__table__.columns if c.type.__class__.__name__ in ("JSON", "JSONB")}
    copy_rows(session, model.__tablename__, cols,
              ([_json.dumps(r[c]) if c in json_cols and r[c] is not None else r[c] for c in cols] for r in rows))


def list_runs(session: Session, strategy: str | None = None, experiment: str | None = None,
              limit: int = 100) -> list[BacktestRun]:
    stmt = select(BacktestRun).order_by(BacktestRun.created_at.desc()).limit(limit)
    if strategy:
        stmt = stmt.where(BacktestRun.strategy_name == strategy)
    if experiment:
        stmt = stmt.where(BacktestRun.experiment == experiment)
    return list(session.scalars(stmt))


def get_run(session: Session, run_id: str) -> BacktestRun | None:
    return session.get(BacktestRun, run_id)


def nav_frame(session: Session, run_id: str) -> pd.DataFrame:
    rows = session.execute(select(BacktestNav.trade_date, BacktestNav.nav, BacktestNav.benchmark_nav,
                                  BacktestNav.cash_weight, BacktestNav.n_holdings)
                           .where(BacktestNav.run_id == run_id).order_by(BacktestNav.trade_date)).all()
    return pd.DataFrame(rows, columns=["date", "nav", "benchmark_nav", "cash_weight", "n_holdings"])


def trades_frame(session: Session, run_id: str, limit: int = 5000) -> pd.DataFrame:
    from database.models import Instrument

    rows = session.execute(
        select(BacktestTrade.trade_date, Instrument.nse_symbol, BacktestTrade.side, BacktestTrade.weight_before,
               BacktestTrade.weight_after, BacktestTrade.trade_value, BacktestTrade.cost, BacktestTrade.reason)
        .join(Instrument, Instrument.id == BacktestTrade.instrument_id)
        .where(BacktestTrade.run_id == run_id).order_by(BacktestTrade.trade_date, BacktestTrade.id).limit(limit)
    ).all()
    return pd.DataFrame(rows, columns=["date", "symbol", "side", "weight_before", "weight_after", "trade_value",
                                       "cost", "reason"])


def latest_holdings(session: Session, run_id: str) -> pd.DataFrame:
    from database.models import Instrument

    last = session.scalar(select(func.max(BacktestHolding.rebalance_date)).where(BacktestHolding.run_id == run_id))
    if last is None:
        return pd.DataFrame()
    rows = session.execute(
        select(Instrument.nse_symbol, BacktestHolding.target_weight, BacktestHolding.score, BacktestHolding.rank,
               BacktestHolding.sector)
        .join(Instrument, Instrument.id == BacktestHolding.instrument_id)
        .where(BacktestHolding.run_id == run_id, BacktestHolding.rebalance_date == last)
        .order_by(BacktestHolding.target_weight.desc())).all()
    return pd.DataFrame(rows, columns=["symbol", "weight", "score", "rank", "sector"]).assign(as_of=last)


def save_research(session: Session, kind: str, params: dict, results: dict, data_quality: dict,
                  code_version: str) -> str:
    rid = str(uuid.uuid4())
    session.add(ResearchRun(id=rid, kind=kind, params=to_jsonable(params), results=to_jsonable(results),
                            data_quality=to_jsonable(data_quality), code_version=code_version))
    return rid


def latest_research(session: Session, kind: str) -> ResearchRun | None:
    return session.scalar(select(ResearchRun).where(ResearchRun.kind == kind)
                          .order_by(ResearchRun.created_at.desc()).limit(1))


def dataset_fingerprint(session: Session) -> dict:
    """Cheap identity of the price/corporate-action dataset a backtest ran on."""
    p = session.execute(select(func.count(), func.min(DailyPrice.trade_date), func.max(DailyPrice.trade_date),
                               func.max(DailyPrice.ingested_at))).one()
    a = session.execute(select(func.count(), func.max(CorporateAction.ingested_at))).one()
    f = session.execute(text("SELECT count(*), max(computed_at) FROM adjustment_factors")).one()
    pit = dict(session.execute(text("SELECT pit_quality, count(*) FROM financial_statements GROUP BY 1")).all())
    filings = session.execute(text("SELECT count(*), max(ingested_at) FROM financial_filings")).one()
    return {"fundamentals_by_pit_quality": {k: int(v) for k, v in pit.items()},
            "filings": filings[0], "filings_ingested_max": filings[1],"price_rows": p[0], "price_first": p[1], "price_last": p[2], "price_ingested_max": p[3],
            "actions": a[0], "actions_ingested_max": a[1], "factors": f[0], "factors_computed_max": f[1]}
