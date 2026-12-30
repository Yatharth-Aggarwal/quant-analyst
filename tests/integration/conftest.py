"""Integration fixtures: migrate + seed the isolated quant_test database with synthetic data."""

from __future__ import annotations

import os
from datetime import date

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from tests.fixtures import synthetic as syn

AS_OF = date(2025, 11, 21)
TABLES = ["company_announcements", "backtest_trades", "backtest_holdings", "backtest_nav", "backtest_runs", "research_runs",
          "instrument_aliases", "audit_logs", "data_quality_issues", "ingestion_runs", "market_regimes", "factor_values", "quant_scores",
          "scoring_runs", "financial_statements", "adjustment_factors", "corporate_actions", "benchmark_prices",
          "daily_prices", "index_constituents", "instrument_symbol_history", "instruments"]


def _reset_caches():
    import apps.api.deps as deps
    from common.settings import get_settings
    from database.session import get_engine
    from workers.jobs.backtest_jobs import reset_context

    get_settings.cache_clear()
    get_engine.cache_clear()
    deps._factory = None
    reset_context()


@pytest.fixture(scope="session")
def test_db(tmp_path_factory):
    from common.settings import get_settings

    url = get_settings().test_database_url
    try:
        create_engine(url).connect().close()
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"test database not reachable ({exc.__class__.__name__}); run `docker compose up -d db`")

    previous = {k: os.environ.get(k) for k in ("DATABASE_URL", "SNAPSHOT_DIR", "CACHE_DIR")}
    os.environ["DATABASE_URL"] = url
    os.environ["SNAPSHOT_DIR"] = str(tmp_path_factory.mktemp("snapshots"))
    os.environ["CACHE_DIR"] = str(tmp_path_factory.mktemp("cache"))
    _reset_caches()

    from alembic import command
    from alembic.config import Config

    from common.settings import PROJECT_ROOT

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "database" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    _seed(url)
    yield url

    for k, v in previous.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    _reset_caches()


def _seed(url: str) -> None:
    from database.models import IndexConstituent, Instrument
    from database.repositories import fundamentals as fund_repo
    from database.repositories import prices as price_repo
    from database.session import session_scope

    u = syn.make_universe(30)
    dates = syn.business_days(AS_OF.isoformat(), 600)
    bench = syn.make_benchmark(dates)
    prices = syn.make_prices(u, dates, bench)
    fundamentals = syn.make_fundamentals(u)

    with session_scope(url) as s:
        for r in u.itertuples():
            s.add(Instrument(id=r.instrument_id, isin=f"INTEST{r.instrument_id:06d}", nse_symbol=r.symbol,
                             name=r.name, sector=r.sector, industry=r.industry, series="EQ", status="active"))
        s.flush()
        for r in u.itertuples():
            s.add(IndexConstituent(index_code="NIFTY_500", instrument_id=r.instrument_id,
                                   valid_from=date(2020, 1, 1), source="test"))
        px = prices.assign(date=prices["date"].dt.date, prev_close=None, num_trades=None)
        price_repo.upsert_prices(s, px, "nse_bhavcopy")
        b = pd.DataFrame({"date": dates.date, "open": bench.values, "high": bench.values, "low": bench.values,
                          "close": bench.values, "volume": 0.0})
        price_repo.upsert_benchmark(s, "NIFTY_50", b, "test")
        f = fundamentals.assign(statement="income", period_end=fundamentals["period_end"].dt.date,
                                published_date=fundamentals["published_date"].dt.date)
        fund_repo.upsert_statements(s, f, "test")
