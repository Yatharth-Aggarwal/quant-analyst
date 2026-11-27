"""Phase 4.5 frozen baseline: freeze, exact verify, and detection of changed results or inputs."""

from __future__ import annotations

import json
from datetime import date

import pytest
import yaml

from tests.integration.conftest import AS_OF

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def frozen(test_db, tmp_path_factory):
    from quant_engine.scoring import load_scoring_config
    from workers.jobs.backtest_jobs import reset_context
    from workers.jobs.baseline_jobs import freeze
    from workers.jobs.history_jobs import historical_universe_config, score_history

    score_history(date(2024, 9, 1), AS_OF, freq="W", workers=1)      # resumes if other tests built it
    reset_context()
    root = tmp_path_factory.mktemp("baseline")
    cfg_dir, data_root = root / "config", root / "data"
    (cfg_dir / "baselines").mkdir(parents=True)
    defn = {
        "baseline_id": "test_baseline",
        "universe": historical_universe_config()["code"],
        "window": {"start": "2024-09-01", "snapshot_end": AS_OF.isoformat(), "session_end": AS_OF.isoformat(),
                   "fundamental_start": "2025-03-01"},
        "cost_model": "india_delivery_v1", "capital": 10_000_000, "cash_rate": 0.0,
        "models": {"multi_factor_v1": load_scoring_config("multi_factor_v1").config_hash},
        "strategies": [
            {"id": "v1_top20", "model": "multi_factor_v1", "strategy": "multi_factor_v1"},
            {"id": "v1_top20_bear", "model": "multi_factor_v1",
             "spec": {"name": "v1_bear", "signal": {"type": "subscore", "column": "rank", "higher_is_better": False},
                      "rebalance": "M", "requires_fundamentals": True,
                      "portfolio": {"top_n": 20, "weighting": "equal", "regime_exposure": {"bearish": 0.5}}}},
        ],
    }
    (cfg_dir / "baselines" / "test_baseline.yaml").write_text(yaml.safe_dump(defn), encoding="utf-8")
    lock = freeze("test_baseline", config_dir=cfg_dir, data_root=data_root)
    return {"lock": lock, "cfg_dir": cfg_dir, "data_root": data_root}


def _verify(frozen, **kw):
    from workers.jobs.baseline_jobs import verify

    return verify("test_baseline", config_dir=frozen["cfg_dir"], data_root=frozen["data_root"], **kw)


def test_freeze_writes_lock_and_refuses_overwrite(frozen):
    from workers.jobs.baseline_jobs import freeze, lock_path

    lock = frozen["lock"]
    assert set(lock["results"]) == {"v1_top20", "v1_top20_bear"}
    assert set(lock["results"]["v1_top20"]) == {"long", "fundamental"}
    assert lock["inputs"]["returns"]["rows"] > 0 and lock["snapshots"]["multi_factor_v1"]["n_dates"] > 10
    assert lock_path("test_baseline", frozen["cfg_dir"]).exists()
    with pytest.raises(FileExistsError):
        freeze("test_baseline", config_dir=frozen["cfg_dir"], data_root=frozen["data_root"])


def test_verify_is_bit_identical(frozen):
    report = _verify(frozen)
    bad = [c for c in report["checks"] if c["status"] != "PASS"]
    assert report["status"] == "PASS" and not report["data_drift"], bad
    assert sum(c["check"].startswith("results ") for c in report["checks"]) == 4


def test_verify_fails_on_a_changed_result(frozen):
    from workers.jobs.baseline_jobs import lock_path

    lp = lock_path("test_baseline", frozen["cfg_dir"])
    original = lp.read_text(encoding="utf-8")
    try:
        lock = json.loads(original)
        lock["results"]["v1_top20"]["long"]["metrics"]["cagr"] += 1e-12
        lp.write_text(json.dumps(lock), encoding="utf-8")
        report = _verify(frozen, check_data=False)
        failed = {c["check"] for c in report["checks"] if c["status"] == "FAIL"}
        assert report["status"] == "FAIL" and failed == {"results v1_top20 long"}
    finally:
        lp.write_text(original, encoding="utf-8")


def test_verify_fails_on_tampered_frozen_inputs(frozen):
    import pandas as pd

    from workers.jobs.baseline_jobs import inputs_dir

    p = inputs_dir("test_baseline", frozen["data_root"]) / "returns.parquet"
    original = pd.read_parquet(p)
    try:
        bad = original.copy()
        bad.loc[len(bad) // 2, "tr"] *= 1.01
        bad.to_parquet(p, index=False)
        report = _verify(frozen, check_data=False)
        status = {c["check"]: c["status"] for c in report["checks"]}
        assert report["status"] == "FAIL" and status["frozen inputs intact"] == "FAIL" and status["results"] == "FAIL"
    finally:
        original.to_parquet(p, index=False)
    assert _verify(frozen, check_data=False)["status"] == "PASS"
