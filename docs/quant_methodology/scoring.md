# Quant Score methodology: `multi_factor_v1`

Status: **initial research hypothesis.** The weights and factor choices below come from the platform plan (§4.6). They have not yet been validated by walk-forward backtests (Phase 4). Treat rankings as research inputs, not recommendations.

Source of truth: [`config/scoring/multi_factor_v1.yaml`](../../config/scoring/multi_factor_v1.yaml). Every scoring run stores the `model_version` and a `config_hash` of that file. Any change to weights, factors or thresholds therefore produces a distinguishable run.

## Pipeline

| Step | What happens | Code |
|---|---|---|
| 1 | Compute every factor as of `as_of`, using only data available on that date | `quant_engine/scoring/factors.py` |
| 2 | Flag invalid observations. Undefined values (losses, negative equity, ±inf) become **missing, never 0** | `scoring/pipeline.py` |
| 3 | Winsorize each factor at the 1st/99th percentile of the universe (needs at least 10 observations) | `winsorize` |
| 4 | Convert to a percentile **within industry** (at least 5 peers). Fall back to sector, then to the whole universe. Flip direction where lower is better | `normalize_within_groups` |
| 5 | Sub-score = mean percentile × 100. A sub-score needs at least 60% of its *applicable* factors present | `compute_subscores` |
| 6 | Overall = weighted mean of the available sub-scores. Weights are renormalised, and at least 50% of total weight must be present | `combine` |
| 7 | Eligibility (see below) | `eligibility` |
| 8 | Rank the eligible names (1 = best) and persist an append-only snapshot | `ranking/rank.py`, `workers/jobs/scoring_jobs.py` |

Percentiles use mid-ranks, `(rank − 0.5) / n`, so the best of 5 peers scores 0.9 rather than 1.0.

## Weights

| Sub-score | Weight |
|---|---|
| Fundamental quality | 25 |
| Momentum | 20 |
| Technical strength | 15 |
| Growth quality | 15 |
| Risk quality | 15 |
| Valuation | 10 |

## Factors

All ratios are fractions (0.15 = 15%). ↑ means higher is better and ↓ means lower is better.

### Quality: profitability and financial health
- `roe` ↑: net income (TTM) / total equity. Missing if equity ≤ 0.
- `roce` ↑: EBIT (TTM) / (total assets − current liabilities).
- `roa` ↑: net income / total assets.
- `operating_margin` ↑: operating income / revenue.
- `net_margin` ↑: net income / revenue.
- `cash_conversion` ↑: operating cash flow / net income. Missing if net income ≤ 0.
- `debt_to_equity` ↓: total debt / total equity.
- `interest_coverage` ↑: EBIT / |interest expense|, capped at 100.
- `current_ratio` ↑: current assets / current liabilities.

### Growth (annual series)
- `revenue_cagr_3y` ↑ and `revenue_cagr_5y` ↑.
- `profit_cagr_3y` ↑: requires positive start and end values.
- `eps_growth` ↑: year-over-year change in diluted EPS, divided by |prior EPS|.
- `ocf_growth` ↑: year-over-year growth in operating cash flow.

### Valuation, at the `as_of` market price
Market cap = raw close on `as_of` × shares outstanding. The share count is scaled for any split or bonus between its report date and `as_of`.
- `pe` ↓: undefined (missing) on losses.
- `pb` ↓
- `ev_ebitda` ↓: EV = market cap + debt − cash.
- `ps` ↓
- `fcf_yield` ↑

### Momentum (adjusted closes)
- `ret_3m` ↑ and `ret_6m` ↑.
- `mom_12_1` ↑: the 12-month return *skipping the latest month*, so short spikes don't count.
- `vol_adj_mom` ↑: `mom_12_1` / annualised volatility.
- `market_relative_6m` ↑: 6-month return minus the Nifty 50's 6-month return.
- `sector_relative_6m` ↑: 6-month return minus the sector median (needs at least 3 peers).

### Technical strength
- `ma_alignment` ↑: share of these that hold: close > SMA20 > SMA50 > SMA100 > SMA200.
- `price_vs_sma200` ↑
- `adx_trend` ↑: ADX(14) × sign(+DI − −DI), so trend strength is signed by direction.
- `dist_52w_high` ↑: close / 52-week high − 1 (always ≤ 0).
- `rs_vs_nifty_3m` ↑
- `rel_volume` ↑: 20-day average volume / 120-day average volume.
- `macd_hist_norm` ↑: MACD(12,26,9) histogram / close.
- `rsi_14` ↑: Wilder RSI, matching Wilder's reference values.

### Risk quality (trailing 252 sessions)
- `volatility_1y` ↓
- `beta_1y` ↓: against the Nifty 50.
- `max_drawdown_1y` ↑: stored as a negative number.
- `sharpe_1y` ↑ and `sortino_1y` ↑: risk-free rate from `RISK_FREE_RATE`, default 6.5%.
- `var_95` ↑: 5th percentile of daily returns (negative).
- `gap_risk` ↓: mean absolute open-versus-prior-close gap.
- `liquidity` ↑: log10 of 20-day average traded value.

Some values are stored per run but not scored, so the API and screener can show them: market cap (₹ crore), ADV, history length, range breakout, ATR %, Bollinger position, OBV change, raw SMAs.

## Sector rules

`sector_overrides.financials` covers NSE sector "Financial Services": banks, NBFCs, insurers, AMCs and exchanges. For these, the following factors are **not applicable**:
- `debt_to_equity`, `interest_coverage`, `current_ratio`, `cash_conversion`
- `roce`, `operating_margin`, `ocf_growth`
- `ev_ebitda`, `ps`, `fcf_yield`

Not-applicable factors are excluded from both the numerator and the denominator of coverage, so a bank is not penalised for them. Financials are scored on ROE, ROA, net margin, P/E, P/B, growth, momentum, technicals and risk. In the screener, a filter on an N/A factor passes; for example, `max_debt_to_equity` does not exclude banks.

## Eligibility

A stock is ranked only if all of these hold:
- It was an index member on `as_of`.
- It has at least 252 sessions of price history.
- Its 20-day average traded value is at least ₹5 crore.
- Its last price is at most 7 days older than `as_of`.
- It has no open *critical* data-quality issue in the last 30 days.
- Its overall score could be computed.

Ineligible stocks are still scored and stored. Their reasons are recorded in `quant_scores.eligibility_reasons`.

## Point-in-time guarantees

- Statements are used only once `published_date <= as_of`. Both the DB loader and the engine apply this filter.
- Prices and corporate actions dated after `as_of` are dropped inside `compute_factor_matrix`.
- `tests/model_validation/test_point_in_time.py` checks this with the plan's own example: results published on 15 Aug are invisible on 10 Aug. It also poisons future prices and checks the scores don't change.

## Known limitations of v1 data

- **Estimated publication dates.** yfinance statements carry no filing date. `published_date` is set to period end + 45 days (quarterly) or + 60 days (annual), the SEBI LODR deadlines, and stored with `pit_quality='estimated'`. Real filings are often earlier. The estimate is conservative, so it does not leak future data, but it can lag. An NSE XBRL provider would supply true filing dates.
- **Short fundamental history.** yfinance gives about 4–5 years of annual data, so `revenue_cagr_5y` is usually missing.
- **Survivorship.** Index membership history starts at the first `sync-universe` snapshot. Scoring dates before that snapshot use the earliest snapshot and set `survivorship_fallback=true` on the run.
- **Regime.** The v1 regime is deterministic and only reported; it does not change the weights.
