"""Financial statements with point-in-time reads."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import FinancialStatement
from database.repositories.common import frame_to_rows, upsert

COLUMNS = ["instrument_id", "period_end", "period_type", "statement", "line_item", "value", "published_date",
           "pit_quality", "source"]


def upsert_statements(session: Session, df: pd.DataFrame, source: str) -> int:
    """df: [instrument_id, period_end, period_type, statement, line_item, value, published_date, pit_quality].

    A later vendor revision of the same (period, line item) updates the value in place;
    true restatement history requires a filing-level source (e.g. NSE XBRL).
    """
    if df.empty:
        return 0
    rows = frame_to_rows(df.assign(source=source), COLUMNS)
    return upsert(session, FinancialStatement, rows,
                  ["instrument_id", "period_end", "period_type", "line_item", "source"],
                  update_cols=["value", "statement", "published_date", "pit_quality"])


def load_fundamentals_asof(session: Session, ids: list[int] | None, as_of: date,
                           years: int = 8) -> pd.DataFrame:
    """Only statements PUBLISHED on or before ``as_of`` (no look-ahead)."""
    stmt = select(*[getattr(FinancialStatement, c) for c in COLUMNS]).where(
        FinancialStatement.published_date <= as_of,
        FinancialStatement.period_end >= as_of - timedelta(days=365 * years),
    )
    if ids is not None:
        stmt = stmt.where(FinancialStatement.instrument_id.in_(ids))
    df = pd.DataFrame(session.execute(stmt).all(), columns=COLUMNS)
    if not df.empty:
        df["value"] = df["value"].astype(float)
    return df


def latest_ingested(session: Session):
    from sqlalchemy import func

    return session.scalar(select(func.max(FinancialStatement.ingested_at)))
