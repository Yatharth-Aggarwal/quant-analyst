"""End-to-end against PostgreSQL/TimescaleDB: migrate -> seed -> validate -> score -> API."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from tests.integration.conftest import AS_OF

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def client(test_db):
    from apps.api.main import app
    from common.settings import get_settings

    c = TestClient(app)
    c.headers["X-API-Key"] = get_settings().api_key
    return c


@pytest.fixture(scope="module")
def scored(test_db):
    from workers.jobs.scoring_jobs import compute_scores

    return compute_scores(AS_OF, actor="test")


def test_point_in_time_loader(test_db):
    from database.repositories.fundamentals import load_fundamentals_asof
    from database.session import session_scope

    with session_scope() as s:
        before = load_fundamentals_asof(s, [1], date(2025, 5, 29))   # FY25 published 2025-05-30
        after = load_fundamentals_asof(s, [1], date(2025, 5, 30))
    assert pd.Timestamp("2025-03-31").date() not in set(before["period_end"])
    assert pd.Timestamp("2025-03-31").date() in set(after["period_end"])


def test_adjusted_view_matches_python(test_db):
    from data_engine.ingestion.prices import rebuild_adjustment_factors
    from database.repositories import prices as price_repo
    from database.session import session_scope

    with session_scope() as s:
        price_repo.upsert_actions(s, pd.DataFrame([{"instrument_id": 30, "ex_date": date(2025, 6, 2),
                                                    "action_type": "split", "ratio": 2.0, "amount": None}]),
                                  "test")
        s.commit()
        rebuild_adjustment_factors(s, [30])
        py = price_repo.load_adjusted_prices(s, [30], date(2025, 5, 26), date(2025, 6, 6)).set_index("date")
        sql = pd.read_sql(text("SELECT trade_date, close, raw_close FROM adjusted_daily_prices "
                               "WHERE instrument_id = 30 AND trade_date BETWEEN '2025-05-26' AND '2025-06-06' "
                               "ORDER BY trade_date"), s.connection(), parse_dates=["trade_date"])
    sql = sql.set_index("trade_date")
    pd.testing.assert_series_equal(py["close"], sql["close"], check_names=False, check_index_type=False)
    pre = py[py.index < "2025-06-02"]
    assert (pre["close"] == pre["raw_close"] / 2).all()


def test_validation_blocks_bad_data(test_db):
    from database.models import DailyPrice
    from database.repositories.system import open_critical_instruments
    from database.session import session_scope
    from workers.jobs.data_jobs import validate

    with session_scope() as s:
        s.execute(DailyPrice.__table__.update()
                  .where(DailyPrice.instrument_id == 29, DailyPrice.trade_date == AS_OF)
                  .values(high=1.0))  # high below close -> critical
    summary = validate(as_of=AS_OF)
    assert summary["issues"]["ohlc_sanity"] >= 1
    with session_scope() as s:
        assert 29 in open_critical_instruments(s, AS_OF)


def test_scoring_run_persisted_and_append_only(test_db, scored):
    from database.models import FactorValue, QuantScore, ScoringRun
    from database.session import session_scope
    from workers.jobs.scoring_jobs import compute_scores

    assert scored["n_instruments"] == 30 and scored["n_eligible"] > 20
    assert scored["regime"] in {"bullish", "bearish", "sideways"}
    assert "data_quality_block" in scored["ineligible_reasons"]   # instrument 29 from the previous test
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(QuantScore).where(QuantScore.run_id == scored["run_id"])) == 30
        assert s.scalar(select(func.count()).select_from(FactorValue)
                        .where(FactorValue.run_id == scored["run_id"])) > 30 * 40
    second = compute_scores(AS_OF, actor="test")
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(ScoringRun).where(ScoringRun.status == "success")) >= 2
    assert second["run_id"] != scored["run_id"]


def test_api_screener_doc_example(client, scored):
    body = {"universe": "NIFTY_500", "filters": {"min_market_cap": 1000, "min_roe": 15, "min_revenue_growth": 5,
                                                 "max_debt_to_equity": 1},
            "ranking": {"model": "multi_factor_v1", "sort": "descending"}, "as_of_date": AS_OF.isoformat()}
    r = client.post("/api/v1/screener/run", json=body)
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["meta"]["model_version"] == "multi_factor_v1"
    assert payload["meta"]["as_of"] == AS_OF.isoformat()
    results = payload["data"]["results"]
    assert results, payload["data"]["summary"]
    overall = [x["overall"] for x in results]
    assert overall == sorted(overall, reverse=True)
    for x in results:
        assert x["metrics"]["roe"] >= 0.15
        assert x["metrics"]["market_cap_cr"] >= 1000


def test_api_requires_key(test_db):
    from apps.api.main import app

    assert TestClient(app).get("/api/v1/system/freshness").status_code == 401


def test_api_score_research_market(client, scored):
    r = client.get("/api/v1/quant/SYM001/score")
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert set(d["subscores"]) == {"quality", "growth", "momentum", "technical", "valuation", "risk"}
    assert 0 <= d["overall"] <= 100
    hist = client.get("/api/v1/quant/SYM001/score/history").json()["data"]["history"]
    assert len(hist) >= 2
    for path in ("/api/v1/stocks/SYM001", "/api/v1/stocks/SYM001/risk", "/api/v1/stocks/SYM001/technicals",
                 "/api/v1/stocks/SYM001/fundamentals", "/api/v1/market/overview", "/api/v1/system/freshness",
                 "/api/v1/quant/rankings", "/api/v1/stocks?q=SYM"):
        resp = client.get(path)
        assert resp.status_code == 200, (path, resp.text)
        assert "meta" in resp.json()
    overview = client.get("/api/v1/market/overview").json()["data"]
    assert overview["regime"]["regime"] in {"bullish", "bearish", "sideways"}
    assert overview["breadth"]["advancers"] + overview["breadth"]["decliners"] <= 30
