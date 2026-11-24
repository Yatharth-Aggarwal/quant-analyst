# Backtesting & validation methodology (Phase 4)

This page covers how strategy results are produced and what they can and cannot claim. Code is in `backtesting/` (pure) and `workers/jobs/backtest_jobs.py` (orchestration). The plan is in [`docs/plans/phase-4-backtesting.md`](../plans/phase-4-backtesting.md).

**Principle:** we are looking for *robust* behaviour across regimes and unseen periods, not the highest historical return. No CAGR or Sharpe target exists, and weights are never fitted to the period they are evaluated on.

## 1. Data used by a backtest

| Input | Source / method | Known limitation |
|---|---|---|
| Prices | NSE bhavcopy for **every** EQ/BE/BZ stock since Nov 2016 (~1.5M+ rows) | yfinance only fills days without an official file |
| Instrument identity | ISIN aliases (ISINs change on face-value splits) + NSE `symbolchange.csv` | Symbol renames missing from NSE's file become separate instruments |
| Delisted stocks | Kept as `inactive` instruments with their full history | — |
| Splits / bonuses | yfinance for stocks listed today. **Gap inference** for everything else: an overnight open/prev-close gap ≥ 25% matching a standard ratio | Small bonuses (e.g. 1:10, a 9% gap) can't be inferred for delisted stocks |
| Demergers | Gap inference: any other overnight gap ≤ −35% is treated as value-preserving (ratio = prev close / open) | Approximation: assumes the demerged entity's value equals the drop |
| Dividends | yfinance (raw per-share) → total-return series | Unavailable for delisted stocks (their total returns are understated) |
| Universe | **LIQUID_500**: on each date, the top 500 by 126-session median traded value, among stocks with ≥ 252 sessions and a trade that day | A survivorship-free *proxy*, not true historical Nifty 500 membership |
| Scores | Weekly historical snapshots recomputed with `multi_factor_v1`, using only data available on each date | Sector classification is today's |
| Fundamentals | yfinance statements, publication date **estimated** (period end + 45/60 days) | ~4–5 years only; growth needs 3-year CAGRs, so it exists only from mid-2025 |
| Benchmark | Nifty 50 TRI if imported (`qa import-benchmark`), otherwise the Nifty 50 **price** index | The price index excludes dividends (~1.2–1.5%/yr) |

Why gap inference? NSE does **not** adjust `PREVCLOSE` on ex-dates in either bhavcopy format. For example, HDFCBANK's 2019 split shows a previous close of 2,187.75 against a close of 1,101.05, so NSE files alone can't provide adjustment factors. Daily price bands make overnight gaps of this size essentially impossible without a corporate action. Genuine crashes usually happen *intraday* after a normal open (e.g. POLICYBZR on 24 Sep 2026) and are left untouched. Every inferred event is stored with `source='inferred_gap'`.

## 2. Simulation

- **Timing:** a snapshot dated *s* uses closes up to *s*. Trades execute at the **next session's close**. Daily returns accrue to the weights held at the previous close.
- **Rebalancing:** weekly (every snapshot), monthly (last snapshot of the month) or quarterly.
- **Selection:**
  - Rank the eligible names by the strategy signal and take the top N.
  - A **holding buffer** keeps an existing position while its rank is ≤ 1.5 × N.
  - A name must have traded on the execution day.
- **Weighting:** equal or inverse volatility (60-session daily vol), then three caps:
  - per position: 10%
  - per sector: 35%
  - liquidity: each position ≤ 5% of 20-day ADV at the current NAV
  - Weight that can't be placed stays in **cash**.
- **Costs** (`config/costs/india_delivery_v1.yaml`, versioned):
  - STT 0.1% buy and sell; stamp duty 0.015% on buys; NSE transaction charge 0.00297%; SEBI fee 0.0001%; GST 18% on (brokerage + exchange + SEBI); brokerage default 0.
  - **Slippage** per order = 5 bps + 1.0 × daily vol × √(order value / ADV20), capped at 2%.
- **Corporate events:** a holding whose series ends (delisting) is sold at its last price, with costs. A gap inside a live series (suspension) carries the price forward.
- **Capital:** ₹1 crore by default. It only affects the liquidity cap and the impact cost.

## 3. Metrics

- **Return and risk:** CAGR, total return, annualised volatility, Sharpe and Sortino (risk-free rate 6.5%), max drawdown and its duration, Calmar, % positive months.
- **Relative to benchmark:** CAPM alpha and beta, information ratio, tracking error, up/down capture, monthly hit rate.
- **Trading:** win rate (% of closed position stints with positive P&L after costs), profit factor (gross profit / gross loss), annual one-way turnover, cost drag per year, delisted exits.
- **Breakdowns:** calendar years (with benchmark and excess) and **market regimes** (deterministic bull / bear / sideways labels at each snapshot).

## 4. Factor research
`qa factor-research` computes, for every scored factor, the six sub-scores and the overall score:
- **Rank IC:**
  - Spearman correlation with the forward return at horizons of 5, 21 and 63 sessions, using the same entry timing as the simulator.
  - ICs are **sign-aligned**, so positive always means "works in the direction the model assumes".
  - Reported: mean, std, ICIR, % positive dates, and a t-statistic computed on **non-overlapping** dates.
  - Also broken down by year and by regime, plus a **sector-neutral** variant (within-sector ranks).
- **Quintile spreads:** monthly Q5 − Q1 mean forward return, its t-stat and % positive, plus monotonicity.
- **Drop-one attribution:** the overall-score IC when each sub-score is removed (weights renormalised).
- **Sub-score correlation:** the average cross-sectional rank correlation between sub-scores.
- **Sector concentration:** average sector weights of the multi-factor top 20 versus the universe, and the financials weight by year.

## 5. Walk-forward validation
`qa walk-forward --variant price_only|full`
- **Windows:**
  - Rolling train/test windows: 36/12 months for price-only (about 9 years of data); 12/6 months for the full six-factor model (its fundamental history is short, so it is flagged `small_sample`).
  - Candidates are **doc weights**, **equal weights**, and **`ic_robust`**.
  - Only `ic_robust` is "optimised": weights ∝ positive train-window ICIR, capped at 35%, then **shrunk 50% toward equal**. A sub-score with negative ICIR receives only its shrinkage share.
- **Label-leakage guard:** a training IC observation is used only if its forward-return window closes before the test window starts. A unit test asserts this.
- **Out-of-sample run:** each candidate is simulated continuously over the concatenated test windows, with identical dates, costs and universe.
- **Stability report:** mean and std of per-window excess return, the worst window, % of windows beating the benchmark, % beating the doc weights, and the weight path over time.

## 6. Reproducibility
Every stored backtest (`backtest_runs`) records:
- the strategy spec and its hash
- the cost model and its hash
- the snapshot manifest (universe, model version, config hash, digest of files)
- the price dataset fingerprint (row count, date range, latest ingestion, action and factor counts)
- the git commit (with `-dirty` if there are uncommitted changes)

Re-running with the same inputs gives identical results; an integration test checks this.

## 7. Data-quality classification
Every result carries a `data_quality` block. A result is **exploratory** when it uses fundamental signals with *estimated* publication dates, or a fundamental sample shorter than 3 calendar years. The block also states:
- the universe method
- the benchmark type
- fundamental coverage by year
- corporate-action sources
- open price-jump issues

Exploratory results are research leads, not evidence.
