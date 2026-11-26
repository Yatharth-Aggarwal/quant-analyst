# Phase 3 plan: Research Dashboard

## Context
Phase 4 showed that the `multi_factor_v1` doc weights are **not supported out of sample**: price factors carry the model, and quality has negative IC. The dashboard therefore presents v1 as a *research view*, not a recommendation engine. Every screen shows the model version, the as-of date, data freshness and any exploratory caveats.

The order agreed on 2026-11-26:
1. Phase 3 dashboard (this plan)
2. `multi_factor_v2`, as a separately versioned model, validated out of sample
3. Phase 5 ML, which complements the deterministic engine and never replaces it
4. AI analyst

## Scope
1. **Nifty 500 rankings and screener:** filter by sector, industry, overall score, each sub-score, market cap and name; sortable; paginated.
2. **Stock research page:** quant score with the six sub-scores and every factor (raw value, peer percentile, direction, missing / not applicable), price chart, fundamentals, technicals, risk, peers.
3. **Six-factor breakdowns** on the ranking table, the stock page and the sector pages.
4. **Sector rankings and comparisons:** sector medians for every sub-score, breadth and returns, top names, and sector score trends.
5. **Market regime indicator:** current regime and volatility state, plus regime history over the Nifty chart.
6. **Historical score and factor trends:** weekly score, rank and sub-score history since 2017, raw factor trends, and "what changed" over 1/3/6/12 months, with each sub-score's exact contribution to the overall change.
7. **Strategy and benchmark performance:** the Phase 4 headline runs against the Nifty 50 TRI and the universe equal-weight baseline, growth-of-1 and drawdown charts, the walk-forward results and the factor IC table, with every caveat shown.

Out of scope for now: persisted saved screens and watchlists (browser-local for now), portfolio intelligence, ML insights, the AI report, and user accounts. The roadmap places these later.

## Architecture
```
browser ──> apps/web (Next.js App Router, TypeScript, Tailwind)
              │  server components + /api/qa/* proxy route (adds X-API-Key; the key never reaches the browser)
              v
            apps/api (FastAPI /api/v1)  ──> repositories ──> Postgres/Timescale + Parquet snapshot store
                                        └─> quant_engine (regime classification only; no new maths)
```
- **The frontend does no financial calculations** (roadmap rule). It formats and plots what the API returns.
- **Routers stay thin.** New aggregation logic lives in `apps/api/dashboard.py`, which calls repositories and `quant_engine`.
- **Universes:**
  - *Current* rankings use the latest **NIFTY_500** scoring run (constituents as of today).
  - *History* comes from the weekly **LIQUID_500** research snapshots (2017 →), the survivorship-free proxy used in Phase 4. The two peer groups differ slightly, so history is labelled as such.
- **Charts:**
  - `lightweight-charts` for price, score and regime time series
  - `recharts` for bars and the strategy growth curves

## New / extended API
| Endpoint | Purpose |
|---|---|
| `GET /quant/rankings` (extended) | filters (sector, industry, q, min overall / sub-scores, min market cap, eligible only), sort, offset/limit, total, sector list, weights |
| `GET /quant/sectors` | per-sector counts, median sub-scores, returns, share of the top 50, top names |
| `GET /quant/sectors/history` | weekly median overall score per sector (LIQUID_500 snapshots) |
| `GET /quant/{symbol}/history` | weekly overall / rank / sub-score history, raw factor series, and "what changed" windows with sub-score contributions |
| `GET /quant/{symbol}/peers` | industry peers (falling back to sector) from the latest run |
| `GET /market/regime/history` | weekly Nifty 50 close plus regime and volatility state |
| `GET /strategies/performance` | latest Phase 4 headline runs (both windows), monthly growth-of-1 incl. benchmark, drawdowns, walk-forward and IC summaries, data-quality classification |

## Pages
- `/`: Market overview (regime, Nifty 50/500 and TRI, breadth, sector heat table, top 10, freshness)
- `/rankings`: screener
- `/stocks/[symbol]`: research page
- `/sectors` and `/sectors/[sector]`
- `/strategies`: strategy lab (read-only Phase 4 results)
- `/data`: data quality and freshness, and model / methodology notes

## Verification
- API integration tests for every new endpoint on the synthetic test DB.
- Web: `tsc --noEmit`, `next lint`, `next build`.
- Smoke check against the real DB: start both servers, then load every page.
- Docs: this file's "As built" section and the README.

---

## As built (2026-11-26)

**Backend**
- `apps/api/dashboard.py` holds the read-side aggregations. Routers stay thin.
- Seven endpoints were added or extended (table above). Each returns the standard envelope: as-of date, model version, freshness and unavailable metrics.
- The weekly snapshot panel (470 dates × 500 stocks, every raw factor) is cached in memory, keyed by the snapshot-store digest. It is warmed in a background thread at API startup, so the first history request no longer pays the ~6 s Parquet load.
- **What changed** splits each overall-score change exactly into sub-score contributions:
  - Formula: overall = Σ aᵍ·sᵍ, where aᵍ is each weight re-normalised over the sub-scores present.
  - Each window reports a `residual`, which is 0.00 on real data.
  - A `coverage_changed` flag marks windows where a sub-score appeared or disappeared.
- Runs shorter than a year are flagged `too_short` and listed last, so 0.5-year annualised numbers (e.g. growth_only's 61%) are never presented at face value.
- Packaging fix: `backtesting` was missing from the setuptools package list. Tests had passed only because they run from the repo root.

**Frontend (`apps/web`)**
- Built on Next.js 16.4, React 19.3, Tailwind 4, Recharts 3.11 and Lightweight Charts 5.3.
- With Cache Components on, every page is a static shell and data streams in per section behind `<Suspense>`. The build needs no running API.
- The screener is a plain GET form, so each screen is a shareable URL.
- **Pages:**
  - Overview: regime, benchmarks, breadth, regime-shaded Nifty chart, top ranked, sector snapshot
  - Rankings / screener: filters, sortable columns, paging
  - Stock: score card, price, score history with sub-score small multiples, what changed, six-factor breakdown, annual / quarterly financials with filing status, technicals / risk, peers
  - Sectors: scorecard and 20 trend panels
  - Sector detail: profile, trend vs all sectors, constituents
  - Strategies: Phase 4 headline for both windows, growth-of-₹1 and drawdown with show/hide, walk-forward, factor IC by regime, drop-one
  - Data & method: freshness, jobs, open data-quality issues, method summary
- **Charts:**
  - Validated categorical palette, with separate selections for light and dark mode.
  - Diverging blue / grey / red tint around the peer median of 50.
  - Colours are fixed per entity, status colours always carry a label, and there are no dual axes.

**Verification**
- API: `tests/integration/test_dashboard_api.py` checks filters, sorting and paging, the sector maths, history decomposition (contributions sum to the change), peers, regime and strategy curves.
- Web: `tsc`, `eslint` and `next build` are clean.
- Smoke run against the real database:
  - All seven page types return 200 with no console errors in production or development mode. That includes an unknown symbol (not-found page), a filtered screen, the long-window tab and dark mode.
  - The one hydration error found, a `<div>` inside a `<p>`, was fixed.

**Not done yet (roadmap §11, phase 3):**
- saved screens and watchlists persisted server-side
- stock-vs-stock comparison
- the per-instrument "score history" from nightly `NIFTY_500` runs, which accumulates going forward; history currently comes from the weekly `LIQUID_500` research snapshots and is labelled as such
