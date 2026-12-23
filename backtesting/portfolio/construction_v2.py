"""Position sizing under ``rules_v2`` (docs/plans/phase-4.6-corrected-backtests.md).

``construction._sector_cap`` hands the excess of a capped sector to the other stocks without
checking the position limit again, so a stock could end far above it. Here both limits are met
together: weights grow in proportion to their base weight, each one stops at its own limit or when
its sector is full, and whatever cannot be placed stays in cash.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from backtesting.portfolio.construction import select
from backtesting.strategies.spec import PortfolioSpec

EPS = 1e-12


def fill_with_limits(base: pd.Series, sectors: pd.Series, max_position: float, max_sector: float,
                     budget: float = 1.0, sector_used: dict | None = None) -> pd.Series:
    """Largest weights proportional to ``base`` within ``budget`` and both limits.

    ``sector_used``: weight already taken in a sector by holdings that cannot be traded."""
    b = base[base > 0].astype(float)
    if b.empty or budget <= EPS:
        return pd.Series(0.0, index=base.index)
    sec = sectors.reindex(b.index).astype(object).where(lambda s: s.notna(), "Unknown")
    codes, names = pd.factorize(sec)
    v = b.to_numpy()
    room = np.array([max(0.0, max_sector - (sector_used or {}).get(n, 0.0)) for n in names])
    w = np.zeros(len(v))
    active = np.ones(len(v), dtype=bool)
    left = budget
    for _ in range(len(v) + len(names) + 1):       # every pass closes at least one stock, sector or the budget
        active &= (w < max_position - EPS) & (room[codes] > EPS)
        if left <= EPS or not active.any():
            break
        by_sector = np.bincount(codes[active], weights=v[active], minlength=len(names))
        step = min(left / v[active].sum(), ((max_position - w[active]) / v[active]).min(),
                   (room[by_sector > 0] / by_sector[by_sector > 0]).min())
        w[active] += step * v[active]
        room -= step * by_sector
        left -= step * v[active].sum()
    return pd.Series(w, index=b.index).reindex(base.index).fillna(0.0)


def target_weights_v2(scores: pd.Series, current: pd.Index, spec: PortfolioSpec, sectors: pd.Series,
                      daily_vol: pd.Series | None = None, adv: pd.Series | None = None, nav: float | None = None,
                      max_participation: float | None = None,
                      locked: pd.Series | None = None) -> tuple[pd.Series, pd.Index, dict]:
    """(target weights of the tradable stocks, locked holdings still wanted, diagnostics).

    ``scores`` holds every candidate, locked ones included. ``locked`` are current weights of holdings
    without a price today, as a share of the invested book: they keep their weight and use up budget
    and sector room."""
    locked = locked if locked is not None else pd.Series(dtype=float)
    chosen = select(scores, current, spec)
    diag = {"candidates": int(len(scores)), "selected": int(len(chosen)), "liquidity_capped": 0,
            "locked": int(len(locked))}
    keep_locked = chosen[chosen.isin(locked.index)]
    buyable = chosen[~chosen.isin(locked.index)]
    if len(buyable) == 0:
        return pd.Series(dtype=float), keep_locked, diag
    if spec.weighting == "inverse_vol" and daily_vol is not None:
        vol = daily_vol.reindex(chosen)
        vol = vol.fillna(vol.median()).clip(lower=1e-4)
        base = 1 / vol
    else:
        base = pd.Series(1.0, index=chosen)
    used: dict = {}
    for iid, w in locked.items():
        s = sectors.get(iid)
        used[s if pd.notna(s) else "Unknown"] = used.get(s if pd.notna(s) else "Unknown", 0.0) + float(w)
    w = fill_with_limits(base.loc[buyable], sectors, spec.max_position, spec.max_sector_weight,
                         max(0.0, 1.0 - float(locked.sum())), used)
    if max_participation and adv is not None and nav:
        limit = (max_participation * adv.reindex(w.index) / nav).fillna(0.0)
        capped = w > limit
        diag["liquidity_capped"] = int(capped.sum())
        w = w.where(~capped, limit)
    return w[w > 0], keep_locked, diag
