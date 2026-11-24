"""Look-ahead / leakage guards (doc §3.3 and §6.3 rule 1-2).

The doc's own example: results announced on 15 August must not influence a decision
simulated on 10 August.
"""

import numpy as np
import pandas as pd
import pytest

from common.settings import PROJECT_ROOT
from quant_engine.scoring import compute_factor_matrix, load_scoring_config, score_universe
from tests.fixtures import synthetic as syn

CONFIG = load_scoring_config(PROJECT_ROOT / "config" / "scoring" / "multi_factor_v1.yaml")
AS_OF_BEFORE = pd.Timestamp("2025-08-10")
AS_OF_AFTER = pd.Timestamp("2025-08-16")


@pytest.fixture(scope="module")
def base():
    u = syn.make_universe(15)
    d = syn.business_days("2025-11-21", 700)
    b = syn.make_benchmark(d)
    return u, syn.make_prices(u, d, b), b, syn.make_fundamentals(u)


def _blockbuster_results(f: pd.DataFrame) -> pd.DataFrame:
    """Q1 FY26 results for instrument 1: period ended 30 Jun, announced 15 Aug, absurd profits."""
    rows = []
    for item, value in {"revenue": 1e13, "net_income": 5e12, "operating_income": 6e12, "ebit": 6e12,
                        "total_equity": 1e12, "shares_outstanding": 1e8}.items():
        rows.append({"instrument_id": 1, "period_end": pd.Timestamp("2025-06-30"), "period_type": "A",
                     "line_item": item, "value": value, "published_date": pd.Timestamp("2025-08-15"),
                     "pit_quality": "reported"})
    return pd.concat([f, pd.DataFrame(rows)], ignore_index=True)


def test_unpublished_results_are_invisible(base):
    u, p, b, f = base
    leaked = _blockbuster_results(f)
    clean = compute_factor_matrix(u, p, b, f, syn.empty_actions(), AS_OF_BEFORE)
    with_future = compute_factor_matrix(u, p, b, leaked, syn.empty_actions(), AS_OF_BEFORE)
    pd.testing.assert_frame_equal(clean, with_future)


def test_published_results_are_used_after_announcement(base):
    u, p, b, f = base
    leaked = _blockbuster_results(f)
    before = compute_factor_matrix(u, p, b, leaked, syn.empty_actions(), AS_OF_AFTER - pd.Timedelta(days=2))
    after = compute_factor_matrix(u, p, b, leaked, syn.empty_actions(), AS_OF_AFTER)
    assert after.loc[1, "roe"] == pytest.approx(5.0)
    assert before.loc[1, "roe"] != pytest.approx(5.0)


def test_future_prices_never_read(base):
    u, p, b, f = base
    poisoned = p.copy()
    future = poisoned["date"] > AS_OF_BEFORE
    poisoned.loc[future, ["open", "high", "low", "close", "raw_close"]] *= 1000
    poisoned_b = b.copy()
    poisoned_b[poisoned_b.index > AS_OF_BEFORE] *= 1000
    a = compute_factor_matrix(u, p, b, f, syn.empty_actions(), AS_OF_BEFORE)
    z = compute_factor_matrix(u, poisoned, poisoned_b, f, syn.empty_actions(), AS_OF_BEFORE)
    pd.testing.assert_frame_equal(a, z)
    sa, sz = score_universe(a, u, CONFIG).scores, score_universe(z, u, CONFIG).scores
    pd.testing.assert_series_equal(sa["overall"], sz["overall"])


def test_future_corporate_actions_ignored(base):
    u, p, b, f = base
    actions = pd.DataFrame([{"instrument_id": 1, "ex_date": AS_OF_BEFORE + pd.Timedelta(days=5),
                             "action_type": "split", "ratio": 10.0, "amount": np.nan}])
    a = compute_factor_matrix(u, p, b, f, syn.empty_actions(), AS_OF_BEFORE)
    z = compute_factor_matrix(u, p, b, f, actions, AS_OF_BEFORE)
    assert a.loc[1, "market_cap"] == pytest.approx(z.loc[1, "market_cap"])


def test_historical_snapshot_path_matches_truncated_data(base):
    """The pre-indexed path used for historical snapshots must equal recomputing from scratch
    on data truncated at as_of (no information from after the snapshot date)."""
    from quant_engine.scoring.factors import PreparedData, compute_factor_matrix_prepared

    u, p, b, f = base
    as_of = pd.Timestamp("2025-06-13")
    prepared = PreparedData.build(p, f, syn.empty_actions())
    fast = compute_factor_matrix_prepared(u, prepared, b, as_of)
    truncated = compute_factor_matrix(u, p[p["date"] <= as_of], b[b.index <= as_of],
                                      f[f["published_date"] <= as_of], syn.empty_actions(), as_of)
    pd.testing.assert_frame_equal(fast, truncated)
