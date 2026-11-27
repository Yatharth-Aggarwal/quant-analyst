import numpy as np
import pandas as pd
import pytest

from backtesting.engine.simulator import MarketData, rebalance_signal_dates, run_backtest
from backtesting.metrics import performance as perf
from backtesting.portfolio.construction import select, target_weights
from backtesting.portfolio.costs import ZERO_COSTS, CostModel, load_cost_model
from backtesting.research.factor_ic import forward_returns, quantile_returns, rank_ic, summarize_ic
from backtesting.research.walk_forward import (
    ic_robust_weights,
    leakage_safe_train_dates,
    make_windows,
)
from backtesting.strategies.spec import (
    PortfolioSpec,
    SignalSpec,
    StrategySpec,
    composite,
    list_strategies,
    resolve_weights,
    strategy_scores,
)
from common.settings import PROJECT_ROOT
from data_engine.corporate_actions import infer_gap_events
from data_engine.normalization.identity import InstrumentResolver
from quant_engine.universe import liquid_universe

DAYS = pd.bdate_range("2024-01-01", periods=5)


def market(tr: dict) -> MarketData:
    trd = pd.DataFrame(tr, index=DAYS)
    adv = pd.DataFrame(1e12, index=DAYS, columns=trd.columns)
    vol = pd.DataFrame(0.01, index=DAYS, columns=trd.columns)
    return MarketData(tr=trd, adv20=adv, vol=vol, sectors=pd.Series("S", index=trd.columns))


def snap(scores: dict) -> pd.DataFrame:
    return pd.DataFrame({"overall": scores, "eligible": True, "sector": "S"})


SPEC = StrategySpec(name="t", signal=SignalSpec("subscore", "overall"),
                    portfolio=PortfolioSpec(top_n=1, max_position=1.0, max_sector_weight=1.0), rebalance="W")


# ------------------------------------------------------------------ costs


def test_india_cost_model_arithmetic():
    cm = load_cost_model("india_delivery_v1", PROJECT_ROOT / "config")
    buy = cm.statutory("buy", 1_000_000)
    expected = 29.7 + 1.0 + 0.18 * (29.7 + 1.0) + 1000 + 150
    assert buy == pytest.approx(expected)
    assert cm.statutory("sell", 1_000_000) == pytest.approx(29.7 + 1.0 + 0.18 * 30.7 + 1000)
    # square-root impact: 5 bps + 1.0 * 2% * sqrt(1e6 / 1e8)
    assert cm.slippage_rate(1_000_000, 1e8, 0.02) == pytest.approx(0.0005 + 0.02 * 0.1)
    assert cm.slippage_rate(1e9, 1e6, 0.05) == cm.max_slippage
    assert cm.hash != ZERO_COSTS.hash


# ------------------------------------------------------------------ simulator


def test_simulator_hand_computed_path():
    m = market({1: [100, 110, 110, 121, 121], 2: [100, 100, 90, 90, 99]})
    panel = {DAYS[0]: snap({1: 2.0, 2: 1.0})}
    r = run_backtest(SPEC, m, panel, ZERO_COSTS, DAYS[0], DAYS[-1], capital=1e7)
    # signal on day0 -> buy instrument 1 at close of day1 -> earns day2..day4 returns only
    assert r.nav.tolist() == pytest.approx([1e7, 1e7, 1e7, 1.1e7, 1.1e7])
    assert r.n_holdings.tolist() == [0, 1, 1, 1, 1]
    assert r.turnover.iloc[0] == pytest.approx(0.5)


def test_simulator_costs_reduce_nav():
    m = market({1: [100, 110, 110, 121, 121], 2: [100, 100, 90, 90, 99]})
    cm = CostModel(stt_buy=0.001)
    r = run_backtest(SPEC, m, {DAYS[0]: snap({1: 2.0, 2: 1.0})}, cm, DAYS[0], DAYS[-1], capital=1e7)
    assert r.costs.iloc[0] == pytest.approx(1e4)
    assert r.nav.iloc[-1] == pytest.approx((1e7 - 1e4) * 1.1)


def test_simulator_rotates_and_exits_delisted():
    m = market({1: [100, 100, 105, np.nan, np.nan], 2: [100, 100, 100, 100, 110]})
    r = run_backtest(SPEC, m, {DAYS[0]: snap({1: 2.0, 2: 1.0})}, ZERO_COSTS, DAYS[0], DAYS[-1])
    assert (r.trades["reason"] == "delisted").sum() == 1
    assert r.nav.iloc[-1] == pytest.approx(1e7 * 1.05)  # sold at last price, then cash
    assert r.n_holdings.iloc[-1] == 0


def test_rebalance_frequency_sampling():
    dates = pd.bdate_range("2024-01-05", periods=30, freq="W-FRI")
    assert len(rebalance_signal_dates(list(dates), "W")) == 30
    monthly = rebalance_signal_dates(list(dates), "M")
    assert len(monthly) == 7 and all(d == max(x for x in dates if x.month == d.month) for d in monthly)
    assert len(rebalance_signal_dates(list(dates), "Q")) == 3


# ------------------------------------------------------------------ portfolio construction


def test_buffer_keeps_existing_holding():
    scores = pd.Series({1: 10.0, 2: 9.0, 3: 8.0, 4: 7.0})
    spec = PortfolioSpec(top_n=2, buffer=1.5)
    assert list(select(scores, pd.Index([3]), spec)) == [3, 1]       # rank 3 <= 1.5*2 -> kept
    assert list(select(scores, pd.Index([4]), spec)) == [1, 2]       # rank 4 > 3 -> replaced


def test_caps_and_liquidity():
    scores = pd.Series({i: float(10 - i) for i in range(1, 5)})
    sectors = pd.Series({1: "A", 2: "A", 3: "B", 4: "C"})
    spec = PortfolioSpec(top_n=4, max_position=1.0, max_sector_weight=0.40)
    w, _ = target_weights(scores, pd.Index([]), spec, sectors)
    assert w.groupby(sectors).sum()["A"] == pytest.approx(0.40)
    assert w.sum() == pytest.approx(1.0)
    tight, _ = target_weights(scores, pd.Index([]), PortfolioSpec(top_n=4, max_position=1.0, max_sector_weight=0.30),
                              sectors)
    assert tight.sum() == pytest.approx(0.90)   # 3 sectors x 30% cap -> 10% must stay in cash
    w2, diag = target_weights(scores, pd.Index([]), PortfolioSpec(top_n=4, max_sector_weight=1.0), sectors,
                              adv=pd.Series(1e6, index=scores.index), nav=1e7, max_participation=0.05)
    assert (w2 <= 0.005 + 1e-12).all() and diag["liquidity_capped"] == 4  # rest stays in cash


def test_inverse_vol_weighting():
    scores = pd.Series({1: 2.0, 2: 1.0})
    w, _ = target_weights(scores, pd.Index([]), PortfolioSpec(top_n=2, weighting="inverse_vol", max_position=1.0,
                                                               max_sector_weight=1.0),
                          pd.Series("S", index=[1, 2]), daily_vol=pd.Series({1: 0.01, 2: 0.03}))
    assert w[1] == pytest.approx(0.75)


# ------------------------------------------------------------------ signals & specs


def test_specs_load_in_priority_order():
    names = [s.name for s in list_strategies()]
    assert names[:7] == ["multi_factor_v1", "quality_only", "momentum_only", "growth_only", "value_only",
                         "equal_weight_factors", "optimized_multi_factor"]


def test_composite_renormalises_like_live_score():
    panel = pd.DataFrame({"quality": [80.0], "growth": [np.nan], "momentum": [40.0], "technical": [50.0],
                          "valuation": [60.0], "risk": [70.0]})
    w = resolve_weights("doc")
    expected = (80 * 25 + 40 * 20 + 50 * 15 + 60 * 10 + 70 * 15) / 85
    assert composite(panel, w).iloc[0] == pytest.approx(expected)


def test_strategy_scores_direction_and_sector_neutral():
    s = pd.DataFrame({"volatility_1y": [0.1, 0.3, 0.2], "overall": [1.0, 3.0, 2.0],
                      "sector": ["A", "A", "B"], "eligible": True}, index=[1, 2, 3])
    lowvol = StrategySpec(name="lv", signal=SignalSpec("factor", "volatility_1y", higher_is_better=False))
    assert strategy_scores(s, lowvol).idxmax() == 1
    neutral = StrategySpec(name="n", signal=SignalSpec("subscore", "overall", sector_neutral=True))
    sc = strategy_scores(s, neutral)
    assert sc[3] == sc[2] == 1.0  # top of each sector


# ------------------------------------------------------------------ metrics


def test_metrics_known_values():
    idx = pd.bdate_range("2020-01-01", "2021-12-31")
    nav = pd.Series(np.linspace(100, 121, len(idx)), index=idx)
    m = perf.summarize(nav, nav * 1.0, rf=0.0)
    assert m["cagr"] == pytest.approx(0.10, abs=0.002)
    assert m["max_drawdown"] == 0
    assert m["beta"] == pytest.approx(1.0) and m["tracking_error"] == pytest.approx(0.0, abs=1e-12)
    dd = pd.Series([100, 120, 60, 90, 130], index=pd.bdate_range("2020-01-01", periods=5))
    assert perf.max_drawdown(dd) == pytest.approx(-0.5)
    assert perf.drawdown_duration_days(dd) == 4  # peak Thu 2 Jan, still below on Mon 6 Jan


# ------------------------------------------------------------------ research


def test_ic_is_one_for_perfect_signal():
    dates = pd.bdate_range("2024-01-01", periods=80)
    tr = pd.DataFrame({i: 100 * (1 + 0.001 * i) ** np.arange(80) for i in range(1, 61)}, index=dates)
    snaps = {dates[d]: pd.DataFrame({"signal": np.arange(1, 61, dtype=float), "noise": np.random.default_rng(d)
                                     .normal(size=60), "eligible": True}, index=range(1, 61))
             for d in range(0, 60, 5)}
    fwd = forward_returns(tr, list(snaps), horizon=5)
    ic = rank_ic(snaps, fwd, ["signal", "noise"], directions={"signal": True, "noise": True})
    assert ic["signal"].min() == pytest.approx(1.0)
    flipped = rank_ic(snaps, fwd, ["signal"], directions={"signal": False})
    assert flipped["signal"].max() == pytest.approx(-1.0)
    summary = summarize_ic(ic, horizon=5)
    assert summary.loc["signal", "pct_positive"] == 1.0
    q = quantile_returns(snaps, fwd, "signal", min_obs=10)
    assert q["monotonicity"] == pytest.approx(1.0) and q["spread_top_minus_bottom"] > 0


def test_walk_forward_never_uses_test_period_returns():
    dates = pd.bdate_range("2018-01-05", "2024-12-27", freq="W-FRI")
    sessions = pd.bdate_range("2018-01-01", "2025-03-31")
    ic = pd.DataFrame({"quality": 0.05, "momentum": 0.02, "risk": -0.01}, index=dates)
    windows = make_windows(list(dates), train_months=36, test_months=12)
    assert windows and all(w.train_end < w.test_start for w in windows)
    for w in windows:
        train = leakage_safe_train_dates(ic, w, sessions, horizon=21)
        assert len(train) > 0
        for d in train:
            exit_pos = sessions.searchsorted(d, side="right") - 1 + 1 + 21
            assert sessions[exit_pos] < w.test_start
    ic.loc[:, "momentum"] = np.random.default_rng(0).normal(0.03, 0.05, len(dates))
    w = ic_robust_weights(ic, dates, ["quality", "momentum", "risk"], cap=0.6, shrink=0.5)
    assert w["risk"] == pytest.approx(0.5 / 3)          # negative ICIR -> only the shrinkage share
    assert sum(w.values()) == pytest.approx(1.0)
    assert max(w.values()) <= 0.6 + 1e-9


# ------------------------------------------------------------------ data layer (pure parts)


def test_liquid_universe_point_in_time():
    idx = pd.bdate_range("2023-01-02", periods=300)
    tv = pd.DataFrame({1: 1e8, 2: 5e8, 3: 3e8}, index=idx)
    close = pd.DataFrame(100.0, index=idx, columns=[1, 2, 3])
    close.loc[idx[-1], 3] = np.nan               # 3 did not trade on as_of
    close.loc[: idx[100], 1] = np.nan            # 1 has too little history
    tv.loc[idx[-1] + pd.Timedelta(days=1):, :] = 0
    assert list(liquid_universe(tv, close, idx[-1], size=2, min_history=252)) == [2]
    assert list(liquid_universe(tv, close, idx[260], size=3, min_history=252)) == [2, 3]


def test_gap_inference_split_vs_demerger_vs_crash():
    d = pd.bdate_range("2024-01-01", periods=4)
    raw = pd.DataFrame({
        "instrument_id": [1] * 4 + [2] * 4 + [3] * 4,
        "date": list(d) * 3,
        "open": [100, 100, 50.5, 51, 700, 750, 342, 350, 100, 100, 92, 60],
        "close": [100, 101, 50, 51, 740, 770, 272, 281, 100, 100, 60, 62],
    })
    ev = infer_gap_events(raw).set_index("instrument_id")
    assert ev.loc[1, "action_type"] == "split" and ev.loc[1, "ratio"] == 2.0
    assert ev.loc[2, "action_type"] == "demerger"
    assert 3 not in ev.index  # -40% intraday crash after a normal open is a real move
    known = pd.DataFrame({"instrument_id": [1], "ex_date": [d[2]]})
    assert 1 not in infer_gap_events(raw, known)["instrument_id"].values


def test_resolver_links_isin_change_and_symbol_change():
    created = []
    r = InstrumentResolver(alias={"NEWISIN": 7}, by_symbol={"HDFCBANK": 7, "NEWNAME": 9},
                           symbol_changes={"OLDNAME": "NEWNAME"},
                           create=lambda i, s, n: created.append(i) or 100 + len(created))
    r.start_day(pd.Timestamp("2016-01-04").date())
    assert r.resolve("OLDISIN", "HDFCBANK") == 7          # face-value split ISIN
    assert r.resolve("RENAMEDISIN", "OLDNAME") == 9       # symbol renamed later
    assert r.resolve("GONE", "DELISTEDCO") == 101         # not in today's list -> new instrument
    assert [a.link_method for a in r.new_aliases] == ["symbol", "symbol_change", "new"]
    r.start_day(pd.Timestamp("2016-01-05").date())
    r.resolve("NEWISIN", "HDFCBANK")
    assert r.resolve("ANOTHER", "HDFCBANK") == 102        # same symbol, same day, different ISIN -> no merge


def test_gap_inference_noise_guards():
    d = pd.bdate_range("2024-01-01", periods=6)
    raw = pd.DataFrame({
        "instrument_id": [1] * 6 + [2] * 6 + [3] * 6,
        "date": list(d) * 3,
        # 1: penny stock tick noise; 2: bad-tick round trip; 3: split with a 6% overnight move
        "open": [0.10, 0.10, 0.15, 0.15, 0.10, 0.10, 500, 500, 750, 500, 500, 500, 400, 400, 208, 210, 210, 210],
        "close": [0.10, 0.10, 0.15, 0.15, 0.10, 0.10, 500, 500, 750, 500, 500, 500, 400, 400, 210, 210, 210, 210],
    })
    events, suspects = infer_gap_events(raw, return_suspects=True)
    assert 1 not in events["instrument_id"].values                       # below INR 5: ignored
    assert 2 not in events["instrument_id"].values and suspects[0]["instrument_id"] == 2
    ev3 = events.set_index("instrument_id").loc[3]
    assert ev3["action_type"] == "split" and ev3["ratio"] == 2.0          # snapped to the exact ratio


def test_monthly_backtest_invests_at_first_snapshot():
    from backtesting.engine.simulator import rebalance_signal_dates

    snaps = pd.to_datetime(["2023-06-02", "2023-06-09", "2023-06-30", "2023-07-07", "2023-07-28"])
    assert rebalance_signal_dates(list(snaps), "M") == [pd.Timestamp("2023-06-30"), pd.Timestamp("2023-07-28")]
    assert rebalance_signal_dates(list(snaps), "M", invest_at_start=True)[0] == pd.Timestamp("2023-06-02")
    # a start that is already a period end is not duplicated
    assert len(rebalance_signal_dates(list(snaps[2:]), "M", invest_at_start=True)) == 2


def test_regime_overlay_scales_exposure_and_cash_earns_rate():
    from dataclasses import replace

    m = market({1: [100, 110, 110, 121, 121], 2: [100, 100, 90, 90, 99]})
    panel = {DAYS[0]: snap({1: 2.0, 2: 1.0})}
    overlay = replace(SPEC, portfolio=replace(SPEC.portfolio, regime_exposure={"bearish": 0.5}))
    bear = pd.Series({DAYS[0]: "bearish"})
    r = run_backtest(overlay, m, panel, ZERO_COSTS, DAYS[0], DAYS[-1], capital=1e7, regimes=bear)
    # half invested: +10% on day 3 on half the book
    assert r.nav.iloc[-1] == pytest.approx(1e7 * 1.05)
    assert r.cash.iloc[-1] == pytest.approx(0.5, abs=0.03)
    bull = run_backtest(overlay, m, panel, ZERO_COSTS, DAYS[0], DAYS[-1], capital=1e7,
                        regimes=pd.Series({DAYS[0]: "bullish"}))
    assert bull.nav.iloc[-1] == pytest.approx(1.1e7)   # rule only bites in the named regime
    paid = run_backtest(overlay, m, panel, ZERO_COSTS, DAYS[0], DAYS[-1], capital=1e7, regimes=bear,
                        cash_rate=0.065)
    assert paid.nav.iloc[-1] > r.nav.iloc[-1]          # uninvested half earns the cash rate


def test_overlay_field_does_not_change_existing_spec_hashes():
    from dataclasses import replace

    assert "regime_exposure" not in SPEC.to_dict()["portfolio"]
    with_overlay = replace(SPEC, portfolio=replace(SPEC.portfolio, regime_exposure={"bearish": 0.5}))
    assert with_overlay.hash != SPEC.hash
