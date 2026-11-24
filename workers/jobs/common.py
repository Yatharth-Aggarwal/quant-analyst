"""Shared helpers for jobs."""

from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy.orm import Session

from common.settings import universe_config
from database.repositories import instruments as inst_repo


def default_index() -> str:
    return universe_config()["index_code"]


def benchmark_index() -> str:
    return universe_config()["benchmark_index"]


def select_instruments(session: Session, symbols: list[str] | None = None, index_code: str | None = None,
                       on: date | None = None) -> pd.DataFrame:
    """[instrument_id, symbol] for explicit symbols, or for the index's members on ``on``."""
    if symbols:
        smap = {k.upper(): v for k, v in inst_repo.symbol_map(session).items()}
        missing = [s for s in symbols if s.upper() not in smap]
        if missing:
            raise ValueError(f"unknown symbols (run `qa sync-universe` first?): {missing}")
        return pd.DataFrame({"instrument_id": [smap[s.upper()] for s in symbols],
                             "symbol": [s.upper() for s in symbols]})
    uni, _ = inst_repo.universe_asof(session, index_code or default_index(), on or date.today())
    if uni.empty:
        raise ValueError("universe is empty: run `qa sync-universe` first")
    return uni[["instrument_id", "symbol"]]
