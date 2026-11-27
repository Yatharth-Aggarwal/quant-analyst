"""Pre-registered statistics: mid-rank percentiles, OLS residualisation, Spearman IC,
Newey-West t-statistic, one-sided normal p-values, Holm-Bonferroni adjustment. Pure numpy/pandas."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd


def midrank_pct(s: pd.Series) -> pd.Series:
    """(average rank - 0.5) / n over the non-missing values; missing stays missing."""
    n = int(s.notna().sum())
    if n == 0:
        return s.astype(float)
    return (s.rank(method="average") - 0.5) / n


def ols_residual(y: pd.Series, X: pd.DataFrame) -> pd.Series:
    """Residual of a cross-sectional OLS of ``y`` on ``X`` with an intercept (rows complete in both)."""
    ok = y.notna() & X.notna().all(axis=1)
    A = np.column_stack([np.ones(int(ok.sum())), X.loc[ok].to_numpy(dtype=float)])
    b = y.loc[ok].to_numpy(dtype=float)
    coef, *_ = np.linalg.lstsq(A, b, rcond=None)
    out = pd.Series(np.nan, index=y.index)
    out.loc[ok] = b - A @ coef
    return out


def spearman(a: pd.Series, b: pd.Series) -> float:
    ok = a.notna() & b.notna()
    if ok.sum() < 3:
        return float("nan")
    return float(a[ok].rank().corr(b[ok].rank()))


def newey_west_t(x, lags: int) -> dict:
    """Mean of ``x`` and its t-statistic with a Newey-West (Bartlett) standard error.

    S = g0 + 2 * sum_{l=1..L} (1 - l/(L+1)) * g_l,  g_l = (1/T) sum_t (x_t - m)(x_{t-l} - m),
    se(mean) = sqrt(S / T).
    """
    x = np.asarray(pd.Series(x).dropna(), dtype=float)
    T = len(x)
    if T < 2:
        return {"mean": float(x.mean()) if T else float("nan"), "se": float("nan"), "t": float("nan"), "n": T}
    m = x.mean()
    d = x - m
    S = float(d @ d) / T
    for lag in range(1, min(lags, T - 1) + 1):
        S += 2 * (1 - lag / (lags + 1)) * float(d[lag:] @ d[:-lag]) / T
    se = math.sqrt(S / T) if S > 0 else float("nan")
    return {"mean": float(m), "se": se, "t": float(m / se) if se and se > 0 else float("nan"), "n": T}


def one_sided_p(t: float) -> float:
    """P(Z >= t) under the normal approximation."""
    if t is None or not math.isfinite(t):
        return float("nan")
    return 0.5 * math.erfc(t / math.sqrt(2))


def holm(pvalues: dict) -> dict:
    """Holm-Bonferroni adjusted p-values: p_adj(k) = max_{j<=k} min(1, (m - j + 1) * p_(j)).
    A missing p-value counts as 1."""
    keys = list(pvalues)
    m = len(keys)
    ps = {k: (pvalues[k] if pvalues[k] is not None and math.isfinite(pvalues[k]) else 1.0) for k in keys}
    order = sorted(keys, key=lambda k: ps[k])
    out, running = {}, 0.0
    for j, k in enumerate(order):
        running = max(running, min(1.0, (m - j) * ps[k]))
        out[k] = running
    return out
