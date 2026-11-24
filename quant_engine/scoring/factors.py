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

    groups = PreparedData.build(prices, fundamentals, actions)
    return compute_factor_matrix_prepared(universe, groups, bench, as_of, risk_free)


LOOKBACK_ROWS = 400  # sessions per instrument fed to the snapshot functions (>= 253 needed)


class PreparedData:
    """Per-instrument frames indexed once, then sliced point-in-time for many dates."""

    def __init__(self, prices: dict, fundamentals: dict, actions: dict):
        self.prices, self.fundamentals, self.actions = prices, fundamentals, actions

    @classmethod
    def build(cls, prices: pd.DataFrame, fundamentals: pd.DataFrame | None,
              actions: pd.DataFrame | None) -> PreparedData:
        price_g = {}
        if prices is not None and not prices.empty:
            p = prices.assign(date=pd.to_datetime(prices["date"]))
            for iid, g in p.groupby("instrument_id", sort=False):
                price_g[iid] = g.drop(columns=["instrument_id"]).set_index("date").sort_index()
        fund_g = {}
        if fundamentals is not None and not fundamentals.empty:
            f = fundamentals.assign(published_date=pd.to_datetime(fundamentals["published_date"]))
            fund_g = dict(_groups(f))
        act_g = {}
        if actions is not None and not actions.empty:
            a = actions.assign(ex_date=pd.to_datetime(actions["ex_date"]))
            act_g = dict(_groups(a))
        return cls(price_g, fund_g, act_g)

    def slice(self, iid, as_of: pd.Timestamp, lookback_rows: int = LOOKBACK_ROWS):
        """(ohlcv, statements, actions, full_history_length) using only data available on as_of."""
        p = self.prices.get(iid)
        n_hist = 0
        if p is not None:
            p = p.loc[:as_of]
            n_hist = len(p)
            p = p.iloc[-lookback_rows:] if n_hist else None
        f = self.fundamentals.get(iid)
        if f is not None:
            f = f[f["published_date"] <= as_of]
        a = self.actions.get(iid)
        if a is not None:
            a = a[a["ex_date"] <= as_of]
        return p, f, a, n_hist


def compute_factor_matrix_prepared(universe: pd.DataFrame, data: PreparedData, benchmark: pd.Series, as_of,
                                   risk_free: float = 0.065) -> pd.DataFrame:
    """Same as compute_factor_matrix, over pre-indexed data (used for historical snapshots)."""
    as_of = to_ts(as_of)
    bench = benchmark.sort_index()
    bench = bench[bench.index <= as_of]
    rows = []
    for iid in universe["instrument_id"]:
        ohlcv, statements, actions, n_hist = data.slice(iid, as_of)
        row = instrument_factors(ohlcv, statements, actions, bench, as_of, risk_free)
        if n_hist:
            row["history_days"] = float(n_hist)
        row["instrument_id"] = iid
        rows.append(row)

    matrix = pd.DataFrame(rows).set_index("instrument_id")
    if "ret_6m" in matrix:
        matrix = add_sector_relative(matrix, universe.set_index("instrument_id")["sector"])
    return matrix.astype(float)
