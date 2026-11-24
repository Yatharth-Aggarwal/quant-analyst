import numpy as np
import pandas as pd
import pytest

from quant_engine.fundamentals import fundamental_snapshot
from quant_engine.fundamentals.statements import StatementBook
from quant_engine.valuation import split_multiplier, valuation_snapshot


def statements(rows):
    out = []
    for period_end, ptype, item, value in rows:
        pe = pd.Timestamp(period_end)
        out.append({"period_end": pe, "period_type": ptype, "line_item": item, "value": value,
                    "published_date": pe + pd.Timedelta(days=60)})
    return pd.DataFrame(out)


def annual_company(equity=50.0):
    rows = []
    for k, year in enumerate([2021, 2022, 2023, 2024]):
        pe = f"{year}-03-31"
        rev = 100 * 1.1**k
        rows += [(pe, "A", "revenue", rev), (pe, "A", "net_income", rev * 0.1), (pe, "A", "operating_income", rev * 0.15),
                 (pe, "A", "ebit", rev * 0.16), (pe, "A", "ebitda", rev * 0.2), (pe, "A", "interest_expense", 2.0),
                 (pe, "A", "eps_diluted", rev * 0.01), (pe, "A", "operating_cash_flow", rev * 0.12),
                 (pe, "A", "free_cash_flow", rev * 0.08), (pe, "A", "total_assets", 200.0),
                 (pe, "A", "total_equity", equity), (pe, "A", "total_debt", 25.0), (pe, "A", "current_assets", 60.0),
                 (pe, "A", "current_liabilities", 40.0), (pe, "A", "cash", 10.0),
                 (pe, "A", "shares_outstanding", 10.0)]
    return statements(rows)


def test_core_ratios_and_growth():
    s = fundamental_snapshot(annual_company())
    ni, rev = 13.31, 133.1
    assert s["roe"] == pytest.approx(ni / 50)
    assert s["roa"] == pytest.approx(ni / 200)
    assert s["net_margin"] == pytest.approx(0.1)
    assert s["roce"] == pytest.approx(rev * 0.16 / (200 - 40))
    assert s["debt_to_equity"] == pytest.approx(0.5)
    assert s["current_ratio"] == pytest.approx(1.5)
    assert s["interest_coverage"] == pytest.approx(rev * 0.16 / 2)
    assert s["revenue_cagr_3y"] == pytest.approx(0.10)
    assert s["profit_cagr_3y"] == pytest.approx(0.10)
    assert s["eps_growth"] == pytest.approx(0.10)
    assert np.isnan(s["revenue_cagr_5y"])  # not enough history -> missing, not zero


def test_negative_equity_makes_ratios_missing():
    s = fundamental_snapshot(annual_company(equity=-5.0))
    assert np.isnan(s["roe"]) and np.isnan(s["debt_to_equity"])


def test_ttm_uses_four_consecutive_newer_quarters():
    f = pd.concat([annual_company(), statements([
        ("2024-06-30", "Q", "revenue", 40.0), ("2024-09-30", "Q", "revenue", 40.0),
        ("2024-12-31", "Q", "revenue", 40.0), ("2025-03-31", "Q", "revenue", 40.0)])])
    v = StatementBook(f).flow("revenue")
    assert v.basis == "ttm" and v.value == pytest.approx(160.0)


def test_ttm_falls_back_to_annual_when_quarters_have_gaps():
    f = pd.concat([annual_company(), statements([
        ("2024-06-30", "Q", "revenue", 40.0), ("2024-12-31", "Q", "revenue", 40.0),
        ("2025-03-31", "Q", "revenue", 40.0), ("2025-06-30", "Q", "revenue", 40.0)])])
    v = StatementBook(f).flow("revenue")
    assert v.basis == "annual" and v.value == pytest.approx(133.1)


def test_restatement_latest_published_wins():
    f = statements([("2024-03-31", "A", "revenue", 100.0)])
    later = f.assign(value=120.0, published_date=f["published_date"] + pd.Timedelta(days=200))
    assert StatementBook(pd.concat([f, later])).flow("revenue").value == 120.0


def test_valuation_and_split_adjusted_share_count():
    fund = fundamental_snapshot(annual_company())
    v = valuation_snapshot(fund, raw_close=100.0, as_of="2024-06-01")
    assert v["market_cap"] == pytest.approx(1000.0)
    assert v["pe"] == pytest.approx(1000 / 13.31)
    assert v["ev_ebitda"] == pytest.approx((1000 + 25 - 10) / (133.1 * 0.2))
    actions = pd.DataFrame({"ex_date": [pd.Timestamp("2024-05-01")], "action_type": ["split"], "ratio": [2.0]})
    assert split_multiplier(actions, pd.Timestamp("2024-03-31"), "2024-06-01") == 2.0
    v2 = valuation_snapshot(fund, raw_close=50.0, as_of="2024-06-01", actions=actions)
    assert v2["market_cap"] == pytest.approx(1000.0)  # half the price, twice the shares


def test_pe_on_losses_is_missing():
    f = annual_company()
    f.loc[f["line_item"] == "net_income", "value"] = -5.0
    v = valuation_snapshot(fundamental_snapshot(f), raw_close=100.0, as_of="2024-06-01")
    assert np.isnan(v["pe"])
