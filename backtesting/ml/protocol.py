"""Phase 5a ML protocol: every setting fixed by docs/plans/phase-5-ml-preregistration.md (committed
393f92a, before any ML code). Nothing in this file may change after results are seen; a change is
a new model version with its own pre-registration, validated on data after the freeze."""

from __future__ import annotations

import hashlib
import json

PREREGISTRATION = "docs/plans/phase-5-ml-preregistration.md"
PREREGISTRATION_COMMIT = "393f92a"
MODEL_VERSION = "ml_price_v1"
COMBINED_VERSION = "combined_v1"
BASELINE_ID = "quant_baseline_v1"
DATA_CUTOFF = "2026-11-20"           # no data after this date in any fit or evaluation

MOMENTUM = ["ret_3m", "ret_6m", "mom_12_1", "vol_adj_mom", "market_relative_6m", "sector_relative_6m"]
TECHNICAL = ["ma_alignment", "price_vs_sma200", "adx_trend", "dist_52w_high", "rs_vs_nifty_3m", "rel_volume",
             "macd_hist_norm", "rsi_14"]
RISK = ["volatility_1y", "beta_1y", "max_drawdown_1y", "sharpe_1y", "sortino_1y", "var_95", "gap_risk", "liquidity"]
RETURNS = ["ret_1m", "ret_12m"]
STOCK_FEATURES = MOMENTUM + TECHNICAL + RISK + RETURNS            # set P: 24 price-only features
REGIME_LABELS = ("bullish", "sideways", "bearish")
VOL_LABELS = ("low", "normal", "high")
REGIME_FEATURES = [f"regime_{x}" for x in REGIME_LABELS] + [f"vol_{x}" for x in VOL_LABELS]

HORIZONS = (21, 63)
ENTRY_LAG = 1                        # backtester entry: close of the first session after the signal date

GB_PARAMS = {"max_iter": 300, "learning_rate": 0.05, "max_depth": 3, "min_samples_leaf": 200,
             "l2_regularization": 1.0, "max_bins": 64, "early_stopping": False, "random_state": 0}
RIDGE_PARAMS = {"alpha": 1.0, "fit_intercept": True}
RIDGE_FILL = 0.5                     # missing percentile feature -> 0.5 for ridge only
MODELS = {"GB": "sklearn.ensemble.HistGradientBoostingRegressor", "RL": "sklearn.linear_model.Ridge"}
TESTS = [("GB", 21), ("GB", 63), ("RL", 21), ("RL", 63)]          # fixed priority order; GB-21 primary

FIRST_TEST = "2021-01-01"
TEST_MONTHS = 6
N_FOLDS = 12
MIN_EVAL_DATES = 4                   # valid fold: >= 4 month-end evaluation dates ...
MIN_STOCKS = 100                     # ... each with >= 100 sample stocks with a defined target
MIN_VALID_FOLDS = 8

T_MIN = 2.0
ALPHA = 0.05                         # one-sided, Holm-Bonferroni across the four tests
REPRODUCE_FLAG = 0.8                 # mean Spearman(p, q1) above this: "mostly reproduces the quant score"
SHUFFLE_SEED = 0
BLEND_ML = 0.5                       # combined = 0.5 * q1 + 0.5 * p (fixed)
GRID = [(n, reb, w) for n in (10, 20, 30, 50) for reb in ("M", "Q") for w in ("equal", "inverse_vol")]
IMPORTANCE_REPEATS = 5


def nw_lags(horizon: int) -> int:
    """Newey-West lag L = ceil(h / 21)."""
    return -(-horizon // 21)


def protocol(sklearn_version: str) -> dict:
    return {"model_version": MODEL_VERSION, "preregistration": PREREGISTRATION,
            "preregistration_commit": PREREGISTRATION_COMMIT, "baseline": BASELINE_ID, "data_cutoff": DATA_CUTOFF,
            "stock_features": STOCK_FEATURES, "regime_features": REGIME_FEATURES,
            "transform": "cross-sectional mid-rank percentile among eligible-in-both stocks at t",
            "targets": {"horizons": list(HORIZONS), "entry_lag": ENTRY_LAG,
                        "fitted": "cross-sectional percentile of forward total return"},
            "models": {"GB": {"class": MODELS["GB"], "params": GB_PARAMS},
                       "RL": {"class": MODELS["RL"], "params": RIDGE_PARAMS, "missing_fill": RIDGE_FILL}},
            "tests": [f"{m}-{h}" for m, h in TESTS],
            "folds": {"first_test": FIRST_TEST, "test_months": TEST_MONTHS, "n": N_FOLDS, "training": "expanding",
                      "purge": "target window closes before the fold's first test date"},
            "validity": {"min_eval_dates": MIN_EVAL_DATES, "min_stocks": MIN_STOCKS, "min_valid_folds": MIN_VALID_FOLDS},
            "significance": {"t_min": T_MIN, "alpha": ALPHA, "nw_lags": "ceil(h/21)", "correction": "holm"},
            "combined": {"version": COMBINED_VERSION, "blend_ml": BLEND_ML, "quant": "multi_factor_v1 overall"},
            "sklearn_version": sklearn_version}


def protocol_hash(sklearn_version: str) -> str:
    return hashlib.sha256(json.dumps(protocol(sklearn_version), sort_keys=True).encode()).hexdigest()[:16]
