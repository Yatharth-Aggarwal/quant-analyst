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

---

## Results (study run 2026-11-27; `python -m workers.jobs.v2_study`; `data/logs/v2_study.json`; research record `v2_study`)

The identity check passed: rescoring v1 from its stored raw factors reproduced the stored scores exactly (max difference 0.0). Settings: monthly, top 20, equal weight, after costs, benchmark Nifty 50 TRI. The long window starts 2017-12-01; the fundamental window starts 2023-05-26.

| Variant | Long: CAGR · Sharpe · MaxDD · IR | Fundamental: CAGR · IR | Decision |
|---|---|---|---|
| v1 | 16.6% · 0.54 · −44.7% · 0.31 | 16.0% · 0.33 | — |
| S sector-neutral rank | 17.6% · 0.59 · −45.3% · 0.39 | 18.5% · 0.49 | **adopted**: IR up, IC t equal, beats v1 in 5/9 years |
| T merged trend | 21.3% · 0.74 · −37.7% · 0.59 | 22.2% · 0.63 | **adopted**: IR up, IC t 3.37 vs 3.20, beats v1 in 8/9 years, turnover 5.4x → 4.3x |
| Q1 quality halved | 18.3% · 0.61 · −44.7% · 0.42 | 19.7% · 0.52 | **adopted** (exploratory): v1 quality IC t −2.4 (21d) / −2.0 (63d) |
| Q2 quality redefined | 17.6% · 0.58 · −44.7% · 0.37 | 17.3% · 0.39 | rejected: its quality IC is also negative (t −2.3 / −1.9) |
| B overlay, cash 0% | 16.6% · 0.57 · −33.1% · 0.28 | 16.3% · 0.34 | **adopted**: drawdown −11.6 pp, CAGR unchanged, Sharpe up |
| B overlay, cash 6.5% | 17.1% · 0.59 · −32.8% · 0.30 | 17.0% · 0.37 | (sensitivity) |
| **v2 = v1 + S + T + Q1 + B** | 17.3% · 0.62 · **−27.7%** · 0.32 | 18.2% · 0.47 | **not accepted** (below) |

**Acceptance test: failed.**
- Headline IR was not lower than v1's in either window (0.32 vs 0.31 long; 0.47 vs 0.33 fundamental).
- Across the 16-configuration grid, however, the median IR was **lower** in the long window: 0.35 vs 0.39. The fundamental window was 0.61 vs 0.59.

v2 is therefore **not accepted**. v1 stays the default. v2 is frozen as `config/scoring/multi_factor_v2.yaml` (config hash `c4838b4baae93a30`, identical to the tested configuration) and is scored nightly next to v1, as registered.

**Other observations**
- **Calendar years:** v2 beat v1 in 2019, 2021, 2022, 2024 and 2025, and lost in 2018, 2020, 2023 and 2026.
- **By regime:** in bearish regimes v2's annualised return was −17% against v1's −19%, at far lower volatility (19% vs 31%).
- **Walk-forward on v2's own sub-scores:**
  - Price-only: v2's fixed weights earned 31% CAGR out of sample, against 26% for both equal and IC-robust weights.
  - Full model, 2024-05 → 2026-11: v2 fixed 7.8%, equal 9.2%, IC-robust 10.3%. In the same Phase 4 test, v1's doc weights lost 3.2% a year.
- **Grid noise:** v1 itself ranges from 14.7% to 30.6% CAGR across the grid. Its top-10 monthly result (30.6%) is an outlier that makes v1's grid median look good.

### Deviations and flaws (recorded, not corrected after the fact)
1. **The overlay was judged on one metric and v2 on another.** B was adopted on absolute risk (drawdown, Sharpe), but the final test uses information ratio against a fully invested benchmark. That penalises holding cash by construction: B alone lowered IR from 0.31 to 0.28 while cutting drawdown by 11.6 pp. The protocol should have judged a portfolio overlay and score changes separately.
2. **Post-hoc diagnostic, not used for any decision** (`data/logs/v2_posthoc.json`). The same score changes **without** the overlay:
   - Headline IR: 0.32 long / 0.45 fundamental.
   - Grid median IR: **0.53 vs 0.39** (long) and **0.78 vs 0.59** (fundamental).

   So the score changes look robust across portfolio configurations, and the acceptance failure comes from the overlay. Because this was found after seeing the results, it cannot justify changing the verdict.
3. **The changes do not add up.** T alone (IR 0.59) beat every combination, so S and Q1 dilute it. Picking "T only" now would be choosing the best result after the fact, so it is not done.
4. **Implementation bug in the research rescoring, found and fixed 2026-11-27 after the study.**
   - **The bug.** The pre-registration says variants are rescored "with the production scoring code". `score_frame` instead took eligibility unchanged from the v1 snapshot. Production eligibility also drops a stock whose overall score cannot be formed (`insufficient_score_coverage`), and that test depends on the weights.
   - **Effect.** A variant that sets technical to weight 0 (T, and so v2) could not admit stocks that v1 had excluded only for coverage.
   - **How it was found.** The nightly v2 history (470 weekly snapshots, built by the production pipeline) was cross-checked against the research rescoring of the v1 raw factors. Sub-scores and overall agreed exactly (max difference 0.0), but 11 stock-dates out of about 234,500 were eligible in production and not in the research panel. Those 11 shifted ranks on 11 dates.
   - **Fix.** The research rescoring now keeps only the model-independent eligibility reasons (history, liquidity, price age, data quality) and re-applies the coverage test on the rescored overall. A regression test is in `tests/unit/test_variants.py`.
   - **Checks after the fix.** Production and research agree on every score, rank, eligibility flag and reason across all 469 shared dates, and the v1 identity check still holds.
   - **Re-run of the study, unchanged code otherwise.** Every decision is the same (S, T, Q1 and B adopted; Q2 rejected), and so is the verdict (not accepted). The proposed config is byte-identical, and v2's headline numbers are unchanged to four decimals.
   - **Numbers that moved.** T's long-window IR went 0.5926 → 0.5928 and its IC t-statistic 3.37 → 3.37. v2's grid median IR went **0.353 → 0.359** (long; v1 0.391) and **0.606 → 0.593** (fundamental; v1 0.586).
   - **Post-hoc diagnostic (no overlay), re-run.** Headline IR is unchanged. Grid median IR went 0.529 → **0.524** (long) and 0.777 → **0.769** (fundamental), so the conclusion under deviation 2 stands.
   - **Where the outputs are.** The original outputs are kept in `data/logs/v2_study_original/`. The re-run replaced `data/logs/v2_study.json` and the `v2_study` research record.
5. **Catch-up for missed nights (2026-12-21, before the first forward review).** Forward tracking now fills sessions the nightly run missed (machine asleep or off, bhavcopy late) through `workers/jobs/catch_up.py`, with the rules recorded in `docs/plans/phase-5b-ml-shadow.md`, deviation 2. The models and the review rules are unchanged.
6. **Late scoring of 27 Nov to 21 Dec 2026 (2026-12-23, before the first forward review).** 17 missed sessions were scored after the fact and marked `scored_late`. They are not forward predictions, so the forward reviews must show results with and without them. Details are in `docs/plans/phase-5b-ml-shadow.md`, deviation 3.

### What this means
- The nightly v2 **score** is exactly S + T + Q1. The overlay is a portfolio rule, not part of the score, so forward tracking tests the score changes directly.
- **Forward reviews** on **2027-05-27** and **2027-11-27** compare, on data after the freeze:
  - v1 top 20
  - v2 top 20
  - v2 top 20 with the bear overlay

  Each is judged on IR versus the Nifty 50 TRI, maximum drawdown, and the agreement of rank IC.
- Any further change (for example T only, or dropping the overlay from the v2 strategy) needs a new model version and its own pre-registration, and can only be validated on post-freeze data. The 2017–2026 history has been used.
