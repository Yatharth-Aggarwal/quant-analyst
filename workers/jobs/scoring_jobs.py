"""Quant scoring job: load PIT data -> factor matrix -> scores -> persist versioned snapshot."""

from __future__ import annotations

import logging
import time
from datetime import UTC, date, datetime, timedelta

from common.settings import get_settings
from data_engine.calendar import scored_late
from database.repositories import fundamentals as fund_repo
from database.repositories import instruments as inst_repo
from database.repositories import prices as price_repo
from database.repositories import scores as score_repo
from database.repositories.system import audit, open_critical_instruments
from database.session import session_scope
from quant_engine.regime import REGIME_MODEL_VERSION, classify_regime
from quant_engine.scoring import compute_factor_matrix, load_scoring_config, score_universe
from workers.jobs.common import benchmark_index, default_index

log = logging.getLogger(__name__)

PRICE_LOOKBACK_DAYS = 600      # >= 252 sessions + 12-1 momentum + 200DMA warm-up
BENCH_LOOKBACK_DAYS = 1300     # ~3y of realized-vol history for the regime model


def compute_scores(as_of: date | None = None, model: str = "multi_factor_v1",
                   index_code: str | None = None, actor: str = "system") -> dict:
    settings = get_settings()
    config = load_scoring_config(model)
    index_code = index_code or default_index()
    t0 = time.monotonic()
    started = datetime.now(UTC)

    with session_scope() as s:
        if as_of is None:
            bench_all = price_repo.load_benchmark(s, benchmark_index())
            if bench_all.empty:
                raise RuntimeError("no benchmark data: run a backfill first")
            as_of = bench_all.index.max().date()

        universe, uni_info = inst_repo.universe_asof(s, index_code, as_of)
        if universe.empty:
            raise RuntimeError(f"no {index_code} members for {as_of}: run `qa sync-universe`")
        run_id = score_repo.create_run(s, as_of, config.model_version, config.config_hash, index_code)
        s.commit()

    try:
        with session_scope() as s:
            ids = [int(x) for x in universe["instrument_id"]]
            prices = price_repo.load_adjusted_prices(s, ids, as_of - timedelta(days=PRICE_LOOKBACK_DAYS), as_of)
            bench = price_repo.load_benchmark(s, benchmark_index(), as_of - timedelta(days=BENCH_LOOKBACK_DAYS),
                                              as_of)
            fundamentals = fund_repo.load_fundamentals_asof(s, ids, as_of)
            actions = price_repo.load_actions(s, ids)
            blocked = open_critical_instruments(s, as_of, config.critical_issue_lookback_days)
            t_load = time.monotonic()

            matrix = compute_factor_matrix(universe, prices, bench, fundamentals, actions, as_of,
                                           settings.risk_free_rate)
            result = score_universe(matrix, universe, config, blocked)
            regime = classify_regime(bench, as_of)
            t_compute = time.monotonic()

            score_repo.save_results(s, run_id, as_of, config.model_version, result.scores, result.factor_values)
            if regime["regime"] != "unknown":
                score_repo.save_regime(s, as_of, REGIME_MODEL_VERSION, benchmark_index(), regime)
            diagnostics = {
                **result.diagnostics, "universe": uni_info, "regime": regime.get("regime"),
                "vol_state": regime.get("vol_state"), "data_quality_blocked": len(blocked),
                "scored_late": scored_late(as_of, started),
                "fundamentals_rows": int(len(fundamentals)),
                "pit_quality": fundamentals["pit_quality"].value_counts().to_dict() if len(fundamentals) else {},
                "timing_s": {"load": round(t_load - t0, 2), "compute": round(t_compute - t_load, 2)},
            }
            score_repo.finish_run(s, run_id, "success", result.diagnostics["n_instruments"],
                                  result.diagnostics["n_eligible"], diagnostics)
            audit(s, actor, "scoring_run", "scoring_runs", run_id,
                  {"as_of": as_of.isoformat(), "model_version": config.model_version,
                   "config_hash": config.config_hash})
    except Exception as exc:
        with session_scope() as s:
            score_repo.finish_run(s, run_id, "failed", diagnostics={"error": str(exc)[:2000]})
        raise

    sc = result.scores.join(universe.set_index("instrument_id")[["symbol", "sector"]])
    top = sc[sc["eligible"]].sort_values("rank").head(15)
    return {
        "run_id": run_id, "as_of": as_of.isoformat(), "model_version": config.model_version,
        "config_hash": config.config_hash, "n_instruments": result.diagnostics["n_instruments"],
        "n_eligible": result.diagnostics["n_eligible"], "regime": regime.get("regime"),
        "vol_state": regime.get("vol_state"), "universe": uni_info,
        "ineligible_reasons": sc["eligibility_reasons"].explode().value_counts().to_dict(),
        "top": top[["symbol", "sector", "overall", "quality", "growth", "momentum", "technical", "valuation",
                    "risk", "rank"]].round(1).to_dict(orient="records"),
        "seconds": round(time.monotonic() - t0, 1),
    }
