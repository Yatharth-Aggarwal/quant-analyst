"""Price ingestion: historical backfill, daily bhavcopy, benchmarks, corporate actions."""

from __future__ import annotations

import logging
from datetime import date

import pandas as pd
from sqlalchemy.orm import Session

from data_engine.corporate_actions import compute_adjustment_factors
from data_engine.providers.base import (
    BenchmarkProvider,
    CorporateActionsProvider,
    EodPriceProvider,
    HistoricalPriceProvider,
    NotAvailable,
)
from data_engine.validation import reconcile_closes
from database.repositories import prices as price_repo
from database.repositories.system import RunHandle, replace_open_issues

log = logging.getLogger(__name__)


def backfill_history(session: Session, provider: HistoricalPriceProvider, instruments: pd.DataFrame,
                     start: date, end: date, handle: RunHandle, batch: int = 40) -> int:
    """instruments: [instrument_id, symbol]. Commits after each batch."""
    sym_to_id = dict(zip(instruments["symbol"], instruments["instrument_id"], strict=True))
    symbols = list(sym_to_id)
    written = 0
    for i in range(0, len(symbols), batch):
        chunk = symbols[i:i + batch]
        try:
            df = provider.fetch_history(chunk, start, end)
        except Exception as exc:  # keep going; record the failure
            handle.error(f"history batch {chunk[0]}..{chunk[-1]} failed: {exc}")
            continue
        got = set(df["symbol"]) if not df.empty else set()
        for s in chunk:
            if s not in got:
                handle.error(f"no price history for {s}")
        if df.empty:
            continue
        df = df.assign(instrument_id=df["symbol"].map(sym_to_id))
        n = price_repo.upsert_prices(session, df, provider.name)
        session.commit()
        written += n
        handle.add(n)
        log.info("backfill %d/%d symbols, %d rows", min(i + batch, len(symbols)), len(symbols), written)
    return written


def ingest_eod_day(session: Session, provider: EodPriceProvider, trade_date: date, handle: RunHandle) -> dict:
    """Load one bhavcopy. Raises NotAvailable on holidays / not-yet-published days."""
    from data_engine.ingestion.history import load_resolver, persist_aliases

    df = provider.fetch_day(trade_date)
    resolver = load_resolver(session)
    resolver.start_day(trade_date)
    df = df.assign(instrument_id=resolver.resolve_frame(df))
    persist_aliases(session, resolver)

    # Reconcile against rows already loaded from another source for the same date.
    existing = price_repo.load_raw_prices(session, list(df["instrument_id"]), trade_date, trade_date)
    existing = existing[existing["source"] != provider.name]
    issues = []
    if not existing.empty:
        cmp = df.assign(date=pd.to_datetime(df["date"]))
        issues = reconcile_closes(cmp, existing, tolerance=0.01, primary_name=provider.name,
                                  secondary_name="previous_source")
        replace_open_issues(session, "source_reconciliation", list(existing["instrument_id"].unique()), issues,
                            handle.id)
    n = price_repo.upsert_prices(session, df, provider.name)
    handle.add(n)
    session.commit()
    return {"date": trade_date.isoformat(), "rows": n, "reconciliation_mismatches": len(issues)}


def ingest_benchmarks(session: Session, provider: BenchmarkProvider, index_codes: list[str], start: date,
                      end: date, handle: RunHandle) -> dict:
    out = {}
    for code in index_codes:
        try:
            df = provider.fetch_index_history(code, start, end)
        except Exception as exc:
            handle.error(f"benchmark {code} failed: {exc}")
            continue
        n = price_repo.upsert_benchmark(session, code, df, provider.name)
        handle.add(n)
        out[code] = n
    session.commit()
    return out


def fill_benchmark_gaps(session: Session, provider, index_codes: list[str], traded: list[date],
                        handle: RunHandle) -> dict:
    """Load NSE's own index close for each traded date the main benchmark source has not published."""
    out: dict = {}
    for code in index_codes:
        if not traded:
            break
        have = {ts.date() for ts in price_repo.load_benchmark(session, code, min(traded), max(traded)).index}
        for d in (x for x in sorted(traded) if x not in have):
            try:
                handle.add(price_repo.upsert_benchmark(session, code, provider.fetch_day(code, d), provider.name))
                out.setdefault(code, []).append(d.isoformat())
            except NotAvailable:
                continue
            except Exception as exc:
                handle.error(f"index close {code} {d} failed: {exc}")
    session.commit()
    return out


MAX_ACTION_CHANGE = 0.20


def keep_recorded_actions(new: pd.DataFrame, stored: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Drop vendor rows that would change a recorded dividend or split by more than MAX_ACTION_CHANGE.

    What was paid in the past does not change. Around a split, yfinance rescales its dividend history
    and split list at different moments, and a refresh in between once multiplied every past Bosch
    dividend by five. The recorded value stays and the conflict is returned for the job's error list."""
    if new.empty or stored.empty:
        return new, []
    key = ["instrument_id", "ex_date", "action_type"]
    old = stored.assign(ex_date=pd.to_datetime(stored["ex_date"])).set_index(key)[["ratio", "amount"]].astype(float)
    n = new.assign(ex_date=pd.to_datetime(new["ex_date"]))
    was = old.reindex(pd.MultiIndex.from_frame(n[key])).set_axis(new.index)
    bad = pd.Series(False, index=new.index)
    for col in ("ratio", "amount"):
        value = pd.to_numeric(new[col], errors="coerce")
        bad |= (value / was[col] - 1).abs() > MAX_ACTION_CHANGE
    conflicts = [{"symbol": r.symbol, "ex_date": str(r.ex_date), "action_type": r.action_type}
                 for r in new[bad].itertuples()]
    return new[~bad], conflicts


def ingest_corporate_actions(session: Session, provider: CorporateActionsProvider, instruments: pd.DataFrame,
                             handle: RunHandle, batch: int = 25) -> int:
    sym_to_id = dict(zip(instruments["symbol"], instruments["instrument_id"], strict=True))
    symbols = list(sym_to_id)
    total = 0
    for i in range(0, len(symbols), batch):
        chunk = symbols[i:i + batch]
        df = provider.fetch_actions(chunk)
        if df.empty:
            continue
        df = df.assign(instrument_id=df["symbol"].map(sym_to_id))
        df, conflicts = keep_recorded_actions(df, price_repo.load_actions(session, [sym_to_id[s] for s in chunk]))
        for sym in sorted({c["symbol"] for c in conflicts}):
            mine = [c for c in conflicts if c["symbol"] == sym]
            handle.error(f"{sym}: kept {len(mine)} recorded corporate action(s), the vendor's values changed "
                         f"(first {mine[0]['action_type']} {mine[0]['ex_date']})")
        n = price_repo.upsert_actions(session, df, provider.name)
        session.commit()
        total += n
    handle.add(total)
    return total


def rebuild_adjustment_factors(session: Session, instrument_ids: list[int], batch: int = 50) -> int:
    """Recompute split/bonus and dividend factors from stored actions + raw prices."""
    total = 0
    for i in range(0, len(instrument_ids), batch):
        ids = instrument_ids[i:i + batch]
        actions = price_repo.load_actions(session, ids)
        raw = price_repo.load_raw_prices(session, ids, None, None)
        factors = compute_adjustment_factors(actions, raw)
        total += price_repo.replace_factors(session, ids, factors)
        session.commit()
    return total
