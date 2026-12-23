"""Celery wrappers + beat schedule. Run in Docker: `docker compose --profile workers up -d`."""

from __future__ import annotations

from celery import Celery, chain
from celery.schedules import crontab

from common.settings import get_settings

celery = Celery("quant_analyst", broker=get_settings().redis_url, backend=get_settings().redis_url)
celery.conf.update(timezone="Asia/Kolkata", enable_utc=False, task_acks_late=True,
                   worker_prefetch_multiplier=1, result_expires=7 * 24 * 3600)
app = celery  # `celery -A workers.celery_app` finds this


@celery.task(name="qa.sync_universe")
def sync_universe_task(index_code: str | None = None) -> dict:
    from workers.jobs.data_jobs import sync_universe

    return sync_universe(index_code)


@celery.task(name="qa.daily_eod")
def daily_eod_task(catch_up_days: int = 5) -> dict:
    from workers.jobs.data_jobs import daily_eod

    return daily_eod(catch_up_days=catch_up_days)


@celery.task(name="qa.refresh_fundamentals")
def refresh_fundamentals_task() -> dict:
    from workers.jobs.data_jobs import refresh_fundamentals

    return refresh_fundamentals()


@celery.task(name="qa.compute_scores")
def compute_scores_task(_previous=None, model: str = "multi_factor_v1") -> dict:
    from workers.jobs.scoring_jobs import compute_scores

    return compute_scores(model=model, actor="celery")


@celery.task(name="qa.ml_shadow_score")
def ml_shadow_score_task(_previous=None, model: str = "ml_price_v1") -> dict:
    """Shadow ML scoring (docs/plans/phase-5b-ml-shadow.md); never feeds the production rankings."""
    from workers.jobs.ml_shadow_jobs import score

    return score(model=model)


@celery.task(name="qa.catch_up")
def catch_up_task(_previous=None, days: int = 14) -> dict:
    """Score every missed session for each tracked model, then the shadow models (workers/jobs/catch_up.py)."""
    from workers.jobs.catch_up import run

    return run(days=days, actor="celery")


@celery.task(name="qa.eod_pipeline")
def eod_pipeline_task() -> str:
    """Daily: bhavcopy + validation, then a scoring snapshot for every tracked model on every session
    still missing one (today's included), then the shadow ML models (which read those runs).
    Idempotent: a re-run with nothing missing only refreshes the bhavcopy."""
    result = chain(daily_eod_task.s(), catch_up_task.s()).apply_async()
    return result.id


celery.conf.beat_schedule = {
    # NSE bhavcopy is published in the evening IST; run after it is available.
    "eod-pipeline": {"task": "qa.eod_pipeline", "schedule": crontab(hour=19, minute=0, day_of_week="mon-fri")},
    # Re-tries for a machine that was asleep at 19:00 or a bhavcopy published late. The pipeline is
    # idempotent, so these only do work when something is missing.
    "eod-pipeline-retry": {"task": "qa.eod_pipeline",
                           "schedule": crontab(hour="21,23", minute=0, day_of_week="mon-fri")},
    "eod-pipeline-morning": {"task": "qa.eod_pipeline", "schedule": crontab(hour=8, minute=30)},
    "weekly-universe": {"task": "qa.sync_universe", "schedule": crontab(hour=8, minute=0, day_of_week="sun")},
    "weekly-fundamentals": {"task": "qa.refresh_fundamentals",
                            "schedule": crontab(hour=9, minute=0, day_of_week="sat")},
}
