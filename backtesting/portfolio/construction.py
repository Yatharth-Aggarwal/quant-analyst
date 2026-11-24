"""Position sizing: selection with a holding buffer, weighting, and caps."""

from __future__ import annotations

import numpy as np
import pandas as pd

from backtesting.strategies.spec import PortfolioSpec


def select(scores: pd.Series, current: pd.Index, spec: PortfolioSpec) -> pd.Index:
    """Top-N by score; existing holdings are kept while their rank <= buffer * N (lower turnover)."""
    ranked = scores.sort_values(ascending=False, kind="mergesort")
    if spec.top_n is None:
        return ranked.index
    n = spec.top_n
    rank = pd.Series(np.arange(1, len(ranked) + 1), index=ranked.index)
    keep = [i for i in current if i in rank.index and rank[i] <= spec.buffer * n]
    keep = sorted(keep, key=lambda i: rank[i])[:n]
    chosen = list(keep)
    for i in ranked.index:
        if len(chosen) >= n:
            break
        if i not in chosen:
            chosen.append(i)
    return pd.Index(chosen)


def _cap(weights: pd.Series, cap: float, max_iter: int = 20) -> pd.Series:
    """Clip weights at ``cap`` and redistribute the excess pro rata to uncapped names."""
    w = weights.copy()
    if cap >= 1 or w.empty or cap * len(w) < 1 - 1e-9:
        return w.clip(upper=cap) if cap < 1 else w
    for _ in range(max_iter):
        over = w > cap + 1e-12
        if not over.any():
            break
        excess = (w[over] - cap).sum()
        w[over] = cap
        under = ~over & (w < cap)
        if not under.any():
            break
        w[under] += excess * w[under] / w[under].sum()
    return w


def _sector_cap(weights: pd.Series, sectors: pd.Series, cap: float, max_iter: int = 20) -> pd.Series:
    if cap >= 1 or weights.empty:
        return weights
    w = weights.copy()
    sec = sectors.reindex(w.index).fillna("Unknown")
    for _ in range(max_iter):
        totals = w.groupby(sec).sum()
        over = totals[totals > cap + 1e-12]
        if over.empty:
            break
        for s, tot in over.items():
            w[sec == s] *= cap / tot
        free = ~sec.isin(totals[totals >= cap - 1e-12].index)
        deficit = 1 - w.sum()
        if not free.any() or w[free].sum() <= 0:
            break
        w[free] += deficit * w[free] / w[free].sum()
    return w


def target_weights(scores: pd.Series, current: pd.Index, spec: PortfolioSpec, sectors: pd.Series,
                   daily_vol: pd.Series | None = None, adv: pd.Series | None = None, nav: float | None = None,
                   max_participation: float | None = None) -> tuple[pd.Series, dict]:
    """Returns (weights summing to <= 1, diagnostics). Unallocated weight stays in cash."""
    chosen = select(scores, current, spec)
    diag = {"candidates": int(len(scores)), "selected": int(len(chosen)), "liquidity_capped": 0}
    if len(chosen) == 0:
        return pd.Series(dtype=float), diag
    if spec.weighting == "inverse_vol" and daily_vol is not None:
        vol = daily_vol.reindex(chosen)
        vol = vol.fillna(vol.median()).clip(lower=1e-4)
        w = (1 / vol) / (1 / vol).sum()
    else:
        w = pd.Series(1.0 / len(chosen), index=chosen)
    w = _cap(w, spec.max_position)
    w = _sector_cap(w, sectors, spec.max_sector_weight)
    if max_participation and adv is not None and nav:
        limit = (max_participation * adv.reindex(w.index) / nav).fillna(0.0)
        capped = w > limit
        diag["liquidity_capped"] = int(capped.sum())
        w = w.where(~capped, limit)
    return w[w > 0], diag
