"""Instrument search and per-stock research endpoints."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import IndexConstituent
from database.repositories import announcements as news_repo
from database.repositories import fundamentals as fund_repo
from database.repositories import instruments as inst_repo
from database.repositories import prices as price_repo
from database.repositories import scores as score_repo
from quant_engine.fundamentals import fundamental_snapshot
from quant_engine.momentum import momentum_snapshot
from quant_engine.risk import risk_snapshot
from quant_engine.technicals import technical_series, technical_snapshot
from quant_engine.valuation import valuation_snapshot

from ..deps import envelope, get_session
from ..services import instrument_freshness, instrument_or_404, nan_keys, ohlcv_asof

router = APIRouter(prefix="/stocks", tags=["stocks"])


def _profile(inst) -> dict:
    return {"symbol": inst.nse_symbol, "name": inst.name, "isin": inst.isin, "sector": inst.sector,
            "industry": inst.industry, "series": inst.series, "listing_date": inst.listing_date,
            "status": inst.status}


@router.get("")
def search_stocks(q: str = Query("", description="symbol, name or ISIN fragment"),
                  limit: int = Query(20, le=200), session: Session = Depends(get_session)):
    items = inst_repo.search(session, q, limit) if q else inst_repo.search(session, "", limit)
    return envelope([_profile(i) for i in items], count=len(items))


@router.get("/{symbol}")
def stock_overview(symbol: str, model: str = "multi_factor_v1", session: Session = Depends(get_session)):
    inst = instrument_or_404(session, symbol)
    memberships = [
        {"index_code": c.index_code, "since": c.valid_from}
        for c in session.scalars(select(IndexConstituent).where(IndexConstituent.instrument_id == inst.id,
                                                                IndexConstituent.valid_to.is_(None)))
    ]
    ohlcv, _, as_of = ohlcv_asof(session, inst.id, None, lookback_days=10)
    price = None
    if not ohlcv.empty:
        last = ohlcv.iloc[-1]
        price = {"date": ohlcv.index[-1].date(), "close": last["raw_close"], "adjusted_close": last["close"],
                 "volume": last["volume"], "source": last["source"]}
    from workers.jobs.common import default_index

    run = score_repo.latest_run(session, model, universe=default_index())
    score = None
    if run:
        qs = score_repo.score_for(session, run.id, inst.id)
        if qs:
            score = {"as_of_date": qs.as_of_date, "overall": qs.overall, "rank": qs.rank, "eligible": qs.eligible,
                     **{k: getattr(qs, k) for k in score_repo.SCORE_COLS if k != "overall"}}
    return envelope({**_profile(inst), "index_memberships": memberships, "latest_price": price,
                     "quant_score": score},
                    as_of=as_of, model_version=model if score else None,
                    data_freshness=instrument_freshness(session, inst.id),
                    unavailable_metrics=[k for k, v in {"latest_price": price, "quant_score": score}.items() if v is None])


@router.get("/{symbol}/prices")
def stock_prices(symbol: str, start: date | None = None, end: date | None = None, adjusted: bool = True,
                 session: Session = Depends(get_session)):
    inst = instrument_or_404(session, symbol)
    loader = price_repo.load_adjusted_prices if adjusted else price_repo.load_raw_prices
    df = loader(session, [inst.id], start, end)
    cols = ["date", "open", "high", "low", "close", "volume"] + (["raw_close", "tr_close"] if adjusted else [])
    rows = df[cols + ["source"]].to_dict(orient="records") if not df.empty else []
    return envelope(rows, as_of=end, data_freshness=instrument_freshness(session, inst.id),
                    adjusted=adjusted, count=len(rows))


@router.get("/{symbol}/fundamentals")
def stock_fundamentals(symbol: str, period_type: str = Query("A", pattern="^(A|Q)$"), as_of: date | None = None,
                       session: Session = Depends(get_session)):
    inst = instrument_or_404(session, symbol)
    as_of = as_of or date.today()
    f = fund_repo.load_fundamentals_asof(session, [inst.id], as_of)
    statements: dict = {}
    for r in f[f["period_type"] == period_type].sort_values("period_end").itertuples():
        statements.setdefault(r.period_end.isoformat(), {"published_date": r.published_date,
                                                         "pit_quality": r.pit_quality})[r.line_item] = r.value
    snap = fundamental_snapshot(f)
    ratios = {k: v for k, v in snap.items() if not k.startswith("input_")}
    ohlcv, _, _ = ohlcv_asof(session, inst.id, as_of, lookback_days=15)
    raw_close = float(ohlcv["raw_close"].iloc[-1]) if not ohlcv.empty else float("nan")
    valuation = valuation_snapshot(snap, raw_close, as_of, price_repo.load_actions(session, [inst.id]))
    return envelope({"symbol": inst.nse_symbol, "period_type": period_type, "statements": statements,
                     "ratios": ratios, "valuation": valuation},
                    as_of=as_of, data_freshness={"pit_quality": f["pit_quality"].value_counts().to_dict()
                                                 if len(f) else {}},
                    unavailable_metrics=nan_keys(ratios) + nan_keys(valuation))


@router.get("/{symbol}/announcements")
def stock_announcements(symbol: str, since: date | None = None, limit: int = Query(50, ge=1, le=500),
                        session: Session = Depends(get_session)):
    """What the company told NSE, newest first. Not used in the scores."""
    inst = instrument_or_404(session, symbol)
    rows, total = news_repo.search(session, symbol=inst.nse_symbol, since=since, limit=limit)
    first, last = news_repo.collected_range(session)
    return envelope(rows, as_of=last, count=len(rows), total=total, collected_since=first)


@router.get("/{symbol}/technicals")
def stock_technicals(symbol: str, as_of: date | None = None, series_days: int = Query(120, le=750),
                     session: Session = Depends(get_session)):
    inst = instrument_or_404(session, symbol)
    ohlcv, bench, as_of = ohlcv_asof(session, inst.id, as_of)
    if ohlcv.empty:
        return envelope(None, as_of=as_of, unavailable_metrics=["prices"])
    snap = technical_snapshot(ohlcv, bench)
    series = technical_series(ohlcv).tail(series_days).reset_index().rename(columns={"index": "date"})
    return envelope({"symbol": inst.nse_symbol, "snapshot": snap, "series": series.to_dict(orient="records")},
                    as_of=as_of, data_freshness=instrument_freshness(session, inst.id),
                    unavailable_metrics=nan_keys(snap))


@router.get("/{symbol}/risk")
def stock_risk(symbol: str, as_of: date | None = None, session: Session = Depends(get_session)):
    from common.settings import get_settings

    inst = instrument_or_404(session, symbol)
    ohlcv, bench, as_of = ohlcv_asof(session, inst.id, as_of)
    if ohlcv.empty:
        return envelope(None, as_of=as_of, unavailable_metrics=["prices"])
    risk = risk_snapshot(ohlcv, bench, get_settings().risk_free_rate)
    mom = momentum_snapshot(ohlcv["close"], bench)
    return envelope({"symbol": inst.nse_symbol, "risk": risk, "momentum": mom, "observations": len(ohlcv)},
                    as_of=as_of, data_freshness=instrument_freshness(session, inst.id),
                    unavailable_metrics=nan_keys(risk) + nan_keys(mom))
