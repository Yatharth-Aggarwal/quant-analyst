"""Weekly score snapshots on ``LIQUID_500_EQ`` (docs/plans/phase-4.6-corrected-backtests.md).

    python -m workers.jobs.corrected_history --workers 3
    python -m workers.jobs.corrected_history --check DIR   # rebuild old LIQUID_500 dates and compare

Same scoring code as ``history_jobs``; the differences are the share filter, that v1 and v2 are
scored from one factor matrix, and that nothing is written to the database. Run it against the
exported November database (set DATABASE_URL) so that no newer company results get in.

A stock's raw factors depend only on that stock and the benchmark (``sector_relative_6m`` is the one
exception and is always recomputed), so shares that were already in ``LIQUID_500`` keep their stored
raw factors and only the shares that take the funds' places are computed.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from common.settings import get_settings
from database.repositories import fundamentals as fund_repo
from database.repositories import instruments as inst_repo
from database.repositories import prices as price_repo
from database.repositories import snapshots
from database.session import session_scope
from quant_engine.momentum import add_sector_relative
from quant_engine.scoring import load_scoring_config, score_universe
from quant_engine.scoring.factors import PreparedData, compute_factor_matrix_prepared
from quant_engine.universe import is_ordinary_share, liquid_universe
from workers.jobs.common import benchmark_index
from workers.jobs.history_jobs import (
    CORRECTED_UNIVERSE,
    INFO_COLUMNS,
    PRICE_LOOKBACK_DAYS,
    _snapshot_table,
    historical_universe_config,
)

log = logging.getLogger(__name__)
MODELS = ("multi_factor_v1", "multi_factor_v2")


def stored_raw_factors(d: date) -> pd.DataFrame:
    """Raw factors of the stored v1 ``LIQUID_500`` snapshot of ``d`` (index instrument_id)."""
    c = load_scoring_config(MODELS[0])
    snap = pd.read_parquet(snapshots.snapshot_dir("LIQUID_500", MODELS[0], c.config_hash) / f"{d}.parquet")
    cols = [x for x in [*c.factors, *INFO_COLUMNS] if x in snap]
    # every member traded on the snapshot date by construction, so the price age is zero
    return snap.set_index("instrument_id")[cols].assign(price_age_days=0.0)


def factor_matrix(members: pd.DataFrame, data: PreparedData, bench: pd.Series, ts: pd.Timestamp, rf: float,
                  stored: pd.DataFrame | None) -> pd.DataFrame:
    if stored is None:
        return compute_factor_matrix_prepared(members, data, bench, ts, rf)
    new = members[~members["instrument_id"].isin(stored.index)]
    parts = [stored.loc[stored.index.isin(members["instrument_id"])]]
    if len(new):
        parts.append(compute_factor_matrix_prepared(new, data, bench, ts, rf).reindex(columns=stored.columns))
    m = pd.concat(parts).reindex(members["instrument_id"])
    m.index.name = "instrument_id"
    return add_sector_relative(m, members.set_index("instrument_id")["sector"]).astype(float)


def score_dates(dates: list[date], universe: str = CORRECTED_UNIVERSE, root: Path | None = None,
                reuse: bool = True) -> dict:
    """Score a contiguous block of dates for both models and store the snapshots. ``reuse=False``
    computes every raw factor from prices and statements (the check uses both ways)."""
    t0 = time.monotonic()
    configs = [load_scoring_config(m) for m in MODELS]
    uni = historical_universe_config()
    rf = get_settings().risk_free_rate
    lo, hi = min(dates) - timedelta(days=PRICE_LOOKBACK_DAYS), max(dates)
    with session_scope() as s:
        prices = price_repo.load_adjusted_prices(s, None, lo, hi)
        inst = inst_repo.instruments_frame(s).set_index("instrument_id")
        fundamentals = fund_repo.load_fundamentals_asof(s, None, hi, years=12)
        actions = price_repo.load_actions(s, None)
        bench = price_repo.load_benchmark(s, benchmark_index(), lo - timedelta(days=800), hi)
    tv = prices.pivot_table(index="date", columns="instrument_id", values="traded_value", aggfunc="first")
    close = prices.pivot_table(index="date", columns="instrument_id", values="close", aggfunc="first")
    if universe == CORRECTED_UNIVERSE:
        shares = [i for i in tv.columns if is_ordinary_share(inst["isin"].get(i))]
        tv, close = tv[shares], close[shares]
    data = PreparedData.build(prices.drop(columns=["source", "quality_status"], errors="ignore"), fundamentals, actions)
    del prices
    loaded = time.monotonic() - t0
    for k, d in enumerate(dates, 1):
        ts = pd.Timestamp(d)
        ids = liquid_universe(tv, close, ts, uni["size"], uni["window"], uni["min_history"])
        if len(ids) == 0:
            continue
        members = inst.loc[ids, ["symbol", "sector", "industry"]].reset_index()
        matrix = factor_matrix(members, data, bench, ts, rf, stored_raw_factors(d) if reuse else None)
        for config in configs:
            result = score_universe(matrix, members, config, dq_blocked=set())
            snapshots.save_snapshot(_snapshot_table(result, matrix, members, config), universe, config.model_version,
                                    config.config_hash, d, root=root)
        if k % 10 == 0:
            log.info("%s: %d/%d", d, k, len(dates))
    return {"dates": len(dates), "load_s": round(loaded, 1), "total_s": round(time.monotonic() - t0, 1)}


def baseline_dates() -> list[date]:
    """The weekly dates quant_baseline_v1 uses, so both baselines have the same grid."""
    c = load_scoring_config(MODELS[0])
    end = date(2026, 11, 20)
    return sorted(d for d in snapshots.existing_dates("LIQUID_500", c.model_version, c.config_hash)
                  if date(2017, 12, 1) <= d <= end)


def build(workers: int = 3) -> dict:
    todo = baseline_dates()
    for m in MODELS:
        c = load_scoring_config(m)
        have = snapshots.existing_dates(CORRECTED_UNIVERSE, c.model_version, c.config_hash)
        todo = [d for d in todo if d not in have] if m == MODELS[0] else sorted(
            {*todo, *(d for d in baseline_dates() if d not in have)})
    if not todo:
        return {"done": 0, "chunks": []}
    # small blocks keep memory low; each process works through several of them
    size = max(1, min(40, -(-len(todo) // workers)))
    blocks = [todo[i:i + size] for i in range(0, len(todo), size)]
    with ProcessPoolExecutor(max_workers=min(workers, len(blocks))) as pool:
        chunks = list(pool.map(score_dates, blocks))
    return {"done": len(todo), "chunks": chunks}


def check(root: Path, n: int = 12, workers: int = 3) -> dict:
    """Required check 2: with the old universe, both ways must reproduce the stored snapshots."""
    all_dates = baseline_dates()
    picks = [all_dates[round(i * (len(all_dates) - 1) / (n - 1))] for i in range(n)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        rows = [r for rr in pool.map(_check_date, picks, [root] * n) for r in rr]
    return {"dates": [d.isoformat() for d in picks], "rows": rows,
            "scores_identical": all(r["scores_identical"] for r in rows),
            "max_raw_difference": max(r["max_raw_difference"] for r in rows)}


def _check_date(d: date, root: Path) -> list[dict]:
    out = []
    scored = ["instrument_id", "quality", "growth", "momentum", "technical", "valuation", "risk", "overall", "rank",
              "eligible", "eligibility_reasons", "not_applicable"]
    for reuse in (True, False):
        r = root / ("reuse" if reuse else "full")
        score_dates([d], universe="LIQUID_500", root=r, reuse=reuse)
        for m in MODELS:
            c = load_scoring_config(m)
            a = pd.read_parquet(snapshots.snapshot_dir("LIQUID_500", m, c.config_hash) / f"{d}.parquet")
            b = pd.read_parquet(snapshots.snapshot_dir("LIQUID_500", m, c.config_hash, r) / f"{d}.parquet")
            raw = [x for x in c.factors if x in a]
            gap = (a[raw] - b[raw]).abs().max().max() if len(a) == len(b) else float("inf")
            same_gaps = a[raw].isna().equals(b[raw].isna())
            out.append({"date": d.isoformat(), "model": m, "way": "reuse" if reuse else "full",
                        "scores_identical": bool(a[scored].equals(b[scored])), "same_gaps": bool(same_gaps),
                        "max_raw_difference": float(gap)})
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(processName)s %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--check", metavar="DIR", help="compare with the stored LIQUID_500 snapshots, using DIR for output")
    a = p.parse_args()
    print(json.dumps(check(Path(a.check)) if a.check else build(a.workers), indent=1))
