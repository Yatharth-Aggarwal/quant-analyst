# multi_factor_v2: pre-registered design and validation protocol

> **Status: PRE-REGISTERED 2026-11-27, before any v2 experiment was run.** This file is committed before the experiment code produces results. Results are appended under "Results" without editing the sections above. Any later change to the variants or the rule is listed under "Deviations", with the reason.

## Why this needs care
Phase 4 already looked at the whole 2017–2026 sample: quality has negative IC, price factors carry the model, sector-neutral ranking helped, and momentum and technical overlap. A v2 designed *from* those diagnostics is partly fitted to the same history, so its backtest is not a clean out-of-sample test. Safeguards:

1. **A small, fixed set of variants**, each a *structural* change with an economic reason. There is no search over weights or parameters: every number below is set here, before testing.
2. **A mechanical decision rule.** Code applies it, and it is written down now.
3. **Every variant gets reported**, including the ones that fail.
4. **Price-factor changes are judged over 9 years** and by year and regime. Fundamental-factor changes have only about 3.5 years, so they are labelled **exploratory**.
5. **Forward tracking is the real test.** From the day v2 is frozen, v1 and v2 are both scored nightly and compared on data neither has seen. Reviews are due at 6 and 12 months.

## Variants (each a single change versus v1)
| Id | Change | Economic reason |
|---|---|---|
| **S** | **Sector-neutral ranking.** Rank on the mid-rank percentile of the overall score *within its sector*, so a one-stock sector gets 0.5. The overall score itself is unchanged. | v1's top 20 holds 21% financials versus 16% in the universe, every year since 2018. Sector bets are an unintended exposure of a stock-selection model. |
| **T** | **Merge momentum and technical into one trend sub-score.** The momentum group keeps `mom_12_1`, `vol_adj_mom`, `ret_6m`, `market_relative_6m`, `sector_relative_6m`, and gains `dist_52w_high`, `price_vs_sma200`, `ma_alignment`. It takes weight **35** (v1's 20 + 15). Dropped from the score: `ret_3m`, `rs_vs_nifty_3m`, `adx_trend`, `rel_volume`, `macd_hist_norm`, `rsi_14`. They stay visible as a weight-0 technical group. | The two sub-scores correlate at 0.66, so trend is double-counted. Intermediate-horizon momentum, 52-week-high proximity and long-trend position are documented cross-sectional effects. Short-horizon oscillators (RSI, MACD, ADX, relative volume, 3-month returns) are not documented as monthly cross-sectional predictors, and 3-month returns mix in short-term reversal. |
| **Q1** | **Quality weight halved**, 25 → 12.5. The freed 12.5 goes to the other sub-scores in proportion to their v1 weights. | Without evidence of positive predictive power, a weight should shrink toward zero, not stay the largest. Quality is kept rather than removed because of long-horizon evidence from other markets. |
| **Q2** | **Quality redefined** as profitability and safety: `roe`, `roa`, `cash_conversion`, `debt_to_equity`, `interest_coverage`, weight 25. Dropped: `operating_margin`, `net_margin`, `roce` (overlaps ROE) and `current_ratio`. | Margin *levels* are structural even within an industry, and high margins often mean mature or expensive businesses. Mainstream quality definitions centre on profitability, earnings quality (cash conversion) and safety (leverage). |
| **B** | **Bear-market exposure overlay** (portfolio level, not part of the score). At each monthly rebalance, if the regime (`regime_rules_v1` on the Nifty 50 at the signal date) is **bearish**, hold **50%** in equities and the rest in cash; otherwise 100%. Reported with cash earning **0%** (primary, conservative) and **6.5%** (liquid-fund proxy). | Phase 4 found every price sub-score has negative IC in bearish regimes, and drawdowns reach −45 to −50%. The regime rule is unchanged from v1; nothing is tuned. |

**Common setup.**
- Monthly rebalance, top 20, equal weight, `india_delivery_v1` costs, LIQUID_500 universe, Nifty 50 TRI benchmark.
- Same eligibility as v1.
- Variants are rescored from the stored weekly raw factors with the production scoring code. A no-op check, rescoring v1 itself, must reproduce the stored v1 scores.

## Decision rule (applied in code)
**Long window:** 2017-12 → 2026-11. **Fundamental window:** from the common fundamental start (2023-05).

- **S and T (price structure).** Adopt if all three hold:
  1. Over the long window, the information ratio versus the TRI is at least v1's.
  2. The 63-day rank-IC t-statistic of the overall score is at least v1's minus 0.5.
  3. It beats v1's return in at least 5 of the 9 calendar years 2018–2026.
- **Quality (exploratory).** Compute the quality sub-score's IC in the fundamental window.
  - Adopt **Q2** only if its quality IC is positive with t ≥ 2 at **both** 21 and 63 days **and** positive in both halves of the window.
  - Otherwise adopt **Q1** if v1's quality IC is not significantly positive (t < 2 at 21 or 63 days).
  - Otherwise keep v1's quality.
- **B (overlay).** Adopt into the v2 *strategy* if, over the long window with 0% cash, all three hold:
  1. Maximum drawdown improves by at least 5 percentage points.
  2. CAGR falls by no more than 1.5 percentage points a year.
  3. Sharpe is no lower.

  Otherwise it stays an optional overlay strategy.
- **Combined v2 = v1 + the adopted changes.** Weights change *only* as those changes dictate; no other re-weighting.

**Final report for v2 versus v1:**
- both windows
- each calendar year and each regime
- the robustness grid: top 10/20/30/50 × monthly/quarterly × equal/inverse-vol
- IC at 21 and 63 days
- the Phase 4 walk-forward machinery re-run on v2 sub-scores (fixed v2 weights versus equal versus IC-robust)

v2 is **accepted for forward tracking** if its information ratio is not below v1's in either window and its median information ratio across the grid is at least v1's. Both models are tracked either way.

## Out of scope for v2
- Machine learning (Phase 5)
- New data sources
- Changes to eligibility or the universe
- Any parameter chosen by looking at results after this date
