import numpy as np
import pandas as pd
import pytest

from quant_engine.momentum import add_sector_relative, momentum_snapshot
from quant_engine.risk import metrics as rm
from quant_engine.risk import risk_snapshot

IDX = pd.bdate_range("2023-01-02", periods=400)


def test_max_drawdown_hand_example():
    assert rm.max_drawdown(pd.Series([100.0, 120, 60, 90])) == pytest.approx(-0.5)


def test_cagr():
    assert rm.cagr(100, 121, 2) == pytest.approx(0.10)
    assert np.isnan(rm.cagr(-1, 121, 2))


def test_beta_of_levered_series():
    rng = np.random.default_rng(0)
    b = pd.Series(rng.normal(0, 0.01, 300))
    assert rm.beta(2 * b, b) == pytest.approx(2.0)


def test_sharpe_and_sortino():
    r = pd.Series(np.tile([0.01, -0.005], 100))
    expected = (r.mean() * 252 - 0.05) / (r.std(ddof=1) * np.sqrt(252))
    assert rm.sharpe_ratio(r, 0.05) == pytest.approx(expected)
    dd = np.sqrt(np.mean(np.minimum(r, 0) ** 2)) * np.sqrt(252)
    assert rm.sortino_ratio(r, 0.05) == pytest.approx((r.mean() * 252 - 0.05) / dd)
    assert np.isnan(rm.sharpe_ratio(pd.Series(np.full(100, 0.001))))  # zero volatility


def test_var_is_lower_quantile():
    r = pd.Series(np.linspace(-0.05, 0.05, 101))
    assert rm.historical_var(r, 0.95) == pytest.approx(-0.045)


def test_risk_snapshot_fields():
    rng = np.random.default_rng(1)
    close = pd.Series(100 * np.cumprod(1 + rng.normal(0.0005, 0.01, len(IDX))), index=IDX)
    ohlcv = pd.DataFrame({"open": close.shift(1).fillna(100), "high": close * 1.01, "low": close * 0.99,
                          "close": close, "volume": 1e6}, index=IDX)
    snap = risk_snapshot(ohlcv, close, 0.06)
    assert snap["beta_1y"] == pytest.approx(1.0)
    assert snap["volatility_1y"] > 0 and snap["max_drawdown_1y"] <= 0
    assert snap["liquidity"] == pytest.approx(np.log10(snap["adv_value_20"]))


def test_momentum_windows_on_geometric_series():
    close = pd.Series(1.001 ** np.arange(len(IDX)), index=IDX)
    m = momentum_snapshot(close, close)
    assert m["ret_1m"] == pytest.approx(1.001**21 - 1)
    assert m["ret_12m"] == pytest.approx(1.001**252 - 1)
    assert m["mom_12_1"] == pytest.approx(1.001**231 - 1)  # skips the most recent month
    assert m["market_relative_6m"] == pytest.approx(0.0)


def test_momentum_short_history_nan():
    close = pd.Series(np.linspace(1, 2, 50), index=IDX[:50])
    m = momentum_snapshot(close)
    assert np.isnan(m["ret_6m"]) and np.isnan(m["mom_12_1"])


def test_sector_relative():
    f = pd.DataFrame({"ret_6m": [0.1, 0.2, 0.3, 0.5, 0.5]}, index=[1, 2, 3, 4, 5])
    sec = pd.Series(["A", "A", "A", "B", "B"], index=[1, 2, 3, 4, 5])
    out = add_sector_relative(f, sec, min_peers=3)
    assert out.loc[1, "sector_relative_6m"] == pytest.approx(-0.1)
    assert np.isnan(out.loc[4, "sector_relative_6m"])  # sector B has too few peers
