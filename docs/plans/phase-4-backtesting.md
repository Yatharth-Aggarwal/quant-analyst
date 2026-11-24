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

---

## As built (2026-11-24): first full results

All numbers come from `python -m workers.jobs.phase4_report --grid` (report: `data/logs/phase4_report.json`; every run is stored in `backtest_runs` / `research_runs`). The headline configuration is monthly rebalancing, top 20, equal weight, `india_delivery_v1` costs. The benchmark is the **Nifty 50 price index**, because TRI is not imported yet; that understates the benchmark by about 1.2–1.5%/yr. **The equal-weight LIQUID_500 universe is the fairer comparison** because it has the same stock pool.

### Data built for Phase 4
| Item | Result |
|---|---|
| Survivorship-free price history | NSE bhavcopy, 2016-11-23 → 2026-11-23, ~3.4M+ rows, 3,700+ instruments (470 later-delisted kept as `inactive`) |
| ISIN / symbol continuity | 744 historical ISIN links (face-value-split ISIN changes, NSE symbol changes) |
| Corporate actions | 522 yfinance splits + 527 inferred splits/bonuses + 121 inferred demergers; 11 bad-tick pairs flagged instead of adjusted |
| The 4 flagged drops | **VEDL** (30 Apr 2026) and **HEGAM** (7 Sep 2026): demergers, now adjusted. **TRENT**: a yfinance artefact, gone with official data. **POLICYBZR** (24 Sep 2026): a genuine −36% intraday move, correctly kept |
| Special sessions | Muhurat 2019-10-27 and 2020-11-14, and Budget day 2025-02-01, loaded from official bhavcopies |
| Historical snapshots | 470 weekly dates (2017-12-01 → 2026-11-23), LIQUID_500, `multi_factor_v1` / config `335901e7af9b892f` |
| Fundamental availability | quality + valuation from **2023-06-02**; growth (needs 3-year CAGRs) only from **2026-06-05** |

### Headline comparison
| Strategy | Long window (from 2017-12)<br>CAGR · Sharpe · MaxDD | Fundamental window (from 2023-06-02)<br>CAGR · Sharpe · MaxDD · alpha | Turnover / cost drag |
|---|---|---|---|
| multi_factor_v1 (doc weights) | 16.4% · 0.53 · −45% (1) | **12.0% · 0.34 · −31% · +4.0%** | 4.8x / 2.3% |
| quality_only | — | 19.9% · 0.79 · −22% · +10.1% | 1.1x / 0.5% |
| momentum_only | **20.5% · 0.63 · −50%** | 26.1% · 0.80 · −32% · +16.7% | 4.8x / 2.4% |
| growth_only | — | 5 months only (not meaningful) | |
| value_only | — | 32.7% · 1.13 · −23% · +20.7% | 1.5x / 0.7% |
| equal_weight_factors | 19.6% · 0.68 · −44% (1) | 22.4% · 0.77 · −29% · +13.0% | 5.1x / 2.4% |
| low_volatility | 9.7% · 0.32 · −23% | 6.6% · 0.05 · −14% · −1.7% | 1.2x / 0.5% |
| multi_factor_sector_neutral | 18.3% · 0.64 · −43% (1) | 19.8% · 0.72 · −25% · +10.4% | 5.2x / 2.4% |
| *universe equal weight (no costs)* | 11.9% · 0.35 · −56% | 17.4% · 0.64 · −24% | 0.9x |
| *Nifty 50 (price index)* | 10.8% · — · −38% | 9.4% · — · −16% | |
| basic_screener | 5 months only (its 3-year growth filter has no earlier data) | | |

(1) Before 2023-06 the composite scores contain only the price sub-scores (momentum, technical, risk), because fundamentals don't exist yet. The long-window composite is therefore mostly a price-factor model.

### Factor research (rank IC, sign-aligned; t-stats on non-overlapping dates)
- **Price factors carry the model.**
  - risk: IC 21d +0.054, t 3.8
  - momentum: +0.030, t 2.2
  - Strongest individual factors: max-drawdown, VaR, volatility, distance to 52-week high, vol-adjusted momentum (t ≈ 3.3–4.3)
  - At 63 days the overall score's IC is +0.061 (t 3.0), with a monotonic quintile spread.
- **Drop-one attribution.** Removing momentum cuts the composite IC from 0.035 to 0.002; removing technical takes it to 0.015, and removing risk to 0.019. **Removing quality *raises* the IC** (to 0.039).
- **Quality has negative IC** in 2023–26 (−0.017 at 21d; −0.037 at 63d, t −2.1). Its *top-20 portfolio* still did fine (19.9%), so the cross-sectional signal and the concentrated portfolio disagree. That points to a non-linear effect, not a clean factor.
- **Valuation** is positive but weak (t 1.1–1.4) over a short sample.
- **Regime dependence.** The composite's IC is +0.061 in bullish regimes, +0.030 sideways and **−0.049 in bearish** regimes. The model is pro-cyclical (momentum and risk), and every price sub-score turns negative in bear markets.
- **Correlations.** Momentum and technical are highly correlated (0.66), so they double-count trend. Valuation is negatively correlated with the price scores (−0.15 to −0.19), which makes it the best diversifier.
- **Sector concentration.** The top 20 hold 21% financials versus 16% in the universe (every year since 2018). **Sector-neutral ranking improved the composite** (12.0% → 19.8% in the fundamental window), which supports the concern about the 7-of-15 financials.

### Walk-forward (out of sample)
| | Price-only (momentum / technical / risk)<br>OOS 2020-12 → 2026-11, 6 windows (36m train / 12m test) | Full six-factor<br>OOS 2024-06 → 2026-11, 5 windows (12m / 6m) |
|---|---|---|
| doc weights | 28.6% CAGR · Sharpe 1.07 · 4/6 windows beat benchmark | **−4.2% CAGR · Sharpe −0.39** · 2/5 windows |
| equal weights | 24.4% · 0.91 · 4/6 | 6.7% · 0.11 · 3/5 · beat doc in 4/5 |
| ic_robust (shrunk) | 24.1% · 0.91 · 3/6 | 11.7% · 0.34 · 2/5 · beat doc in 3/5 |

- In the price-only model, IC-based weights stayed close to equal (about 0.34 / 0.32 / 0.34 every window). **How the price sub-scores are weighted barely matters**; their differences are well inside the window-to-window noise (std of window excess ≈ 26–28%).
- In the full model, the robust weights consistently **put growth at 0 and quality at the floor**, and leaned on valuation, momentum and risk. Both alternatives beat the doc weights out of sample, but over only 2.5 years with estimated filing dates, so this is **exploratory**.

### Grid (192 backtests: W/M/Q × top 10/20/30/50 × equal / inverse-vol)
- **Monthly ≥ weekly** for every composite, because weekly turnover costs eat the edge. Quarterly helps the slow fundamental signals.
- Inverse-vol weighting helps the composites and momentum slightly, and hurts low-vol and quality.
- Concentration (top 10 vs top 50) has no consistent winner across strategies. That's a sign of noise, so there's no reason to pick N by backtest.

### What this does and does not show
1. **The current doc weights are not supported.** `multi_factor_v1` was the weakest composite in the common fundamental window. It trailed the equal-weight universe (12.0% vs 17.4%) and lost to both alternatives out of sample. The drags are its quality weight (negative IC) and financials concentration.
2. **Price factors (momentum, risk, technical) show consistent, statistically meaningful predictive power over 9 years**, survivorship-free and after costs. But they **fail in bearish regimes**, with deep drawdowns (momentum −50%).
3. **Fundamental conclusions are exploratory:**
   - only ~3.5 years of data
   - estimated publication dates
   - fundamentals exist only for currently listed companies (about 77% of the universe; delisted names have none)
4. **No weights are being changed yet.** Following the guiding rule, changing `multi_factor_v1` would be a new model version (`multi_factor_v2`), justified by out-of-sample evidence. The obvious candidates to evaluate are: lower or zero quality weight; sector-neutral ranking; merging momentum and technical; and a regime-aware risk overlay.

### Acceptance criteria
- [x] Reproducible from fixed dataset, model version, spec and cost model (fingerprints, hashes and git commit stored; integration test).
- [x] Historical calculations respect availability dates (PIT tests now also cover the snapshot path; train/test leakage guard in walk-forward).
- [x] Corporate actions reflected in returns (VEDL / HEGAM demergers adjusted; split/bonus inference; TRENT and POLICYBZR reconciled).
- [x] Transaction costs and slippage included (cost drag reported per run: 0.5–3%/yr).
- [x] Benchmark comparison works. Nifty price index for now; TRI can be imported.
- [x] Factor contribution measurable (IC, quintiles, drop-one, correlations, sector concentration).
- [x] Out-of-sample results available.
- [x] Walk-forward validation works (price-only 6 windows; full 5 windows).
- [x] Reports identify data-quality limitations (`data_quality` block; exploratory classification).
- [x] Results comparable side by side (`backtest-headline`, `/backtests/compare`).

### Bias corrections still open (Step 5)
- **Actual filing dates.** The free NSE filings feed needs a browser session. Automated cookie-based access was blocked here as unauthorised, so this needs the owner's decision (a licensed source, or a manual export).
- **Nifty 50 / 500 TRI.** Download from niftyindices.com and import with `qa import-benchmark`.
- **True historical Nifty 500 membership.** Not freely available; LIQUID_500 is the proxy.
- **Fundamentals for delisted companies.** Not available from yfinance.
