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
