"""Replace ESTIMATED statement publication dates with ACTUAL exchange filing dates.

Matching: (instrument, period_end). A March quarter-end filing also dates the annual
statement for that fiscal year, because Indian companies release Q4 and full-year results
together. When several filings exist for a period (standalone / consolidated / revised),
the EARLIEST availability wins: that is when the information first became public.
"""

from __future__ import annotations

import pandas as pd
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from database.models import FinancialFiling
from database.repositories import instruments as inst_repo


def map_symbols(session: Session, symbols: pd.Series, symbol_changes: dict[str, str] | None = None) -> pd.Series:
    """NSE symbol at filing time -> instrument_id (follows later renames)."""
    smap = {k.upper(): v for k, v in inst_repo.symbol_map(session).items()}
    changes = {k.upper(): v.upper() for k, v in (symbol_changes or {}).items()}

    def resolve(sym: str):
        seen = set()
        while sym and sym not in smap and sym in changes and sym not in seen:
            seen.add(sym)
            sym = changes[sym]
        return smap.get(sym)

    return symbols.map(resolve)


def store_filings(session: Session, filings: pd.DataFrame, source: str, source_file: str) -> int:
    rows = [{"instrument_id": int(r.instrument_id), "symbol": r.symbol, "period_end": r.period_end.date(),
             "broadcast_at": r.broadcast_at.to_pydatetime(), "available_date": r.available_date.date(),
             "consolidated": None if pd.isna(r.consolidated) else bool(r.consolidated),
             "audited": None if pd.isna(r.audited) else str(r.audited)[:32],
             "period_label": None if pd.isna(r.period_label) else str(r.period_label)[:64],
             "source": source, "source_file": source_file[:256]}
            for r in filings.itertuples(index=False)]
    for i in range(0, len(rows), 2000):
        session.execute(pg_insert(FinancialFiling).values(rows[i:i + 2000]).on_conflict_do_nothing(
            index_elements=["instrument_id", "period_end", "broadcast_at", "consolidated"]))
    return len(rows)


def apply_filing_dates(session: Session, statement_source: str | None = None, tolerance_days: int = 3,
                       dry_run: bool = False) -> dict:
    """Set published_date = earliest actual availability for matching (instrument, period_end).

    A filing date belongs to the company's reporting period, not to a data vendor, so it applies
    to statements from every source unless ``statement_source`` restricts it.
    ``tolerance_days`` lets a filing period_end match a statement period_end a few days apart
    (vendors occasionally use 30 Jun vs 1 Jul style boundaries).
    """
    params = {"src": statement_source, "tol": tolerance_days}
    src_clause = "s.source = :src AND " if statement_source else ""
    match_template = """
        WITH f AS (
            SELECT instrument_id, period_end, min(available_date) AS available_date
            FROM financial_filings GROUP BY instrument_id, period_end
        ),
        m AS (
            SELECT DISTINCT ON (s.id) s.id, s.period_type, s.published_date AS old_date,
                   f.available_date AS new_date, s.pit_quality
            FROM financial_statements s
            JOIN f ON f.instrument_id = s.instrument_id
                  AND abs(f.period_end - s.period_end) <= :tol
            WHERE {src}s.period_type IN ('Q', 'A')
            ORDER BY s.id, abs(f.period_end - s.period_end), f.available_date
        )
    """
    match_sql = match_template.replace("{src}", src_clause)
    audit = session.execute(text(match_sql + """
        SELECT period_type, count(*) AS rows,
               count(*) FILTER (WHERE pit_quality = 'estimated') AS were_estimated,
               count(*) FILTER (WHERE new_date > old_date AND pit_quality = 'estimated') AS estimate_too_early,
               count(*) FILTER (WHERE new_date < old_date AND pit_quality = 'estimated') AS estimate_too_late,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY (new_date - old_date)) AS median_shift_days,
               min(new_date - old_date) AS min_shift_days, max(new_date - old_date) AS max_shift_days
        FROM m GROUP BY period_type
    """), params).mappings().all()
    lag = session.execute(text(match_sql + """
        SELECT m.period_type, percentile_cont(0.5) WITHIN GROUP (ORDER BY (m.new_date - s.period_end)) AS median,
               percentile_cont(0.9) WITHIN GROUP (ORDER BY (m.new_date - s.period_end)) AS p90,
               max(m.new_date - s.period_end) AS max
        FROM m JOIN financial_statements s ON s.id = m.id GROUP BY m.period_type
    """), params).mappings().all()
    updated = 0
    if not dry_run:
        res = session.execute(text(match_sql + """
            UPDATE financial_statements s SET published_date = m.new_date, pit_quality = 'reported'
            FROM m WHERE s.id = m.id
        """), params)
        updated = res.rowcount or 0
    remaining = session.execute(text(
        "SELECT pit_quality, count(*) FROM financial_statements "
        + ("WHERE source = :src " if statement_source else "") + "GROUP BY pit_quality"),
        {"src": statement_source}).all()
    return {
        "matched_by_period_type": [dict(r) for r in audit],
        "actual_lag_days_after_period_end": [dict(r) for r in lag],
        "rows_updated": int(updated), "dry_run": dry_run,
        "statements_by_pit_quality": {k: int(v) for k, v in remaining},
        "note": "estimate_too_early = the real filing came AFTER the 45/60-day estimate; earlier backtests "
                "could have used those statements a little too soon (look-ahead) and should be re-run.",
    }
