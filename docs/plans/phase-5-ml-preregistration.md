# Phase 5a: price-based ML, pre-registered evaluation protocol

> **Status: PRE-REGISTERED 2026-11-27, before any ML code is written or run.** This file is committed before the ML implementation exists. Results are appended under "Results" without editing the sections above. Any later change is listed under "Deviations" with the reason. A change that would alter a decision needs a new pre-registration and data after the freeze.

## Purpose and the one rule
ML complements the deterministic quant engine and never replaces it. It must show predictive value **beyond** the existing quant scores, not learn to reproduce them. So the main test is on the part of the ML prediction that the quant ranks do not already explain (the *residual*). Raw IC alone is not enough.

Three outputs stay separately visible and versioned:
- the quant scores (`multi_factor_v1`, `multi_factor_v2`, unchanged);
- the ML predictions;
- the combined ranking.

## The reference this is measured against
The frozen quantitative baseline `quant_baseline_v1` (`config/baselines/quant_baseline_v1.yaml`, lock `quant_baseline_v1.lock.json`, verified by `qa baseline verify`; see `docs/plans/phase-4.5-baseline.md`).
- **Data.** ML uses exactly the baseline's frozen inputs:
  - its return panel (`data/baselines/quant_baseline_v1/returns.parquet`), sessions up to 2026-11-26;
  - the v1 and v2 weekly snapshots from 2017-12-01 to 2026-11-20.
- **No other data.** No data after 2026-11-20 is used in any fit or evaluation in this document. Data after the freeze is reserved for forward tracking.
- **Quant comparator.**
  - The primary comparator is v1, the default model. Its quant rank is the percentile of v1 `overall` among the sample.
  - v2's score (its sector-neutral `rank`, as a percentile) is used in the residualisation and is reported as a secondary comparison.
  - Nothing is decided on v2, because v2 is not accepted.

## Sample
- **Stocks.** At snapshot date *t*, a stock is in the sample if it is eligible under **both** v1 and v2 (both quant ranks are defined) and its target is defined (tradable at entry; see Targets).
- **Training dates.** All weekly snapshot dates, after the purge (see Walk-forward).
- **Evaluation dates.** Month-end snapshots only: the last weekly snapshot of each calendar month, the same dates the monthly backtests rebalance on.

## Features: set P (price-only), fixed now
These are the raw factors stored in the weekly snapshots, all computed from data up to and including the close of *t* (Phase 1–2 point-in-time rules, covered by the existing leakage tests):

| Group | Features |
|---|---|
| Momentum (6) | `ret_3m`, `ret_6m`, `mom_12_1`, `vol_adj_mom`, `market_relative_6m`, `sector_relative_6m` |
| Technical (8) | `ma_alignment`, `price_vs_sma200`, `adx_trend`, `dist_52w_high`, `rs_vs_nifty_3m`, `rel_volume`, `macd_hist_norm`, `rsi_14` |
| Risk (8) | `volatility_1y`, `beta_1y`, `max_drawdown_1y`, `sharpe_1y`, `sortino_1y`, `var_95`, `gap_risk`, `liquidity` |
| Return (2) | `ret_1m` (short-term reversal; not in either quant model), `ret_12m` |
| Regime (gradient boosting only) | the `regime_rules_v1` label at *t* (bullish / sideways / bearish) and its volatility state (low / normal / high), one-hot encoded |

- **Not features:** fundamentals, sector, market cap and the quant sub-scores. This keeps the features price-only, and it means the ML cannot simply read off the quant score.
- **Regime.** These features are the same for every stock on a date, so they can only act through interactions. This is how "regime-aware" is tested.
- **Transform.** Each stock feature becomes its cross-sectional percentile within the sample at *t* (mid-rank, 0–1).
  - Missing values stay missing for gradient boosting, which handles them natively.
  - Missing values become 0.5 for ridge regression.
- **No feature selection**, before or after results.

## Targets
- **Definition.**
  - `y21`: the total return from the close of the first session after *t* to 21 sessions later, computed by `backtesting.research.factor_ic.forward_returns(tr, dates, 21, lag=1)`.
  - `y63`: the same over 63 sessions, by `forward_returns(tr, dates, 63, lag=1)`.
  - Entry is the backtester's execution session.
  - A stock not tradable at entry has no target.
  - A stock delisted inside the horizon keeps its last price, so its return after delisting is 0, as in the backtester.
- **Fitted target.** The model is fitted to the cross-sectional percentile of the target within the sample at *t*.

## Models: fixed settings, no tuning
| Id | Model | Settings |
|---|---|---|
| **GB** | `sklearn.ensemble.HistGradientBoostingRegressor` | `max_iter=300, learning_rate=0.05, max_depth=3, min_samples_leaf=200, l2_regularization=1.0, max_bins=64, early_stopping=False, random_state=0` |
| **RL** | `sklearn.linear_model.Ridge` on the percentile features (regime features excluded) | `alpha=1.0`, intercept fitted |

- There are four (model, horizon) tests: GB-21, GB-63, RL-21, RL-63.
- **The priority order is fixed now:** GB-21 (primary), then GB-63, then RL-21, then RL-63. If more than one passes, the first in this order is the candidate. The best-looking one is never chosen.
- **Versions.** scikit-learn is added as an optional `ml` dependency, and its exact version is recorded with every run. One run is deterministic given the seed: no subsampling and no early stopping.

## Walk-forward
- **Folds.** Expanding-window training with 6-month test blocks:
  - The first test block starts on 2021-01-01, after 37 months of training data from 2017-12-01, including the 2020 crash.
  - The last block ends at the baseline's last snapshot, 2026-11-20.
  - That gives **12 folds**: 2021 H1 to 2026 H2, where 2026 H2 runs July to 2026-11-20.
- **Retraining.** The model is refitted at the start of each fold on all earlier data and then held fixed for the whole block.
- **Gap (purge).** A training sample at date *d* is used only if its target window closes **before** the fold's first test date, using the rule in `backtesting.research.walk_forward.leakage_safe_train_dates`. In effect:
  - for `y21`, about the last 5 weeks before each test block are dropped;
  - for `y63`, about the last 3 months are dropped.
- **No other information crosses folds**: no scaling fitted on test data, and every transform is cross-sectional within a date.
- **A valid fold** has at least 4 month-end evaluation dates, each with at least 100 sample stocks with a defined target.
  - With the data ending on 2026-11-26, the last fold is expected to be invalid for both horizons, because its later targets fall outside the data.
- **Minimum valid folds: 8 of 12 for a horizon.** With fewer, that horizon's tests are **inconclusive**, which counts as not passing.

## Residualisation (defined now)
At each month-end evaluation date *t*, using the sample stocks with a defined target:
- *p* is the percentile of the ML prediction.
- *q1* is the percentile of v1 `overall`.
- *q2* is the percentile of v2's ranking basis: its sector-neutral rank, so a lower rank gives a higher percentile.

1. **Remove what the quant ranks explain.** Run a cross-sectional OLS with intercept, *p* = a + b₁·*q1* + b₂·*q2* + e. The residual *e* is the part of the ML prediction that neither quant rank explains.
2. **Residual IC at t.** This is the Spearman correlation between *e* and the forward return (`y21` or `y63`, matching the model's horizon).
3. **Also reported, not decisive.**
   - Raw IC of *p*, *q1* and *q2*.
   - The mean Spearman correlation of *p* with *q1* and with *q2*.
   - If the correlation of *p* with *q1* averages above 0.8, the result is flagged *"mostly reproduces the quant score"*.

## Significance (defined now)
- **The series tested.** The test pools the residual IC across all month-end evaluation dates in the **valid** folds of a horizon: one value per month, in time order.
- **t-statistic.** The mean residual IC divided by its Newey–West standard error, using a Bartlett kernel with lag L = ⌈h / 21⌉. That is L = 1 for `y21` and L = 3 for `y63`, because 63-session targets on monthly dates overlap by about 3 months. It is implemented in numpy and unit-tested against a hand-computed case.
- **Pass.** A (model, horizon) passes when **t ≥ 2.0** and its one-sided p-value (normal approximation) is still below 0.05 after a **Holm–Bonferroni** correction across the four tests.

## Combined ranking (defined now)
- **Formula.** *c* = 0.5·*q1* + 0.5·*p*, the equal-weighted average of the two percentiles. The 0.5 is fixed and not tuned.
- **Test period.** One continuous backtest from 2021-01-01 to 2026-11-26. At each month-end signal date, *p* comes from the model of the fold that contains that date.
- **Execution.** The same simulator, costs (`india_delivery_v1`), buffer and caps as the baseline. Cash earns 0%, and there is no overlay.
- **Quant-only comparator.** `v1_top20`, run on the frozen baseline inputs over the same test period.

## Decision rule (applied in code)
ML is **accepted as a candidate** only if **all** of the following hold. Accepted means the combined ranking is versioned and forward-tracked next to v1 and v2. It does not replace any default.

1. **Validity gates.**
   - The leakage tests pass. Features at *t* use only data up to *t*, and every training sample's target window closes before its fold's first test date.
   - **Shuffled-target control.** The full pipeline is re-run for the candidate with each date's targets randomly permuted across stocks (seed 0). It must give |t| < 2 on residual IC. A failed control means leakage or a bug, so the result is invalid.
2. **Folds.** The candidate's horizon has at least 8 valid folds.
3. **Residual IC.** The candidate passes the significance test above.
4. **Most folds.** The top-20 combined portfolio (monthly, equal weight) has a higher total return than `v1_top20` in **more than half** of the valid folds. Each fold's return is measured from the continuous backtests' NAV between the fold's start and end.
5. **Grid median IR.** Over the test period, the median information ratio against the Nifty 50 TRI is **strictly higher** for the combined ranking than for v1. The grid is the 16 configurations: top 10/20/30/50 × monthly/quarterly × equal/inverse-volatility.

**If the rule fails:**
- ML is not accepted, and the result is recorded under Results with every number.
- Nothing is re-run on this history with other features, models, settings, targets or blend weights.
- Any such change is a new pre-registration, validated only on data after the freeze.

**Also reported, not decisive:**
- The ML-only top 20.
- The combined ranking built on v2.
- Results by year and by regime.
- Turnover and cost drag.
- Each fold's residual IC.
- Gradient-boosting feature importance (permutation importance on the test folds).

## Storage and versioning
- **Model version.** `ml_price_v1` is pinned by a hash of this protocol's settings: features, transforms, model class and settings, targets, folds and the scikit-learn version.
- **ML predictions.** Stored per (model version, fold, date, instrument) with the fold's training window. They are written to their own store (`data/ml/ml_price_v1/<hash>/`, and a database table at implementation) and never into the quant snapshots or `quant_scores`.
- **Combined rankings.** Stored separately again (`combined_v1`), with references to the quant config hash and the ML model version they were built from.
- **The dashboard** shows all three side by side and never merges them silently.

## Phase 5b: fundamentals ML (exploratory, outside this decision)
- **Status.** The same machinery may be run with fundamental raw factors added, but every result is labelled **exploratory** and cannot be accepted under this protocol.
- **Requirements before it can be pre-registered for acceptance:**
  - at least 6 years of point-in-time fundamentals;
  - fundamentals for delisted stocks;
  - at least 8 valid folds in which fundamental coverage is at least 50% of the sample.

## Out of scope
- Hyperparameter search.
- Feature selection.
- Alternative targets or horizons.
- Sector-neutral ML targets.
- Tuning the blend weight.
- Any use of data after 2026-11-20.
- Any change to v1, the frozen v2, the baseline or their forward tracking.

---

## Results
*(empty until the implementation runs; appended, never edited above)*

## Deviations
*(none)*
