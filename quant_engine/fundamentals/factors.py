"""Fundamental factors (doc §4.1): profitability, growth, financial health.

All ratios are fractions (0.15 == 15%). Undefined ratios (negative equity, losses
for growth rates, zero denominators) are returned as NaN, never as 0, so they are
treated as *missing* by the scoring pipeline.
"""

from __future__ import annotations

import pandas as pd

from quant_engine.fundamentals.statements import StatementBook, Value, value_years_back
from quant_engine.risk.metrics import cagr
from quant_engine.utils import NAN, is_missing, safe_div

INTEREST_COVERAGE_CAP = 100.0


def _growth(series: pd.Series) -> float:
    if len(series) < 2:
        return NAN
    curr, prev = float(series.iloc[-1]), float(series.iloc[-2])
    if prev == 0:
        return NAN
    return (curr - prev) / abs(prev)


def _cagr_years(series: pd.Series, years: int) -> float:
    end, start = value_years_back(series, years)
    return cagr(start, end, years)


def fundamental_snapshot(f: pd.DataFrame) -> dict[str, float]:
    """Compute fundamental factors from one instrument's PIT-filtered statements.

    Returns factor values plus ``input_*`` entries consumed by the valuation module.
    """
    if f is None or f.empty:
        return {}
    book = StatementBook(f)
    flow_value = book.flow
    latest_balance = book.latest_balance
    annual_series = book.annual

    revenue = flow_value("revenue")
    op_income = flow_value("operating_income")
    ebit = flow_value("ebit")
    if is_missing(ebit.value):
        ebit = op_income
    ebitda = flow_value("ebitda")
    net_income = flow_value("net_income")
    interest = flow_value("interest_expense")
    ocf = flow_value("operating_cash_flow")
    fcf = flow_value("free_cash_flow")
    if is_missing(fcf.value):
        capex = flow_value("capex")
        if not is_missing(ocf.value) and not is_missing(capex.value):
            fcf = Value(ocf.value - abs(capex.value), ocf.period_end, ocf.basis)

    assets = latest_balance("total_assets").value
    equity = latest_balance("total_equity").value
    debt = latest_balance("total_debt").value
    cur_assets = latest_balance("current_assets").value
    cur_liab = latest_balance("current_liabilities").value
    cash = latest_balance("cash").value
    shares = latest_balance("shares_outstanding")

    ni = net_income.value
    rev = revenue.value

    if is_missing(interest.value) or is_missing(ebit.value):
        coverage = NAN
    elif interest.value == 0:
        coverage = INTEREST_COVERAGE_CAP if ebit.value > 0 else NAN
    else:
        coverage = min(ebit.value / abs(interest.value), INTEREST_COVERAGE_CAP)

    capital_employed = assets - cur_liab if not (is_missing(assets) or is_missing(cur_liab)) else NAN

    rev_a = annual_series("revenue")
    ni_a = annual_series("net_income")
    eps_a = annual_series("eps_diluted")
    ocf_a = annual_series("operating_cash_flow")

    return {
        # profitability
        "roe": safe_div(ni, equity, positive_denominator=True),
        "roce": safe_div(ebit.value, capital_employed, positive_denominator=True),
        "roa": safe_div(ni, assets, positive_denominator=True),
        "operating_margin": safe_div(op_income.value, rev, positive_denominator=True),
        "net_margin": safe_div(ni, rev, positive_denominator=True),
        "cash_conversion": safe_div(ocf.value, ni, positive_denominator=True),
        # financial health
        "debt_to_equity": safe_div(debt, equity, positive_denominator=True),
        "interest_coverage": coverage,
        "current_ratio": safe_div(cur_assets, cur_liab, positive_denominator=True),
        "fcf_margin": safe_div(fcf.value, rev, positive_denominator=True),
        # growth
        "revenue_cagr_3y": _cagr_years(rev_a, 3),
        "revenue_cagr_5y": _cagr_years(rev_a, 5),
        "profit_cagr_3y": _cagr_years(ni_a, 3),
        "eps_growth": _growth(eps_a),
        "ocf_growth": _growth(ocf_a),
        # inputs for valuation (not scored directly)
        "input_revenue_ttm": rev,
        "input_net_income_ttm": ni,
        "input_ebitda_ttm": ebitda.value,
        "input_fcf_ttm": fcf.value,
        "input_total_equity": equity,
        "input_total_debt": debt,
        "input_cash": cash,
        "input_shares": shares.value,
        "input_shares_date": shares.period_end.timestamp() if shares.period_end is not None else NAN,
        "input_latest_period_ts": (
            net_income.period_end.timestamp() if net_income.period_end is not None else NAN
        ),
    }
