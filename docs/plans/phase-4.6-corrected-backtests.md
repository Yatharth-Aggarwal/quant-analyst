# Phase 4.6: corrected backtest rules (`rules_v2`) and `quant_baseline_v2`

> **Status: PRE-REGISTERED 2026-12-23, before any corrected backtest was run.** Results are appended under "Results" without editing the sections above. Later changes go under "Deviations", with the reason.

## Why
A review of the project found three errors in the historical backtests. All three were confirmed in the code and in the frozen baseline's own trades.

| # | Error | Size in `quant_baseline_v1` (long window) |
|---|---|---|
| 1 | **Funds are ranked as shares.** `LIQUID_500` takes the 500 most traded instruments with no check of what they are, so ETFs and liquid funds get in. | v1 top 20: 27% of holdings in 2025 and 22% in 2026 were funds. v2 top 20: 6% and 4%. |
| 2 | **The 10% position limit can be broken.** The sector cap runs after the position cap and hands its excess to the remaining stocks without checking them again. | v1 top 20: 3 of 109 rebalances, largest position 32.5%. v2 top 20: none. |
| 3 | **Shares are sold on days without a price.** A holding that did not trade on the rebalance day is sold at an old price. A holding whose price series ends is sold the next day, using the knowledge that no later price exists. | v1 top 20: 6 sales. v2 top 20: 3. |

**What is not affected:** the nightly scores of v1, v2 and the ML shadow. They rank the official Nifty 500 list, which holds no funds, and they build no portfolio. Their forward record stands.

## The corrected rules
1. **Universe `LIQUID_500_EQ`.** The same selection as `LIQUID_500` (top 500 by 126-session median traded value, traded that day, at least 252 sessions of history), applied to ordinary shares only. An ordinary share has an ISIN starting `INE` or `IN9` with security type `01` (characters 8-9). Funds (`INF...`), rights, REITs/InvITs and exchange test symbols fail this. The funds' places go to the next most traded shares.
2. **Joint limits.** All target weights grow together from zero in proportion to their base weight. A stock stops growing when it reaches the position limit or its sector reaches the sector limit; the others continue. If everything has stopped, the rest stays in cash. No limit is broken to stay fully invested. The liquidity limit is applied afterwards, as before.
3. **No price, no trade.**
   - A holding without a price on the rebalance day keeps its weight. The rest of the portfolio is sized around it.
   - If the strategy no longer wants it, it is sold at the first later session with a price. The money stays in cash until the next rebalance.
   - A holding with no price for **20 sessions in a row** is closed at its last price and marked `delisted`. The rule never looks at whether a later price exists.
   - **Sensitivity:** the same runs with a 30% loss on every such closure. The delisted holdings found in the frozen baseline were mergers or share-class conversions, which is why the main case uses the last price.

Everything else stays as in `quant_baseline_v1`: window, strategies, costs, capital, cash rate, scoring configs, benchmark, signal and execution timing.

## Data
All corrected runs use the database as it was exported from the original machine (prices to 2026-11-26, company results as of 2026-11-24). The live database has newer company results since 2026-12-23, and using it would mix a data change into the comparison. Market inputs are the frozen files of `quant_baseline_v1`.

## Checks required before the results count
1. `qa baseline verify` still passes for `quant_baseline_v1`, bit-identical.
2. The new scoring path, run with the old universe on the exported database, reproduces stored `LIQUID_500` snapshots of v1 and v2 exactly, on at least 12 dates spread over the window.
3. With no limit binding and no missing prices, the new engine gives the same NAV as the old one (relative difference below 1e-9).
4. In every corrected run: no position above its limit at any rebalance, no sector above its limit, no fund ever held, no buy or sell without a price except a marked `delisted` closure.

## What gets reported
- The three baseline strategies (`v1_top20`, `v2_top20`, `v2_top20_bear`) in both windows: old rules, each correction alone, and all three together.
- The 16-configuration grid (top 10/20/30/50, monthly/quarterly, equal/inverse-vol) for v1 and v2 under the corrected rules.
- Rank IC of v1 and v2 at 21 and 63 sessions on the corrected universe.
- The delisting sensitivity.

## How the results are used
- **The corrections are adopted whatever they do to the results.** They fix errors; they are not strategy choices.
- `quant_baseline_v2` is frozen from the corrected runs and becomes the reference for later models. `quant_baseline_v1` stays as the record of what was believed before.
- **No verdict is reopened.** v1 stays the default, v2 stays "not accepted", nothing is re-tuned. v2's acceptance test is recomputed under the corrected rules for information only.
- The forward reviews (2027-05-27 and 2027-11-27) report both sets of rules, with the corrected one as the headline. No review has happened yet.

## Known and not fixed here
- `ml_price_v1` was trained on `LIQUID_500`, funds included. It stays frozen; a retrained version needs its own plan.
- A stock whose ISIN changes (for example after a split) can split into two instruments, which looks like a delisting (`JBCHEPHARM`, September 2023).
- `factor_ic` significance uses a fixed spacing between snapshots, and freshness is measured against the database's own latest date.

---

## Results (run 2026-12-23; `python -m workers.jobs.corrected_study`; `data/logs/corrected_study.json`)

Each cell: CAGR · Sharpe · maximum drawdown · information ratio against the Nifty 50 TRI, after costs. The TRI itself returned 12.3% a year over the long window and 11.3% over the fundamental one.

### Long window, 2017-12-01 to 2026-11-26

| Rules | `v1_top20` | `v2_top20` | `v2_top20_bear` |
|---|---|---|---|
| Old rules (`quant_baseline_v1`) | 16.7% · 0.54 · -44.7% · 0.32 | 16.7% · 0.55 · -40.4% · 0.32 | 17.3% · 0.62 · -27.7% · 0.32 |
| 1 only: no funds | 17.6% · 0.59 · -44.3% · 0.38 | 16.9% · 0.56 · -41.0% · 0.34 | 17.7% · 0.64 · -29.5% · 0.35 |
| 2 only: joint limits | 17.0% · 0.56 · -44.7% · 0.34 | 16.7% · 0.55 · -40.4% · 0.32 | 17.3% · 0.62 · -27.7% · 0.32 |
| 3 only: no price, no trade | 16.6% · 0.54 · -44.7% · 0.31 | 16.6% · 0.55 · -40.4% · 0.32 | 17.3% · 0.62 · -27.7% · 0.32 |
| **All three (`quant_baseline_v2`)** | 17.5% · 0.58 · -44.3% · 0.38 | 16.9% · 0.56 · -41.0% · 0.34 | 17.6% · 0.64 · -29.5% · 0.35 |
| All three, 30% loss on delisting | 16.8% · 0.55 · -44.3% · 0.33 | 16.3% · 0.53 · -41.0% · 0.31 | 17.2% · 0.62 · -30.5% · 0.32 |

### Fundamental window, 2023-05-26 to 2026-11-26

| Rules | `v1_top20` | `v2_top20` | `v2_top20_bear` |
|---|---|---|---|
| Old rules (`quant_baseline_v1`) | 16.3% · 0.51 · -30.8% · 0.34 | 18.0% · 0.61 · -30.4% · 0.45 | 18.1% · 0.64 · -26.0% · 0.46 |
| 1 only: no funds | 18.2% · 0.61 · -31.1% · 0.46 | 17.2% · 0.57 · -33.4% · 0.41 | 17.1% · 0.60 · -29.1% · 0.41 |
| 2 only: joint limits | 17.0% · 0.56 · -30.8% · 0.38 | 18.0% · 0.61 · -30.4% · 0.45 | 18.1% · 0.64 · -26.0% · 0.46 |
| 3 only: no price, no trade | 16.1% · 0.50 · -30.9% · 0.33 | 18.0% · 0.61 · -30.4% · 0.45 | 18.1% · 0.64 · -26.0% · 0.46 |
| **All three (`quant_baseline_v2`)** | 18.1% · 0.60 · -31.1% · 0.45 | 17.2% · 0.57 · -33.4% · 0.41 | 17.1% · 0.60 · -29.1% · 0.41 |
| All three, 30% loss on delisting | 16.6% · 0.54 · -32.1% · 0.38 | 16.2% · 0.53 · -34.3% · 0.36 | 16.1% · 0.56 · -30.0% · 0.35 |

### Grid of 16 portfolio shapes, median information ratio

| Model (score only, no overlay) | Long: old → corrected | Fundamental: old → corrected |
|---|---|---|
| multi_factor_v1 | 0.40 → 0.37 | 0.59 → 0.54 |
| multi_factor_v2 | 0.52 → 0.50 | 0.77 → 0.60 |

### Rank IC of the overall score

| Model | 21 sessions: old → corrected | 63 sessions: old → corrected |
|---|---|---|
| multi_factor_v1 | 0.035 (t 2.9) → 0.035 (t 3.1) | 0.062 (t 3.2) → 0.062 (t 3.4) |
| multi_factor_v2 | 0.042 (t 3.2) → 0.042 (t 3.5) | 0.070 (t 3.5) → 0.071 (t 3.8) |

### What this says
- **The overall picture stands.** Both models still beat the Nifty 50 TRI after costs in both windows, and rank IC is unchanged or slightly stronger. The headline numbers were not an artefact of the three errors.
- **The funds were the error that mattered.** The other two moved returns by 0.3 points a year or less in the long window. In the fundamental window the position limit was worth 0.8 points for v1.
- **v1's headline rises, v2's recent numbers fall.** For v1, funds were taking places from shares that did better. For v2 the reverse holds after 2023.
- **The grid medians fall in all four cases.** They are the fairer summary, because a single 20-stock portfolio is noisy. The largest drop is v2 in the fundamental window, 0.77 to 0.60.
- **2025 looks worse than before:** v1 -20.0% instead of -16.7%, v2 -19.6% instead of -16.6%. Funds had cushioned that year.
- **Delisting matters more than expected.** Only 4 closures in nine years for v1, yet a 30% loss on each costs 0.7 points a year. The known cases were mergers, a share-class conversion and an ISIN change, so the main case is the realistic one.
- **v2's acceptance test, recomputed for information only: still not accepted.** With its overlay, v2's information ratio is now below v1's in both windows (0.35 against 0.38, and 0.41 against 0.45). The verdict was not up for review.

### Checks
| Required check | Result |
|---|---|
| 1. `quant_baseline_v1` still verifies | PASS, bit-identical |
| 2. Old universe through the new scoring path | 12 dates, both models: every sub-score, overall score, rank and eligibility flag identical |
| 3. New engine with both corrections off equals the old engine | identical in all 6 strategy-window pairs (difference 0.0) |
| 4. Audit of every corrected run | 76 corrected runs, 0 violations |

`quant_baseline_v2` is frozen (`config/baselines/quant_baseline_v2.lock.json`) and `qa baseline verify --id quant_baseline_v2` passes. Its results equal the study's.

## Deviations
1. **Check 2, raw indicators.** The plan asked for exact equality. Scores are exactly equal. When every raw factor is recomputed from prices, RSI, ADX and MACD differ by at most 5e-9 for 4 stock-dates with short histories, because the price block starts on another date. The corrected snapshots reuse the stored raw factors for every share that was already in the universe, so they do not carry this difference.
2. **Correction 3 alone** uses the joint limits on the few rebalances where a holding has no price, since the old sizing cannot leave room for it.
3. **Not re-run:** the other Phase 4 strategies (momentum only, low volatility and so on), the walk-forward study and the v2 variant study. Their published numbers still contain the three errors.

## Live data problems found on the way (2026-12-23)
They touch the live database only. The frozen inputs and every result above are unaffected, and the scores up to 22 Dec were made before the refresh that caused them.
1. **Past dividends rewritten.** Bosch's 1:5 split and 3:1 bonus went ex on 23 Dec (one share became 20). yfinance listed only the split and rescaled its history while the refresh ran, so all 28 stored dividends came back five times too large. They were restored, the bonus was recorded by hand (`source = manual`) and the share count was corrected. `ingest_corporate_actions` now keeps a recorded dividend or split when the vendor's value moves by more than 20%, and reports it.
2. **A split created a second company.** `sync_instruments` looked shares up by their current ISIN only, and a split changes the ISIN. Five empty duplicates (BOSCHLTD, INTERARCH, KAPSTON, SPAL, VGL) were removed, and the sync now follows an ISIN change. Bosch would otherwise have had no price history from 23 Dec on.
3. **Reproducing the snapshots.** `corrected_history` needs the exported November database. It was restored from `quant.dump` for this work and removed afterwards; the 469 snapshots per model are kept in `data/snapshots/LIQUID_500_EQ/`.
