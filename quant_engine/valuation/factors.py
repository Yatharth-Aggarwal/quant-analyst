"""Valuation factors (doc §4.1) measured at ``as_of`` market prices.

Market cap = raw (unadjusted) close on as_of x shares outstanding, where the share
count is scaled by any split/bonus between the share-count date and as_of.
"""

from __future__ import annotations

import pandas as pd

from quant_engine.utils import NAN, is_missing, safe_div, to_ts

CRORE = 1e7


def split_multiplier(actions: pd.DataFrame | None, after, upto) -> float:
    """Product of split/bonus ratios with ``after < ex_date <= upto``."""
    if actions is None or actions.empty or after is None:
        return 1.0
    ex = pd.to_datetime(actions["ex_date"])
    sel = actions[(actions["action_type"].isin(["split", "bonus"])) & (ex > to_ts(after)) & (ex <= to_ts(upto))]
    mult = 1.0
    for r in sel["ratio"].dropna():
        if r > 0:
            mult *= float(r)
    return mult


def valuation_snapshot(fund: dict[str, float], raw_close: float, as_of,
                       actions: pd.DataFrame | None = None) -> dict[str, float]:
    shares = fund.get("input_shares", NAN)
    shares_ts = fund.get("input_shares_date", NAN)
    if is_missing(shares) or is_missing(raw_close) or shares <= 0:
        return {k: NAN for k in ("market_cap", "market_cap_cr", "pe", "pb", "ev_ebitda", "ps", "fcf_yield")}

    shares_date = pd.Timestamp(shares_ts, unit="s") if not is_missing(shares_ts) else None
    shares_adj = shares * split_multiplier(actions, shares_date, as_of)
    mcap = float(raw_close) * shares_adj

    ni = fund.get("input_net_income_ttm", NAN)
    equity = fund.get("input_total_equity", NAN)
    ebitda = fund.get("input_ebitda_ttm", NAN)
    revenue = fund.get("input_revenue_ttm", NAN)
    fcf = fund.get("input_fcf_ttm", NAN)
    debt = fund.get("input_total_debt", NAN)
    cash = fund.get("input_cash", NAN)

    ev = NAN
    if not is_missing(debt):
        ev = mcap + debt - (0.0 if is_missing(cash) else cash)

    return {
        "market_cap": mcap,
        "market_cap_cr": mcap / CRORE,
        # Ratios on losses / negative book are undefined -> NaN (flagged as missing).
        "pe": safe_div(mcap, ni, positive_denominator=True),
        "pb": safe_div(mcap, equity, positive_denominator=True),
        "ev_ebitda": safe_div(ev, ebitda, positive_denominator=True) if not is_missing(ev) else NAN,
        "ps": safe_div(mcap, revenue, positive_denominator=True),
        "fcf_yield": safe_div(fcf, mcap, positive_denominator=True),
    }
