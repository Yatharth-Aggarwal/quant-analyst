# Phase 4 plan: Quant Strategy Research Framework

> Status: **framework built, first results in** (2026-11-24) on branch `phase-4/backtesting`. See "As built" at the end. Baseline is preserved as tag `quant-engine-v1.0-baseline` (branch `phase-2/quant-engine-baseline`).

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
- **Actual filing dates.** Imported from NSE's financial-results and Integrated Filing exports, which carry broadcast timestamps. Matched rows get `pit_quality='reported'`. Estimated dates are never presented as verified.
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

---

## As built: results (re-run 2026-11-26 on actual filing dates and the TRI benchmark)

All numbers come from `python -m workers.jobs.phase4_report --grid` (report: `data/logs/phase4_report.json`, code `1de39d2`). Every run is stored in `backtest_runs` / `research_runs`.
- **Headline configuration:** monthly rebalancing, top 20, equal weight, `india_delivery_v1` costs.
- **Benchmark:** the **Nifty 50 Total Return Index**, which includes dividends.
- **Fairer comparison:** the **equal-weight LIQUID_500 universe**, because it has the same stock pool.
- **First run:** the results of 2026-11-24 (estimated filing dates, price-index benchmark) are kept in `data/logs/phase4_report_v1_estimated_dates_price_bench.json`. What changed is summarised [below](#what-changed-since-the-first-run-2026-11-24).

### Data built for Phase 4
| Item | Result |
|---|---|
| Survivorship-free price history | NSE bhavcopy, 2016-11-23 → 2026-11-23, ~3.4M+ rows, 3,700+ instruments (470 later-delisted kept as `inactive`) |
| ISIN / symbol continuity | 744 historical ISIN links (face-value-split ISIN changes, NSE symbol changes) |
| Corporate actions | 522 yfinance splits + 527 inferred splits/bonuses + 121 inferred demergers; 11 bad-tick pairs flagged instead of adjusted |
| The 4 flagged drops | **VEDL** (30 Apr 2026) and **HEGAM** (7 Sep 2026): demergers, now adjusted. **TRENT**: a yfinance artefact, gone with official data. **POLICYBZR** (24 Sep 2026): a genuine −36% intraday move, correctly kept |
| Special sessions | Muhurat 2019-10-27 and 2020-11-14, and Budget day 2025-02-01, loaded from official bhavcopies |
| Historical snapshots | 470 weekly dates (2017-12-01 → 2026-11-23), LIQUID_500, `multi_factor_v1` / config `335901e7af9b892f` |
| **Filing dates** | 72,715 NSE result filings: Financial Results export 2022 → Mar 2025, plus Integrated Filing (Financials) Apr 2025 → Nov 2026. **94% of statement rows (65,313 / 69,636) now use actual broadcast dates** (`pit_quality='reported'`). The remaining 6% are pre-IPO periods, insurers, REITs, MCX and Abbott |
| **Benchmarks** | Nifty 50 TRI and Nifty 500 TRI, 2016-01-01 → 2026-11-25 (niftyindices.com). TRI minus price index is 1.1–1.7%/yr, the dividend yield |
| Fundamental availability | quality + valuation from **2023-05-26** (one week earlier than with estimated dates); growth (needs 3-year CAGRs) only from **2026-05** |

**What the real filing dates showed:**
- **Real reporting lags:** median 36 days for quarterly results and 44 days for annual results; 90th percentile 50 and 59 days.
- **Estimates mostly conservative:** the 45/60-day estimates were usually *late* (median shift −9 days quarterly).
- **Some look-ahead:** 4,971 quarterly and 467 annual line-item rows had been used too early, because the real filing came after the estimate.

### Headline comparison
| Strategy | Long window (from 2017-12)<br>CAGR · Sharpe · MaxDD · alpha | Fundamental window (from 2023-05-26)<br>CAGR · Sharpe · MaxDD · alpha | Turnover / cost drag |
|---|---|---|---|
| multi_factor_v1 (doc weights) | 16.6% · 0.54 · −45% · +5.5% (1) | **16.1% · 0.50 · −31% · +6.5%** | 4.9x / 2.4% |
| quality_only | — | 23.2% · 0.95 · −21% · +11.7% | 1.2x / 0.5% |
| momentum_only | **21.1% · 0.65 · −49% · +9.8%** | 30.9% · 0.94 · −32% · +19.1% | 4.9x / 2.6% |
| growth_only | — | half a year only (2026-05 →), not meaningful | |
| value_only | — | 35.8% · 1.24 · −23% · +21.5% | 1.7x / 0.8% |
| equal_weight_factors | 21.4% · 0.75 · −44% · +9.6% (1) | 28.4% · 1.00 · −29% · +16.7% | 5.2x / 2.6% |
| low_volatility | 10.1% · 0.35 · −23% · +0.3% | 7.7% · 0.16 · −14% · −1.4% | 1.3x / 0.5% |
| multi_factor_sector_neutral | 19.1% · 0.67 · −43% · +7.5% (1) | 21.4% · 0.79 · −25% · +10.4% | 5.3x / 2.5% |
| *universe equal weight (no costs)* | 12.8% · 0.39 · −56% · +1.5% | 20.0% · 0.76 · −24% · +8.7% | 0.9x |
| *Nifty 50 TRI* | 12.1% · — · −38% | 10.7% · — · −15% | |
| basic_screener | half a year only (its 3-year growth filter has no earlier data) | | |

(1) Before 2023-05 the composite scores contain only the price sub-scores (momentum, technical, risk), because fundamentals don't exist yet. The long-window composite is therefore mostly a price-factor model.

Annualised figures for windows under a year (growth_only, basic_screener: 0.5 years) swing by tens of points when the start moves by a few weeks. They are reported for completeness only.

### Factor research (rank IC, sign-aligned; t-stats on non-overlapping dates)
- **Price factors carry the model.**
  - risk: IC 21d +0.054, t 3.8
  - momentum: +0.030, t 2.2
  - technical: +0.011, t 1.4 (63d: +0.039, t 3.0)
  - The overall score's IC is +0.035 at 21 days (t 2.9) and +0.062 at 63 days (t 3.1), with a monotonic quintile spread.
- **Drop-one attribution (21d).** Removing momentum cuts the composite IC from 0.035 to −0.001; removing technical takes it to 0.014, and removing risk to 0.019. **Removing quality *raises* the IC** (to 0.039).
- **Quality has negative IC**, and on real filing dates it is *more* clearly negative: −0.021 at 21d (t −1.7) and −0.040 at 63d (t −2.3), with a monotonically *inverted* quintile spread (t −2.0). Its *top-20 portfolio* still did well (23.2%), so the cross-sectional signal and the concentrated portfolio disagree. That points to a non-linear effect, not a clean factor.
- **Valuation** is positive but weak (21d +0.025, t 1.1) over a short sample.
- **Growth** has only 26 weekly dates (6 independent). The IC is +0.076, but the sample is far too short to judge.
- **Regime dependence.** The composite's IC is +0.060 in bullish regimes, +0.030 sideways and **−0.049 in bearish** regimes. The model is pro-cyclical: every sub-score except growth turns negative in bear markets.
- **Correlations.** Momentum and technical are highly correlated (0.66), so they double-count trend. Valuation is negatively correlated with the price scores (−0.15 to −0.19), which makes it the best diversifier.
- **Sector concentration.** The top 20 hold 21% financials versus 16% in the universe (every year since 2018). **Sector-neutral ranking beat the doc-weight composite in both windows** (19.1% vs 16.6% long; 21.4% vs 16.1% fundamental).

### Walk-forward (out of sample, against Nifty 50 TRI)
| | Price-only (momentum / technical / risk)<br>OOS 2020-12 → 2026-11, 6 windows (36m train / 12m test) | Full six-factor<br>OOS 2024-05 → 2026-11, 5 windows (12m / 6m) |
|---|---|---|
| doc weights | 28.8% CAGR · Sharpe 1.08 · 3/6 windows beat benchmark | **−3.2% CAGR · Sharpe −0.30** · 2/5 windows |
| equal weights | 25.1% · 0.94 · 3/6 | 9.2% · 0.22 · 3/5 · beat doc in 4/5 |
| ic_robust (shrunk) | 24.6% · 0.92 · 3/6 | 13.3% · 0.41 · 3/5 · **beat doc in 5/5** |

- **Price-only model:** IC-based weights stayed close to equal (about 0.34 / 0.32 / 0.34 every window). **How the price sub-scores are weighted barely matters**; their differences are well inside the window-to-window noise (std of window excess ≈ 26–28%).
- **Full model:** the robust weights consistently **put growth at 0 and quality at the floor**, and leaned on valuation, momentum and risk.
  - On real filing dates, ic_robust beat the doc weights in every out-of-sample window.
  - This still covers only 2.5 years, so it stays **exploratory**.

### Grid (192 backtests: W/M/Q × top 10/20/30/50 × equal / inverse-vol)
- **Monthly ≥ weekly** for every composite, because weekly turnover costs eat the edge. Quarterly helps the slow fundamental signals.
- Inverse-vol weighting helps the composites and momentum slightly, and hurts low-vol and quality.
- Concentration (top 10 vs top 50) has no consistent winner across strategies. That's a sign of noise, so there's no reason to pick N by backtest.

### What changed since the first run (2026-11-24)
Three things changed at once. Separated:

1. **TRI benchmark.**
   - Price-only results are unchanged, but alpha fell by about 1–1.5 points, which is the dividend yield the price index left out.
   - In the price-only walk-forward, windows beating the benchmark fell from 4/6 to 3/6.
2. **Actual filing dates.** Measured on a common window (from the first shared rebalance, 2023-07-03), the effect is small and has no consistent direction:

   | Strategy | Estimated dates | Real dates |
   |---|---|---|
   | multi_factor_v1 | 12.4% | 12.3% |
   | quality_only | 20.5% | 22.2% |
   | value_only | 33.8% | 32.2% |
   | equal_weight_factors | 23.1% | 24.9% |
   | sector-neutral | 20.5% | 19.8% |
   | momentum (control, no fundamentals) | 27.0% | 26.9% |

   **No conclusion changed.** Quality's negative IC became more significant, and ic_robust's out-of-sample win over the doc weights became more consistent (3/5 → 5/5 windows).
3. **Backtest start fix (`1de39d2`).** Monthly and quarterly runs used to sit in cash until the first month-end signal, up to about 4 weeks. The first run's fundamental window started on 2 June, so every strategy lost almost a month. That is why the raw fundamental-window numbers above are 2–5 points higher than in the first run; most of that rise is this fix and the earlier start, not the data. Runs now invest at the first snapshot.

### What this does and does not show
1. **The current doc weights are not supported.**
   - `multi_factor_v1` was again the weakest composite in the fundamental window. It trailed the equal-weight universe (16.1% vs 20.0%) and lost to both alternatives out of sample.
   - The drags are its quality weight (negative IC) and its financials concentration.
2. **Price factors (momentum, risk, technical) show consistent, statistically meaningful predictive power over 9 years**, survivorship-free, after costs and against a dividend-inclusive benchmark.
   - But they **fail in bearish regimes**, with deep drawdowns (momentum −49%).
3. **Fundamental conclusions are still exploratory**, though no longer because of filing dates:
   - only ~3.5 years of data (2023-05 → 2026-11), one mostly bullish market phase
   - fundamentals exist only for currently listed companies (about 77% of the universe; delisted names have none)
   - statement *values* come from yfinance and may be restated, not as first reported
4. **No weights are being changed in v1.** Following the guiding rule, any change becomes a new model version, `multi_factor_v2`, justified by out-of-sample evidence. The candidates to evaluate are:
   - lower or zero quality weight, or a redefined quality factor
   - sector-neutral ranking
   - merging momentum and technical
   - a regime-aware risk overlay

### Acceptance criteria
- [x] Reproducible from fixed dataset, model version, spec and cost model (fingerprints, hashes and git commit stored; integration test).
- [x] Historical calculations respect availability dates:
  - PIT tests now also cover the snapshot path
  - the walk-forward has a train/test leakage guard
  - **94% of fundamentals use actual NSE filing timestamps**
- [x] Corporate actions reflected in returns (VEDL / HEGAM demergers adjusted; split/bonus inference; TRENT and POLICYBZR reconciled).
- [x] Transaction costs and slippage included (cost drag reported per run: 0.5–3%/yr).
- [x] Benchmark comparison works. **Nifty 50 / 500 TRI imported**; a TRI is used only when it covers the whole window.
- [x] Factor contribution measurable (IC, quintiles, drop-one, correlations, sector concentration).
- [x] Out-of-sample results available.
- [x] Walk-forward validation works (price-only 6 windows; full 5 windows).
- [x] Reports identify data-quality limitations (`data_quality` block; exploratory classification).
- [x] Results comparable side by side (`backtest-headline`, `/backtests/compare`).

### Bias corrections
- **Done: actual filing dates.** Imported from NSE browser exports (`qa import-filing-dates`, [guide](../guides/data-downloads.md)).
- **Done: Nifty 50 / 500 TRI.** Imported from niftyindices.com (`qa import-benchmark`).
- **Open: as-first-reported statement values.** These need the XBRL filings; the URLs are in the NSE exports.
- **Open: true historical Nifty 500 membership.** Not freely available; LIQUID_500 is the proxy.
- **Open: fundamentals for delisted companies.** Not available from yfinance.
- **Open: insurers' filing dates.** NSE publishes these in a separate format.
