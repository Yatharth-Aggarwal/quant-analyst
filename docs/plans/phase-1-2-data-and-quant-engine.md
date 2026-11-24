# Phase 1–2 plan: Data Engine + Quant Engine + API

> Status: **built** (2026-11-24). Approved plan below; see "As built" at the end for what changed during implementation.

## Context
The user's Google Doc ("Quant Analyst – Complete Platform Architecture & Development Roadmap") describes an Indian-equity (NSE/BSE) research platform. It owns its own scoring and methodology, uses external services only for raw data, and has a quant engine that works without any AI layer. The full roadmap has 7 phases over about 24 weeks. The user chose to build **Phases 1–2 first**:
- **Phase 1 (doc §3, §9, §11):** instrument master, daily OHLCV, fundamentals, corporate-action adjustment, validation and freshness, all point-in-time.
- **Phase 2 (doc §4):** fundamental, technical, momentum, valuation, risk and regime factors; industry-wise normalization; the composite Quant Score; ranking; versioned score snapshots.
- These are exposed through a FastAPI backend. No frontend yet.

Decisions already made:
- Universe: **Nifty 500**, analysed **end-of-day**.
- Data: **free sources behind a pluggable provider interface**, so a licensed vendor can be swapped in later.
- Infrastructure: **local Docker** (Postgres + TimescaleDB + Redis); AWS is deferred.

Environment:
- `c:\Users\pc\Desktop\Quant_Model` is empty and is not a git repo.
- Installed: Python 3.13, Docker 27 + Compose v2, git, and Node 22 (Node is unused for now). `uv` is not installed, so use `python -m venv` and pip.

## Repository layout (subset of doc §12, monorepo, one Python project)
```
Quant_Model/
├── pyproject.toml              # one installable project: data_engine, quant_engine, database, workers, apps.api
├── docker-compose.yml          # timescale/timescaledb-ha:pg16, redis:7, worker + beat containers
├── .env.example                # DATABASE_URL, REDIS_URL, API_KEY, NSE user-agent
├── config/
│   ├── universe.yaml           # NIFTY_500, min history, liquidity floor
│   └── scoring/multi_factor_v1.yaml   # factor list, direction, weights, winsor %, sector overrides
├── apps/api/                   # FastAPI: main.py, deps.py, routers/{stocks,quant,screener,market,system}.py, schemas/
├── data_engine/
│   ├── providers/              # base.py (Protocol) + nse_archives.py, nse_bhavcopy.py, yfinance_provider.py
│   ├── ingestion/              # instruments, index_constituents, prices, corporate_actions, fundamentals
│   ├── normalization/          # symbol→instrument_id mapping, line-item mapping to a canonical chart of accounts
│   ├── corporate_actions/      # adjustment-factor computation, adjusted price series
│   ├── validation/             # OHLC sanity, gaps vs trading calendar, jump-without-CA, reconciliation, staleness
│   └── calendar.py             # NSE trading calendar (derived from bhavcopy dates + holiday list)
├── quant_engine/               # PURE pandas functions, no DB/HTTP imports (doc rule: reusable package)
│   ├── fundamentals/  technicals/  momentum/  valuation/  risk/  regime/
│   ├── scoring/                # pipeline: flag → winsorize → industry normalize → sub-scores → weights → eligibility
│   └── ranking/
├── database/
│   ├── models.py               # SQLAlchemy 2.0 ORM
│   ├── migrations/             # Alembic (+ create_hypertable for daily_prices)
│   └── repositories/           # point-in-time readers: prices_asof(), fundamentals_asof(), universe_asof()
├── workers/
│   ├── cli.py                  # Typer CLI `qa ...` (each job is a plain function)
│   ├── celery_app.py           # thin Celery wrappers + beat schedule (runs in Docker, which avoids Windows Celery issues)
│   └── jobs/                   # sync_universe, backfill_prices, daily_eod, ingest_fundamentals, validate, compute_scores
├── tests/{unit,integration,model_validation}/  + tests/fixtures/ (small synthetic OHLCV + statements)
└── docs/quant_methodology/scoring.md   # every factor's formula, direction and sector exceptions
```
Dependencies: fastapi, uvicorn, sqlalchemy>=2, psycopg[binary], alembic, pydantic-settings, pandas, numpy, httpx, yfinance, pyyaml, typer, celery, redis, pytest, pytest-cov, ruff.
Do **not** use TA-Lib: it is hard to install on Windows, and the doc allows custom functions. All indicators are written in pandas and unit-tested.

## Data sources (free, each behind `providers/base.py` protocols)
| Data | Provider v1 | Notes |
|---|---|---|
| Instrument master | NSE `EQUITY_L.csv` (archives) | ISIN is the natural key; internal `instrument_id` is a surrogate |
| Nifty 500 constituents | NSE/niftyindices `ind_nifty500list.csv` | Industry column seeds the sector/industry mapping. Store snapshots with `valid_from`/`valid_to` so membership builds up over time and survivorship bias shrinks |
| Daily OHLCV (ongoing EOD) | NSE CM bhavcopy (UDiFF zip, `BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv.zip`) | Authoritative, unadjusted |
| Historical backfill (10y) | yfinance `SYMBOL.NS` (unadjusted OHLC via `auto_adjust=False`) | Reconciled against bhavcopy where the two overlap |
| Corporate actions | yfinance splits/dividends | NSE corporate-actions endpoint can be added later as a second provider |
| Fundamentals | yfinance quarterly/annual income, balance sheet, cash flow | **Limitation:** no filing date. `published_date` is estimated as period_end + 45 days (quarterly) or + 60 days (annual), the SEBI LODR deadlines, and stored with `pit_quality='estimated'`. An NSE XBRL provider is a follow-up that gives true filing dates. |
| Benchmarks | yfinance `^NSEI` (Nifty 50), `^CRSLDX` (Nifty 500) | Used for RS, beta and regime |

NSE archive requests need a browser User-Agent and a short delay between calls. `httpx` clients get retry/backoff, and raw files are cached under `data/raw/` (gitignored).

## Database schema (doc §9 domains needed for Phase 1–2)
- **Instrument master:**
  - `instruments` (id, isin, nse_symbol, bse_code, name, sector, industry, listing_date, delisting_date, status)
  - `instrument_symbol_history`
  - `index_constituents` (index_code, instrument_id, valid_from, valid_to)
- **Market data:**
  - `daily_prices`: a Timescale hypertable keyed on (instrument_id, trade_date), holding raw OHLCV, traded value, source, ingested_at and quality_status.
  - `benchmark_prices`
  - `adjustment_factors`: cumulative factor per instrument and date. An `adjusted_daily_prices` view is built from it, so raw prices are never overwritten.
- **Corporate:** `corporate_actions` (instrument_id, ex_date, action_type, ratio/amount, source).
- **Fundamentals:**
  - `financial_statements` in long format: instrument_id, period_end, period_type (Q/A/TTM kept separate), statement, line_item, value, published_date, pit_quality, source, ingested_at.
  - TTM figures are derived, not ingested.
- **Quant:**
  - `scoring_runs` (run_id, as_of_date, model_version, config_hash, started/finished, status)
  - `factor_values` (run_id, instrument_id, factor, raw, winsorized, normalized, flag)
  - `quant_scores` (run_id, instrument_id, quality, growth, momentum, technical, valuation, risk, overall, rank, eligible, missing_factors jsonb)
  - Rows are append-only (never overwritten), which gives the score history.
- **Regime:** `market_regimes` (as_of_date, regime, vol_state, inputs jsonb).
- **System:** `data_sources`, `ingestion_runs` (job, params, rows, status, errors), `data_quality_issues`, `audit_logs`.

## Quant engine (doc §4), pure functions with signature `(frames…, as_of_date) -> DataFrame`
- **Fundamentals:**
  - ROE, ROCE, operating margin, net margin, ROA.
  - Revenue CAGR (3Y and 5Y; 5Y only if history allows), profit CAGR, EPS growth, OCF growth.
  - D/E, interest coverage, current ratio, FCF, cash conversion (OCF/net income).
- **Valuation:** P/E, P/B, EV/EBITDA, P/S, FCF yield, computed with the market cap as of `as_of_date`.
- **Technicals:**
  - SMA 20/50/100/200, RSI(14), MACD(12,26,9), ROC, ATR(14), Bollinger(20,2), relative volume, OBV.
  - RS vs Nifty 50, distance to 52-week high, range breakout, ADX(14), MA alignment score.
- **Momentum:**
  - 1/3/6/12-month returns and 12-1 momentum (skip the last month so short spikes don't count).
  - Vol-adjusted momentum, sector-relative and market-relative strength.
- **Risk:** annualized vol, beta vs Nifty 50, max drawdown, Sharpe, Sortino, downside deviation, 95% historical VaR, ADV liquidity, gap risk (frequency and size of open-vs-prior-close gaps).
- **Regime (deterministic v1):**
  - Nifty vs its 200DMA plus the slope of its 50DMA gives bull, bear or sideways.
  - The percentile of 20-day realized vol over a 3-year window gives high, normal or low vol.
  - The regime is stored, and in v1 it is only reported; it does not change the weights.
- **Sector handling:** banks/NBFC/insurance (mapped from the NSE industry field) drop D/E, interest coverage, EV/EBITDA, current ratio and cash conversion, and lean on P/B, ROA and ROE. This is defined as overrides in `multi_factor_v1.yaml`.

**Scoring pipeline (doc §4.6, in this order):**
1. Compute factors.
2. Flag invalid values (NaN, negative-equity ROE, P/E on losses) and mark them as missing, never 0.
3. Winsorize at the 1st/99th percentile across the universe.
4. Turn each factor into a percentile within its industry group, falling back to sector when the group has fewer than 5 names, and flip direction where lower is better.
5. Each sub-score is the mean of its factor percentiles × 100. A sub-score needs at least 60% factor coverage, otherwise it is flagged.
6. Overall score = 25 Quality + 15 Growth + 20 Momentum + 15 Technical + 10 Valuation + 15 Risk, with weights renormalized over the sub-scores that are present.
7. Eligibility: Nifty 500 member as of the date, at least 252 days of price history, ADV above the floor, and no open critical data-quality issue.
8. Rank the eligible names and persist the run with its model_version and config_hash.

## API (doc §10 subset). Every response carries `as_of`, `data_freshness`, `model_version` and `unavailable_metrics`
- `GET /api/v1/stocks?q=` (search)
- `GET /api/v1/stocks/{symbol}`, `/prices`, `/fundamentals`, `/technicals`, `/risk`
- `GET /api/v1/quant/{symbol}/score` and `/score/history`
- `POST /api/v1/screener/run`: takes the doc's request shape (universe, filters such as min_market_cap / min_roe / min_revenue_growth / max_debt_to_equity, ranking.model, sort, as_of_date). It returns matches with factor scores, overall score, rank, freshness, failed metrics and model version.
- `GET /api/v1/market/overview`: regime, Nifty levels, breadth (advance/decline, % of stocks above 200DMA), sector performance.
- `GET /api/v1/system/freshness` and `/system/ingestion-runs`
- Auth: an `X-API-Key` header checked against a key in `.env`. This is the minimal version of doc Phase 1 "basic auth"; user management is deferred.
- Routers call repositories and `quant_engine`. Routers contain **no calculations** (doc rule).

## Jobs (Typer CLI, also scheduled by Celery beat)
- `qa sync-universe`: refreshes `EQUITY_L` and the Nifty 500 list, and updates the instruments and constituent snapshots.
- `qa backfill-prices --years 10 [--symbols ...]`: yfinance backfill, then corporate actions, then adjustment factors.
- `qa daily-eod --date`: pulls the bhavcopy and benchmarks, then runs validation and reconciliation.
- `qa ingest-fundamentals`
- `qa validate`
- `qa score --as-of YYYY-MM-DD [--model multi_factor_v1]`
- Beat schedule: daily-eod at 19:00 IST, then score. Fundamentals and the universe sync run weekly.

## Build order (milestones)
1. **Scaffold:** git init, pyproject, ruff/pytest config, docker-compose, `.env.example`, settings module, README.
2. **DB:** ORM models, Alembic migrations (including the hypertable and adjusted-prices view), repositories with point-in-time readers.
3. **Providers + ingestion:** NSE archives, bhavcopy, yfinance. Instruments, constituents, prices, corporate actions, fundamentals. `ingestion_runs` logging.
4. **Validation + adjustment:** checks, `data_quality_issues`, adjustment factors, trading calendar, freshness.
5. **Quant factors:** the fundamentals, valuation, technicals, momentum, risk and regime modules, each with unit tests.
6. **Scoring + ranking:** the pipeline, the YAML config, run persistence, score history.
7. **API:** routers, schemas, API-key auth, screener.
8. **Scheduling + docs:** Celery app and beat, `docs/quant_methodology/scoring.md`.

## Verification
- **Unit tests (`pytest tests/unit`):**
  - Indicator values checked against hand-computed fixtures (RSI, ATR, ADX, MACD, max drawdown, Sharpe, CAGR).
  - Winsorize/normalize behaviour, sector overrides, and weight renormalization when sub-scores are missing.
- **Point-in-time and leakage test (`tests/model_validation`):** a fixture statement published on 15 Aug must not affect a score with as_of 10 Aug (this is the doc's own example). Prices dated after `as_of` must never be read.
- **Integration tests (`tests/integration`, against the compose DB):** migrate, then ingest fixture files, then score, then call the API with `TestClient`.
- **End-to-end smoke run on real data:**
  1. `docker compose up -d`
  2. `alembic upgrade head`
  3. `qa sync-universe`
  4. `qa backfill-prices --years 3 --symbols RELIANCE TCS HDFCBANK INFY ITC` and `qa ingest-fundamentals` for the same symbols
  5. `qa daily-eod`, then `qa score --as-of <last trading day>`
  6. `uvicorn apps.api.main:app`, then `POST /api/v1/screener/run` with the doc's example body
  7. Sanity checks: scores fall in 0–100, HDFCBANK is scored with the financials overrides, and the freshness endpoint shows today's ingestion.
- After the smoke run passes, run the full Nifty 500 backfill.

## Known limitations to state in the README
- Free-data fundamentals have estimated publish dates and short history (about 4–5 years).
- Survivorship-bias-free history builds up only from constituent snapshots taken going forward.
- Data licensing must be reviewed before any commercial or display use (doc §13).
- Research and analytics only: no order execution.

---

## As built (2026-11-24)

### Differences from the plan
- **Ports:** this machine already uses 5432 (a native PostgreSQL 17 service), 5433 and 8000 (another Docker project). So TimescaleDB is published on host port **5434** and the API runs on **8001**.
- **Settings:** shared settings live in a small `common/` package (`common/settings.py`).
- **Trading calendar:** there is no hand-maintained holiday list. Sessions are the dates on which the Nifty 50 benchmark printed, and a 404 on a weekday bhavcopy is treated as a holiday (`data_engine/calendar.py`).
- **Partial bars:** yfinance bars after the latest *completed* session (18:30 IST cutoff) are dropped, so partial intraday bars are never stored.
- **Wilder smoothing:** RSI, ATR and ADX use true Wilder smoothing (simple-average seed, then the recursive average), not an EWM. RSI matches Wilder's published reference values exactly.
- **Statements:** fundamentals are indexed once per instrument (`StatementBook`), which made factor computation about 3x faster.
- **Share count:** a profile `shares_outstanding` snapshot (period type `S`, `pit_quality='snapshot'`) is stored at each fundamentals refresh. It's usable only from its fetch date onward.
- **New CLI command:** `qa ingest-actions` re-runs corporate actions and adjustment factors on their own.
- **Dividends:** Yahoo dividends are split-adjusted too, so they are converted back to raw per-share INR before storage.
- **Docker image:** installs the project in editable mode, so `PROJECT_ROOT/config` resolves inside the container.

### First full run (as of 2026-11-23)
| Item | Result |
|---|---|
| Instruments / Nifty 500 members | 2,643 / 501 |
| Daily price rows | ~1.0M (10y yfinance backfill + bhavcopy from 2026-11-18) |
| Bhavcopy vs yfinance reconciliation | 0 mismatches on overlapping days |
| Statement rows | 69,636 (about 4–5 years per company) |
| Corporate actions / adjustment factors | 10,268 / 5,576 |
| Open data-quality issues | 4 price-jump warnings (VEDL, HEGAM, TRENT, POLICYBZR: demergers or similar, not in Yahoo split data) |
| Scored / eligible | 501 / 486 (15 insufficient history, 4 insufficient coverage, 2 no liquidity data, 2 stale) |
| Regime | bullish, high volatility |
| Scoring runtime | ~95 s |
| Tests | 65 passing (unit, look-ahead guards, integration on TimescaleDB) |

### Open issues carried forward
- Weights are unvalidated. Financials take 7 of the top 15, so check sector concentration in Phase 4.
- Index membership history starts at the first snapshot (survivorship bias for earlier dates).
- Fundamentals publication dates are estimated; an NSE XBRL provider would give true filing dates.
- Demergers are not modelled as corporate actions.
