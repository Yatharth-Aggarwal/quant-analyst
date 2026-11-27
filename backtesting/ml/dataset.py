"""Point-in-time ML dataset from the weekly snapshots: one row per (date, stock eligible under both
v1 and v2). Every feature is a raw factor stored in the snapshot at t (computed from data up to
the close of t), turned into its cross-sectional percentile at t. Targets are kept raw here; the
fitted target (their percentile within the stocks that have one) is formed at fit time."""

from __future__ import annotations

import numpy as np
import pandas as pd

from backtesting.ml import protocol as P
from backtesting.ml.stats import midrank_pct


def trade_set(s1: pd.DataFrame, s2: pd.DataFrame) -> pd.Index:
    """Eligible under both models, with both quant ranks defined."""
    ok1 = s1["eligible"].fillna(False).astype(bool) & s1["overall"].notna()
    ok2 = s2["eligible"].fillna(False).astype(bool) & s2["rank"].notna()
    return s1.index[ok1].intersection(s2.index[ok2]).sort_values()


def date_frame(d: pd.Timestamp, s1: pd.DataFrame, s2: pd.DataFrame, regime: str, vol_state: str,
               targets: dict[int, pd.Series]) -> pd.DataFrame:
    idx = trade_set(s1, s2)
    df = pd.DataFrame(index=idx)
    for f in P.STOCK_FEATURES:
        col = s1[f].reindex(idx).astype(float).replace([np.inf, -np.inf], np.nan) if f in s1 else \
            pd.Series(np.nan, index=idx)
        df[f] = midrank_pct(col)
    for lbl in P.REGIME_LABELS:
        df[f"regime_{lbl}"] = float(regime == lbl)
    for lbl in P.VOL_LABELS:
        df[f"vol_{lbl}"] = float(vol_state == lbl)
    df["q1"] = midrank_pct(s1["overall"].reindex(idx).astype(float))
    df["q2"] = midrank_pct(-s2["rank"].reindex(idx).astype(float))   # lower rank = better
    df["sector"] = s1["sector"].reindex(idx)
    for h, row in targets.items():
        df[f"y{h}"] = row.reindex(idx).astype(float) if row is not None else np.nan
    df.index.name = "instrument_id"
    return df.reset_index().assign(date=pd.Timestamp(d))


def build_dataset(panel1: dict, panel2: dict, fwd: dict[int, pd.DataFrame], regimes: dict) -> pd.DataFrame:
    """``fwd[h]``: (date x instrument) forward returns; ``regimes[d]``: classify_regime output."""
    frames = []
    for d in sorted(panel1):
        if d not in panel2:
            continue
        targets = {h: (f.loc[d] if d in f.index else None) for h, f in fwd.items()}
        r = regimes.get(d, {})
        frames.append(date_frame(d, panel1[d], panel2[d], r.get("regime", "unknown"), r.get("vol_state", "unknown"),
                                 targets))
    out = pd.concat(frames, ignore_index=True)
    return out.sort_values(["date", "instrument_id"], kind="mergesort").reset_index(drop=True)


def fitted_target(data: pd.DataFrame, horizon: int) -> pd.Series:
    """Percentile of the forward return within the stocks that have one, per date."""
    return data.groupby("date", sort=False)[f"y{horizon}"].transform(midrank_pct)


def shuffle_targets(data: pd.DataFrame, seed: int = P.SHUFFLE_SEED) -> pd.DataFrame:
    """Negative control: each date's defined targets randomly permuted across its stocks. Each horizon
    column is permuted independently, dates in order, from one generator seeded with ``seed``."""
    rng = np.random.default_rng(seed)
    out = data.copy()
    for h in P.HORIZONS:
        col = f"y{h}"
        vals = out[col].to_numpy(copy=True)
        for _, pos in out.groupby("date", sort=True).indices.items():
            defined = pos[~np.isnan(vals[pos])]
            vals[defined] = vals[rng.permutation(defined)]
        out[col] = vals
    return out
