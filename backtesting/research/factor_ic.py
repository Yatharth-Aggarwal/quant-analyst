"""Factor research: rank IC, quintile spreads, correlations, drop-one attribution.

Forward returns use the same timing as the simulator: a signal on snapshot date s is
entered at the close of the next session and held for ``horizon`` sessions.
"""

from __future__ import annotations

import math

import pandas as pd

from backtesting.strategies.spec import composite, resolve_weights

NAN = float("nan")


def forward_returns(tr: pd.DataFrame, dates: list, horizon: int, lag: int = 1) -> pd.DataFrame:
    """(snapshot date x instrument) forward total return; NaN if not tradable at entry."""
    trf = tr.ffill()
    idx = tr.index
    rows = {}
    for d in dates:
        pos = idx.searchsorted(pd.Timestamp(d), side="right") - 1 + lag
        if pos < 0 or pos + horizon >= len(idx):
            continue
        entry = tr.iloc[pos]
        r = trf.iloc[pos + horizon] / trf.iloc[pos] - 1
        rows[pd.Timestamp(d)] = r.where(entry.notna())
    return pd.DataFrame(rows).T


def exit_date(tr_index: pd.DatetimeIndex, d, horizon: int, lag: int = 1):
    pos = tr_index.searchsorted(pd.Timestamp(d), side="right") - 1 + lag + horizon
    return tr_index[pos] if pos < len(tr_index) else None


def _spearman(x: pd.Series, y: pd.Series) -> float:
    return float(x.rank().corr(y.rank()))


def rank_ic(panel: dict, fwd: pd.DataFrame, columns: list[str], directions: dict[str, bool] | None = None,
            min_obs: int = 30, sector_neutral: bool = False) -> pd.DataFrame:
    """Per-date Spearman IC (date x column). With ``directions`` (col -> higher_is_better),
    ICs are sign-aligned so positive always means 'works as the model intends'."""
    directions = directions or {}
    out = {}
    for d, snap in panel.items():
        if d not in fwd.index:
            continue
        s = snap[snap["eligible"].fillna(False).astype(bool)] if "eligible" in snap else snap
        y = fwd.loc[d].reindex(s.index)
        row = {}
        for c in columns:
            if c not in s:
                continue
            x = s[c]
            if sector_neutral and "sector" in s:
                sec = s["sector"].fillna("Unknown")
                x = x.groupby(sec).rank(pct=True)
                yy = y.groupby(sec).rank(pct=True)
            else:
                yy = y
            m = x.notna() & yy.notna()
            if m.sum() < min_obs:
                continue
            ic = _spearman(x[m], yy[m])
            row[c] = ic if directions.get(c, True) else -ic
        out[d] = row
    return pd.DataFrame(out).T.sort_index()


def summarize_ic(ic: pd.DataFrame, horizon: int, snapshot_spacing: int = 5) -> pd.DataFrame:
    """Mean, std, ICIR, t-stat (on NON-overlapping dates), % positive, observations."""
    step = max(1, math.ceil(horizon / snapshot_spacing))
    rows = []
    for c in ic.columns:
        s = ic[c].dropna()
        if s.empty:
            continue
        nov = s.iloc[::step]
        t = nov.mean() / nov.std(ddof=1) * math.sqrt(len(nov)) if len(nov) > 2 and nov.std(ddof=1) > 0 else NAN
        rows.append({"column": c, "mean_ic": s.mean(), "std_ic": s.std(ddof=1),
                     "icir": s.mean() / s.std(ddof=1) if s.std(ddof=1) > 0 else NAN, "t_stat": t,
                     "pct_positive": (s > 0).mean(), "n_dates": len(s), "n_independent": len(nov),
                     "first": s.index[0].date().isoformat(), "last": s.index[-1].date().isoformat()})
    return pd.DataFrame(rows).set_index("column") if rows else pd.DataFrame()


def ic_by_group(ic: pd.DataFrame, labels: pd.Series) -> pd.DataFrame:
    """Mean IC per label (e.g. year or regime) x column."""
    lab = labels.reindex(ic.index)
    return ic.groupby(lab).mean()


def quantile_returns(panel: dict, fwd: pd.DataFrame, column: str, q: int = 5, higher_is_better: bool = True,
                     min_obs: int = 50) -> dict:
    """Mean forward return per quantile (Q1 = worst by the model's own direction)."""
    rows = {}
    for d, snap in panel.items():
        if d not in fwd.index or column not in snap:
            continue
        s = snap[snap["eligible"].fillna(False).astype(bool)] if "eligible" in snap else snap
        x = s[column] if higher_is_better else -s[column]
        y = fwd.loc[d].reindex(s.index)
        m = x.notna() & y.notna()
        if m.sum() < min_obs:
            continue
        buckets = pd.qcut(x[m].rank(method="first"), q, labels=range(1, q + 1))
        rows[d] = y[m].groupby(buckets, observed=True).mean()
    table = pd.DataFrame(rows).T
    if table.empty:
        return {"column": column, "n_dates": 0}
    mean = table.mean()
    spread = table[q] - table[1]
    mono = float(pd.Series(mean.values).rank().corr(pd.Series(range(1, q + 1), dtype=float)))
    return {"column": column, "n_dates": int(len(table)),
            "mean_by_quantile": {f"Q{k}": float(v) for k, v in mean.items()},
            "spread_top_minus_bottom": float(spread.mean()),
            "spread_t_stat": float(spread.mean() / spread.std(ddof=1) * math.sqrt(len(spread)))
            if len(spread) > 2 and spread.std(ddof=1) > 0 else NAN,
            "spread_pct_positive": float((spread > 0).mean()), "monotonicity": mono}


def subscore_correlation(panel: dict, columns: list[str]) -> pd.DataFrame:
    mats = []
    cols_all = [c for c in columns]
    for snap in panel.values():
        s = snap[snap["eligible"].fillna(False).astype(bool)] if "eligible" in snap else snap
        cols = [c for c in cols_all if c in s]
        if len(s) > 30 and cols:
            mats.append(s[cols].rank().corr(min_periods=30).reindex(index=cols_all, columns=cols_all).values)
    if not mats:
        return pd.DataFrame()
    import numpy as np

    with np.errstate(all="ignore"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            avg = np.nanmean(np.stack(mats), axis=0)
    return pd.DataFrame(avg, index=cols_all, columns=cols_all)


def drop_one_attribution(panel: dict, fwd: pd.DataFrame, subscores: list[str], weights=None,
                         min_obs: int = 30) -> pd.DataFrame:
    """IC of the composite with each sub-score removed (weights renormalised).

    'ic_change' < 0 means removing that sub-score HURTS the composite (it contributes)."""
    base_w = resolve_weights(weights, subscores)
    variants = {"all": base_w}
    for g in subscores:
        w = dict(base_w)
        w[g] = 0.0
        variants[f"without_{g}"] = resolve_weights(w, subscores) if sum(w.values()) else w
    comp_panel = {}
    for d, snap in panel.items():
        s = snap[snap["eligible"].fillna(False).astype(bool)] if "eligible" in snap else snap
        comp_panel[d] = pd.DataFrame({k: composite(s, w) for k, w in variants.items()}).assign(eligible=True)
    ic = rank_ic(comp_panel, fwd, list(variants), min_obs=min_obs)
    means = ic.mean()
    out = pd.DataFrame({"mean_ic": means, "ic_change_vs_all": means - means.get("all", NAN)})
    return out
