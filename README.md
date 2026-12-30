# Quant Analyst – Indian Equity Intelligence Platform

An independent research platform for NSE equities. It owns its own data pipeline, factor models, scoring and ranking, and uses external services only for raw data.

This repository implements **Phases 1–4** of the platform roadmap: data and quant engines, the **Phase 4 strategy research framework** ([plan and results](docs/plans/phase-4-backtesting.md)) and the **Phase 3 research dashboard** ([plan](docs/plans/phase-3-dashboard.md)):

- **Data engine:**
  - NSE instrument master and Nifty 500 membership snapshots
  - Raw end-of-day prices (NSE bhavcopy, plus yfinance for backfill)
  - Corporate actions and adjustment factors
  - Quarterly and annual fundamentals
  - Data-quality validation and freshness tracking, all point-in-time
- **Quant engine:** fundamental, valuation, technical, momentum, risk and regime factors; industry-relative normalisation; the composite **Quant Score (0–100)**; ranking; versioned score snapshots.
- **API:** FastAPI endpoints for search, stock research, scores and score history, a multi-factor screener, market overview and system freshness.

- **Strategy research (Phase 4):**
  - Survivorship-free 10-year NSE history and point-in-time historical scores.
  - Strategy backtests with Indian costs and slippage.
  - Factor IC research and walk-forward validation, all reproducible and flagged for data quality.

- **Research dashboard (Phase 3):** Next.js app in `apps/web`. It covers:
  - Nifty 500 rankings and screener
  - stock research pages with all six sub-scores and every factor
  - weekly score history with "what changed"
  - sector comparisons
  - market regime
  - Phase 4 strategy results against the Nifty 50 TRI

- **`multi_factor_v2`:** a separately versioned candidate model with a pre-registered study ([design, results and verdict](docs/plans/multi-factor-v2.md); run with `python -m workers.jobs.v2_study`).
  - The study did not accept v2, so v1 stays the default.
  - v2 is frozen and scored nightly beside v1 for forward comparison.

- **Frozen quantitative baseline (Phase 4.5):** `quant_baseline_v1` pins v1 top 20, v2 top 20 and v2 top 20 with the bear overlay, with their inputs and results ([details](docs/plans/phase-4.5-baseline.md)).
  - `qa baseline verify` re-runs them and requires bit-identical results. Data drift in the live database is reported separately.
- **Corrected baseline (Phase 4.6):** `quant_baseline_v2` is the reference for new work. It fixes three errors in the original backtests: funds ranked as shares, a position limit that could be broken, and sales without a price ([plan and results](docs/plans/phase-4.6-corrected-backtests.md)).
  - `qa baseline verify --id quant_baseline_v2` checks it. `quant_baseline_v1` stays frozen as the earlier record.
  - The nightly scores were never affected.
- **Phase 5a (price-based ML):** run exactly as [pre-registered](docs/plans/phase-5-ml-preregistration.md) on the frozen baseline (`qa ml-study`).
  - `ml_price_v1` was **not accepted**: its residual IC is significant, but the 50/50 combined ranking did not beat v1 across folds or on grid median IR, and the shuffled control was borderline.
  - v1 stays the default. Predictions and combined rankings are kept in their own versioned stores under `data/ml/`.
- **Phase 5b (ML shadow tracking):** the frozen `ml_price_v1` is scored nightly from the v1 and v2 runs into `data/ml/shadow/` only, and never promoted ([plan](docs/plans/phase-5b-ml-shadow.md)).
  - `qa ml-shadow freeze|verify|score|report`. The report tracks residual IC at 21 and 63 days, prediction stability, agreement with v1 and v2, and research top-20 portfolios.

- **Shuffled-control investigation:** a post-hoc record that does not alter Phase 5a ([findings](docs/research/ml-control-investigation.md)).
  - The control is unbiased. Seed 0 was a tail draw, and across 61 seeds the mean t is about 0.
  - Noise models scored on real returns spread wider than the permutation null, which informs the design of the next pre-registration.

Next: a new ML pre-registration (post-freeze data only) and the AI analyst (Phase 6) are on hold until shadow tracking is established.

> Research and analytics only. No order execution. Outputs are quantitative research, not investment advice.

## Layout

```
apps/api/            FastAPI app (routers call repositories + quant_engine; no maths in routers)
apps/web/            Next.js research dashboard (server-rendered; formats and plots API data, no calculations)
quant_engine/        Pure pandas factor / scoring / ranking library: no DB, no HTTP
backtesting/         Pure strategy research framework: specs, portfolio, costs, simulator, metrics, research
  technicals/ momentum/ risk/ fundamentals/ valuation/ regime/ scoring/ ranking/
data_engine/         Providers (NSE archives, bhavcopy, yfinance), ingestion, CA adjustment, validation
database/            SQLAlchemy models, Alembic migrations (TimescaleDB hypertables), repositories
workers/             `qa` CLI + Celery tasks/beat schedule; jobs are plain functions
config/              universe.yaml, scoring/*.yaml (model), strategies/*.yaml, costs/*.yaml (all versioned)
docs/roadmap.md                     Full platform plan (from the roadmap doc) + phase status
docs/plans/                         Per-phase implementation plans (approved plan + as-built notes)
docs/quant_methodology/scoring.md   Every factor, weight, rule and known limitation
tests/               unit/ model_validation/ (look-ahead guards) integration/ (real Postgres)
```

## Quick start (Windows / PowerShell or Git Bash)

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"
cp .env.example .env                 # set API_KEY

docker compose up -d db redis        # TimescaleDB on localhost:5434, Redis on 6379
.venv/Scripts/qa db-upgrade          # migrations: tables, hypertables, adjusted_daily_prices view

.venv/Scripts/qa sync-universe                       # NSE equity list + Nifty 500 snapshot
.venv/Scripts/qa backfill-prices --years 10          # prices + corporate actions + factors + validation
.venv/Scripts/qa ingest-fundamentals --no-actions    # statements + profile (~20 min for 500 names)
.venv/Scripts/qa ingest-actions                      # re-run splits/dividends + adjustment factors alone
.venv/Scripts/qa daily-eod --catch-up-days 5         # NSE bhavcopy (authoritative raw EOD)
.venv/Scripts/qa score                               # versioned Quant Score snapshot
.venv/Scripts/qa coverage                            # what's loaded + freshness

.venv/Scripts/uvicorn apps.api.main:app --port 8001  # docs at http://localhost:8001/docs
```

The database is published on host port **5434** and the API runs on **8001**, because 5432, 5433 and 8000 were already in use on the development machine. Change them in `docker-compose.yml` and `.env` if you like.

For a quick smoke run, add `-s RELIANCE -s TCS -s HDFCBANK -s INFY -s ITC` to `backfill-prices` and `ingest-fundamentals`.

### Strategy research (Phase 4)

```bash
.venv/Scripts/qa backfill-bhavcopy --years 10        # every NSE stock, every session (~2h one-time, resumable)
.venv/Scripts/qa rebuild-actions                     # infer splits/demergers from overnight gaps + rebuild factors
.venv/Scripts/qa score-history --start 2017-12-01 --workers 4   # weekly point-in-time snapshots (LIQUID_500)
.venv/Scripts/qa backtest momentum_only --rebalance M --top-n 20
.venv/Scripts/qa backtest-headline                   # all strategies + baselines, long and common windows
.venv/Scripts/qa backtest-grid                       # rebalance W/M/Q x top 10/20/30/50 x equal/inverse-vol
.venv/Scripts/qa factor-research                     # rank IC, quintiles, drop-one, sector concentration
.venv/Scripts/qa walk-forward --variant price_only   # out-of-sample: doc vs equal vs robust IC weights
.venv/Scripts/qa import-benchmark NIFTY_50_TRI -f data/manual/tri/nifty50   # TRI (browser download)
.venv/Scripts/qa import-filing-dates -f data/manual/filings --dry-run       # actual NSE filing dates
```

The method and its limitations are described in [docs/quant_methodology/backtesting.md](docs/quant_methodology/backtesting.md). How to download TRI benchmarks and actual filing dates is in [docs/guides/data-downloads.md](docs/guides/data-downloads.md).

### Research dashboard (Phase 3)

```bash
cd apps/web
npm install
cp .env.example .env.local        # QA_API_URL=http://localhost:8001, QA_API_KEY = the API's API_KEY
npm run build && npm start        # http://localhost:3000  (or `npm run dev` while developing)
```

The API must be running on port 8001.
- **Rendering:** pages render on the server, so the API key never reaches the browser.
- **Current rankings:** come from the latest `NIFTY_500` scoring run (`qa daily-eod` then `qa score`).
- **History and strategy pages:** read the weekly `LIQUID_500` research snapshots and the stored Phase 4 runs.

### Scheduling

```bash
docker compose --profile workers up -d --build    # Celery worker + beat (Asia/Kolkata)
```

Running everything on one Windows laptop (WSL, Docker, moving data across, backups): [docs/guides/windows-base-setup.md](docs/guides/windows-base-setup.md). `qa catch-up --dry-run` lists any session the nightly runs missed. On that laptop Windows Task Scheduler runs the pipeline (`scripts/install-nightly.ps1`) instead of these containers; don't run both.

| Schedule | Task |
|---|---|
| Mon–Fri 19:00 (retries 21:00, 23:00) and daily 08:30 | `daily_eod` (bhavcopy, benchmarks, validation), then `catch_up`: scores every session still missing for each tracked model, then the shadow models |
| Saturday 09:00 | fundamentals, corporate actions, adjustment factors |
| Sunday 08:00 | universe sync (equity list + index snapshot) |

### Company announcements (for stock research)

`scripts/nightly.ps1` also saves what companies tell NSE that day, from [NSE's announcements feed](https://www.nseindia.com/rss-feed). Look here first when researching a stock: "what happened, and when?"

```bash
.venv/Scripts/qa news-search -s RELIANCE --since 2027-01-01     # one stock, newest first, as JSON
.venv/Scripts/qa news-search --kind order --since 2027-01-01    # one kind over all stocks (`--kinds` lists them)
.venv/Scripts/qa news-search -q "solar"                         # words in the name, heading or text
.venv/Scripts/qa news                                           # save now by hand (skipped if saved in the last 40 minutes)
```

- **Each row:** symbol, exact time (IST), plain-word kind, short text, the text as filed, link to the filing, and when it was first saved.
- **Paperwork** (newspaper notices, trading windows and so on) is marked `routine` and left out unless you add `--routine`.
- **Not in the scores.** No scoring, backtest or ML code reads it, and a test checks that. Using it there needs its own pre-registered study.
- **Limits:** company statements only, not press stories. The history starts on 31 Dec 2026. The feed empties at midnight, so a night without a run is a gap, and so are the last few minutes before midnight.
- **Private data:** the feed files (`data/raw/nse_announcements/`) and the database stay on the computer. Don't commit or republish them: NSE's terms restrict automated collection.
- **Labels:** the rules are in `data_engine/normalization/announcement_kind.py`. After changing them, run `qa news-search --relabel`.

## API

Every request needs the header `X-API-Key: <API_KEY>`. Every response has this shape:

```json
{"data": ..., "meta": {"as_of": "...", "model_version": "...", "data_freshness": {...}, "unavailable_metrics": [...]}}
```

| Method | Path | What |
|---|---|---|
| GET | `/api/v1/announcements?symbol=&since=&until=&kind=&q=&routine=` | search company announcements (`/announcements/kinds` counts each kind) |
| GET | `/api/v1/stocks/{symbol}/announcements` | one stock's announcements |
| GET | `/api/v1/stocks?q=` | search by symbol / name / ISIN |
| GET | `/api/v1/stocks/{symbol}` | profile, latest price, latest score, index memberships |
| GET | `/api/v1/stocks/{symbol}/prices?start&end&adjusted` | OHLCV (adjusted or raw) |
| GET | `/api/v1/stocks/{symbol}/fundamentals?period_type=A\|Q&as_of` | point-in-time statements, ratios, valuation |
| GET | `/api/v1/stocks/{symbol}/technicals?as_of` | indicator snapshot + series |
| GET | `/api/v1/stocks/{symbol}/risk?as_of` | risk + momentum metrics |
| GET | `/api/v1/quant/{symbol}/score?as_of` | Quant Score with per-factor breakdown |
| GET | `/api/v1/quant/{symbol}/score/history` | score snapshots over time |
| GET | `/api/v1/quant/rankings?sector` | top-ranked stocks |
| POST | `/api/v1/screener/run` | multi-factor screener |
| GET | `/api/v1/screener/filters` | available filters and units |
| GET | `/api/v1/market/overview` | Nifty levels, regime, breadth, sector performance |
| GET | `/api/v1/system/freshness`, `/ingestion-runs`, `/data-quality` | pipeline status |
| GET | `/api/v1/strategies` | strategy specs + latest run |
| POST | `/api/v1/backtests/run` | run and store a backtest |
| GET | `/api/v1/backtests`, `/backtests/{id}`, `/backtests/{id}/trades`, `/backtests/compare?ids=` | results, NAV, holdings, trades, side-by-side |
| GET | `/api/v1/research/factor-ic`, `/research/walk-forward?variant=` | latest research results |

Screener example. Units: market cap in ₹ crore, ratios and growth in percent; `min_revenue_growth` uses 3-year revenue CAGR.

```bash
curl -X POST localhost:8001/api/v1/screener/run -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" -d '{
  "universe": "NIFTY_500",
  "filters": {"min_market_cap": 1000, "min_roe": 15, "min_revenue_growth": 10, "max_debt_to_equity": 1},
  "ranking": {"model": "multi_factor_v1", "sort": "descending"}
}'
```

## Tests

```bash
.venv/Scripts/pytest tests/unit tests/model_validation   # no DB needed
.venv/Scripts/pytest tests/integration                   # needs `docker compose up -d db`; uses the quant_test DB
```

The `model_validation` tests guard against look-ahead. Results published on 15 Aug must not affect a 10 Aug score, and poisoned future prices must not change any factor.

## Data sources and limitations (v1)

| Data | Source | Notes |
|---|---|---|
| Instrument master, index lists | NSE archives (`EQUITY_L.csv`, `ind_nifty500list.csv`) | ISIN-keyed; internal permanent `instrument_id` |
| Daily EOD prices | NSE CM bhavcopy (UDiFF since 2024-07-08, legacy before) | Authoritative raw prices; overwrites other sources |
| Historical backfill | yfinance | Yahoo closes are split-adjusted, so they are **converted back to raw** before storage, then reconciled against the bhavcopy |
| Corporate actions | yfinance | Yahoo reports bonuses as splits |
| Fundamentals | yfinance | About 4–5 years. **Publication dates are estimated** (period end + 45 days quarterly / + 60 days annual) and flagged `pit_quality='estimated'` |
| Benchmarks | yfinance `^NSEI`, `^CRSLDX` | Also used as the trading-session calendar |

- Providers implement `data_engine/providers/base.py`. A licensed vendor, or an NSE XBRL filings provider for true filing dates, can be swapped in without touching the engine.
- **Survivorship bias:** index membership history begins with the first `sync-universe` snapshot. Earlier scoring dates fall back to the earliest snapshot and the run records `survivorship_fallback: true`.
- **Licensing:** NSE archive files and Yahoo data are used here for internal research and development. Review data licensing before any commercial display or redistribution. Have securities-law counsel review the product (SEBI Research Analyst rules) before offering any recommendations.

## Next phases

3. Next.js research dashboard and screener UI.
4. Backtesting / strategy lab, which validates or replaces these weights: walk-forward, costs, slippage, survivorship-free universe.
5. ML ranking models.
6. AI analyst over the deterministic quant tools.
