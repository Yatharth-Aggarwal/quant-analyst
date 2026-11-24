import numpy as np
import pandas as pd
import pytest

from data_engine.corporate_actions import apply_adjustments, compute_adjustment_factors
from data_engine.providers.yfinance_provider import unadjust_splits
from data_engine.validation import (
    check_missing_sessions,
    check_ohlc_sanity,
    check_price_jumps,
    check_staleness,
    reconcile_closes,
)

DATES = pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"])


def raw_prices():
    close = [200.0, 202.0, 101.0, 102.0]  # 1:2 split effective 2024-01-03
    return pd.DataFrame({"instrument_id": 1, "date": DATES, "open": close, "high": close, "low": close,
                         "close": close, "volume": [1000.0, 1000, 2000, 2000]})


def test_split_factor_halves_prior_prices_and_doubles_volume():
    actions = pd.DataFrame([{"instrument_id": 1, "ex_date": "2024-01-03", "action_type": "split",
                             "ratio": 2.0, "amount": None}])
    f = compute_adjustment_factors(actions, raw_prices())
    assert f.iloc[0]["factor"] == pytest.approx(0.5) and f.iloc[0]["kind"] == "price"
    adj = apply_adjustments(raw_prices(), f)
    assert adj["close"].tolist() == [100.0, 101.0, 101.0, 102.0]
    assert adj["volume"].tolist() == [2000.0, 2000, 2000, 2000]
    assert adj["raw_close"].tolist() == [200.0, 202.0, 101.0, 102.0]  # raw kept


def test_dividend_factor_only_affects_total_return_series():
    actions = pd.DataFrame([{"instrument_id": 1, "ex_date": "2024-01-02", "action_type": "dividend",
                             "ratio": None, "amount": 10.0}])
    f = compute_adjustment_factors(actions, raw_prices())
    assert f.iloc[0]["factor"] == pytest.approx(1 - 10 / 200)
    adj = apply_adjustments(raw_prices(), f)
    assert adj["close"].iloc[0] == 200.0
    assert adj["tr_close"].iloc[0] == pytest.approx(190.0)


def test_multiple_events_compound():
    actions = pd.DataFrame([
        {"instrument_id": 1, "ex_date": "2024-01-02", "action_type": "split", "ratio": 2.0, "amount": None},
        {"instrument_id": 1, "ex_date": "2024-01-04", "action_type": "bonus", "ratio": 1.5, "amount": None},
    ])
    adj = apply_adjustments(raw_prices(), compute_adjustment_factors(actions, raw_prices()))
    assert adj["close"].iloc[0] == pytest.approx(200 / 3)
    assert adj["close"].iloc[2] == pytest.approx(101 / 1.5)
    assert adj["close"].iloc[3] == 102.0


def test_unadjust_yahoo_splits_round_trip():
    adjusted = pd.DataFrame({"open": 100.0, "high": 100.0, "low": 100.0, "close": [100.0, 101, 101, 102],
                             "volume": [2000.0, 2000, 2000, 2000]}, index=DATES)
    raw = unadjust_splits(adjusted, pd.Series({pd.Timestamp("2024-01-03"): 2.0}))
    assert raw["close"].tolist() == [200.0, 202.0, 101.0, 102.0]
    assert raw["volume"].tolist() == [1000.0, 1000, 2000, 2000]


def test_yahoo_actions_parsing_with_and_without_splits():
    from data_engine.providers.yfinance_provider import actions_to_rows

    idx = pd.DatetimeIndex(["2020-01-10", "2022-06-01", "2023-01-05"]).tz_localize("Asia/Kolkata")
    acts = pd.DataFrame({"Dividends": [4.0, 0.0, 2.0], "Stock Splits": [0.0, 2.0, 0.0]}, index=idx)
    rows = actions_to_rows("ABC", acts)
    div_2020 = next(r for r in rows if r["action_type"] == "dividend" and r["ex_date"].year == 2020)
    assert div_2020["amount"] == 8.0  # split-adjusted 4.0 -> raw 8.0 (split came later)
    assert [r["ratio"] for r in rows if r["action_type"] == "split"] == [2.0]
    only_divs = actions_to_rows("XYZ", acts[["Dividends"]])  # no 'Stock Splits' column at all
    assert {r["amount"] for r in only_divs} == {4.0, 2.0}


def test_ohlc_sanity_flags_inconsistent_bar():
    p = raw_prices()
    p.loc[1, "high"] = 150.0  # high below close
    issues = check_ohlc_sanity(p)
    assert len(issues) == 1 and issues[0]["severity"] == "critical"


def test_price_jump_detects_missing_corporate_action():
    issues = check_price_jumps(raw_prices(), threshold=0.3)
    assert len(issues) == 1 and issues[0]["check_name"] == "price_jump"
    assert str(issues[0]["trade_date"]) == "2024-01-03"


def test_reconciliation_tolerance():
    a = raw_prices()
    b = a.copy()
    b.loc[0, "close"] = 210.0
    issues = reconcile_closes(a, b, tolerance=0.01)
    assert len(issues) == 1 and issues[0]["detail"]["rel_diff"] > 0.04


def test_missing_sessions_and_staleness():
    sessions = pd.bdate_range("2024-01-01", "2024-01-10")
    p = raw_prices()
    issues = check_missing_sessions(p.drop(index=1), sessions)
    assert issues and issues[0]["detail"]["count"] == 1
    stale = check_staleness(pd.Series({1: pd.Timestamp("2024-01-04")}), sessions.max().date(), 3, sessions)
    assert stale and stale[0]["detail"]["sessions_behind"] == 4
    assert not check_staleness(pd.Series({1: pd.Timestamp("2024-01-09")}), sessions.max().date(), 3, sessions)


def test_no_issues_on_clean_data():
    p = raw_prices().assign(close=[100.0, 101, 102, 103])
    p["open"] = p["high"] = p["low"] = p["close"]
    assert check_ohlc_sanity(p) == [] and check_price_jumps(p) == []
    assert np.isfinite(p["close"]).all()
