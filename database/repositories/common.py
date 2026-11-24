"""Bulk upsert helpers (PostgreSQL ON CONFLICT)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from datetime import date, datetime

import numpy as np
import pandas as pd
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

MAX_PARAMS = 30000


def clean_value(v):
    """Convert numpy / pandas scalars and NaN into DB-friendly Python values."""
    if v is None:
        return None
    if isinstance(v, (np.floating, float)):
        return None if math.isnan(v) or math.isinf(v) else float(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if v is pd.NaT or v is pd.NA:
        return None
    return v


def to_jsonable(obj):
    """Recursively convert dates, numpy scalars, NaN and sets into JSON-safe values."""
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, (pd.Timestamp, datetime, date)):
        return obj.isoformat()
    return clean_value(obj)


def frame_to_rows(df: pd.DataFrame, columns: Sequence[str]) -> list[dict]:
    sub = df[list(columns)]
    return [{c: clean_value(v) for c, v in zip(columns, row, strict=True)} for row in sub.itertuples(index=False)]


def upsert(session: Session, model, rows: Iterable[dict], conflict_cols: Sequence[str],
           update_cols: Sequence[str] | None = None, where=None) -> int:
    rows = list(rows)
    if not rows:
        return 0
    ncols = len(rows[0])
    chunk = max(1, MAX_PARAMS // max(ncols, 1))
    table = model.__table__
    if update_cols is None:
        update_cols = [c for c in rows[0] if c not in conflict_cols]
    total = 0
    for i in range(0, len(rows), chunk):
        stmt = pg_insert(table).values(rows[i:i + chunk])
        if update_cols:
            stmt = stmt.on_conflict_do_update(
                index_elements=list(conflict_cols),
                set_={c: stmt.excluded[c] for c in update_cols},
                where=where,
            )
        else:
            stmt = stmt.on_conflict_do_nothing(index_elements=list(conflict_cols))
        result = session.execute(stmt)
        rc = result.rowcount
        # multi-row upserts may not report a rowcount; fall back to rows submitted
        total += rc if rc is not None and rc >= 0 else len(rows[i:i + chunk])
    return total


def copy_rows(session: Session, table: str, columns: Sequence[str], rows: Iterable[Sequence]) -> int:
    """Fast bulk load via PostgreSQL COPY (psycopg 3). Values must already be DB-ready."""
    conn = session.connection().connection  # DBAPI connection within the session's transaction
    n = 0
    with conn.cursor() as cur, cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as cp:
        for row in rows:
            cp.write_row(row)
            n += 1
    return n
