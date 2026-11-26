"""Market overview: benchmarks, regime, breadth, sector performance."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from common.settings import universe_config
from database.repositories import instruments as inst_repo
from database.repositories import prices as price_repo
from database.repositories import scores as score_repo
from quant_engine.regime import classify_regime, market_breadth
from quant_engine.utils import trailing_return

from .. import dashboard as dash
from ..deps import envelope, get_session
from ..services import latest_session

router = APIRouter(prefix="/market", tags=["market"])


@router.get("/overview")
def market_overview(as_of: date | None = None, session: Session = Depends(get_session)):
    cfg = universe_config()
    as_of = as_of or latest_session(session)
    if as_of is None:
        return envelope(None, unavailable_metrics=["prices"])

    benchmarks = {}
    bench_series = {}
    for code in cfg["benchmark_tickers"]:
        s = price_repo.load_benchmark(session, code, as_of - timedelta(days=1300), as_of)
        bench_series[code] = s
        if s.empty:
            continue
        benchmarks[code] = {"date": s.index[-1].date(), "close": float(s.iloc[-1]),
                            "ret_1d": trailing_return(s, 1), "ret_1m": trailing_return(s, 21),
                            "ret_3m": trailing_return(s, 63), "ret_1y": trailing_return(s, 252)}

    stored = score_repo.latest_regime(session, as_of)
    bench = bench_series.get(cfg["benchmark_index"])
    if stored is not None and stored.as_of_date == as_of:
        regime = {"regime": stored.regime, "vol_state": stored.vol_state, "as_of": stored.as_of_date,
                  "inputs": stored.inputs, "source": "stored"}
    elif bench is not None and not bench.empty:
        regime = {**classify_regime(bench, as_of), "source": "computed"}
    else:
        regime = None

    universe, uni_info = inst_repo.universe_asof(session, cfg["breadth_index"], as_of)
    breadth = None
    if not universe.empty:
        px = price_repo.load_adjusted_prices(session, list(universe["instrument_id"]), as_of - timedelta(days=320),
                                             as_of)
        breadth = market_breadth(px, universe.set_index("instrument_id")["sector"]) if not px.empty else None

    missing = [k for k, v in {"regime": regime, "breadth": breadth}.items() if not v]
    missing += [c for c in cfg["benchmark_tickers"] if c not in benchmarks]
    return envelope({"benchmarks": benchmarks, "regime": regime, "breadth": breadth,
                     "breadth_universe": uni_info},
                    as_of=as_of, data_freshness={"latest_price_date": latest_session(session)},
                    unavailable_metrics=missing)


@router.get("/regime/history")
def regime_history(index_code: str = "NIFTY_50", start: date | None = None,
                   session: Session = Depends(get_session)):
    """Weekly index close with the deterministic regime (trend vs 200DMA + 50DMA slope) and vol state."""
    rows = dash.regime_history(session, index_code, start)
    return envelope(rows, as_of=rows[-1]["date"] if rows else None, model_version="regime_rules_v1",
                    index_code=index_code, count=len(rows),
                    method="bullish: close > 200DMA +2% and 50DMA rising; bearish: close < 200DMA -2% and 50DMA "
                           "falling; else sideways. Vol state: 20d realised vol percentile over 3y (>=80% high, "
                           "<=20% low)")
