import numpy as np
import pandas as pd
import pytest

from quant_engine.technicals import indicators as ind
from quant_engine.technicals import technical_snapshot

IDX = pd.bdate_range("2024-01-01", periods=300)


def test_sma_matches_hand_computation():
    s = pd.Series([1.0, 2, 3, 4, 5])
    assert ind.sma(s, 3).tolist()[2:] == [2.0, 3.0, 4.0]
    assert ind.sma(s, 3).isna().sum() == 2


def test_rsi_bounds_and_symmetry():
    up = pd.Series(np.arange(1, 60, dtype=float))
    assert ind.rsi(up, 14).iloc[-1] == pytest.approx(100.0)
    flat = pd.Series(np.full(40, 5.0))
    assert ind.rsi(flat, 14).iloc[-1] == pytest.approx(50.0)
    zigzag = pd.Series(np.tile([10.0, 11.0], 100))
    assert abs(ind.rsi(zigzag, 14).iloc[-1] - 50) < 5


def test_rsi_wilder_reference_values():
    # Wilder's classic worked example (as reproduced by StockCharts): RSI(14) from bar 15 on.
    closes = pd.Series([44.3389, 44.0902, 44.1497, 43.6124, 44.3278, 44.8264, 45.0955, 45.4245, 45.8433,
                        46.0826, 45.8931, 46.0328, 45.6140, 46.2820, 46.2820, 46.0028, 46.0328, 46.4116,
                        46.2222, 45.6439])
    r = ind.rsi(closes, 14).dropna().round(2).tolist()
    assert r == pytest.approx([70.53, 66.32, 66.55, 69.41, 66.36, 57.97], abs=0.01)


def test_atr_constant_range():
    close = pd.Series(100.0, index=IDX[:50])
    atr = ind.atr(close + 1, close - 1, close, 14)
    assert atr.iloc[-1] == pytest.approx(2.0)


def test_macd_zero_for_constant_series():
    m = ind.macd(pd.Series(50.0, index=IDX[:100]))
    assert m.iloc[-1].abs().max() == pytest.approx(0.0)


def test_bollinger_collapses_on_constant():
    bb = ind.bollinger(pd.Series(10.0, index=IDX[:30]))
    assert bb.iloc[-1]["upper"] == bb.iloc[-1]["lower"] == bb.iloc[-1]["mid"] == 10.0


def test_obv_hand_example():
    close = pd.Series([10.0, 11, 10, 10, 12])
    vol = pd.Series([100.0, 200, 300, 400, 500])
    assert ind.obv(close, vol).tolist() == [0, 200, -100, -100, 400]


def test_adx_strong_uptrend():
    low = pd.Series(np.arange(100, 200, dtype=float))
    high, close = low + 1, low + 0.5
    a = ind.adx(high, low, close, 14)
    assert a["adx"].iloc[-1] > 90
    assert a["plus_di"].iloc[-1] > a["minus_di"].iloc[-1]


def test_technical_snapshot_uptrend_signs():
    close = pd.Series(100 * 1.002 ** np.arange(300), index=IDX)
    ohlcv = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                          "volume": 1e6}, index=IDX)
    bench = pd.Series(100 * 1.001 ** np.arange(300), index=IDX)
    snap = technical_snapshot(ohlcv, bench)
    assert snap["ma_alignment"] == 1.0
    assert snap["price_vs_sma200"] > 0
    assert snap["adx_trend"] > 0
    assert snap["rs_vs_nifty_3m"] > 0
    assert snap["dist_52w_high"] <= 0


def test_technical_snapshot_short_history_is_nan_not_zero():
    ohlcv = pd.DataFrame({"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0, "volume": 1.0}, index=IDX[:30])
    snap = technical_snapshot(ohlcv)
    assert np.isnan(snap["ma_alignment"]) and np.isnan(snap["price_vs_sma200"])
