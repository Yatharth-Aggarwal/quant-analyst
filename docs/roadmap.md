# Quant Analyst: Platform Architecture & Development Roadmap

> Source: the project owner's Google Doc *"Quant Analyst – Complete Platform Architecture & Development Roadmap"*, transcribed here so the plan lives with the code. Per-phase implementation plans are in [`docs/plans/`](plans/).

**Direction:** a hybrid Quant + ML + AI platform for the Indian market (NSE/BSE). It is an independent research system that owns its scoring, strategies and methodology, and uses external services only for raw data. **The quant engine must work without the AI layer.**

The platform should answer five questions:
1. Which stocks merit research?
2. Which have the strongest fundamentals?
3. Which have the best technical / momentum setups?
4. What are the risks?
5. Why does one stock rank above another?

## Status

| Phase | Weeks (indicative) | Status | Plan |
|---|---|---|---|
| 1. Foundation & data infrastructure | 1–3 | ✅ built | [phase-1-2](plans/phase-1-2-data-and-quant-engine.md) |
| 2. Quantitative engine | 4–7 | ✅ built | [phase-1-2](plans/phase-1-2-data-and-quant-engine.md) |
| 4. Backtesting & strategy lab | 11–14 | ✅ built; validated on actual filing dates + TRI | [phase-4](plans/phase-4-backtesting.md) |
| 3. Screener & research dashboard | 8–10 | ✅ core built (saved screens / watchlists / comparison pending) | [phase-3](plans/phase-3-dashboard.md) |
| — `multi_factor_v2` (separately versioned model) | — | ✅ pre-registered study done; v2 **not accepted**, frozen and forward-tracked beside v1 (reviews 2027-05-27 / 2027-11-27) | [multi-factor-v2](plans/multi-factor-v2.md) |
| — 4.5 Frozen quantitative baseline | — | ✅ `quant_baseline_v1` frozen and verified bit-identical (`qa baseline verify`); bear overlay documented | [phase-4.5](plans/phase-4.5-baseline.md) |
| 5. Machine learning | 15–18 | 5a price-based ML run as pre-registered: `ml_price_v1` **not accepted** (significant residual IC, but the combined ranking failed the fold and grid tests and the shuffled control was borderline); v1 stays default | [phase-5 pre-registration + results](plans/phase-5-ml-preregistration.md) |
| — 5b ML shadow forward-tracking | — | ✅ frozen `ml_price_v1` scored nightly into its own store, never promoted; reviews with v2's (2027-05-27 / 2027-11-27). New ML pre-registration on **hold**. Shuffled-control investigation done: no bias, seed 0 was a tail draw, design recommendations recorded | [phase-5b](plans/phase-5b-ml-shadow.md), [control investigation](research/ml-control-investigation.md) |
| 6. AI Quant Analyst | 19–21 | **hold** until shadow tracking is established; will explain existing quant outputs (why a stock ranks, factor contributions, what changed, sector standing, risks, thesis trend), not add a scoring model | — |
| 7. Hardening & release | 22–24 | planned | — |

Decisions taken so far (doc §16):
- Universe: **Nifty 500**.
- Frequency: **end-of-day**.
- Methodology: **multi-factor**, with every strategy family available in the strategy lab.
- Infrastructure: **local Docker now, AWS later**.
- Scope: **research and analysis only**.

---

## 1. Product vision
**Quant Analyst – Indian Equity Intelligence Platform:** *Research. Discover. Evaluate. Rank. Validate.*

Six modules:
- **Stock Discovery**
- **Quant Scoring** (proprietary ranking)
- **Research Engine**
- **Risk Intelligence**
- **Strategy Lab** (backtesting and validation)
- **AI Quant Analyst** (explanations and reports)

## 2. Architecture
These layers are logical. Start with a modular backend and move computation into workers later, rather than building microservices on day one.

- **Presentation:** Next.js, React, TypeScript, TradingView-style charts.
- **Application / API:** FastAPI, authentication, Screener / Research / Portfolio APIs.
- **Engines:**
  - Quant Engine: factors, scoring, ranking.
  - ML Engine: prediction, classification.
  - Risk Engine: volatility, drawdown.
  - AI Analyst: LLM, RAG, research.
- **Data engineering:** ingestion, validation, normalisation, feature engineering, scheduling.
- **Storage:** PostgreSQL (fundamentals, metadata), TimescaleDB (market time series), Redis (cache, queues).
- **External sources:** NSE, BSE, corporate filings, licensed data vendors, news.

**Stack:**
- Frontend: Next.js + TypeScript, Tailwind + shadcn/ui, Lightweight Charts / Plotly.
- Backend: Python + FastAPI.
- Calculations: NumPy, Pandas, Polars; TA-Lib or custom indicators.
- ML: scikit-learn, XGBoost, LightGBM; PyTorch later.
- AI: LLM + LangChain/LangGraph.
- Data and jobs: Postgres + TimescaleDB, Redis, Celery, S3-compatible object storage.
- Deployment and monitoring: Docker + AWS, Prometheus + Grafana.

The frontend stays independent of the financial calculations.

## 3. Data architecture
- **Coverage:** NSE equities first. Add BSE with security mapping so stocks aren't duplicated. Indices: Nifty 50, Next 50, 100, 200, 500, plus sectoral and thematic indices. Start with a defined universe of liquid stocks.
- **Sources:**
  - Licensed NSE/BSE vendor: OHLCV and live data.
  - NSE/BSE filings: financial statements (XBRL), shareholding, corporate actions, announcements.
  - Licensed provider: news.
  - RBI/MOSPI: macro data.
  - Check licensing, storage, display and redistribution rights before choosing a provider.
- **Pipeline:** ingestion → raw storage → validation & reconciliation → normalisation → corporate-action adjustment → financial processing → feature engineering → research → database → scoring / ML / backtesting → dashboard & AI analyst.
- **Every record keeps:** source, retrieval timestamp, effective date, reporting period, publication/filing date, adjustment status, data-quality status.
- **Point-in-time handling is mandatory.** Results announced on 15 Aug must not be used for a 10 Aug decision.

## 4. Proprietary Quant Engine
- **4.1 Fundamentals:**
  - Profitability: ROE, ROCE, operating and net margin, ROA.
  - Growth: revenue CAGR 3Y/5Y, profit CAGR, EPS growth, OCF growth.
  - Health: D/E, interest coverage, current ratio, FCF, cash conversion.
  - Valuation: P/E, P/B, EV/EBITDA, P/S, FCF yield.
  - Use sector-specific rules; for example, D/E means something different for a bank.
- **4.2 Technicals:**
  - Trend: SMA 20/50/100/200. Momentum: RSI, MACD, ROC. Volatility: ATR, Bollinger.
  - Volume: relative volume, OBV. Strength: RS vs Nifty 50.
  - Breakouts: 52-week high, range breakout. Trend quality: ADX, MA alignment.
  - Calculate in-house and store the results for reproducibility.
- **4.3 Momentum:** 1/3/6/12-month, risk-adjusted, sector- and market-relative. Don't treat short spikes as momentum.
- **4.4 Risk:** annualised volatility, beta vs Nifty 50, max drawdown, Sharpe, Sortino, downside deviation, VaR, liquidity, gap risk.
- **4.5 Market regime:** bullish → momentum and trend; bearish → capital preservation; sideways → relative strength and mean reversion; high vol → tighten risk filters; low vol → watch for breakouts. Start with deterministic rules; HMMs later.
- **4.6 Composite Quant Score (100):** Quality 25, Momentum 20, Technical 15, Growth 15, Valuation 10, Risk 15. This is *an initial research hypothesis to be validated with historical data*.
  - Method: calculate → flag invalid → winsorize → normalise (within industry) → weight → data-quality / eligibility checks → score and rank.
  - Outputs: Quality, Growth, Momentum, Technical, Valuation, Risk and Overall scores.

## 5. Machine Learning Engine
Avoid deep learning at first, since there isn't enough clean point-in-time data. Use specialised models (candidates, not guaranteed winners):

| Model | Algorithm | Purpose |
|---|---|---|
| Stock ranking | XGBoost / LightGBM | Rank by expected future risk-adjusted return |
| Return classification | LightGBM | Probability of a positive return |
| Return prediction | Gradient boosting regression | Return ranges |
| Market regime | HMM / clustering | Market conditions |
| Anomaly detection | Isolation Forest | Unusual price/volume behaviour |
| Sentiment | NLP / transformer | News and announcements |

- **Training pipeline:** PIT data → features → labels → time-based train/validation/test split → train → evaluate → passes validation? (if not, iterate) → model registry → inference → dashboard.
- **Horizons:** 5, 20, 60 and 120 trading days, each evaluated independently.
- **Evaluation:** ranking quality, calibration, turnover, transaction costs and drawdown; accuracy alone is not enough.
- **Reading probabilities:** "76% probability" means a 76% chance of meeting the defined positive-return outcome, not a 76% return. Calibrate out of sample.

## 6. Backtesting & Strategy Lab (critical)
Never deploy a strategy just because its scores look attractive. Simulate using only the information available on each decision date.

- **Initial strategies:** quality, momentum, growth, value and multi-factor. Later: mean reversion, trend following, sector rotation, low volatility, market-neutral.
- **Inputs:** start/end dates, universe, entry and exit rules, rebalancing frequency, position sizing, transaction costs, brokerage and statutory charges, slippage, liquidity constraints, benchmark.
- **Metrics:** CAGR, Sharpe, Sortino, max drawdown, win rate, profit factor (gross profits / gross losses), turnover, alpha, information ratio.
- **Benchmarks:** Nifty 50 TRI plus sector and market-cap benchmarks.
- **Non-negotiable validation rules:**
  1. No future data leakage.
  2. Point-in-time financial statements.
  3. Survivorship-bias-free universe.
  4. Corporate-action-adjusted prices.
  5. Realistic transaction costs and slippage.
  6. Walk-forward validation.
  7. Out-of-sample testing.
  8. Paper trading before any live deployment.
- **Model registry:** record each model version, training data, feature definitions, parameters, validation results and deployment date.

## 7. AI Quant Analyst
The AI never calculates RSI, ROE, Sharpe or scores itself; it calls deterministic quant tools and explains their output.

- **Tools:** `get_stock_profile`, `get_fundamental_analysis`, `get_technical_analysis`, `get_quant_score`, `screen_stocks`, `compare_stocks`, `get_risk_metrics`, `run_backtest`, `get_market_regime`.
- **Agents:** research planner, screener, fundamental / technical / risk / strategy analysts, report generator. Start with one orchestrator plus deterministic tools, and add agents only when they prove their value.
- **Explanations:** why a stock passed, which factors drove its score, its weaknesses, how its momentum is changing, and what would invalidate the thesis.
- **Reports:** include data timestamps and source references; store inputs and report versions for audit.

## 8. Dashboard ("Quantify Terminal")
- **Screens:**
  - Market Overview: indices, sectors, breadth, volatility, A/D ratio, regime.
  - Quant Stock Screener: custom filters, multi-factor ranking, sector / market-cap / liquidity filters, saved screens.
  - Stock Research Page.
  - Portfolio Intelligence: holdings, allocation, exposures, risk contribution, correlation, stress tests.
  - Strategy Lab.
  - AI Quant Analyst.
- **Research page sections:** overview, quant score, fundamentals, technicals, momentum, valuation (historical and peer), risk, ML insights, AI report (thesis and counterarguments), score history.
- **Score History:** a highlighted feature; for example, a score moving from 54 to 78 over six months, with the factors that changed.

## 9. Database domains
- Instrument master: instruments, exchanges, sectors, industry mapping.
- Market data: daily, intraday and volume data.
- Fundamentals: statements and ratios.
- Corporate data: corporate actions, shareholding, announcements.
- Quant: factor values, quant scores, rankings.
- ML: model registry, predictions, evaluations.
- Backtesting: strategies, backtest runs, backtest trades.
- Portfolio: portfolios, holdings, transactions.
- AI: research reports, sessions, sources.
- System: data sources, ingestion runs, audit logs.

Rules:
- Use a permanent internal instrument ID.
- Keep quarterly, annual and TTM figures separate.
- Never overwrite historical scores; keep versioned snapshots.
- Record missing, delayed, stale and inconsistent data explicitly.
- Store the model and feature-set version with every prediction.

## 10. API (examples)
| Area | Endpoint |
|---|---|
| Market | `GET /api/v1/market/overview` |
| Stocks | `GET /api/v1/stocks`, `GET /stocks/{symbol}/fundamentals` · `/technicals` · `/risk` |
| Screener | `POST /api/v1/screener/run` |
| Quant | `GET /api/v1/quant/{symbol}/score` |
| ML | `GET /api/v1/ml/{symbol}/predictions` |
| Strategies | `GET /api/v1/strategies` |
| Backtests | `POST /api/v1/backtests/run` |
| Portfolio | `GET /api/v1/portfolios/{id}/analytics` |
| Analyst | `POST /api/v1/analyst/research` |

Screener responses include matches, factor scores, overall score, rank, data freshness, failed or unavailable metrics, and model version.

## 11. Roadmap (about 20–24 weeks for a small team; indicative)
1. **Foundation (wk 1–3):**
   - Repos, Postgres + Timescale, instrument master, daily OHLCV, financial statements.
   - Ingestion workers, corporate-action adjustment, validation and freshness, basic auth.
2. **Quant engine (wk 4–7):** fundamental, technical, momentum, valuation and risk factors; industry normalisation; composite scoring; ranking; score snapshots.
3. **Screener & dashboard (wk 8–10):** market overview, Nifty and sector analysis, screener, comparison, research page, score visualisation, saved screens, watchlists.
4. **Backtesting (wk 11–14):** strategy configuration, simulations, portfolio construction, rebalancing, costs, benchmarks, metrics, walk-forward, strategy comparison.
5. **ML (wk 15–18):** feature pipeline, datasets, XGBoost/LightGBM, multiple horizons, regime detection, evaluation, registry, prediction API, monitoring.
6. **AI analyst (wk 19–21):** LangGraph orchestrator, quant tools, research agents, comparison, reports, citations and auditability.
7. **Hardening (wk 22–24):**
   - Security, data licensing and model validation reviews.
   - Performance, load testing, monitoring and alerting.
   - Access control, audit logs, paper trading, production deployment.

Frontend work may overlap with the other phases, but data-quality and backtesting milestones must not be compromised.

## 12. Repository structure
The plan calls for a monorepo:
- `apps/web`, `apps/api`
- `quant_engine/`, `ml_engine/`, `backtesting/`, `ai_analyst/`, `data_engine/`
- `database/`, `workers/`, `tests/`, `infrastructure/`, `docs/`

The quant engine is a reusable package, not code embedded in API controllers.

## 13. Regulatory (India)
- **Analytics** requires data licensing.
- **Recommendations** may bring SEBI Research Analyst / Investment Adviser obligations.
- **Automated execution** falls under the SEBI/exchange algo-trading rules. The retail algo framework was issued on 4 Feb 2025 and applies to all brokers from 1 Apr 2026.
- **First release:** research and analytics only, with no order execution or broker order placement. Keep quant research separate from personalised advice. Get legal review before any paid advisory service, and confirm data-provider permissions.

## 14. MVP scope
**Core question:** can the in-house model rank Indian stocks better than a basic filter screener, evaluated fairly on historical data?

**Build first:**
- Nifty 500 universe, daily prices, quarterly and annual financials.
- Fundamental, technical/momentum and risk engines.
- Composite score, ranking and filtering.
- Stock page, basic backtesting, market overview.
- Data freshness and model versioning.

**Excluded from the MVP:** deep learning, autonomous agents, live trading, advanced portfolio optimisation.

## 15. Team
- Quant developer.
- Python backend developer.
- Frontend developer.
- ML engineer.
- Product / Quant Research Lead (the most important role).

## 16. Decisions before coding
- Universe: Nifty 50 / 200 / **500** / all.
- Frequency: **EOD** / intraday / both.
- Methodology: multi-factor / growth-quality / momentum / all via the lab.
- Infrastructure: AWS / local / local + AWS.
- Scope: **research only** / + paper trading / eventually live.

## 17. Build order
1. Data Intelligence
2. Quant Intelligence
3. Research Intelligence
4. Strategy Intelligence
5. Predictive Intelligence
6. AI Intelligence

Don't build a model that only outputs BUY/HOLD/SELL. Build one that explains rankings, evidence, risks and historical reliability.
