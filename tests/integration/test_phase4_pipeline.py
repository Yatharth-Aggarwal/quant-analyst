"""Phase 4 end-to-end on synthetic data: history snapshots -> backtests -> research -> API."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import AS_OF

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def history(test_db):
    from workers.jobs.backtest_jobs import reset_context
    from workers.jobs.history_jobs import score_history

    out = score_history(date(2024, 9, 1), AS_OF, freq="W", workers=1)
    reset_context()
    return out


@pytest.fixture(scope="module")
def client(test_db):
    from apps.api.main import app
    from common.settings import get_settings

    c = TestClient(app)
    c.headers["X-API-Key"] = get_settings().api_key
    return c


def test_score_history_snapshots_and_resume(history):
    from workers.jobs.history_jobs import score_history

    assert history["requested"] > 50 and history["manifest"]["n_dates"] == history["requested"]
    again = score_history(date(2024, 9, 1), AS_OF, freq="W", workers=1)
    assert again["already_present"] == again["requested"] and not again["chunks"]


def test_backtest_reproducible_and_stored(history):
    from workers.jobs.backtest_jobs import run_strategy

    a = run_strategy("momentum_only", experiment="itest")
    b = run_strategy("momentum_only", experiment="itest", save=False)
    assert a["metrics"]["cagr"] == pytest.approx(b["metrics"]["cagr"])   # same inputs -> same result
    assert a["metrics"]["total_costs_inr"] > 0 and a["data_quality"]["universe_method"].startswith("LIQUID_500")
    assert a["run_id"]


def test_fundamental_strategy_flagged_exploratory(history):
    from workers.jobs.backtest_jobs import run_strategy

    r = run_strategy("quality_only", save=False)
    dq = r["data_quality"]
    assert dq["classification"] == "exploratory"
    assert any("ESTIMATED" in x for x in dq["exploratory_reasons"])


def test_headline_research_walk_forward(history):
    from workers.jobs.backtest_jobs import factor_research, headline_comparison, walk_forward

    h = headline_comparison()
    fund = [r for r in h["tables"]["fundamental"] if "skipped" not in r]
    assert {"multi_factor_v1", "equal_weight_factors", "universe_equal_weight"} <= {r["strategy"] for r in fund}
    fr = factor_research(horizons=(5, 21))
    cols = {r["column"] for r in fr["horizons"]["21"]["ic_summary"]}
    assert {"overall", "momentum", "quality"} <= cols
    assert fr["drop_one_21d"] and fr["sector_concentration"]
    w = walk_forward("price_only", train_months=6, test_months=3)
    assert w["n_windows"] >= 1 and set(w["candidates"]) == {"doc_weights", "equal_weights", "ic_robust"}
    for row in w["ic_robust_weights"]:
        assert sum(v for k, v in row.items() if k in w["subscores"]) == pytest.approx(1.0, abs=1e-3)


def test_strategy_lab_api(client, history):
    assert client.get("/api/v1/strategies").status_code == 200
    r = client.post("/api/v1/backtests/run", json={"strategy": "low_volatility", "rebalance": "M", "top_n": 10})
    assert r.status_code == 200, r.text
    run_id = r.json()["data"]["run_id"]
    detail = client.get(f"/api/v1/backtests/{run_id}").json()["data"]
    assert detail["nav"] and detail["spec"]["name"] == "low_volatility"
    assert client.get(f"/api/v1/backtests/{run_id}/trades").status_code == 200
    listing = client.get("/api/v1/backtests?limit=5").json()["data"]
    ids = ",".join(x["run_id"] for x in listing[:2])
    assert client.get(f"/api/v1/backtests/compare?ids={ids}").status_code == 200
    assert client.get("/api/v1/research/factor-ic").status_code == 200
    assert client.get("/api/v1/research/walk-forward?variant=price_only").status_code == 200
    bad = client.post("/api/v1/backtests/run", json={"strategy": "optimized_multi_factor"})
    assert bad.status_code == 409   # only defined out-of-sample
