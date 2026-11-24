# Phase 4 plan: Quant Strategy Research Framework

> Status: **in progress** on branch `phase-4/backtesting`. Baseline is preserved as tag `quant-engine-v1.0-baseline` (branch `phase-2/quant-engine-baseline`).

## Context
Phases 1–2 produced a working engine that scores the Nifty 500 every day. Its six-factor weights (Quality 25 / Momentum 20 / Technical 15 / Growth 15 / Valuation 10 / Risk 15) are **hypotheses**. Phase 4 answers the question that decides whether this is a real quant platform:

> Does the model identify stocks that outperform their benchmarks on a risk-adjusted basis, using only information available at the time?

Phase 4 runs before Phase 3 (dashboard): there's no point building a UI around unvalidated scores.

**Guiding rule: do not optimise weights to maximise historical returns.** The objective is weights and strategies that stay robust across market regimes and unseen periods. No target CAGR or Sharpe is set, because that would encourage overfitting.

Decisions already made:
- **Universe:** survivorship-free. Download the full NSE bhavcopy history (all listed stocks, ~10 years) and take the liquidity-ranked top 500 on each date.
- **Fundamental history:** accept the short window (yfinance from about 2022). Fundamental strategies are flagged as short-sample; price-based ones run over 10 years.
- **Scope:** backtester, factor research (IC), walk-forward validation, and API / DB / CLI.

## Architecture
```
Historical PIT data      prices (all NSE stocks) · fundamentals · corporate actions · historical universe
        ↓
Historical score engine  recompute factors + sub-scores on each snapshot date using only data available then
        ↓
Strategy engine          selection & ranking (score column, top-N, filters, buffers)
        ↓
Portfolio engine         position sizing (equal / inverse-vol), sector & liquidity caps
        ↓
Execution simulator      next-session execution · rebalancing · Indian costs · slippage · delistings
        ↓
Performance & validation CAGR · Sharpe · Sortino · drawdown · alpha · IR · turnover · IC · walk-forward
```
`backtesting/` is a pure package, like `quant_engine`: no DB and no HTTP.

## Implementation order (as recommended)

### Step 0: Historical point-in-time data (the prerequisite)
1. **`qa backfill-bhavcopy --years 10`** loads every EQ/BE stock for every session. It runs chronologically, is resumable and caches raw files.
   - **ISIN continuity:** Indian ISINs change on face-value splits, so a new table `instrument_aliases` (isin → instrument_id) is used.
   - An unknown ISIN is linked to an existing instrument when the symbol continues. NSE's `symbolchange.csv` maps renamed symbols.
   - Stocks absent from today's equity list become `status='delisted'` instruments, so they stay in history.
2. **Corporate actions from NSE itself.** NSE adjusts `PREVCLOSE` on ex-dates, so `implied factor = prev_close(t) / close(t−1)`. A deviation above 1% becomes a `price` adjustment factor (source `bhavcopy_implied`).
   - This covers splits, bonuses, rights **and demergers**. Acceptance test: the VEDL, HEGAM, TRENT and POLICYBZR price-jump warnings disappear.
   - yfinance splits are used only outside bhavcopy coverage, so nothing is double-counted. Dividends still come from yfinance (for the total-return series).
3. **Historical universe `LIQUID_500`.** On each date, take the top 500 stocks by 126-session median traded value, requiring at least 252 sessions of history and a price on that date. Delisted stocks are included.
   - This is survivorship-free, but it is **an approximation of the Nifty 500, not its true membership**. That isn't freely available, so it's labelled as such in reports.
   - Sector coverage is extended with NSE's `ind_niftytotalmarket_list.csv` (~750 stocks). Unknown sectors fall back to universe-wide normalisation.
4. **Benchmarks.** Try Nifty 50 TRI and Nifty 500 TRI from niftyindices.com. If they can't be obtained, use the price indices, flagged as "price index – excludes dividends (~1.2–1.5%/yr)".
   - Also compute an equal-weight `LIQUID_500` total-return benchmark (the "market" baseline).
5. **Historical score snapshots: `qa score-history --freq W`.**
   - Compute the factor matrix and sub-scores every Friday (about 520 dates over 10 years) and store them as scoring runs (`mode=historical`, universe `LIQUID_500`).
   - Runs in parallel over date chunks (4 workers), skips dates already scored with the same config hash, and uses COPY for factor writes. Database writes are currently ~55 s of the 95 s nightly run.
   - One snapshot set serves weekly, monthly and quarterly rebalancing.

### Step 1: Backtesting engine and portfolio simulator
- **Strategy spec** (`config/strategies/*.yaml`, versioned and hashed):
  - selector: score column or factor, plus direction
  - `top_n`, weighting (`equal` | `inverse_vol`), rebalance (`W` | `M` | `Q`)
  - holding buffer (keep a holding while rank ≤ 1.5 × N), max sector weight, optional pre-filters
- **Simulator.** Weight-based daily simulation on total-return series:
  - **Execution:** the signal uses the close on the snapshot date, and trades execute at the next session's close.
  - **Capital and liquidity:** initial capital is configurable (default ₹1 crore). A position may not exceed 5% of its 20-day ADV; the excess stays in cash.
  - **Delisting:** an instrument whose series ends is exited at its last price and logged.
  - **Suspension:** the price is carried forward (zero return).
- **Indian delivery cost model** (`config/costs/india_delivery_v1.yaml`, versioned):
  - STT 0.1% on both sides; stamp duty 0.015% on buys; NSE transaction charge ~0.00297%; SEBI fee 0.0001%; GST 18% on brokerage + exchange + SEBI fees.
  - Brokerage is configurable (default 0).
  - **Slippage** = base 5 bps + σ_daily × √(trade value / ADV), a square-root impact model.
- **Metrics:**
  - Return and risk: CAGR, volatility, Sharpe, Sortino, max drawdown, Calmar.
  - Trading: win rate (% of profitable position stints), profit factor (gross profit / gross loss), annual turnover, total costs.
  - Relative to benchmark: CAPM alpha and beta, information ratio, tracking error, monthly hit rate.
  - Breakdowns: per year and **per regime** (bull / bear / sideways, high / low vol).
- **Strategies, in the order you gave:**
  1. Current multi-factor (`multi_factor_v1`)
  2. Quality only
  3. Momentum only
  4. Growth only
  5. Value only
  6. Equal-weight factors
  7. Optimised multi-factor (walk-forward only, see Step 3)
  - Also: low volatility, the **basic filter screener** baseline (the doc's ROE / growth / D/E / market-cap filters, which tests the MVP question), equal-weight universe, Nifty 50 and Nifty 500.
- **Experiment grid:** rebalance {W, M, Q} × top-N {10, 20, 30, 50} × weighting {equal, inverse_vol}, with **monthly / top-20 / equal weight as the headline configuration**. All results are side by side in a comparison table.

### Step 2: Factor research on the existing six-factor model
- **Rank IC:** Spearman correlation between factor or sub-score and forward return at horizons 5, 21 and 63 sessions. Report mean, standard deviation, ICIR, t-statistic and % positive months for every factor and the six sub-scores.
- **Quintile portfolios:** Q5−Q1 spread and monotonicity.
- **Robustness:** IC by year and by regime; sector-neutral IC (within-sector ranks).
- **Factor contribution:** drop-one analysis (overall-score IC and backtest with each sub-score removed) and the correlation matrix between sub-scores.
- **Financial-sector concentration:** sector weights of the top-N portfolios over time, and the overall score with versus without sector neutralisation. This investigates the 7-of-15 financials observation.

### Step 3: Walk-forward and out-of-sample validation
- Rolling windows: train 36 months / test 12 months, stepping 12 months. Shorter windows are used for fundamental composites because data starts in about 2022; this is flagged as small-sample.
- **Candidate weightings** (no free optimisation):
  - doc weights (fixed)
  - equal weights
  - **robust IC-weighted**: weights ∝ positive trailing ICIR, clipped at 0, capped at 35%, **shrunk 50% toward equal weights**, estimated on the train window only
- Every candidate is evaluated only on the test windows that follow. Out-of-sample segments are concatenated, and the doc weights and equal weights are compared on identical periods.
- **Stability:** dispersion of OOS results across windows and regimes, and weight turnover between windows. A weighting that only wins in one regime is reported as fragile.
- A test asserts that the weights chosen for a window use no data from that window or later.

### Step 4: API, DB storage and CLI
- **Migration 0002:** `instrument_aliases`, `backtest_runs` (spec, spec hash, cost-model version, dataset fingerprint, git commit, metrics, data-quality report), `backtest_nav`, `backtest_holdings`, `backtest_trades`, `research_runs` (IC / walk-forward results).
- **API:**
  - `GET /api/v1/strategies`
  - `POST /api/v1/backtests/run`, `GET /api/v1/backtests`, `GET /api/v1/backtests/{id}` (plus `/trades`)
  - `GET /api/v1/backtests/compare?ids=`
  - `GET /api/v1/research/factor-ic`, `GET /api/v1/research/walk-forward`
- **CLI:** `qa backfill-bhavcopy`, `qa score-history`, `qa backtest`, `qa backtest-grid`, `qa factor-research`, `qa walk-forward`.

### Step 5: Historical bias correction (continues after the framework works)
- **Actual filing dates.** Attempt NSE's corporate financial-results feed, which carries broadcast timestamps. Matched rows get `pit_quality='reported'`. Estimated dates are never presented as verified.
- **Missing 5-year metrics** stay explicitly missing. Coverage per factor and per date is reported in every backtest.

## Data-quality classification (on every report)
Each backtest and research run carries a data-quality section:
- universe method (LIQUID_500 proxy versus current constituents)
- benchmark type (TRI or price index)
- share of fundamentals with estimated rather than reported dates
- fundamental coverage over the period
- corporate-action reconciliation status
- open data-quality issues

A result is labelled **exploratory** while any of these holds: it uses current constituents, it relies on estimated filing dates for fundamental factors, or it uses a fundamental sample shorter than 3 years.

## Acceptance criteria
- [ ] All strategies reproduce exactly from a fixed dataset, model version, strategy spec and cost model (fingerprints stored).
- [ ] Historical calculations respect information-availability dates (PIT tests extended to the snapshot and backtest layers).
- [ ] Corporate actions are correctly reflected in returns (demerger warnings resolved; split / bonus tests).
- [ ] Transaction costs and slippage are included and reported.
- [ ] Benchmark comparison works.
- [ ] Factor contribution is measurable (IC, quintiles, drop-one).
- [ ] Out-of-sample results are available.
- [ ] Walk-forward validation works.
- [ ] Reports identify data-quality limitations.
- [ ] Strategy results can be compared side by side.

## Verification
- **Unit tests:** cost model arithmetic; a hand-computed 2-asset simulation (drift, rebalance, costs, delisting); metrics on known series; IC = 1 on perfectly ordered data; walk-forward no-look-ahead; implied corporate-action factors; ISIN linking; LIQUID_500 selection.
- **Integration test:** synthetic history → score-history → backtest → API compare.
- **Real data:** bhavcopy backfill, demerger reconciliation check, weekly snapshots, the strategy grid, IC report and walk-forward report. The results get summarised in this file's "As built" section.
