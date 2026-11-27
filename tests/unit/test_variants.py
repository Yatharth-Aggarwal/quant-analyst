"""The pre-registered v2 variants are exactly what docs/plans/multi-factor-v2.md says."""

import numpy as np
import pandas as pd
import pytest

from backtesting.research import variants as V
from quant_engine.scoring import load_scoring_config


@pytest.fixture(scope="module")
def raw():
    return load_scoring_config("multi_factor_v1").raw


def test_trend_merge_moves_factors_and_weight(raw):
    cfg = V.build(raw, ["T"], "t")
    assert cfg.weights["momentum"] == pytest.approx(0.35) and cfg.weights["technical"] == 0
    assert sorted(cfg.factors_in("momentum")) == sorted(V.TREND_FACTORS)
    assert sorted(cfg.factors_in("technical")) == sorted(V.OSCILLATORS)
    assert sum(cfg.weights.values()) == pytest.approx(1.0)


def test_quality_halved_redistributes_pro_rata(raw):
    cfg = V.build(raw, ["Q1"], "q1")
    assert cfg.weights["quality"] == pytest.approx(0.125)
    # momentum 20 + 12.5 * 20/75
    assert cfg.weights["momentum"] == pytest.approx((20 + 12.5 * 20 / 75) / 100)
    assert sum(cfg.weights.values()) == pytest.approx(1.0)
    both = V.build(raw, ["T", "Q1"], "tq")          # Q1 after T: redistributes over the merged weights
    assert both.weights["technical"] == 0 and both.weights["momentum"] == pytest.approx((35 + 12.5 * 35 / 75) / 100)


def test_quality_redefined_factor_set(raw):
    cfg = V.build(raw, ["Q2"], "q2")
    assert sorted(cfg.factors_in("quality")) == sorted(V.QUALITY_Q2)
    assert cfg.weights["quality"] == pytest.approx(0.25)
    assert not (cfg.not_applicable_for("Financial Services") - set(cfg.factors))   # overrides stay consistent


def test_sector_neutral_changes_rank_basis_only(raw):
    cfg = V.build(raw, ["S"], "s")
    assert cfg.rank_within == "sector" and cfg.weights == load_scoring_config("multi_factor_v1").weights
    overall = pd.Series({1: 90.0, 2: 50.0, 3: 70.0})
    ms = V.model_score(overall, pd.Series(True, index=overall.index), pd.Series({1: "A", 2: "A", 3: "B"}), cfg)
    assert ms[1] > ms[2] and abs(ms[3] - 50) < 0.01             # a one-stock sector is neutral
    plain = V.model_score(overall, pd.Series(True, index=overall.index), pd.Series(dtype=object),
                          load_scoring_config("multi_factor_v1"))
    assert np.allclose(plain, overall)


def test_config_hashes_differ_and_are_stable(raw):
    hashes = {k: V.build(raw, [k], "x").config_hash for k in ("S", "T", "Q1", "Q2")}
    assert len(set(hashes.values())) == 4
    assert V.build(raw, ["T"], "x").config_hash == hashes["T"]


def test_rescoring_reapplies_score_coverage_eligibility():
    """Eligibility from the base snapshot is kept for model-independent reasons only; the
    score-coverage test is redone under the rescoring config (a variant with other weights can
    score a stock the base model could not, and vice versa)."""
    cfg = load_scoring_config("multi_factor_v1")
    rng = np.random.default_rng(0)
    n = 40
    snap = pd.DataFrame(rng.uniform(1, 2, size=(n, len(cfg.factors))), columns=list(cfg.factors))
    snap["sector"] = ["A", "B"] * (n // 2)
    snap["industry"] = snap["sector"]
    reasons = [""] * n
    reasons[0] = "insufficient_score_coverage"          # base model could not score it; this one can
    reasons[1] = "illiquid"                              # model-independent: stays out
    reasons[2] = "illiquid,insufficient_score_coverage"
    snap["eligibility_reasons"] = reasons
    snap["eligible"] = [r == "" for r in reasons]
    snap.loc[3, list(cfg.factors)] = np.nan              # nothing to score under any model
    assert list(V.base_eligible(snap)[:4]) == [True, False, False, True]

    out = V.rescore_panel({pd.Timestamp("2024-01-05"): snap}, cfg)[pd.Timestamp("2024-01-05")]
    assert out.loc[0, "eligible"] and out.loc[0, "eligibility_reasons"] == "" and out.loc[0, "rank"] > 0
    assert not out.loc[1, "eligible"] and out.loc[1, "eligibility_reasons"] == "illiquid"
    assert not out.loc[2, "eligible"] and out.loc[2, "eligibility_reasons"] == "illiquid"
    assert not out.loc[3, "eligible"] and out.loc[3, "eligibility_reasons"] == "insufficient_score_coverage"
    assert out["rank"].notna().sum() == out["eligible"].sum() == n - 3
