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

## Results (study run 2026-11-27; code `c584627`; protocol hash `bb6563626318c067`; scikit-learn 1.9.1)
**Where the outputs are.**
- Run with `qa ml-study` (or `python -m workers.jobs.ml_jobs`). Results are in `data/logs/ml_price_v1.json` and research record `ml_price_v1`.
- Predictions are in `data/ml/ml_price_v1/bb6563626318c067/`. Combined rankings are in `data/ml/combined_v1/bb6563626318c067/`, marked `not_accepted`.

**Inputs.**
- The run used the frozen `quant_baseline_v1` inputs, after every digest was checked.
- The dataset has 213,317 stock-weeks on 469 dates (2017-12-01 → 2026-11-20). No target uses a session after 2026-11-20.
- Two runs gave identical results on every decision quantity.

### Residual-IC tests (month-end evaluation dates, the 11 valid folds, 66 months each)
| Test | Residual IC | NW t | one-sided p | Holm p | Raw IC of p (t) | v1 IC (t) | mean ρ(p, q1) | Passes |
|---|---|---|---|---|---|---|---|---|
| **GB-21** (primary) | 0.044 | **3.12** | 0.0009 | 0.004 | 0.049 (3.36) | 0.022 (1.54) | 0.22 | ✓ |
| GB-63 | 0.059 | 2.81 | 0.0024 | 0.007 | 0.073 (4.24) | 0.035 (2.06) | 0.34 | ✓ |
| RL-21 | 0.027 | 1.44 | 0.075 | 0.149 | 0.032 (1.58) | 0.022 (1.54) | 0.37 | ✗ |
| RL-63 | 0.036 | 1.30 | 0.097 | 0.149 | 0.043 (1.64) | 0.035 (2.06) | 0.50 | ✗ |

- **Folds.** Every test had 11 valid folds out of 12. Fold 12 (2026 H2) had too few usable dates, as anticipated above.
- **Candidate.** The candidate, by the fixed order, is **GB-21**.
- **Reproduction flag.** No model "mostly reproduces the quant score": every mean ρ(p, q1) is at most 0.50.
- **Residual IC by fold, GB-21.** −0.014, 0.052, 0.034, 0.085, 0.062, −0.027, 0.127, 0.001, 0.055, 0.081, 0.027 (positive in 9 of 11).

### Decision rule for the candidate GB-21: **NOT ACCEPTED**
| Criterion | Result | |
|---|---|---|
| 1. Validity: purge checks | all four tests pass | ✓ |
| 1. Validity: shuffled-target control (seed 0) | residual-IC t = **−2.03**; the rule requires \|t\| < 2 | **✗** |
| 2. At least 8 valid folds | 11 | ✓ |
| 3. Residual IC: t ≥ 2 and Holm p < 0.05 | t 3.12, Holm p 0.004 | ✓ |
| 4. Combined beats v1 top 20 in more than half the folds | **4 of 11** | **✗** |
| 5. Combined grid median IR strictly above v1's | **0.685 vs 0.710** | **✗** |

**Consequences.**
- ML `ml_price_v1` is **not accepted**. No combined ranking is promoted, and v1 stays the default model.
- Criteria 4 and 5 fail independently of the control, so the verdict does not hinge on the borderline control result.

### Portfolios over the test period (2021-01-01 → 2026-11-26, top 20, monthly, equal weight, after costs; benchmark Nifty 50 TRI)
| Strategy | CAGR | Sharpe | MaxDD | IR | Turnover | Cost drag |
|---|---|---|---|---|---|---|
| **combined_v1** (0.5·q1 + 0.5·p) | 20.2% | 0.73 | −32.2% | 0.54 | 6.6× | 3.5% |
| **v1_top20** (comparator) | 20.8% | 0.70 | −30.9% | 0.53 | 5.4× | 3.0% |
| ML only (reported, not decisive) | 21.1% | 0.74 | −32.2% | 0.57 | 8.0× | 4.4% |
| combined on v2 (secondary) | 24.6% | 0.90 | −29.0% | 0.77 | 6.5× | 3.7% |
| v2_top20 (secondary) | 22.8% | 0.81 | −30.7% | 0.67 | 5.6× | 3.1% |

**By fold, combined vs v1.**

| Fold | Combined | v1 |
|---|---|---|
| 2021 H1 | 45.3% | 46.9% |
| 2021 H2 | 11.2% | 28.5% |
| 2022 H1 | −22.2% | −14.8% |
| 2022 H2 | 19.4% | 14.9% |
| 2023 H1 | 11.8% | 12.6% |
| 2023 H2 | 39.3% | 39.6% |
| 2024 H1 | 21.1% | 15.5% |
| 2024 H2 | 7.4% | −1.3% |
| 2025 H1 | −15.7% | −15.3% |
| 2025 H2 | −2.1% | −1.5% |
| 2026 H1 | 7.1% | 2.0% |

**By calendar year, combined vs v1.**

| Year | Combined | v1 |
|---|---|---|
| 2021 | 61.6% | 88.7% |
| 2022 | −7.2% | −2.2% |
| 2023 | 55.7% | 57.1% |
| 2024 | 30.0% | 14.0% |
| 2025 | −17.4% | −16.6% |
| 2026 (to 26 Nov) | 18.1% | 10.4% |

**By regime, annualised, combined vs v1.**

| Regime | Combined | v1 |
|---|---|---|
| Bearish | 7.1% | −23.8% |
| Bullish | 31.5% | 30.2% |
| Sideways | 8.3% | 30.9% |

**Grid of IR, combined vs v1** (top N × rebalance; equal-weight / inverse-vol where they differ):

| | Monthly | Quarterly |
|---|---|---|
| Top 10 | 0.56 vs 1.09 | 0.69 vs 0.71 |
| Top 20 | 0.54 vs 0.53; 0.47 vs 0.66 | 0.64 vs 0.59; 0.69 vs 0.77 |
| Top 30 | 0.68 vs 0.66; 0.68 vs 0.77 | 0.80 vs 0.52; 0.87 vs 0.71 |
| Top 50 | 0.80 vs 0.73; 0.83 vs 0.85 | 0.98 vs 0.40; 1.04 vs 0.55 |

At top 10, equal weight and inverse-volatility are identical: the 10% position cap forces equal weights.

**Permutation importance, GB-21, mean over the valid test folds.**
- Highest: `sector_relative_6m` 0.0042, `volatility_1y` 0.0028, `ret_1m` 0.0016, `regime_bullish` 0.0014, `dist_52w_high` 0.0011.
- Close to zero or negative: `var_95`, `macd_hist_norm`, `beta_1y`, `mom_12_1`.

### What this means
- **What the ML found.** The gradient-boosting model finds information that neither quant rank contains, in IC terms: residual IC t 3.1 at 21 days and 2.8 at 63 days, both significant after the Holm correction. It is not a copy of the quant score: ρ(p, q1) is only 0.22.
- **Why that isn't enough.** The fixed 50/50 blend does **not** turn this into better top-20 portfolios. Combined lost to v1 in 7 of 11 folds, and its grid median IR is lower.
- **Not grounds for promotion.** The ML-only and v2-combined results look better, but they are reported only. Under the rule, standalone promise is not grounds for promotion.
- **Post-hoc observations, not used for any decision.**
  - The grid suggests the ML information is spread across the cross-section rather than concentrated in the top names: combined does better at top 30/50 and quarterly, and worse at top 10.
  - The combined portfolio did far better in bearish regimes and worse in sideways ones.
  - Both observations are hypotheses for a *new* pre-registration, testable only on data after the freeze.
- **No re-runs on this history.** Nothing is re-run here with other features, models, settings, blend weights or seeds.

## Deviations and clarifications (recorded; none changes a decision quantity)
1. **Feature percentiles are taken among the eligible-in-both stocks at *t*,** not among those with a defined target.
   - Whether a target is defined depends on trading after *t*, so it must not enter a feature.
   - The fitted target and every evaluation percentile (p, q1, q2, and the residual IC) use the target-defined sample, as registered.
   - The combined backtest trades all eligible-in-both stocks; requiring a target there would be look-ahead.
2. **Predictions are made on every weekly test date,** not only month-ends.
   - The backtest needs signals on the first test snapshot (2021-01-01) and on the quarterly grid dates.
   - Evaluation uses month-end dates only, as registered.
3. **Storage.** The parquet stores under `data/ml/` are the system of record for now. A database table is deferred until predictions are served by the API.
4. **Reporting bug, fixed before this write-up.** The by-year and by-regime breakdowns were missing from the first run, because of a key-name bug. The fix re-ran the whole study, and every decision quantity was identical.
5. **BLAS pinned to one thread** (`OPENBLAS_NUM_THREADS=1`), because per-thread buffers exhausted memory. Results do not depend on it.
6. **Protocol flaw: a single-seed control.**
   - Under a true null, a single permuted run reaches |t| ≥ 2 about 5% of the time, so one seed is a noisy gate.
   - A **post-hoc diagnostic** re-ran the control with seeds 1–10 (`data/logs/ml_price_v1_control_diagnostic.json`; `workers/jobs/ml_control_diagnostic.py`). It is not used for any decision.
     - Mean t was −0.57 (sd 0.93), and 1 of 10 runs reached |t| ≥ 2 (seed 6, −2.21).
     - No run was strongly positive, which is what leakage would produce.
   - **Unexplained.** 10 of the 11 control runs (seed 0 and seeds 1–10) are negative. That is unusual (sign test p ≈ 0.01), because a per-date permutation gives zero expected IC.
   - **Next step.** This should be investigated before the next ML pre-registration. That pre-registration should use a multi-seed control: for example, 20 seeds, with the mean t's confidence interval required to contain 0.
