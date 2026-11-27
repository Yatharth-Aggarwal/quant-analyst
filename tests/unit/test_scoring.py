import copy

import numpy as np
import pandas as pd
import pytest
import yaml

from common.settings import PROJECT_ROOT
from quant_engine.ranking import screen
from quant_engine.scoring import compute_factor_matrix, load_scoring_config, score_universe
from quant_engine.scoring.config import config_from_dict
from quant_engine.scoring.pipeline import combine, normalize_within_groups, winsorize
from tests.fixtures import synthetic as syn

CONFIG_PATH = PROJECT_ROOT / "config" / "scoring" / "multi_factor_v1.yaml"
AS_OF = "2025-11-21"


@pytest.fixture(scope="module")
def config():
    return load_scoring_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def market():
    u = syn.make_universe(30)
    d = syn.business_days(AS_OF, 600)
    b = syn.make_benchmark(d)
    return u, syn.make_prices(u, d, b), b, syn.make_fundamentals(u)


@pytest.fixture(scope="module")
def result(market, config):
    u, p, b, f = market
    m = compute_factor_matrix(u, p, b, f, syn.empty_actions(), AS_OF)
    return m, score_universe(m, u, config)


def test_weights_match_doc(config):
    assert config.weights == {"quality": 0.25, "momentum": 0.20, "technical": 0.15, "growth": 0.15,
                              "valuation": 0.10, "risk": 0.15}


def test_config_validation_and_hash():
    raw = yaml.safe_load(CONFIG_PATH.read_text())
    bad = copy.deepcopy(raw)
    bad["weights"]["quality"] = 30
    with pytest.raises(ValueError):
        config_from_dict(bad)
    changed = copy.deepcopy(raw)
    changed["winsor_limits"] = [0.02, 0.98]
    assert config_from_dict(changed).config_hash != config_from_dict(raw).config_hash


def test_winsorize_clips_extremes():
    s = pd.Series(list(range(100)) + [10_000.0])
    w = winsorize(s, 0.01, 0.99, 10)
    assert w.max() < 10_000 and w.min() == s.quantile(0.01)
    small = pd.Series([1.0, 1000.0])
    assert winsorize(small, 0.01, 0.99, 10).equals(small)  # too few observations


def test_normalize_industry_then_sector_fallback():
    idx = list(range(1, 9))
    values = pd.Series([1.0, 2, 3, 4, 5, 10, 20, 30], index=idx)
    industry = pd.Series(["I1"] * 5 + ["I2"] * 3, index=idx)
    sector = pd.Series(["S"] * 8, index=idx)
    pct, level = normalize_within_groups(values, industry, sector, min_group_size=5)
    assert (level.loc[1:5] == "industry").all() and (level.loc[6:8] == "sector").all()
    assert pct.loc[5] == pytest.approx(0.9)        # top of its industry (5 peers)
    assert pct.loc[8] == pytest.approx(7.5 / 8)    # ranked within the 8-name sector
    lower, _ = normalize_within_groups(values, industry, sector, 5, higher_is_better=False)
    assert lower.loc[5] == pytest.approx(0.1)


def test_scores_in_range_and_ranked(result):
    _, r = result
    s = r.scores
    for col in ["quality", "growth", "momentum", "technical", "valuation", "risk", "overall"]:
        assert s[col].dropna().between(0, 100).all()
    ranked = s[s["eligible"]].sort_values("rank")
    assert ranked["rank"].iloc[0] == 1
    assert ranked["overall"].is_monotonic_decreasing


def test_financials_overrides_do_not_penalise_coverage(result, config):
    _, r = result
    fin_id = 2  # synthetic universe: every 3rd name (i % 3 == 1) is Financial Services
    mf = r.scores.loc[fin_id, "missing_factors"]
    assert "debt_to_equity" in mf["not_applicable"] and "ev_ebitda" in mf["not_applicable"]
    assert mf["coverage"]["quality"] == 1.0
    fv = r.factor_values
    flag = fv[(fv.instrument_id == fin_id) & (fv.factor == "debt_to_equity")]["flag"].iloc[0]
    assert flag == "not_applicable"


def test_weight_renormalisation_when_subscore_missing(config):
    sub = pd.DataFrame({"quality": [80.0], "growth": [60.0], "momentum": [40.0], "technical": [50.0],
                        "valuation": [np.nan], "risk": [70.0]})
    expected = (80 * 25 + 60 * 15 + 40 * 20 + 50 * 15 + 70 * 15) / 90
    assert combine(sub, config).iloc[0] == pytest.approx(expected)
    too_sparse = sub.assign(quality=np.nan, momentum=np.nan, risk=np.nan)  # 40% of weight left
    assert np.isnan(combine(too_sparse, config).iloc[0])


def test_eligibility_reasons(market, config):
    u, p, b, f = market
    p = p.copy()
    p.loc[p.instrument_id == 3, ["volume", "traded_value"]] = 1.0   # illiquid
    p = p[~((p.instrument_id == 4) & (p.date < "2025-06-01"))]  # short history
    m = compute_factor_matrix(u, p, b, f, syn.empty_actions(), AS_OF)
    s = score_universe(m, u, config, dq_blocked={5}).scores
    assert "illiquid" in s.loc[3, "eligibility_reasons"]
    assert "insufficient_history" in s.loc[4, "eligibility_reasons"]
    assert "data_quality_block" in s.loc[5, "eligibility_reasons"]
    assert s.loc[[3, 4, 5], "rank"].isna().all()


def test_scoring_is_deterministic(market, config, result):
    u, p, b, f = market
    m2 = compute_factor_matrix(u, p, b, f, syn.empty_actions(), AS_OF)
    r2 = score_universe(m2, u, config)
    pd.testing.assert_frame_equal(result[1].scores[["overall", "rank"]], r2.scores[["overall", "rank"]])


def test_screen_units_and_not_applicable(result, market):
    m, r = result
    u = market[0].set_index("instrument_id")
    table = r.scores.join(m).join(u[["sector"]])
    table["not_applicable"] = [set(x["not_applicable"]) for x in table["missing_factors"]]
    out, report = screen(table, {"min_roe": 15, "max_debt_to_equity": 0.3})
    assert (out["roe"] >= 0.15).all()
    non_fin = out[out["sector"] != "Financial Services"]
    assert (non_fin["debt_to_equity"] <= 0.3).all()
    fin = out[out["sector"] == "Financial Services"]
    assert len(fin) > 0  # D/E is N/A for financials -> filter passes
    assert report["matched"] == len(out)
    with pytest.raises(ValueError):
        screen(table, {"min_unknown": 1})


def test_sector_neutral_rank_uses_mid_rank_percentile():
    from quant_engine.ranking import rank_scores

    overall = pd.Series({1: 90.0, 2: 80.0, 3: 70.0, 4: 60.0, 5: 99.0})
    sectors = pd.Series({1: "A", 2: "A", 3: "B", 4: "B", 5: "Solo"})
    eligible = pd.Series(True, index=overall.index)
    r = rank_scores(overall, eligible, sectors)
    # sector leaders (1 and 3) first; the one-stock sector sits at 0.5, not on top
    assert r[1] == 1 and r[3] == 2 and r[5] == 3
    assert rank_scores(overall, eligible)[5] == 1         # plain ranking unchanged


def test_score_frame_matches_score_universe_and_ranking_option(market, result, config):
    from quant_engine.scoring.pipeline import score_frame

    u = market[0]
    m, res = result
    full = res.scores
    uni = u.set_index("instrument_id")
    fast = score_frame(m, uni["sector"].reindex(m.index), uni["industry"].reindex(m.index), config, full["eligible"])
    for c in ["quality", "momentum", "overall"]:
        assert np.allclose(fast[c].fillna(-1), full[c].fillna(-1))
    assert (fast["rank"].fillna(-1) == full["rank"].fillna(-1)).all()
    raw = copy.deepcopy(config.raw)
    raw["ranking"] = {"within": "sector"}
    neutral = config_from_dict(raw)
    assert neutral.rank_within == "sector" and neutral.config_hash != config.config_hash
    nr = score_universe(m, u, neutral).scores
    assert np.allclose(nr["overall"].fillna(-1), full["overall"].fillna(-1))   # score unchanged, only the rank
    raw["ranking"] = {"within": "industry"}
    with pytest.raises(ValueError):
        config_from_dict(raw)


def test_zero_weight_group_is_computed_but_not_in_overall(market, result, config):
    u = market[0]
    m = result[0]
    raw = copy.deepcopy(config.raw)
    raw["weights"] = {**raw["weights"], "momentum": 35, "technical": 0}
    cfg0 = config_from_dict(raw)
    s = score_universe(m, u, cfg0).scores
    assert s["technical"].notna().any()
    sub = s.loc[s["overall"].notna(), ["quality", "growth", "momentum", "valuation", "risk"]]
    w = pd.Series({"quality": .25, "growth": .15, "momentum": .35, "valuation": .10, "risk": .15})
    expected = (sub.fillna(0) * w).sum(axis=1) / (sub.notna() * w).sum(axis=1)
    assert np.allclose(expected, s.loc[sub.index, "overall"])
