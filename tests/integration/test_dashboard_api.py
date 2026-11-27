"""Phase 3 dashboard endpoints on the synthetic test database."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import AS_OF

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def client(test_db):
    from apps.api.main import app
    from common.settings import get_settings
    from workers.jobs.backtest_jobs import reset_context, run_strategy
    from workers.jobs.history_jobs import score_history
    from workers.jobs.scoring_jobs import compute_scores

    score_history(date(2024, 9, 1), AS_OF, freq="W", workers=1)      # resumes if Phase 4 tests ran first
    reset_context()
    compute_scores(AS_OF, "multi_factor_v1", None, actor="test")
    for window in ("long", "fundamental"):
        for name in ("momentum_only", "universe_equal_weight"):
            run_strategy(name, experiment=f"headline_20990101_{window}")
    c = TestClient(app)
    c.headers["X-API-Key"] = get_settings().api_key
    return c


def _get(client, path):
    r = client.get(path)
    assert r.status_code == 200, r.text
    return r.json()


def test_rankings_filters_sort_and_paging(client):
    body = _get(client, "/api/v1/quant/rankings?limit=5")
    rows, meta = body["data"], body["meta"]
    assert len(rows) == 5 and meta["total"] >= 5 and meta["weights"]["quality"] > 0
    assert [r["rank"] for r in rows] == sorted(r["rank"] for r in rows)
    sector = rows[0]["sector"]
    sub = _get(client, f"/api/v1/quant/rankings?sector={sector}&min_momentum=0&sort=momentum&limit=50")
    assert all(r["sector"] == sector for r in sub["data"])
    moms = [r["momentum"] for r in sub["data"] if r["momentum"] is not None]
    assert moms == sorted(moms, reverse=True)
    page2 = _get(client, "/api/v1/quant/rankings?limit=5&offset=5")["data"]
    assert {r["symbol"] for r in page2}.isdisjoint({r["symbol"] for r in rows})
    assert _get(client, "/api/v1/quant/rankings?q=SYM001")["data"][0]["symbol"] == "SYM001"


def test_sectors_summary(client):
    rows = _get(client, "/api/v1/quant/sectors?top_k=2")["data"]
    assert rows[0]["sector"] == "All sectors"
    assert sum(r["n_eligible"] for r in rows[1:]) == rows[0]["n_eligible"]
    assert all(len(r["top"]) <= 2 for r in rows)


def test_sector_history(client):
    body = _get(client, "/api/v1/quant/sectors/history")
    assert len(body["data"]) > 10 and "date" in body["data"][0]


def test_stock_history_changes_decompose_exactly(client):
    body = _get(client, "/api/v1/quant/SYM001/history?factors=roe,mom_12_1")
    d = body["data"]
    assert len(d["series"]) > 10 and {"overall", "momentum", "rank_percentile", "mom_12_1"} <= set(d["series"][-1])
    for ch in d["changes"].values():
        total = sum(s["contribution"] for s in ch["subscores"].values())
        assert total == pytest.approx(ch["overall_change"], abs=0.05)
        assert {f["factor"] for f in ch["factor_changes"]} == {"roe", "mom_12_1"}


def test_peers_and_regime_history(client):
    peers = _get(client, "/api/v1/quant/SYM001/peers?limit=5")["data"]
    assert peers["basis"] in ("industry", "sector") and any(r["symbol"] == "SYM001" for r in peers["rows"])
    regime = _get(client, "/api/v1/market/regime/history")
    assert regime["data"] and {"regime", "vol_state", "close"} <= set(regime["data"][-1])


def test_strategy_performance(client):
    d = _get(client, "/api/v1/strategies/performance")["data"]
    long = d["headline"]["long"]
    assert {r["strategy"] for r in long["runs"]} == {"momentum_only", "universe_equal_weight"}
    last = long["growth_of_1"][-1]
    assert "momentum_only" in last and "benchmark" in last
    assert all(v <= 0 for k, v in long["drawdown"][-1].items() if k != "month" and v is not None)


def test_models_endpoint_lists_tracked_models(client):
    rows = client.get("/api/v1/quant/models").json()["data"]
    assert rows[0]["model_version"] == "multi_factor_v1" and rows[0]["role"] == "default"
    v2 = next(r for r in rows if r["model_version"] == "multi_factor_v2")
    assert v2["role"] == "candidate" and v2["rank_within"] == "sector" and v2["weights"]["technical"] == 0
    assert abs(sum(v2["weights"].values()) - 100) < 0.05


def test_v2_ranking_is_sector_neutral(client):
    from workers.jobs.scoring_jobs import compute_scores

    compute_scores(None, "multi_factor_v2", None, actor="test")
    rows = client.get("/api/v1/quant/rankings?model=multi_factor_v2&limit=500").json()["data"]
    assert rows and [r["rank"] for r in rows] == sorted(r["rank"] for r in rows)
    # every sector's best stock ranks ahead of any sector's third-best
    first_by_sector, third = {}, []
    seen: dict = {}
    for r in rows:
        seen[r["sector"]] = seen.get(r["sector"], 0) + 1
        if seen[r["sector"]] == 1:
            first_by_sector[r["sector"]] = r["rank"]
        if seen[r["sector"]] == 3:
            third.append(r["rank"])
    big = [s for s, n in seen.items() if n >= 3]
    assert max(first_by_sector[s] for s in big) < min(third)
