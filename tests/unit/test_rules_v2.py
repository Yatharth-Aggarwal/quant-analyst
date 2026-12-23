"""Corrected backtest rules (docs/plans/phase-4.6-corrected-backtests.md)."""

import numpy as np
import pandas as pd
import pytest

from backtesting.engine.simulator import MarketData, run_backtest
from backtesting.engine.simulator_v2 import DELIST_SESSIONS, run_backtest_v2
from backtesting.portfolio.construction import target_weights
from backtesting.portfolio.construction_v2 import fill_with_limits, target_weights_v2
from backtesting.portfolio.costs import ZERO_COSTS
from backtesting.strategies.spec import PortfolioSpec, SignalSpec, StrategySpec
from quant_engine.universe import is_ordinary_share

# ------------------------------------------------------------------ 1. funds


@pytest.mark.parametrize(("isin", "ok"), [
    ("INE002A01018", True),    # ordinary share
    ("IN9155A01020", True),    # DVR share
    ("INF204KB14I2", False),   # ETF
    ("INF732E01037", False),   # fund whose type digits happen to be 01
    ("INE041025011", False),   # REIT
    ("INE364U20019", False),   # rights entitlement
    ("DUM123A01011", False), ("", False), (None, False)])
def test_ordinary_share(isin, ok):
    assert is_ordinary_share(isin) is ok


# ------------------------------------------------------------------ 2. limits


def test_old_rule_breaks_the_position_limit_and_the_new_one_does_not():
    # 17 stocks in one sector push their excess onto the only 3 others
    ids = pd.Index(range(20))
    sectors = pd.Series(["A"] * 17 + ["B", "C", "D"], index=ids)
    scores = pd.Series(np.arange(20, 0, -1.0), index=ids)
    spec = PortfolioSpec(top_n=20)
    old, _ = target_weights(scores, pd.Index([]), spec, sectors)
    assert old.max() > 0.2
    new, _, _ = target_weights_v2(scores, pd.Index([]), spec, sectors)
    assert new.max() <= 0.10 + 1e-9
    assert new[sectors == "A"].sum() <= 0.35 + 1e-9
    assert new.sum() == pytest.approx(0.65)                    # the rest stays in cash


def test_limits_hold_for_random_books_and_nothing_more_could_be_placed():
    rng = np.random.default_rng(7)
    for _ in range(300):
        n = int(rng.integers(1, 60))
        base = pd.Series(rng.random(n) + 1e-3, index=range(n))
        sectors = pd.Series(rng.choice(["A", "B", "C", "D", None], n), index=range(n), dtype=object)
        budget = float(rng.choice([1.0, 0.7]))
        w = fill_with_limits(base, sectors, 0.10, 0.35, budget)
        s = w.groupby(sectors.where(sectors.notna(), "Unknown")).sum()
        assert w.min() >= 0 and w.max() <= 0.10 + 1e-9 and s.max() <= 0.35 + 1e-9 and w.sum() <= budget + 1e-9
        if w.sum() < budget - 1e-9:      # cash is left only when every stock is stopped by a limit
            full = s[s >= 0.35 - 1e-9].index
            assert all(w[i] >= 0.10 - 1e-9 or (sectors[i] or "Unknown") in full for i in w.index)


def test_unlimited_book_is_unchanged():
    ids = pd.Index(range(20))
    sectors = pd.Series([f"S{i % 5}" for i in ids], index=ids)
    scores = pd.Series(np.arange(20, 0, -1.0), index=ids)
    vol = pd.Series(np.linspace(0.01, 0.03, 20), index=ids)
    for weighting in ("equal", "inverse_vol"):
        spec = PortfolioSpec(top_n=20, weighting=weighting)
        old, _ = target_weights(scores, pd.Index([]), spec, sectors, vol)
        new, _, _ = target_weights_v2(scores, pd.Index([]), spec, sectors, vol)
        pd.testing.assert_series_equal(old.sort_index(), new.sort_index(), check_names=False, rtol=1e-12)


# ------------------------------------------------------------------ 3. trades need a price


def _market(tr: pd.DataFrame) -> MarketData:
    return MarketData(tr=tr, adv20=tr * 0 + 1e12, vol=tr * 0 + 0.01, sectors=pd.Series("S", index=tr.columns))


def _spec(n=2):
    return StrategySpec(name="t", signal=SignalSpec("subscore", column="overall"), rebalance="M",
                        portfolio=PortfolioSpec(top_n=n, buffer=1.0, max_position=1.0, max_sector_weight=1.0))


def _snap(scores: dict) -> pd.DataFrame:
    return pd.DataFrame({"overall": scores, "eligible": True, "sector": "S"})


DAYS = pd.bdate_range("2024-01-01", "2024-06-28")


def _prices(cols=(1, 2, 3), growth=(0.001, 0.0, 0.002)) -> pd.DataFrame:
    return pd.DataFrame({c: 100 * (1 + g) ** np.arange(len(DAYS)) for c, g in zip(cols, growth, strict=True)}, index=DAYS)


def _on(day: str) -> pd.Timestamp:
    return DAYS[DAYS <= pd.Timestamp(day)][-1]


def test_same_result_as_the_old_engine_when_nothing_is_missing():
    m = _market(_prices())
    panel = {_on("2024-01-02"): _snap({1: 3, 2: 2, 3: 1}), _on("2024-02-29"): _snap({1: 1, 2: 2, 3: 3}),
             _on("2024-04-30"): _snap({1: 3, 2: 1, 3: 2})}
    a = run_backtest(_spec(), m, panel, ZERO_COSTS, DAYS[0], DAYS[-1])
    b = run_backtest_v2(_spec(), m, panel, ZERO_COSTS, DAYS[0], DAYS[-1])
    np.testing.assert_allclose(a.nav, b.nav, rtol=1e-12)
    assert len(a.trades) == len(b.trades)


def test_no_price_on_rebalance_day_delays_the_sale():
    tr = _prices()
    signal = _on("2024-02-29")
    execution = DAYS[DAYS > signal][0]
    gap = DAYS[(DAYS >= execution)][:3]
    tr.loc[gap, 1] = np.nan                                    # stock 1 does not trade for three days
    m = _market(tr)
    panel = {_on("2024-01-02"): _snap({1: 3, 2: 2, 3: 1}), signal: _snap({1: 1, 2: 2, 3: 3})}
    old = run_backtest(_spec(), m, panel, ZERO_COSTS, DAYS[0], DAYS[-1]).trades
    new = run_backtest_v2(_spec(), m, panel, ZERO_COSTS, DAYS[0], DAYS[-1])
    assert old[(old.instrument_id == 1) & (old.side == "sell")].trade_date.iloc[-1] == execution      # the bug
    sale = new.trades[(new.trades.instrument_id == 1) & (new.trades.side == "sell")]
    assert sale.trade_date.iloc[-1] == DAYS[DAYS > gap[-1]][0] and sale.reason.iloc[-1] == "delayed exit"
    assert all(m.traded_np[m.row_pos[r.trade_date], m.col_pos[r.instrument_id]] for r in new.trades.itertuples())
    held = new.holdings[new.holdings.rebalance_date == signal].target_weight
    assert held.sum() <= 1 + 1e-9 and (new.cash >= -1e-12).all()


def test_untraded_stock_that_is_still_wanted_is_kept():
    tr = _prices()
    signal = _on("2024-02-29")
    tr.loc[DAYS[DAYS > signal][0], 1] = np.nan
    panel = {_on("2024-01-02"): _snap({1: 3, 2: 2, 3: 1}), signal: _snap({1: 3, 2: 1, 3: 2})}
    r = run_backtest_v2(_spec(), _market(tr), panel, ZERO_COSTS, DAYS[0], DAYS[-1])
    assert not ((r.trades.instrument_id == 1) & (r.trades.side == "sell")).any()
    assert r.holdings[r.holdings.rebalance_date == signal].target_weight.sum() == pytest.approx(1.0)


@pytest.mark.parametrize("loss", [0.0, 0.3])
def test_delisting_waits_and_does_not_use_later_prices(loss):
    tr = _prices(growth=(0.0, 0.0, 0.0))
    stop = _on("2024-02-15")
    tr.loc[DAYS > stop, 1] = np.nan
    back = tr.copy()
    back.loc[DAYS[-1], 1] = 100.0                               # the same path, but it trades again months later
    panel = {_on("2024-01-02"): _snap({1: 3, 2: 2, 3: 1})}
    runs = [run_backtest_v2(_spec(), _market(x), panel, ZERO_COSTS, DAYS[0], DAYS[-1], delist_loss=loss)
            for x in (tr, back)]
    for r in runs:
        d = r.trades[r.trades.reason == "delisted"]
        assert d.trade_date.tolist() == [DAYS[DAYS > stop][DELIST_SESSIONS - 1]]
        assert r.nav.iloc[-1] == pytest.approx(1e7 * (1 - 0.5 * loss))
    np.testing.assert_allclose(runs[0].nav, runs[1].nav)       # the future price changes nothing


def test_bear_overlay_leaves_room_for_an_untraded_holding():
    tr = _prices()
    signal = _on("2024-02-29")
    tr.loc[DAYS[DAYS > signal][0], 1] = np.nan
    spec = StrategySpec(name="t", signal=SignalSpec("subscore", column="overall"), rebalance="M",
                        portfolio=PortfolioSpec(top_n=2, buffer=1.0, max_position=1.0, max_sector_weight=1.0,
                                                regime_exposure={"bearish": 0.5}))
    first = _on("2024-01-02")
    panel = {first: _snap({1: 3, 2: 2, 3: 1}), signal: _snap({1: 3, 2: 1, 3: 2})}
    r = run_backtest_v2(spec, _market(tr), panel, ZERO_COSTS, DAYS[0], DAYS[-1],
                        regimes=pd.Series({first: "bullish", signal: "bearish"}))
    w = r.holdings[r.holdings.rebalance_date == signal].set_index("instrument_id").target_weight
    assert w[1] > 0.45 and w.sum() == pytest.approx(max(0.5, w[1]))
