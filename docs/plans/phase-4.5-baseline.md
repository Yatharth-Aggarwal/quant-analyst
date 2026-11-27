# Phase 4.5: the frozen quantitative baseline

> **Status: frozen 2026-11-27** (code `05c4632`), lock `config/baselines/quant_baseline_v1.lock.json`. The ML evaluation protocol that is measured against this baseline is pre-registered in `docs/plans/phase-5-ml-preregistration.md`.

## Why
- **The problem.** Every later model (Phase 5 ML, any v3) has to be compared with something that cannot move. Until now the reference was "re-run the backtest". But the live database changes every night, and snapshot sets can grow.
- **The baseline.** `quant_baseline_v1` pins:
  - the window;
  - the scoring configs;
  - the strategies;
  - the exact market inputs;
  - the full results.

  `qa baseline verify` proves that the current code still reproduces them bit for bit.
- **What it leaves alone.** The baseline changes nothing about v1, the frozen v2 or their nightly forward tracking. It only *reads* their weekly snapshots.

## What is frozen
| Item | Value |
|---|---|
| Definition | `config/baselines/quant_baseline_v1.yaml` (never edited after the lock; a changed baseline is a new id) |
| Universe | LIQUID_500 (point-in-time membership, as in Phase 4) |
| Window | weekly snapshots 2017-12-01 → **2026-11-20** (469 dates, the last weekly-grid date both models have); sessions to **2026-11-26** |
| Fundamental window | from 2023-05-26 (the Phase 4 rule: quality and valuation cover at least 50%) |
| Scoring configs | `multi_factor_v1` `335901e7af9b892f`, `multi_factor_v2` `c4838b4baae93a30` (the run refuses if either hash changes) |
| Costs and cash | `india_delivery_v1`; uninvested weight earns 0% |
| Benchmark | Nifty 50 TRI |
| Frozen inputs | `data/baselines/quant_baseline_v1/` (local, about 73 MB, not in git): 4,573,319 return rows for 3,674 instruments, the sector map, and the Nifty 50/500 price and TRI series. Each has a content digest in the lock. |
| Snapshot digests | content digests (file names and bytes) of the 469 v1 and 469 v2 snapshots in the window |

## The three strategies
All three are monthly, top 20, equal weight, after costs. NAV runs from the window start (or the fundamental start) to 2026-11-26.

| Id | Score | Portfolio rule | Long: CAGR · Sharpe · MaxDD · IR | Fundamental: CAGR · Sharpe · MaxDD · IR |
|---|---|---|---|---|
| `v1_top20` | v1 overall (the default model) | fully invested | 16.7% · 0.54 · −44.7% · 0.32 | 16.3% · 0.51 · −30.8% · 0.34 |
| `v2_top20` | frozen v2 (S + T + Q1), sector-neutral rank | fully invested | 16.7% · 0.55 · −40.4% · 0.32 | 18.0% · 0.61 · −30.4% · 0.45 |
| `v2_top20_bear` | frozen v2 | bear-market overlay (below) | 17.3% · 0.62 · −27.7% · 0.32 | 18.1% · 0.64 · −26.0% · 0.46 |

- **Full precision.** The lock holds every metric, plus digests of each NAV, holdings, trades, cash and benchmark-NAV series.
- **Consistency with the study.** These numbers match the v2 study and its post-hoc diagnostic to about 0.001. The small differences come from the window: the study also used the off-grid latest snapshots.

## Reproducibility: `qa baseline verify`
There are two independent questions, and they are reported separately:

1. **Does the code still reproduce the baseline?** *(This decides PASS or FAIL.)*
   - **Checks.**
     - The definition is unchanged.
     - The pinned state is unchanged: config hashes, cost-model hash, risk-free rate and strategy-spec hashes.
     - The snapshot contents are unchanged.
     - The frozen inputs are intact.
     - Every strategy and window is re-run on the frozen inputs, and each result is compared with the lock **bit for bit**: every metric at full float precision, and every series digest.
   - **At freeze,** each strategy was run twice and the two runs had to be identical.
2. **Has the live database drifted from the frozen inputs?** *(This only warns.)*
   - The window's inputs are rebuilt from the database and compared with the frozen digests.
   - A later corporate action that rescales total-return levels without changing any daily return counts as *equivalent*.
   - A real drift, such as a restated price, is a WARN. It does not undermine the baseline, because the baseline runs on its frozen copy.

**Exit codes.** `qa baseline verify` exits 1 on any FAIL. `qa baseline verify --skip-data-check` runs only the first question. If the frozen copy is missing (on another machine, say), verify falls back to the live database, but only when its inputs have exactly the frozen digests.

**Tests.** `tests/integration/test_baseline.py`:
- freeze, then a verify that is bit-identical;
- refusal to overwrite a lock;
- a FAIL on a result changed by 1e-12;
- a FAIL on a tampered frozen input.

## Backup and restore
- **What's at risk.** Re-running `qa baseline verify` needs two things that are not in git: the frozen inputs, and the 938 snapshot files inside the window.
- **The archive.** `data/backups/quant_baseline_v1.tar` (258 MB, 943 files) holds those files, together with the definition, the lock and a `quant_baseline_v1.SHA256SUMS` manifest.
  - The tar's SHA-256 starts `a0dcf06710775d2d`.
  - It sits on the same disk as the project, so **keep a copy off the machine** (an external drive or cloud storage).
- **Restore.**
  1. Extract the archive at the project root. The paths inside are relative to the root.
  2. Check the files with `sha256sum -c quant_baseline_v1.SHA256SUMS`.
  3. Run `qa baseline verify`.

## The bear-market overlay
- **Purpose.** Phase 4 found that every price sub-score has negative IC in bearish regimes, and that top-20 drawdowns reach −45% to −50%. The overlay is a **portfolio rule, not part of any score**. It cuts equity exposure when the market regime is bearish, and it does not try to predict which stocks do well.
- **Rule** (pre-registered in `docs/plans/multi-factor-v2.md`; nothing tuned).
  - At each monthly rebalance, the regime is checked with `regime_rules_v1` on the Nifty 50 at the signal date.
  - If the regime is **bearish**, the portfolio holds **50%** equities and 50% cash. Otherwise it holds 100% equities.
  - The regime rule is v1's, unchanged.
- **Its three pre-registered criteria** (long window, 0% cash, against the same strategy without the overlay):

| Criterion | v1 + overlay (the study test) | v2 + overlay (baseline) |
|---|---|---|
| Max drawdown improves by at least 5 pp | −44.7% → −33.1% (**+11.6 pp**) ✓ | −40.4% → −27.7% (**+12.7 pp**) ✓ |
| CAGR falls by no more than 1.5 pp a year | 16.6% → 16.6% ✓ | 16.7% → 17.3% ✓ |
| Sharpe is no lower | 0.54 → 0.57 ✓ | 0.55 → 0.62 ✓ |

- **Result.** The overlay passed all three criteria and was adopted into the v2 *strategy*.
- **The IR limitation.**
  - The v2 acceptance test then used the information ratio against the Nifty 50 TRI. That benchmark is always fully invested.
  - Holding 50% cash in a bearish regime creates tracking error by construction, and it gives up active return in the rebounds that often follow. So IR penalises a risk-reducing overlay even when the overlay does its job.
  - Across the robustness grid, v2's median IR was 0.36 with the overlay and 0.52 without it (long window). v1's was 0.39, so v2 with the overlay was not accepted.
  - This was a **flaw in the protocol**, not evidence that the overlay failed out of sample. Every test so far used the same 2017–2026 history, so none of it is out of sample.
  - A portfolio overlay should be judged on absolute risk-adjusted measures, and the score changes on IR, separately. This is recorded as deviation 1 in the v2 plan.
- **Status.**
  - The overlay is an **independently tracked portfolio strategy**: `v2_top20_bear` in the baseline, forward-tracked next to `v1_top20` and `v2_top20`.
  - There is no further historical search over its parameters (the 50% level, the bearish-only trigger, the regime rule) and no variant on the 2017–2026 data. Any change is a new pre-registration validated after the freeze.
- **At the forward reviews** (2027-05-27 and 2027-11-27):
  - `v2_top20_bear` is compared with `v2_top20` on the same three criteria: drawdown, CAGR and Sharpe.
  - IR against the TRI is reported for information only.
  - If no bearish regime occurs in a review window, the overlay has not been tested in that window, and the review says so instead of drawing a conclusion.
  - This criterion is set now, before any data after the freeze exists.

## What the baseline is for next
- Phase 5a (price-based ML) is evaluated on exactly these frozen inputs and against `v1_top20`, under `docs/plans/phase-5-ml-preregistration.md`.
- No ML code is written before that protocol is committed.
