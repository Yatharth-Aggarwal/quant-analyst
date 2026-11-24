"""`qa` command line: every job is a plain function in workers/jobs."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime

import typer

app = typer.Typer(add_completion=False, help="Quant Analyst data + scoring jobs")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("yfinance", "peewee", "urllib3", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _date(value: str | None) -> date | None:
    return datetime.strptime(value, "%Y-%m-%d").date() if value else None


def _print(obj) -> None:
    typer.echo(json.dumps(obj, indent=2, default=str))


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    _setup_logging(verbose)


@app.command("db-upgrade")
def db_upgrade(url: str = typer.Option(None, help="Database URL (default: DATABASE_URL)")) -> None:
    """Apply Alembic migrations (creates hypertables + adjusted price view)."""
    from alembic import command
    from alembic.config import Config

    from common.settings import PROJECT_ROOT

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "database" / "migrations"))
    if url:
        cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    typer.echo("database at head")


@app.command("sync-universe")
def sync_universe(index_code: str = typer.Option(None, help="e.g. NIFTY_500 (default from universe.yaml)")) -> None:
    """Refresh the NSE equity master and index constituent snapshot."""
    from workers.jobs.data_jobs import sync_universe as job

    _print(job(index_code))


@app.command("backfill-prices")
def backfill_prices(years: int = typer.Option(10), symbols: list[str] = typer.Option(None, "--symbols", "-s"),
                    index_code: str = typer.Option(None), no_validate: bool = typer.Option(False)) -> None:
    """Historical OHLCV (yfinance, de-adjusted to raw) + corporate actions + adjustment factors."""
    from workers.jobs.data_jobs import backfill_prices as job

    _print(job(years, symbols or None, index_code, validate_after=not no_validate))


@app.command("daily-eod")
def daily_eod(trade_date: str = typer.Option(None, "--date", help="YYYY-MM-DD (default: latest session)"),
              catch_up_days: int = typer.Option(0, help="also load missing bhavcopies in the last N weekdays"),
              no_validate: bool = typer.Option(False)) -> None:
    """Load the NSE bhavcopy (authoritative raw EOD prices) and refresh benchmarks."""
    from workers.jobs.data_jobs import daily_eod as job

    _print(job(_date(trade_date), catch_up_days, validate_after=not no_validate))


@app.command("ingest-fundamentals")
def ingest_fundamentals(symbols: list[str] = typer.Option(None, "--symbols", "-s"),
                        index_code: str = typer.Option(None), no_profile: bool = typer.Option(False),
                        no_actions: bool = typer.Option(False)) -> None:
    """Quarterly/annual statements (+ profile snapshot, corporate actions)."""
    from workers.jobs.data_jobs import refresh_fundamentals as job

    _print(job(symbols or None, index_code, with_profile=not no_profile, with_actions=not no_actions))


@app.command("ingest-actions")
def ingest_actions(symbols: list[str] = typer.Option(None, "--symbols", "-s"),
                   index_code: str = typer.Option(None)) -> None:
    """Corporate actions (splits/bonus/dividends) + rebuild adjustment factors."""
    from workers.jobs.data_jobs import refresh_corporate_actions as job

    _print(job(symbols or None, index_code))


@app.command("validate")
def validate(as_of: str = typer.Option(None, help="YYYY-MM-DD (default: today)")) -> None:
    """Run data-quality checks over the universe."""
    from workers.jobs.data_jobs import validate as job

    _print(job(_date(as_of)))


@app.command("score")
def score(as_of: str = typer.Option(None, help="YYYY-MM-DD (default: latest benchmark session)"),
          model: str = typer.Option("multi_factor_v1"), index_code: str = typer.Option(None)) -> None:
    """Compute and persist a versioned Quant Score snapshot."""
    from workers.jobs.scoring_jobs import compute_scores

    _print(compute_scores(_date(as_of), model, index_code, actor="cli"))


@app.command("coverage")
def coverage() -> None:
    """Show stored price rows per source and system freshness."""
    from database.repositories.system import freshness
    from database.session import session_scope
    from workers.jobs.data_jobs import price_coverage

    typer.echo(price_coverage().to_string(index=False))
    with session_scope() as s:
        _print(freshness(s))


if __name__ == "__main__":
    app()
