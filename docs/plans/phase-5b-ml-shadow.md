# Phase 5b: ml_price_v1 shadow forward-tracking

> **Status: REGISTERED 2026-11-30, before the shadow model is fitted and before any shadow prediction exists.** Everything below is fixed now. Results are appended under "Results" without editing the sections above. Any later change is listed under "Deviations" with the reason.

## Why
Phase 5a (`docs/plans/phase-5-ml-preregistration.md`) found that `ml_price_v1` GB-21 carries information beyond v1 and v2: its residual IC t was 3.12, with Holm p 0.004. But the pre-registered combined ranking did not produce better portfolios. It beat v1 top 20 in only 4 of 11 folds, and its grid median IR was 0.685 against 0.710 for v1. The verdict was **NOT ACCEPTED**.

> A model that discovers a genuine predictive signal but cannot convert it into a better investment strategy is a research finding, not a production model.

The 2017–2026 history has been used. The only honest way to learn more is to watch the frozen model on data it has never seen. That is all this phase does.

## Roles

| Model | Status |
|---|---|
| `multi_factor_v1` | Default production model. Shown in the API and dashboard. |
| `multi_factor_v2` | Shadow tracking (scored nightly; forward reviews 2027-05-27 and 2027-11-27). |
| `multi_factor_v2` + bear overlay | Shadow tracking (a portfolio rule on the v2 score). |
| `ml_price_v1` | **Shadow tracking only.** Never promoted on this evidence, whatever the early numbers show. |

## Rules
- **No promotion.** No shadow result, however good, changes the default model or any ranking. Using the shadow evidence in a model requires a new pre-registration, and that is on hold until the shuffled-control investigation is finished.
- **No retraining, tuning or feature changes.** The shadow model is fitted **once**, at the freeze below, and then only used for prediction. A different fit, feature, parameter or blend is a new model version.
- **Out of production.** Shadow predictions are written only to their own store under `data/ml/shadow/`. Nothing is written to `scoring_runs`, `quant_scores`, the snapshot store, the API or the dashboard rankings.
- **v1, the frozen v2, the baseline and their forward tracking are untouched.** The shadow scorer only reads the nightly v1 and v2 runs. It refuses to run if their config hashes differ from the ones the baseline pins (v1 `335901e7af9b892f`, v2 `c4838b4baae93a30`).

## The frozen shadow model
- **Heads.**
  - **GB-21** is the `ml_price_v1` score. It was the Phase 5a candidate, and the ML percentile, ML rank and top 20 come from it.
  - **GB-63** is tracked only for the 63-day residual IC.
  - The ridge heads failed the IC test and are not tracked.
- **Settings.** The heads use exactly the Phase 5a protocol: features, transform, targets, `HistGradientBoostingRegressor` parameters, and the protocol hash `bb6563626318c067`.
- **Training data.** The frozen `quant_baseline_v1` inputs and snapshots, checked against the baseline lock before fitting.
- **Training dates.** The Phase 5a walk-forward rule applied to a block that starts on 2026-11-21, the day after the data cutoff. Each head is refitted at the block start on every earlier snapshot date whose target window closes on or before 2026-11-20. This is `purged_train_dates` with a fold starting 2026-11-21.
- **Freezing.** Each head is fitted once, pickled, and fingerprinted in `config/ml/ml_price_v1_shadow.lock.json`, which is committed. The lock records:
  - the protocol hash and the sklearn, numpy and Python versions;
  - the training dates and row counts;
  - each model file's SHA-256;
  - a digest of each head's predictions on a reference frame (the 2026-11-20 frame of the frozen data).
- **Commands.**
  - `qa ml-shadow freeze` writes the lock. It refuses to overwrite one, and it fits every head twice, which must give identical results.
  - `qa ml-shadow verify` refits from the frozen inputs and requires the reference predictions to be bit-identical. It also checks that the stored model files still match.

## Nightly scoring
- **When.** The step runs after the nightly v1 and v2 runs, as the last step of the EOD pipeline. It is listed as `shadow_models` in `config/universe.yaml`.
- **Command.** `qa ml-shadow score [--as-of]` runs the same step by hand.
- **Inputs.** The nightly NIFTY_500 runs of v1 and v2 for the same date. Their stored raw factor values are the features, v1 `overall` gives `q1`, v2 `rank` gives `q2`, and the regime is the one the v1 run recorded.
- **Features.** Built by the Phase 5a code (`backtesting.ml.dataset.date_frame`): the eligible-in-both stocks, mid-rank percentiles at *t*, and the regime one-hots.
- **Output.** One file per date: `data/ml/shadow/ml_price_v1/<shadow id>/<date>.parquet`. Each row is one stock in either run, with:
  - v1 and v2 eligibility, score and rank;
  - whether the stock is in the trade set;
  - the features;
  - `pred_21` and `pred_63`;
  - `ml`, the percentile of `pred_21` in the trade set;
  - `ml_rank`;
  - `combined`, which is 0.5 `q1` + 0.5 `ml`, the Phase 5a blend, kept for research only.
- **Rewrites.** A date already in the store is only rewritten if the new content is identical. Otherwise the step refuses.
- **Known difference from Phase 5a.** The model was trained on the weekly LIQUID_500 snapshots and is scored on the nightly NIFTY_500 runs. The two universes overlap heavily, but the percentile features are computed within a slightly different cross-section. This is recorded rather than "fixed": the nightly runs are what any real use would see.

## What is tracked (`qa ml-shadow report`)
All metrics are computed from the shadow store and post-freeze market data only. Every number is descriptive: there is no pass or fail, and no number triggers anything.

1. **Residual IC at 21 and 63 days.**
   - **Pairing.** GB-21 is evaluated against `y21` and GB-63 against `y63`, the same pairing as in Phase 5a.
   - **Return windows.** `y` is `forward_returns(tr, dates, h, lag=1)` on live total-return prices.
   - **Calculation.** On each date whose window has closed and that has at least 100 trade-set stocks with a defined `y`:
     - `p`, `q1` and `q2` are mid-rank percentiles within that sample;
     - `e` is the residual of an OLS of `p` on 1, `q1` and `q2`;
     - the residual IC is Spearman(`e`, `y`).
   - **Primary series.** Month-end dates, with a pooled mean and a Newey-West t using L = ceil(h/21).
   - **Supplementary series.** Weekly (last scored date of each week), report only. Overlapping 21- and 63-day windows are not independent, so its t is not comparable with the month-end t.
   - **Also reported.** Raw IC of `p`, `q1` and `q2`, and the residual IC by regime.
2. **Prediction stability.**
   - Spearman of `pred_21` between consecutive scored dates, and between consecutive month-end dates, over the stocks in both trade sets.
   - Retention of the ML top 20 between consecutive month-end dates.
3. **Rank correlation and overlap with the quant models.**
   - Per date, Spearman(`ml`, `q1`) and Spearman(`ml`, `q2`).
   - The overlap of the ML top 20 with the v1 top 20 and the v2 top 20.
4. **Research portfolios.**
   - **Strategies:** `ml_top20`, `combined_top20`, `v1_top20`, `v2_top20` and `v2_top20_bear`.
   - **Data:** each is built from the nightly runs stored with the shadow predictions.
   - **Construction:** they use the baseline's specs, the `india_delivery_v1` costs, ₹1 crore of capital and a cash rate of 0.
   - **Rebalancing:** monthly, starting at the first shadow date.
   - **Comparison:** CAGR, volatility, Sharpe, maximum drawdown and IR against the Nifty 50 TRI, plus month-by-month returns.
   - These portfolios are for research. They are not the forward review of v1 and v2, and they do not replace it.

## Reviews
- Reviews fall on the v2 forward-review dates, **2027-05-27** and **2027-11-27**, and are appended under Results.
- With one month-end date per month, six months gives at most about 5 usable 21-day dates. The t-statistics will be noisy, and the report states the number of dates alongside every t.

## Not in this phase
- A new ML version, a different blend, or different portfolio sizes or rebalancing. These are on hold until the shuffled-control investigation is finished, and then need a new pre-registration validated only on post-freeze data.
- Any change to the Phase 5a results or criteria.
- Showing ML in the API or dashboard rankings.

## As built (2026-11-30)
- **Freeze.**
  - **Shadow id:** `f238d1855480dad5`; protocol hash `bb6563626318c067`; sklearn 1.9.1, numpy 2.5.5, pandas 3.1.1, Python 3.13.9.
  - **Training sets:**
    - GB-21: 210,812 rows on 464 snapshot dates, 2017-12-01 → 2026-10-16. The 2026-10-23 window would close after the cutoff.
    - GB-63: 206,312 rows on 455 dates, 2017-12-01 → 2026-08-14.
  - **Determinism:** the two fits were identical. `qa ml-shadow verify` passes: the refit's reference predictions are bit-identical, and the stored files match the lock.
  - **Storage:** the model files are in `data/ml/shadow/ml_price_v1/models/` (local, like every store under `data/`). They can always be rebuilt from the frozen baseline inputs, and `verify` proves the rebuild is identical.
- **First shadow date: 2026-11-26.**
  - This is the first post-freeze date with both nightly v1 and v2 runs; none exist for 23–25 Nov.
  - Nightly runs for past dates were **not** backfilled, since that would add production v1/v2 runs.
  - 486 stocks were in the trade set; the regime was bullish with high volatility.
- **Input-path check, 2026-11-26.** The nightly v1 run's stored raw factors were compared with the LIQUID_500 snapshot of the same date, over the 386 stocks in both:
  - 23 of the 24 features are **bit-identical**.
  - `sector_relative_6m` differs (max 0.23), because it is measured against sector peers within each universe.
  - The two universes share **386 of about 500** stocks. That is less overlap than "heavily" suggests; see deviation 1.
- **Benchmark.** The research portfolios use the research context's rule: the first preferred benchmark that covers the window to within 10 days. The Nifty 50 TRI comes from manual downloads and currently ends on 2026-11-25. The report states the benchmark's last date. Keep the TRI updated (`docs/guides/data-downloads.md`) or the portfolios fall back to the price index.
- **Code smoke test.** The report was exercised on a temporary store built from 2025 snapshots, which are **in-sample** for the model, so the numbers mean nothing and were not kept. It confirmed that every path runs: IC tables, Newey-West t, stability, agreement, and the five portfolios.
- **Nightly pipeline.**
  - `shadow_models: [ml_price_v1]` adds `qa.ml_shadow_score` after the tracked models in the Celery chain.
  - The worker image now copies `backtesting` and installs the `ml` extra. It previously had neither, so the shadow step could not have run in Docker.
- **Tests.** `tests/unit/test_ml_shadow.py` checks:
  - the cutoff purge;
  - the trade set, ML percentile, ranking and blend;
  - that the per-date metrics equal the Phase 5a `evaluate_dates` exactly;
  - the stability, agreement and IC tables;
  - that the store never overwrites a date.

## Results
*(none yet: the first review is due 2027-05-27)*

## Deviations
1. **Universe overlap.** The plan says the two universes "overlap heavily". On 2026-11-26 they share 386 of about 500 stocks. The tracked quantities are unchanged. The difference stays a known limitation of comparing shadow numbers with Phase 5a, and any future pre-registration should choose one universe for both training and scoring.
2. **Catch-up for missed nights (2026-12-21, before any review).** The pipeline used to score only the latest session, so a night the machine was off left a permanent gap. `qa.eod_pipeline` now ends with `workers/jobs/catch_up.py`, which scores each missing session of the tracked models and then the shadow, oldest first. It never goes before a model's first run, never scores a session whose bhavcopy is not loaded, and looks back at most 14 days. A late run is point-in-time on its `as_of` date like a nightly one; its real run time is in `scoring_runs.started_at`, so reviews can tell late runs apart. Nothing about the models, features or tracked quantities changes.
3. **Late scoring of 27 Nov to 21 Dec 2026 (run on 2026-12-23, before any review).** The database holds no nightly run after 26 Nov; the project has since moved to a new main machine. At the owner's request, the 17 missed sessions were scored once for v1, v2 and the shadow, going past deviation 2's 14-day limit this one time. The limit is unchanged for normal runs.
   - **Label.** Every run now stores `scored_late` in its diagnostics, and shadow dates store it in their metadata. A run is late if it started after the next weekday's 09:15 IST market open. The shadow report lists `late_dates`. These 17 dates are all late: **they are not forward predictions, and reviews must show results with and without them.**
   - **Inputs.** Prices, index levels and corporate actions were loaded on 22 and 23 Dec. Only data dated on or before each session was used. Fundamentals and index members are the ones stored in late November, because the weekly refreshes did not run either.
   - **Earlier records.** The runs up to 26 Nov were not changed or labelled. By the same rule, the v2 run for 26 Nov was also late: it started on 27 Nov at 13:37 IST. The shadow record for that date uses it and was itself created on 30 Nov.
   - **Cause of a data gap found on the way.** `daily_eod` refreshed only 15 days of index prices whatever the catch-up length, which left 27 Nov to 4 Dec empty. It now covers the whole catch-up window.
4. **Nightly run on the new main machine, and an index backup source (2026-12-23, before any review).** Windows Task Scheduler now runs the same steps through `workers/jobs/nightly.py`. The nightly record resumes with 22 Dec, scored on 23 Dec at 08:56 IST, before the market opened, so it is on time. yfinance had not published the 22 Dec index close by then, so NSE's own daily index file now fills any close yfinance is missing (`data_engine/providers/nse_indices.py`). The two sources agreed exactly on the four sessions compared (26 Nov, 4, 18 and 21 Dec). The models, features and tracked quantities are unchanged.
   - Company results and the index member list were refreshed on 23 Dec, after the 22 Dec run. Scores up to 22 Dec use the late-November versions.
