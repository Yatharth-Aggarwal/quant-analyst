"""Catch-up for missed nightly runs.

A laptop or a stopped container misses the 19:00 run, and ``compute_scores`` only scores the latest
session, so a missed night used to leave a permanent gap in the forward record of every tracked
model (docs/plans/multi-factor-v2.md, docs/plans/phase-5b-ml-shadow.md).

This job scores every session that is missing, oldest first, under three rules:
- only sessions on or after the model's first successful run on the universe: forward tracking is
  never extended backwards into dates that were never tracked;
- only sessions whose NSE bhavcopy is loaded, so a run never scores on stale prices;
- only sessions within ``days`` calendar days of today.

With no earlier run at all (a fresh database), it scores the latest priced session only, which is
what the nightly pipeline always did. Every run is point-in-time on its ``as_of`` date, as for a
nightly run; the late run time is kept in ``scoring_runs.started_at``.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import date, timedelta

log = logging.getLogger(__name__)

DEFAULT_DAYS = 14


def plan_dates(sessions: Iterable[date], priced: Iterable[date], done: Iterable[date],
               first_run: date | None, window_start: date) -> list[date]:
    """Sessions to score for one model, oldest first (pure: no database)."""
    usable = sorted(set(sessions) & set(priced))
    if not usable:
        return []
    if first_run is None:
        return [usable[-1]]
    start = max(first_run, window_start)
    done = set(done)
    return [d for d in usable if d >= start and d not in done]


def _model_state(s, model: str, universe: str) -> tuple[date | None, set[date]]:
    from sqlalchemy import func, select

    from database.models import ScoringRun

    ok = (ScoringRun.model_version == model, ScoringRun.universe == universe, ScoringRun.status == "success")
    first = s.scalar(select(func.min(ScoringRun.as_of_date)).where(*ok))
    done = set(s.scalars(select(ScoringRun.as_of_date).where(*ok).distinct()))
    return first, done


def plan(days: int = DEFAULT_DAYS, today: date | None = None) -> dict:
    """What a catch-up would score, per tracked model, and which shadow dates are missing."""
    from sqlalchemy import select

    from common.settings import universe_config
    from database.models import DailyPrice
    from database.repositories import prices as price_repo
    from database.session import session_scope
    from workers.jobs.common import benchmark_index, default_index

    cfg = universe_config()
    models = cfg.get("tracked_models") or ["multi_factor_v1"]
    universe = default_index()
    today = today or date.today()
    window_start = today - timedelta(days=days)
    out: dict = {"universe": universe, "window_start": window_start.isoformat(), "models": {}}
    with session_scope() as s:
        sessions = [ts.date() for ts in price_repo.sessions(s, window_start, today, benchmark_index())]
        priced = set(s.scalars(select(DailyPrice.trade_date).where(
            DailyPrice.source == "nse_bhavcopy", DailyPrice.trade_date >= window_start).distinct()))
        out["sessions"] = [d.isoformat() for d in sessions]
        out["sessions_without_bhavcopy"] = [d.isoformat() for d in sessions if d not in priced]
        for m in models:
            first, done = _model_state(s, m, universe)
            todo = plan_dates(sessions, priced, done, first, window_start)
            out["models"][m] = {"first_run": first.isoformat() if first else None,
                                "missing": [d.isoformat() for d in todo]}
    out["shadow"] = {m: _shadow_missing(m, universe, window_start)
                     for m in cfg.get("shadow_models") or []}
    return out


def _shadow_missing(model: str, universe: str, window_start: date) -> dict:
    """Dates with both v1 and v2 runs but no shadow file. Reported, not fatal, when the shadow lock
    or store is absent (e.g. a machine without the data/ folder)."""
    try:
        from backtesting.ml import shadow as S
        from workers.jobs import ml_shadow_jobs as J
        lock = J.load_lock()
        directory = J.store_dir(lock["shadow_id"])
    except Exception as exc:  # noqa: BLE001 - surfaced in the report
        return {"error": f"shadow not available: {exc}"[:300], "missing": []}

    from database.session import session_scope

    with session_scope() as s:
        runs = [_model_state(s, m, universe)[1] for m in ("multi_factor_v1", "multi_factor_v2")]
    both = sorted(runs[0] & runs[1])
    have = {p.stem for p in directory.glob("[0-9]*.parquet")} if directory.exists() else set()
    first_ok = S.freeze_block_start().date()
    missing = [d for d in both if d >= max(window_start, first_ok) and d.isoformat() not in have]
    return {"shadow_id": lock["shadow_id"], "missing": [d.isoformat() for d in missing]}


def run(days: int = DEFAULT_DAYS, today: date | None = None, actor: str = "catch_up") -> dict:
    """Score every missing session for every tracked model, then the shadow models. Failures are
    recorded per date and do not stop the other dates."""
    from workers.jobs.scoring_jobs import compute_scores

    p = plan(days, today)
    results: dict = {"plan": p, "scored": [], "failed": []}
    for model, info in p["models"].items():
        for d in info["missing"]:
            try:
                r = compute_scores(date.fromisoformat(d), model, p["universe"], actor=actor)
                results["scored"].append({"model": model, "as_of": d, "run_id": r["run_id"]})
            except Exception as exc:  # noqa: BLE001
                log.exception("catch-up %s %s failed", model, d)
                results["failed"].append({"model": model, "as_of": d, "error": str(exc)[:500]})

    # Re-plan the shadow after the quant runs exist.
    if p["shadow"]:
        from workers.jobs.ml_shadow_jobs import score as shadow_score

        window_start = date.fromisoformat(p["window_start"])
        for model in p["shadow"]:
            info = _shadow_missing(model, p["universe"], window_start)
            if info.get("error"):
                results["failed"].append({"model": model, "as_of": None, "error": info["error"]})
                continue
            for d in info["missing"]:
                try:
                    shadow_score(date.fromisoformat(d), model=model)
                    results["scored"].append({"model": model, "as_of": d})
                except Exception as exc:  # noqa: BLE001
                    log.exception("shadow catch-up %s %s failed", model, d)
                    results["failed"].append({"model": model, "as_of": d, "error": str(exc)[:500]})
    return results
