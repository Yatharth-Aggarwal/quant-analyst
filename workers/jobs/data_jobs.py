"""Data jobs: universe sync, price backfill, daily EOD, fundamentals, validation."""

from __future__ import annotations

import logging
import pathlib
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import func, select, update

from common.settings import universe_config
from data_engine import calendar
from data_engine.ingestion.fundamentals import ingest_fundamentals
from data_engine.ingestion.instruments import sync_constituents, sync_instruments
from data_engine.ingestion.prices import (
    backfill_history,
    fill_benchmark_gaps,
    ingest_benchmarks,
    ingest_corporate_actions,
    ingest_eod_day,
    rebuild_adjustment_factors,
)
from data_engine.providers.base import NotAvailable
from data_engine.validation import (
    check_fundamentals,
    check_missing_sessions,
    check_ohlc_sanity,
    check_price_jumps,
    check_staleness,
)
from database.models import DailyPrice
from database.repositories import fundamentals as fund_repo
from database.repositories import instruments as inst_repo
from database.repositories import prices as price_repo
from database.repositories.system import ingestion_run, replace_open_issues
from database.session import session_scope
from workers.jobs.common import benchmark_index, default_index, select_instruments

log = logging.getLogger(__name__)


def _yf():
    from data_engine.providers.yfinance_provider import YFinanceProvider

    return YFinanceProvider()


def _nse():
    from data_engine.providers.nse_archives import NseArchivesProvider

    return NseArchivesProvider()


def _nse_indices():
    from data_engine.providers.nse_indices import NseIndexCloseProvider

    return NseIndexCloseProvider()


def _bhav():
    from data_engine.providers.nse_bhavcopy import NseBhavcopyProvider

    return NseBhavcopyProvider()


def benchmark_codes() -> list[str]:
    return list(universe_config()["benchmark_tickers"])


# ------------------------------------------------------------------ jobs


def sync_universe(index_code: str | None = None) -> dict:
    index_code = index_code or default_index()
    with session_scope() as s, ingestion_run(s, "sync_universe", {"index_code": index_code}) as h:
        nse = _nse()
        h.summary["instruments"] = sync_instruments(s, nse)
        h.summary["constituents"] = sync_constituents(s, nse, index_code)
        for extra in universe_config().get("sector_sources", []):
            if extra != index_code:
                h.summary[f"sectors_{extra}"] = sync_constituents(s, nse, extra)
        h.add(h.summary["instruments"]["new"] + h.summary["constituents"]["added"])
        return h.summary


def backfill_prices(years: int = 10, symbols: list[str] | None = None, index_code: str | None = None,
                    validate_after: bool = True) -> dict:
    end = date.today()
    start = end - timedelta(days=int(365.25 * years))
    params = {"years": years, "symbols": symbols, "index_code": index_code}
    with session_scope() as s, ingestion_run(s, "backfill_prices", params) as h:
        inst = select_instruments(s, symbols, index_code)
        yf = _yf()
        h.summary["benchmarks"] = ingest_benchmarks(s, yf, benchmark_codes(), start - timedelta(days=400), end, h)
        h.summary["price_rows"] = backfill_history(s, yf, inst, start, end, h)
        h.summary["corporate_actions"] = ingest_corporate_actions(s, yf, inst, h)
        h.summary["adjustment_factors"] = rebuild_adjustment_factors(s, list(inst["instrument_id"]))
        h.summary["instruments"] = len(inst)
        ids = [int(x) for x in inst["instrument_id"]]
    out = {**h.summary, "errors": len(h.errors)}
    if validate_after:
        out["validation"] = validate(ids=ids)
    return out


def daily_eod(trade_date: date | None = None, catch_up_days: int = 0, validate_after: bool = True) -> dict:
    """Load the NSE bhavcopy for ``trade_date`` (default: latest published session).

    ``catch_up_days`` also loads any missing bhavcopies in the preceding N weekdays.
    """
    target = trade_date or calendar.latest_expected_session()
    days = [target]
    bench_start = target - timedelta(days=15)
    with session_scope() as s:
        if catch_up_days:
            start = target - timedelta(days=int(catch_up_days * 7 / 5) + 1)
            # The benchmark defines the session list, so it must cover the whole catch-up window.
            bench_start = min(bench_start, start)
            loaded = set(s.scalars(select(DailyPrice.trade_date).where(
                DailyPrice.source == "nse_bhavcopy", DailyPrice.trade_date >= start).distinct()))
            days = [d for d in calendar.weekdays_between(start, target) if d not in loaded] or [target]

    with session_scope() as s, ingestion_run(s, "daily_eod", {"dates": [d.isoformat() for d in days]}) as h:
        bhav = _bhav()
        loaded, holidays = [], []
        for d in days:
            try:
                loaded.append(ingest_eod_day(s, bhav, d, h))
            except NotAvailable:
                holidays.append(d.isoformat())
        h.summary.update(loaded=loaded, not_available=holidays)
        h.summary["benchmarks"] = ingest_benchmarks(s, _yf(), benchmark_codes(), bench_start, target, h)
        traded = list(s.scalars(select(DailyPrice.trade_date).where(
            DailyPrice.source == "nse_bhavcopy", DailyPrice.trade_date.between(bench_start, target)).distinct()))
        h.summary["benchmarks_from_nse"] = fill_benchmark_gaps(s, _nse_indices(), benchmark_codes(), traded, h)
    out = dict(h.summary)
    if validate_after and loaded:
        out["validation"] = validate(as_of=max(date.fromisoformat(x["date"]) for x in loaded))
    return out


def refresh_fundamentals(symbols: list[str] | None = None, index_code: str | None = None,
                         with_profile: bool = True, with_actions: bool = True) -> dict:
    params = {"symbols": symbols, "index_code": index_code, "with_profile": with_profile}
    with session_scope() as s, ingestion_run(s, "ingest_fundamentals", params) as h:
        inst = select_instruments(s, symbols, index_code)
        yf = _yf()
        h.summary["statement_rows"] = ingest_fundamentals(s, yf, inst, h, with_profile=with_profile)
        if with_actions:
            h.summary["corporate_actions"] = ingest_corporate_actions(s, yf, inst, h)
            h.summary["adjustment_factors"] = rebuild_adjustment_factors(s, list(inst["instrument_id"]))
        h.summary["instruments"] = len(inst)
        return {**h.summary, "errors": len(h.errors)}


def refresh_corporate_actions(symbols: list[str] | None = None, index_code: str | None = None) -> dict:
    """Splits / bonuses / dividends, then rebuild adjustment factors from stored raw prices."""
    with session_scope() as s, ingestion_run(s, "ingest_corporate_actions",
                                             {"symbols": symbols, "index_code": index_code}) as h:
        inst = select_instruments(s, symbols, index_code)
        h.summary["corporate_actions"] = ingest_corporate_actions(s, _yf(), inst, h)
        h.summary["adjustment_factors"] = rebuild_adjustment_factors(s, [int(x) for x in inst["instrument_id"]])
        h.summary["instruments"] = len(inst)
        return {**h.summary, "errors": len(h.errors)}


def validate(as_of: date | None = None, ids: list[int] | None = None, lookback_days: int = 400) -> dict:
    """Run data-quality checks; open issues are replaced per check and scope."""
    as_of = as_of or date.today()
    with session_scope() as s, ingestion_run(s, "validate", {"as_of": as_of, "n_ids": len(ids or [])}) as h:
        if ids is None:
            ids = list(select_instruments(s, None, None, as_of)["instrument_id"])
        start = as_of - timedelta(days=lookback_days)
        raw = price_repo.load_raw_prices(s, ids, start, as_of)
        adjusted = price_repo.load_adjusted_prices(s, ids, start, as_of)
        sessions = price_repo.sessions(s, start, as_of, benchmark_index())

        results = {}
        ohlc = check_ohlc_sanity(raw)
        results["ohlc_sanity"] = replace_open_issues(s, "ohlc_sanity", ids, ohlc, h.id)
        for i in ohlc:  # mark the offending raw rows
            s.execute(update(DailyPrice).where(DailyPrice.instrument_id == i["instrument_id"],
                                               DailyPrice.trade_date == i["trade_date"])
                      .values(quality_status="suspect"))
        results["price_jump"] = replace_open_issues(s, "price_jump", ids, check_price_jumps(adjusted), h.id)
        if len(sessions):
            results["missing_sessions"] = replace_open_issues(
                s, "missing_sessions", ids, check_missing_sessions(raw, sessions), h.id)
            last = price_repo.latest_price_dates(s, ids)
            results["stale_price"] = replace_open_issues(
                s, "stale_price", ids, check_staleness(last, sessions.max().date(), 3, sessions), h.id)
            no_data = [i for i in ids if i not in last.index]
            h.summary["instruments_without_prices"] = len(no_data)
        fund = fund_repo.load_fundamentals_asof(s, ids, as_of)
        results["fundamentals_negative"] = replace_open_issues(s, "fundamentals_negative", ids,
                                                               check_fundamentals(fund), h.id)
        h.summary["issues"] = results
        h.summary["price_rows_checked"] = int(len(raw))
        h.add(sum(results.values()))
        return h.summary


def price_coverage() -> pd.DataFrame:
    with session_scope() as s:
        rows = s.execute(select(DailyPrice.source, func.count(), func.min(DailyPrice.trade_date),
                                func.max(DailyPrice.trade_date)).group_by(DailyPrice.source)).all()
    return pd.DataFrame(rows, columns=["source", "rows", "first", "last"])


# ------------------------------------------------------------------ Phase 4: survivorship-free history


def backfill_bhavcopy_history(years: int = 10, start: date | None = None, end: date | None = None) -> dict:
    """Every NSE EQ/BE/BZ stock from every bhavcopy, chronologically; resumable."""
    from data_engine.ingestion.history import (
        backfill_bhavcopy,
        drop_superseded_yfinance_rows,
        load_resolver,
        reconcile_orphan_sessions,
    )

    end = end or calendar.latest_expected_session()
    start = start or end - timedelta(days=int(365.25 * years))
    with session_scope() as s, ingestion_run(s, "backfill_bhavcopy", {"start": start, "end": end}) as h:
        resolver = load_resolver(s, _nse().fetch_symbol_changes())
        bhav = _bhav()
        h.summary.update(backfill_bhavcopy(s, bhav, resolver, start, end, h))
        h.summary["yfinance_rows_superseded"] = drop_superseded_yfinance_rows(s)
        h.summary["orphan_sessions"] = reconcile_orphan_sessions(s, bhav, resolver, h)
        return {**h.summary, "errors": len(h.errors)}


def rebuild_corporate_actions(instrument_ids: list[int] | None = None) -> dict:
    """Re-infer gap-based splits/demergers, then rebuild all adjustment factors."""
    from data_engine.ingestion.history import reinfer_gap_actions

    with session_scope() as s, ingestion_run(s, "rebuild_corporate_actions", {}) as h:
        if instrument_ids is None:
            instrument_ids = [int(x) for x in s.scalars(select(DailyPrice.instrument_id).distinct())]
        suspects: list = []
        h.summary["inferred_actions"] = reinfer_gap_actions(s, instrument_ids, issues_out=suspects)
        h.summary["bad_tick_suspects"] = replace_open_issues(s, "bad_tick_suspect", None, suspects, h.id)
        h.summary["adjustment_factors"] = rebuild_adjustment_factors(s, instrument_ids)
        h.summary["instruments"] = len(instrument_ids)
        return dict(h.summary)


# ------------------------------------------------------------------ manual downloads (browser exports)


def import_filing_dates(files: list[str], dry_run: bool = False) -> dict:
    """Actual result-filing timestamps from NSE 'Corporate Filings > Financial Results' CSV exports."""
    from data_engine.ingestion.filings import (
        apply_filing_dates,
        map_company_names,
        map_symbols,
        store_filings,
    )
    from data_engine.providers.manual_files import expand_paths, parse_financial_results

    files = [str(f) for f in expand_paths(files)]

    with session_scope() as s, ingestion_run(s, "import_filing_dates", {"files": files, "dry_run": dry_run}) as h:
        try:
            changes = _nse().fetch_symbol_changes()
        except Exception as exc:  # renames are a nicety; continue without them
            h.error(f"symbol changes unavailable: {exc}")
            changes = {}
        id_to_symbol = {v: k for k, v in inst_repo.symbol_map(s).items()}
        per_file, unmatched = [], {}
        stored = 0
        broadcasts: list[pd.Series] = []
        for f in files:
            df, stats = parse_financial_results(f)
            ids = pd.Series(None, index=df.index, dtype=object)
            has_sym = df["symbol"].notna()
            if has_sym.any():
                ids[has_sym] = map_symbols(s, df.loc[has_sym, "symbol"], changes)
            by_name = ids.isna() & df["company"].notna()
            if by_name.any():
                ids[by_name] = map_company_names(s, df.loc[by_name, "company"])
            stats["matched_by"] = {"symbol": int((has_sym & ids.notna()).sum()),
                                   "company_name": int((by_name & ids.notna()).sum())}
            df["instrument_id"] = ids
            miss = df[df["instrument_id"].isna()]
            labels = miss["symbol"].fillna(miss["company"])
            for lab, n in labels.value_counts().items():
                unmatched[lab] = unmatched.get(lab, 0) + int(n)
            df = df.dropna(subset=["instrument_id"]).copy()
            df["symbol"] = df["symbol"].fillna(df["instrument_id"].astype(int).map(id_to_symbol))
            stats.update(matched_rows=int(len(df)), instruments=int(df["instrument_id"].nunique()),
                         period_range=[str(df["period_end"].min().date()) if len(df) else None,
                                       str(df["period_end"].max().date()) if len(df) else None])
            broadcasts.append(df["broadcast_at"])
            stored += store_filings(s, df, "nse_financial_results", pathlib.Path(f).name)
            per_file.append(stats)
        h.summary["files"] = per_file
        h.summary["filings_stored"] = stored
        h.summary["coverage"] = filing_coverage(pd.concat(broadcasts) if broadcasts else pd.Series(dtype="datetime64[ns]"))
        h.summary["unmatched_symbols"] = dict(sorted(unmatched.items(), key=lambda kv: -kv[1])[:50])
        h.summary["apply"] = apply_filing_dates(s, dry_run=dry_run)
        if dry_run:
            s.rollback()  # staged filings were only used to preview the matches
        h.add(h.summary["apply"]["rows_updated"])
        h.summary["next_step"] = ("re-run `qa score-history --start 2022-06-01 --overwrite` so historical scores use "
                                  "the corrected dates, then the Phase 4 report") if not dry_run else \
            "dry run only: nothing was written"
        return dict(h.summary)


BENCHMARK_HISTORY_FROM = "2016-01-01"  # backtests start Dec 2017; the regime model needs ~2 years before


def filing_coverage(broadcast_at: pd.Series) -> dict:
    """Filings per broadcast quarter; quarters far below the typical count usually mean a missing
    download chunk (or a change of NSE filing format, as with Integrated Filing from 2025)."""
    if broadcast_at.empty:
        return {"per_quarter": {}, "thin_quarters": [], "warning": "no filings"}
    per_q = broadcast_at.dt.to_period("Q").value_counts().sort_index()
    full = pd.period_range(per_q.index.min(), pd.Timestamp.today().to_period("Q"), freq="Q")
    per_q = per_q.reindex(full, fill_value=0)
    typical = float(per_q.median())
    thin = [str(q) for q, n in per_q.items() if n < 0.25 * typical and q != full[-1]]
    return {"per_quarter": {str(q): int(n) for q, n in per_q.items()}, "thin_quarters": thin,
            "warning": (f"few filings in {', '.join(thin)}: download those periods (from April 2025 NSE "
                        "publishes results under Corporate Filings > Integrated Filing > Financials); see "
                        "docs/guides/data-downloads.md Part B") if thin else None}


def import_benchmark_files(index_code: str, files: list[str]) -> dict:
    """Index history (e.g. Nifty 50 TRI) from one or more niftyindices.com CSV exports."""
    from data_engine.providers.manual_files import parse_index_history

    df, stats = parse_index_history(files)
    df["open"] = df["high"] = df["low"] = df["close"]
    df["volume"] = None
    with session_scope() as s, ingestion_run(s, "import_benchmark", {"index_code": index_code, "files": files}) as h:
        n = price_repo.upsert_benchmark(s, index_code, df, "user_import")
        h.add(n)
        gaps = pd.Series(pd.to_datetime(df["date"])).diff().dt.days
        stats["largest_gap_days"] = int(gaps.max()) if len(gaps.dropna()) else None
        first = pd.Timestamp(df["date"].min()) if len(df) else None
        stats["warning"] = None
        if first is None or first > pd.Timestamp(BENCHMARK_HISTORY_FROM) + pd.Timedelta(days=31):
            stats["warning"] = (f"history starts {first.date() if first is not None else 'nowhere'}; backtests only use "
                                f"this benchmark once it covers their whole window: download from "
                                f"{BENCHMARK_HISTORY_FROM} (docs/guides/data-downloads.md Part A)")
        h.summary.update(stats)
    try:
        from workers.jobs.backtest_jobs import reset_context

        reset_context()
    except Exception:
        pass
    return {"index_code": index_code, "rows_upserted": n, **stats}
