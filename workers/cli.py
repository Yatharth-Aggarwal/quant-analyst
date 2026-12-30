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


@app.command("backfill-bhavcopy")
def backfill_bhavcopy(years: int = typer.Option(10), start: str = typer.Option(None), end: str = typer.Option(None)) -> None:
    """Survivorship-free history: every NSE stock from every daily bhavcopy (resumable)."""
    from workers.jobs.data_jobs import backfill_bhavcopy_history

    _print(backfill_bhavcopy_history(years, _date(start), _date(end)))


@app.command("rebuild-actions")
def rebuild_actions() -> None:
    """Re-infer gap-based splits/demergers and rebuild adjustment factors for all instruments."""
    from workers.jobs.data_jobs import rebuild_corporate_actions

    _print(rebuild_corporate_actions())


@app.command("score-history")
def score_history(start: str = typer.Option("2017-12-01"), end: str = typer.Option(None),
                  freq: str = typer.Option("W", help="W | M | Q snapshot frequency"),
                  model: str = typer.Option("multi_factor_v1"), workers: int = typer.Option(4),
                  overwrite: bool = typer.Option(False)) -> None:
    """Historical score snapshots on the LIQUID_500 universe (parallel, resumable)."""
    from workers.jobs.history_jobs import score_history as job

    _print(job(_date(start), _date(end), freq, model, workers, overwrite))


@app.command("backtest")
def backtest(strategy: str = typer.Argument(..., help="strategy name (config/strategies/*.yaml)"),
             start: str = typer.Option(None), end: str = typer.Option(None),
             rebalance: str = typer.Option(None, help="W | M | Q"), top_n: int = typer.Option(None),
             weighting: str = typer.Option(None, help="equal | inverse_vol"),
             cost: str = typer.Option("india_delivery_v1"), capital: float = typer.Option(1e7)) -> None:
    """Run and store one backtest; prints headline metrics + data-quality classification."""
    from backtesting.strategies.spec import load_strategy
    from workers.jobs.backtest_jobs import headline, run_strategy

    over = {k: v for k, v in {"rebalance": rebalance, "top_n": top_n, "weighting": weighting}.items() if v}
    r = run_strategy(load_strategy(strategy).variant(**over), _date(start), _date(end), cost, capital)
    _print({**headline(r), "benchmark": r["benchmark"], "data_quality": r["data_quality"],
            "by_year": r["metrics"].get("by_year"), "by_regime": r["metrics"].get("by_regime")})


@app.command("backtest-headline")
def backtest_headline(rebalance: str = typer.Option("M"), top_n: int = typer.Option(20),
                      weighting: str = typer.Option("equal")) -> None:
    """All strategies + baselines side by side on the long and the common fundamental window."""
    from workers.jobs.backtest_jobs import headline_comparison

    _print(headline_comparison(rebalance, top_n, weighting))


@app.command("backtest-grid")
def backtest_grid(strategies: list[str] = typer.Option(None, "--strategy", "-s"),
                  rebalances: str = typer.Option("W,M,Q"), top_ns: str = typer.Option("10,20,30,50"),
                  weightings: str = typer.Option("equal,inverse_vol")) -> None:
    """Experiment grid: rebalance x top-N x weighting for each strategy (stored, comparable)."""
    from workers.jobs.backtest_jobs import run_grid

    _print(run_grid(strategies or None, tuple(rebalances.split(",")), tuple(int(x) for x in top_ns.split(",")),
                    tuple(weightings.split(","))))


@app.command("factor-research")
def factor_research(horizons: str = typer.Option("5,21,63")) -> None:
    """Rank IC, quintile spreads, drop-one attribution, sub-score correlation, sector concentration."""
    from workers.jobs.backtest_jobs import factor_research as job

    _print(job(tuple(int(h) for h in horizons.split(","))))


@app.command("walk-forward")
def walk_forward(variant: str = typer.Option("price_only", help="price_only | full"),
                 train_months: int = typer.Option(None), test_months: int = typer.Option(None),
                 horizon: int = typer.Option(21), top_n: int = typer.Option(20)) -> None:
    """Out-of-sample comparison of doc / equal / robust IC-weighted sub-score weightings."""
    from workers.jobs.backtest_jobs import walk_forward as job

    _print(job(variant, train_months, test_months, horizon, top_n))


@app.command("import-benchmark")
def import_benchmark(index_code: str = typer.Argument(..., help="NIFTY_50_TRI or NIFTY_500_TRI"),
                     files: list[str] = typer.Option(..., "--file", "-f",
                                                     help="niftyindices.com CSV export(s); repeat -f per file")) -> None:
    """Import an index history (e.g. Nifty 50 / 500 TRI) to use as the backtest benchmark."""
    from workers.jobs.data_jobs import import_benchmark_files

    try:
        _print(import_benchmark_files(index_code, files))
    except (FileNotFoundError, ValueError) as exc:
        typer.secho(f"import-benchmark: {exc}. See docs/guides/data-downloads.md (Part A).", fg="red", err=True)
        raise typer.Exit(1) from exc


@app.command("import-filing-dates")
def import_filing_dates(files: list[str] = typer.Option(..., "--file", "-f",
                                                        help="NSE financial-results CSV export(s); repeat -f"),
                        dry_run: bool = typer.Option(False, help="parse + match + report, write nothing")) -> None:
    """Replace estimated statement publication dates with actual NSE filing timestamps."""
    from workers.jobs.data_jobs import import_filing_dates as job

    try:
        _print(job(files, dry_run))
    except (FileNotFoundError, ValueError) as exc:
        typer.secho(f"import-filing-dates: {exc}. See docs/guides/data-downloads.md (Part B).", fg="red",
                    err=True)
        raise typer.Exit(1) from exc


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


@app.command("catch-up")
def catch_up(days: int = typer.Option(14, help="look back this many calendar days"),
             dry_run: bool = typer.Option(False, "--dry-run", help="only list what is missing")) -> None:
    """Score every session the nightly runs missed (tracked models, then shadow models)."""
    from workers.jobs.catch_up import plan, run

    if dry_run:
        _print(plan(days))
        return
    out = run(days, actor="cli")
    _print({"scored": out["scored"], "failed": out["failed"]})
    if out["failed"]:
        raise typer.Exit(1)


@app.command("nightly")
def nightly(if_needed: bool = typer.Option(False, "--if-needed", help="exit 3 at once when there is nothing to do; "
                                                                      "does not touch the database")) -> None:
    """The whole nightly run plus a check of its result (scripts/nightly.ps1 runs this on a schedule)."""
    from workers.jobs import nightly as job

    if if_needed:
        raise typer.Exit(0 if job.is_needed(job.read_status()) else 3)
    status = job.run()
    _print(status)
    if not status["ok"]:
        raise typer.Exit(1)


@app.command("news")
def news(fetch_only: bool = typer.Option(False, "--fetch-only", help="save the feed as a file, without the "
                                                                     "database")) -> None:
    """Save today's NSE company announcements (kept apart from scoring). Exit 1: a problem, 2: none saved for 3 days."""
    from workers.jobs.news_jobs import run

    out = run(fetch_only)
    _print(out)
    if out["stale"] or out["problems"]:
        raise typer.Exit(2 if out["stale"] else 1)


@app.command("news-search")
def news_search(symbol: str = typer.Option(None, "--symbol", "-s"), since: str = typer.Option(None, help="YYYY-MM-DD"),
                until: str = typer.Option(None, help="YYYY-MM-DD, included"),
                kind: str = typer.Option(None, help="part of a kind, e.g. order, results, management"),
                text: str = typer.Option(None, "--text", "-q", help="words in the name, heading or text"),
                routine: bool = typer.Option(False, "--routine", help="include routine paperwork"),
                limit: int = typer.Option(50), kinds: bool = typer.Option(False, "--kinds", help="only count each kind"),
                relabel: bool = typer.Option(False, "--relabel", help="first apply changed label rules to old rows")) -> None:
    """Search saved company announcements, newest first, as JSON (for stock research)."""
    from data_engine.ingestion.announcements import relabel as relabel_all
    from database.repositories import announcements as repo
    from database.session import session_scope

    with session_scope() as s:
        if relabel:
            relabel_all(s)
            s.flush()
        if kinds:
            _print({"kinds": repo.kinds(s, _date(since))})
            return
        rows, total = repo.search(s, symbol=symbol, since=_date(since), until=_date(until), kind=kind, text=text,
                                  routine=None if routine else False, limit=limit)
        first, last = repo.collected_range(s)
    _print({"total": total, "shown": len(rows), "saved_from": first, "saved_to": last, "announcements": rows})


@app.command("coverage")
def coverage() -> None:
    """Show stored price rows per source and system freshness."""
    from database.repositories.system import freshness
    from database.session import session_scope
    from workers.jobs.data_jobs import price_coverage

    typer.echo(price_coverage().to_string(index=False))
    with session_scope() as s:
        _print(freshness(s))


@app.command("ml-study")
def ml_study(save: bool = typer.Option(True, help="also save a research record")) -> None:
    """Run the pre-registered Phase 5a price-based ML study on the frozen baseline inputs."""
    from workers.jobs.ml_jobs import study

    res = study(save=save)
    _print({"decision": res["decision"], "criteria": res["criteria"], "holm": res["holm"]})


baseline_app = typer.Typer(add_completion=False, help="Frozen quantitative baseline (Phase 4.5)")
app.add_typer(baseline_app, name="baseline")


@baseline_app.command("freeze")
def baseline_freeze(baseline_id: str = typer.Option("quant_baseline_v1", "--id"),
                    force: bool = typer.Option(False, help="overwrite an existing lock (never for a committed one)")) -> None:
    """Copy the window's inputs, run every baseline strategy twice, write config/baselines/<id>.lock.json."""
    from workers.jobs.baseline_jobs import freeze

    lock = freeze(baseline_id, force=force)
    _print({"baseline_id": lock["baseline_id"], "code_version": lock["code_version"], "inputs": lock["inputs"],
            "snapshots": lock["snapshots"], "summary": lock["summary"]})


@baseline_app.command("verify")
def baseline_verify(baseline_id: str = typer.Option("quant_baseline_v1", "--id"),
                    skip_data: bool = typer.Option(False, "--skip-data-check",
                                                   help="do not compare the live database with the frozen inputs"),
                    as_json: bool = typer.Option(False, "--json")) -> None:
    """Re-run the baseline on its frozen inputs; exit 1 unless every result is bit-identical."""
    from workers.jobs.baseline_jobs import verify

    report = verify(baseline_id, check_data=not skip_data)
    if as_json:
        _print(report)
    else:
        for c in report["checks"]:
            typer.echo(f"{c['status']:<5} {c['kind']:<15} {c['check']:<38} {c['detail']}")
        typer.echo(f"\n{report['baseline_id']}: {report['status']}"
                   + (" (live data has drifted from the frozen inputs; see WARN rows)" if report["data_drift"] else "")
                   + f"  code {report['code_version']} (locked at {report['locked_code_version']})")
    if report["status"] != "PASS":
        raise typer.Exit(1)


shadow_app = typer.Typer(add_completion=False, help="ml_price_v1 shadow forward-tracking (Phase 5b; never promoted)")
app.add_typer(shadow_app, name="ml-shadow")


@shadow_app.command("freeze")
def ml_shadow_freeze() -> None:
    """Fit the shadow heads once on the frozen baseline and write config/ml/ml_price_v1_shadow.lock.json."""
    from workers.jobs.ml_shadow_jobs import freeze

    lock = freeze()
    _print({k: lock[k] for k in ("shadow_id", "protocol_hash", "block_start", "heads", "versions")})


@shadow_app.command("verify")
def ml_shadow_verify() -> None:
    """Refit from the frozen inputs; exit 1 unless the reference predictions are bit-identical."""
    from workers.jobs.ml_shadow_jobs import verify

    rep = verify()
    for c in rep["checks"]:
        typer.echo(f"{c['status']:<5} {c['check']:<22} {c['detail']}")
    typer.echo(f"\nml_price_v1 shadow {rep['shadow_id']}: {rep['status']}")
    if rep["status"] != "PASS":
        raise typer.Exit(1)


@shadow_app.command("score")
def ml_shadow_score(as_of: str = typer.Option(None, help="YYYY-MM-DD (default: latest date with v1 and v2 runs)")) -> None:
    """Shadow-score one date from the nightly v1 and v2 runs (written only to data/ml/shadow/)."""
    from workers.jobs.ml_shadow_jobs import score

    _print(score(_date(as_of)))


@shadow_app.command("report")
def ml_shadow_report(as_json: bool = typer.Option(False, "--json")) -> None:
    """Descriptive forward tracking of the shadow store -> data/logs/ml_price_v1_shadow_report.json."""
    from workers.jobs.ml_shadow_jobs import report

    rep = report()
    if as_json or "residual_ic" not in rep:
        _print(rep)
        return
    typer.echo(f"{rep['label']}\nshadow {rep['shadow_id']}: {rep['n_dates']} dates, {rep['first_date']} .. "
               f"{rep['last_date']} (prices to {rep['last_session']})")
    for head, r in rep["residual_ic"].items():
        for kind in ("month_end", "weekly_report_only"):
            s = r[kind]
            ric = s.get("residual_ic")
            txt = f"mean {ric['mean']:.4f}  t {ric['t']:.2f}" if ric and ric.get("t") == ric.get("t") else "n/a"
            typer.echo(f"  residual IC {head:<6} {kind:<19} usable dates {s['dates_usable']:>3}  {txt}")
    st, ag = rep["stability"], rep["agreement"]
    typer.echo(f"  stability: nightly pred spearman {st['nightly']['mean_pred_spearman']}, "
               f"month-end top-20 retention {st['month_end']['mean_top20_retention']}")
    typer.echo(f"  agreement: spearman(ml, v1) {ag['mean_spearman_ml_q1']}, spearman(ml, v2) {ag['mean_spearman_ml_q2']}, "
               f"top-20 overlap v1 {ag['mean_top20_overlap_v1']}, v2 {ag['mean_top20_overlap_v2']}")
    pf = rep["portfolios"]
    for name, m in (pf.get("strategies") or {}).items():
        typer.echo(f"  {name:<15} total {m['total_return']}  maxDD {m['max_drawdown']}")


if __name__ == "__main__":
    app()
