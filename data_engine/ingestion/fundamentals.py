"""Fundamentals ingestion (statements + profile snapshot)."""

from __future__ import annotations

import logging
from datetime import date

import pandas as pd
from sqlalchemy.orm import Session

from data_engine.providers.base import FundamentalsProvider
from database.models import Instrument
from database.repositories import fundamentals as fund_repo
from database.repositories.system import RunHandle

log = logging.getLogger(__name__)


def ingest_fundamentals(session: Session, provider: FundamentalsProvider, instruments: pd.DataFrame,
                        handle: RunHandle, with_profile: bool = True, on: date | None = None) -> int:
    """instruments: [instrument_id, symbol]. Commits every 10 instruments."""
    on = on or date.today()
    total = 0
    for k, (iid, sym) in enumerate(zip(instruments["instrument_id"], instruments["symbol"], strict=True), 1):
        try:
            st = provider.fetch_statements(sym)
        except Exception as exc:
            handle.error(f"statements failed for {sym}: {exc}")
            st = pd.DataFrame()
        rows = [st] if not st.empty else []

        if with_profile:
            profile = provider.fetch_profile(sym)
            inst = session.get(Instrument, int(iid))
            if profile.get("industry") and inst is not None:
                inst.industry = profile["industry"]
            shares = profile.get("sharesOutstanding")
            if shares:
                # Current share count, usable only from today onward (point-in-time snapshot).
                rows.append(pd.DataFrame([{
                    "period_end": on, "period_type": "S", "statement": "profile",
                    "line_item": "shares_outstanding", "value": float(shares),
                    "published_date": on, "pit_quality": "snapshot",
                }]))
        if not rows:
            handle.error(f"no fundamentals for {sym}")
            continue
        df = pd.concat(rows, ignore_index=True).assign(instrument_id=int(iid))
        n = fund_repo.upsert_statements(session, df, provider.name)
        total += n
        handle.add(n)
        if k % 10 == 0:
            session.commit()
            log.info("fundamentals %d/%d", k, len(instruments))
    session.commit()
    return total
