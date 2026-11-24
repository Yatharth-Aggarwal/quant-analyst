"""Historical score snapshots stored as Parquet (one file per date).

Layout: data/snapshots/{universe}/{model_version}/{config_hash}/{YYYY-MM-DD}.parquet
Each file: one row per universe member with identity, sub-scores, overall, eligibility
and raw factor values. Research loads hundreds of dates at once; Parquet keeps that
fast without putting ~10M factor rows into Postgres.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import pandas as pd

from common.settings import get_settings


def snapshot_dir(universe: str, model_version: str, config_hash: str, root: Path | None = None) -> Path:
    return Path(root or get_settings().snapshot_dir) / universe / model_version / config_hash


def save_snapshot(table: pd.DataFrame, universe: str, model_version: str, config_hash: str, as_of: date,
                  root: Path | None = None) -> Path:
    d = snapshot_dir(universe, model_version, config_hash, root)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{as_of.isoformat()}.parquet"
    out = table.reset_index() if table.index.name == "instrument_id" else table.copy()
    out.insert(0, "date", pd.Timestamp(as_of))
    tmp = path.with_suffix(".tmp")
    out.to_parquet(tmp, index=False)
    tmp.replace(path)
    return path


def existing_dates(universe: str, model_version: str, config_hash: str, root: Path | None = None) -> set[date]:
    d = snapshot_dir(universe, model_version, config_hash, root)
    if not d.exists():
        return set()
    return {date.fromisoformat(p.stem) for p in d.glob("*.parquet")}


def load_panel(universe: str, model_version: str, config_hash: str, start: date | None = None,
               end: date | None = None, columns: list[str] | None = None, root: Path | None = None) -> pd.DataFrame:
    """Long panel: one row per (date, instrument_id)."""
    d = snapshot_dir(universe, model_version, config_hash, root)
    files = sorted(d.glob("*.parquet")) if d.exists() else []
    files = [f for f in files if (start is None or date.fromisoformat(f.stem) >= start)
             and (end is None or date.fromisoformat(f.stem) <= end)]
    if not files:
        return pd.DataFrame()
    cols = None if columns is None else sorted({"date", "instrument_id", *columns})
    frames = [pd.read_parquet(f, columns=cols) for f in files]
    return pd.concat(frames, ignore_index=True)


def manifest(universe: str, model_version: str, config_hash: str, root: Path | None = None) -> dict:
    """Fingerprint of a snapshot set (for backtest reproducibility)."""
    d = snapshot_dir(universe, model_version, config_hash, root)
    files = sorted(d.glob("*.parquet")) if d.exists() else []
    h = hashlib.sha256()
    for f in files:
        st = f.stat()
        h.update(f"{f.name}:{st.st_size}".encode())
    return {"universe": universe, "model_version": model_version, "config_hash": config_hash,
            "n_dates": len(files), "first": files[0].stem if files else None,
            "last": files[-1].stem if files else None, "digest": h.hexdigest()[:16]}


def to_json(obj) -> str:
    return json.dumps(obj, default=str, sort_keys=True)
