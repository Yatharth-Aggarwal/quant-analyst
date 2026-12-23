"""Historical score engine: recompute scores on past dates using only data available then."""

from __future__ import annotations

import logging
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, timedelta

import pandas as pd

from common.settings import get_settings, universe_config
from database.repositories import fundamentals as fund_repo
from database.repositories import instruments as inst_repo
from database.repositories import prices as price_repo
from database.repositories import scores as score_repo
from database.repositories import snapshots
from database.session import session_scope
from quant_engine.regime import classify_regime
from quant_engine.scoring import SUBSCORES, load_scoring_config, score_universe
from quant_engine.scoring.factors import PreparedData, compute_factor_matrix_prepared
from quant_engine.universe import liquid_universe
from workers.jobs.common import benchmark_index

log = logging.getLogger(__name__)

PRICE_LOOKBACK_DAYS = 600
INFO_COLUMNS = ["market_cap_cr", "adv_value_20", "history_days", "last_close", "ret_1m", "ret_12m"]


def historical_universe_config() -> dict:
    cfg = universe_config().get("historical_universe", {})
    return {"code": cfg.get("code", "LIQUID_500"), "size": int(cfg.get("size", 500)),
            "window": int(cfg.get("window", 126)), "min_history": int(cfg.get("min_history", 252))}


CORRECTED_UNIVERSE = "LIQUID_500_EQ"   # ordinary shares only; docs/plans/phase-4.6-corrected-backtests.md


def snapshot_dates(sessions: pd.DatetimeIndex, start: date, end: date, freq: str = "W") -> list[date]:
    """Last session of each week (W) / month (M) / quarter (Q) within [start, end]."""
    s = pd.Series(sessions, index=sessions)
    s = s[(s.index >= pd.Timestamp(start)) & (s.index <= pd.Timestamp(end))]
    if s.empty:
        return []
    rule = {"W": "W-FRI", "M": "ME", "Q": "QE"}[freq]
    return [d.date() for d in s.groupby(pd.Grouper(freq=rule)).max().dropna()]


def _snapshot_table(result, matrix: pd.DataFrame, universe: pd.DataFrame, config) -> pd.DataFrame:
    sc = result.scores
    table = universe.set_index("instrument_id")[["symbol", "sector", "industry"]].join(
        sc[[*SUBSCORES, "overall", "rank", "eligible"]])
    table["eligibility_reasons"] = sc["eligibility_reasons"].map(lambda r: ",".join(r or []))
    table["not_applicable"] = sc["missing_factors"].map(lambda m: ",".join(m.get("not_applicable", [])))
    factor_cols = [c for c in [*config.factors, *INFO_COLUMNS] if c in matrix.columns]
    table = table.join(matrix[factor_cols])
    table["rank"] = table["rank"].astype("float")
    table.index.name = "instrument_id"
    return table


def score_chunk(dates: list[date], model: str = "multi_factor_v1", database_url: str | None = None) -> dict:
    """Score one contiguous block of snapshot dates. Runs in a worker process."""
    import logging as _l

    _l.basicConfig(level=_l.INFO, format="%(asctime)s %(processName)s %(message)s")
    t0 = time.monotonic()
    config = load_scoring_config(model)
    uni_cfg = historical_universe_config()
    rf = get_settings().risk_free_rate
    lo, hi = min(dates) - timedelta(days=PRICE_LOOKBACK_DAYS), max(dates)

    with session_scope(database_url) as s:
        prices = price_repo.load_adjusted_prices(s, None, lo, hi)
        instruments = inst_repo.instruments_frame(s)
        fundamentals = fund_repo.load_fundamentals_asof(s, None, hi, years=12)
        actions = price_repo.load_actions(s, None)
        bench = price_repo.load_benchmark(s, benchmark_index(), lo - timedelta(days=800), hi)
    tv = prices.pivot_table(index="date", columns="instrument_id", values="traded_value", aggfunc="first")
    close = prices.pivot_table(index="date", columns="instrument_id", values="close", aggfunc="first")
    data = PreparedData.build(prices.drop(columns=["source", "quality_status"], errors="ignore"),
                              fundamentals, actions)
    del prices
    inst = instruments.set_index("instrument_id")
    t_load = time.monotonic() - t0

    done = 0
    for d in dates:
        ts = pd.Timestamp(d)
        ids = liquid_universe(tv, close, ts, uni_cfg["size"], uni_cfg["window"], uni_cfg["min_history"])
        if len(ids) == 0:
            continue
        universe = inst.loc[ids, ["symbol", "sector", "industry"]].reset_index()
        matrix = compute_factor_matrix_prepared(universe, data, bench, ts, rf)
        result = score_universe(matrix, universe, config, dq_blocked=set())
        regime = classify_regime(bench, ts)
        table = _snapshot_table(result, matrix, universe, config)
        snapshots.save_snapshot(table, uni_cfg["code"], config.model_version, config.config_hash, d)
        with session_scope(database_url) as s:
            run_id = score_repo.create_run(s, d, config.model_version, config.config_hash, uni_cfg["code"])
            score_repo.save_results(s, run_id, d, config.model_version, result.scores, pd.DataFrame(
                columns=["instrument_id", "factor", "raw", "winsorized", "normalized", "flag"]))
            score_repo.finish_run(s, run_id, "success", result.diagnostics["n_instruments"],
                                  result.diagnostics["n_eligible"],
                                  {"mode": "historical", "regime": regime.get("regime"),
                                   "vol_state": regime.get("vol_state"), "universe_method": "liquidity_top_n",
                                   **{k: v for k, v in uni_cfg.items() if k != "code"}})
        done += 1
        if done % 10 == 0:
            log.info("scored %s (%d/%d in chunk)", d, done, len(dates))
    return {"dates": done, "first": min(dates).isoformat(), "last": max(dates).isoformat(),
            "load_s": round(t_load, 1), "total_s": round(time.monotonic() - t0, 1)}


def score_history(start: date, end: date | None = None, freq: str = "W", model: str = "multi_factor_v1",
                  workers: int = 4, overwrite: bool = False) -> dict:
    config = load_scoring_config(model)
    uni_cfg = historical_universe_config()
    with session_scope() as s:
        sessions = price_repo.sessions(s, start, end, benchmark_index())
    dates = snapshot_dates(sessions, start, end or sessions.max().date(), freq)
    have = set() if overwrite else snapshots.existing_dates(uni_cfg["code"], config.model_version,
                                                            config.config_hash)
    todo = [d for d in dates if d not in have]
    out = {"requested": len(dates), "already_present": len(dates) - len(todo), "chunks": []}
    if not todo:   # nothing to do: still report the store, so callers always get the same shape
        out["manifest"] = snapshots.manifest(uni_cfg["code"], config.model_version, config.config_hash)
        return out
    n = max(1, min(workers, len(todo)))
    size = -(-len(todo) // n)
    chunks = [todo[i:i + size] for i in range(0, len(todo), size)]
    if n == 1:
        out["chunks"] = [score_chunk(chunks[0], model)]
    else:
        with ProcessPoolExecutor(max_workers=n) as pool:
            futures = [pool.submit(score_chunk, c, model) for c in chunks]
            for f in as_completed(futures):
                out["chunks"].append(f.result())
    out["manifest"] = snapshots.manifest(uni_cfg["code"], config.model_version, config.config_hash)
    return out
