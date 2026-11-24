"""Step 1 of the scoring pipeline: compute every factor for every instrument as of a date."""

from __future__ import annotations

import pandas as pd

from quant_engine.fundamentals import fundamental_snapshot
from quant_engine.momentum import add_sector_relative, momentum_snapshot
from quant_engine.risk import risk_snapshot
from quant_engine.technicals import technical_snapshot
from quant_engine.utils import NAN, pit_fundamentals, pit_prices, to_ts
from quant_engine.valuation import valuation_snapshot


def _groups(df: pd.DataFrame | None, key: str = "instrument_id") -> dict:
    if df is None or df.empty:
        return {}
    return {k: g for k, g in df.groupby(key, sort=False)}


def instrument_factors(ohlcv: pd.DataFrame | None, statements: pd.DataFrame | None,
                       actions: pd.DataFrame | None, bench: pd.Series | None, as_of,
                       risk_free: float = 0.065) -> dict[str, float]:
    """All factors for one instrument. ``ohlcv`` is date-indexed, already PIT-filtered."""
    as_of = to_ts(as_of)
    row: dict[str, float] = {}
    raw_close = NAN
    if ohlcv is not None and not ohlcv.empty:
        ohlcv = ohlcv.sort_index()
        row.update(technical_snapshot(ohlcv, bench))
        row.update(momentum_snapshot(ohlcv["close"], bench))
        row.update(risk_snapshot(ohlcv, bench, risk_free))
        row["history_days"] = float(len(ohlcv))
        row["price_age_days"] = float((as_of - ohlcv.index[-1]).days)
        raw_close = float(ohlcv["raw_close"].iloc[-1]) if "raw_close" in ohlcv else float(ohlcv["close"].iloc[-1])
        row["last_close"] = raw_close
    else:
        row["history_days"] = 0.0

    fund = fundamental_snapshot(statements) if statements is not None and not statements.empty else {}
    row.update({k: v for k, v in fund.items() if not k.startswith("input_")})
    row.update(valuation_snapshot(fund, raw_close, as_of, actions))
    return row


def compute_factor_matrix(universe: pd.DataFrame, prices: pd.DataFrame, benchmark: pd.Series,
                          fundamentals: pd.DataFrame, actions: pd.DataFrame | None, as_of,
                          risk_free: float = 0.065) -> pd.DataFrame:
    """Factor matrix (index instrument_id) as of ``as_of``.

    universe:     [instrument_id, symbol, sector, industry]  (members as of as_of)
    prices:       long [instrument_id, date, open, high, low, close, volume, raw_close, traded_value]
                  close/open/high/low/volume are corporate-action adjusted.
    benchmark:    Series date -> close (Nifty 50)
    fundamentals: long [instrument_id, period_end, period_type, line_item, value, published_date]
    actions:      long [instrument_id, ex_date, action_type, ratio, amount]

    Point-in-time filters are applied HERE as well as in the loaders, so the engine
    can never see data from after ``as_of`` regardless of how it was called.
    """
    as_of = to_ts(as_of)
    prices = pit_prices(prices, as_of)
    fundamentals = pit_fundamentals(fundamentals, as_of)
    if actions is not None and not actions.empty:
        actions = actions[pd.to_datetime(actions["ex_date"]) <= as_of]
    bench = benchmark.sort_index()
    bench = bench[bench.index <= as_of]

    if not prices.empty:
        prices = prices.assign(date=pd.to_datetime(prices["date"]))
    price_g, fund_g, act_g = _groups(prices), _groups(fundamentals), _groups(actions)

    rows = []
    for iid in universe["instrument_id"]:
        p = price_g.get(iid)
        ohlcv = p.drop(columns=["instrument_id"]).set_index("date") if p is not None else None
        row = instrument_factors(ohlcv, fund_g.get(iid), act_g.get(iid), bench, as_of, risk_free)
        row["instrument_id"] = iid
        rows.append(row)

    matrix = pd.DataFrame(rows).set_index("instrument_id")
    if "ret_6m" in matrix:
        matrix = add_sector_relative(matrix, universe.set_index("instrument_id")["sector"])
    return matrix.astype(float)
