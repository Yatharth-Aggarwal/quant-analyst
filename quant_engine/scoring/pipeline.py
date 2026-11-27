"""Composite Quant Score pipeline (doc §4.6).

  1. compute factors                       (scoring.factors.compute_factor_matrix)
  2. flag invalid observations             -> NaN + flag, never 0
  3. winsorize extreme values              (1st / 99th percentile)
  4. normalize within industry groups      (fallback: sector, then universe)
  5. sub-scores per factor group           (mean percentile x 100, coverage check)
  6. apply weights                         (renormalized over available sub-scores)
  7. data-quality and eligibility checks
  8. final score and rank
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from quant_engine.ranking import rank_scores
from quant_engine.scoring.config import ScoringConfig

COVERAGE_REASON = "insufficient_score_coverage"
SUBSCORES = ["quality", "growth", "momentum", "technical", "valuation", "risk"]


@dataclass
class ScoreResult:
    scores: pd.DataFrame          # index instrument_id
    factor_values: pd.DataFrame   # long: instrument_id, factor, raw, winsorized, normalized, flag
    model_version: str
    config_hash: str
    diagnostics: dict = field(default_factory=dict)


# ---------------------------------------------------------------- step 2 / 3


def applicability(index: pd.Index, sectors: pd.Series, config: ScoringConfig) -> pd.DataFrame:
    """Boolean frame [instrument x scored factor]: False where a factor is N/A for the sector."""
    factors = list(config.factors)
    mask = pd.DataFrame(True, index=index, columns=factors)
    sec = sectors.reindex(index)
    for iid, s in sec.items():
        na = config.not_applicable_for(s)
        if na:
            cols = [c for c in factors if c in na]
            mask.loc[iid, cols] = False
    return mask


def winsorize(series: pd.Series, lower: float, upper: float, min_obs: int) -> pd.Series:
    valid = series.dropna()
    if len(valid) < min_obs:
        return series
    lo, hi = valid.quantile(lower), valid.quantile(upper)
    return series.clip(lower=lo, upper=hi)


# ---------------------------------------------------------------- step 4


def _pct_rank(values: pd.Series, groups: pd.Series | None) -> tuple[pd.Series, pd.Series]:
    """Mid-rank percentile in (0, 1) and peer count, within groups (or globally)."""
    if groups is None:
        ranks = values.rank(method="average")
        counts = pd.Series(values.notna().sum(), index=values.index, dtype=float)
    else:
        g = values.groupby(groups)
        ranks = g.rank(method="average")
        counts = g.transform("count").astype(float)
    pct = (ranks - 0.5) / counts
    return pct.where(values.notna()), counts.where(values.notna())


def normalize_within_groups(values: pd.Series, industry: pd.Series, sector: pd.Series,
                            min_group_size: int, higher_is_better: bool = True) -> tuple[pd.Series, pd.Series]:
    """Percentile within industry; fall back to sector, then the whole universe.

    Returns (percentile in (0,1), level used: 'industry' | 'sector' | 'universe').
    """
    ind = industry.reindex(values.index)
    sec = sector.reindex(values.index)
    p_ind, n_ind = _pct_rank(values, ind)
    p_sec, n_sec = _pct_rank(values, sec)
    p_all, _ = _pct_rank(values, None)

    use_ind = ind.notna() & (n_ind >= min_group_size)
    use_sec = ~use_ind & sec.notna() & (n_sec >= min_group_size)
    pct = p_all.where(~(use_ind | use_sec))
    pct = pct.mask(use_sec, p_sec).mask(use_ind, p_ind)
    level = pd.Series(np.where(use_ind, "industry", np.where(use_sec, "sector", "universe")), index=values.index)
    if not higher_is_better:
        pct = 1 - pct
    return pct.where(values.notna()), level.where(values.notna())


# ---------------------------------------------------------------- steps 5 / 6


def compute_subscores(normalized: pd.DataFrame, applicable: pd.DataFrame,
                      config: ScoringConfig) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (sub-scores 0-100, coverage 0-1) per factor group."""
    scores, coverage = {}, {}
    for group in SUBSCORES:
        cols = [c for c in config.factors_in(group) if c in normalized]
        if not cols:
            scores[group] = pd.Series(np.nan, index=normalized.index)
            coverage[group] = pd.Series(0.0, index=normalized.index)
            continue
        present = normalized[cols].notna() & applicable[cols]
        n_applicable = applicable[cols].sum(axis=1)
        cov = (present.sum(axis=1) / n_applicable.replace(0, np.nan)).fillna(0.0)
        mean = normalized[cols].where(applicable[cols]).mean(axis=1) * 100
        scores[group] = mean.where(cov >= config.min_subscore_coverage)
        coverage[group] = cov
    return pd.DataFrame(scores), pd.DataFrame(coverage)


def combine(subscores: pd.DataFrame, config: ScoringConfig) -> pd.Series:
    w = pd.Series({g: config.weights.get(g, 0.0) for g in SUBSCORES})
    present = subscores[SUBSCORES].notna()
    weight_present = present.mul(w, axis=1).sum(axis=1)
    weighted = subscores[SUBSCORES].fillna(0).mul(w, axis=1).sum(axis=1)
    overall = weighted / weight_present.replace(0, np.nan)
    return overall.where(weight_present / w.sum() >= config.min_weight_coverage)


# ---------------------------------------------------------------- step 7


def eligibility(matrix: pd.DataFrame, overall: pd.Series, config: ScoringConfig,
                dq_blocked: set | None = None) -> tuple[pd.Series, pd.Series]:
    dq_blocked = dq_blocked or set()
    reasons: dict = {}
    for iid in matrix.index:
        r = []
        hist = matrix.at[iid, "history_days"] if "history_days" in matrix else 0
        if not (hist >= config.min_history_days):
            r.append("insufficient_history")
        adv = matrix.at[iid, "adv_value_20"] if "adv_value_20" in matrix else np.nan
        if not (adv >= config.min_adv_value_inr):
            r.append("illiquid" if pd.notna(adv) else "no_liquidity_data")
        age = matrix.at[iid, "price_age_days"] if "price_age_days" in matrix else np.nan
        if not (age <= config.max_price_age_days):
            r.append("stale_price")
        if config.block_on_critical_issues and iid in dq_blocked:
            r.append("data_quality_block")
        if pd.isna(overall.get(iid)):
            r.append(COVERAGE_REASON)
        reasons[iid] = r
    reasons_s = pd.Series(reasons)
    return reasons_s.map(lambda r: len(r) == 0), reasons_s


# ---------------------------------------------------------------- driver


@dataclass
class Normalized:
    scored: list
    raw: pd.DataFrame
    invalid: pd.DataFrame
    applicable: pd.DataFrame
    winsorized: pd.DataFrame
    normalized: pd.DataFrame
    norm_level: pd.DataFrame


def normalize_factors(matrix: pd.DataFrame, sector: pd.Series, industry: pd.Series,
                      config: ScoringConfig) -> Normalized:
    """Steps 2-4: flag invalid values, winsorize, percentile within industry/sector/universe."""
    scored = [f for f in config.factors if f in matrix.columns]
    raw = matrix.replace([np.inf, -np.inf], np.nan)
    invalid = matrix.isin([np.inf, -np.inf])
    applicable = applicability(matrix.index, sector, config).reindex(columns=scored)

    winsorized = pd.DataFrame(index=matrix.index)
    normalized = pd.DataFrame(index=matrix.index)
    norm_level = pd.DataFrame(index=matrix.index)
    lo, hi = config.winsor_limits
    for f in scored:
        values = raw[f].where(applicable[f])
        w = winsorize(values, lo, hi, config.min_winsor_obs)
        p, lvl = normalize_within_groups(w, industry, sector, config.min_group_size,
                                         config.factors[f].higher_is_better)
        winsorized[f], normalized[f], norm_level[f] = w, p, lvl
    return Normalized(scored, raw, invalid, applicable, winsorized, normalized, norm_level)


def rank_for(config: ScoringConfig, overall: pd.Series, eligible: pd.Series, sector: pd.Series) -> pd.Series:
    return rank_scores(overall, eligible, sector if config.rank_within == "sector" else None)


def score_frame(matrix: pd.DataFrame, sector: pd.Series, industry: pd.Series, config: ScoringConfig,
                eligible: pd.Series) -> pd.DataFrame:
    """Steps 2-6 + rank for research rescoring: sub-scores, overall and rank.

    ``eligible`` is the model-independent part of eligibility (history, liquidity, price age, data
    quality); the score-coverage test is applied here on the rescored overall, as in ``eligibility``.
    Same arithmetic as ``score_universe`` without the per-factor audit table.
    """
    n = normalize_factors(matrix, sector, industry, config)
    subscores, _ = compute_subscores(n.normalized, n.applicable, config)
    out = subscores.copy()
    out["overall"] = combine(subscores, config)
    out["eligible"] = eligible.reindex(out.index).fillna(False).astype(bool) & out["overall"].notna()
    out["rank"] = rank_for(config, out["overall"], out["eligible"], sector)
    return out


def score_universe(matrix: pd.DataFrame, universe: pd.DataFrame, config: ScoringConfig,
                   dq_blocked: set | None = None) -> ScoreResult:
    """Run steps 2-8 on a factor matrix produced by ``compute_factor_matrix``."""
    uni = universe.set_index("instrument_id")
    sector = uni["sector"].reindex(matrix.index)
    industry = uni["industry"].reindex(matrix.index) if "industry" in uni else pd.Series(index=matrix.index)
    n = normalize_factors(matrix, sector, industry, config)
    scored, raw, invalid, applicable = n.scored, n.raw, n.invalid, n.applicable
    winsorized, normalized, norm_level = n.winsorized, n.normalized, n.norm_level

    subscores, coverage = compute_subscores(normalized, applicable, config)
    overall = combine(subscores, config)
    eligible, reasons = eligibility(raw, overall, config, dq_blocked)

    scores = subscores.copy()
    scores["overall"] = overall
    scores["eligible"] = eligible.reindex(scores.index).fillna(False).astype(bool)
    scores["rank"] = rank_for(config, scores["overall"], scores["eligible"], sector)
    scores["eligibility_reasons"] = reasons.reindex(scores.index)
    scores["missing_factors"] = [
        {
            "factors": sorted(f for f in scored if applicable.at[iid, f] and pd.isna(raw.at[iid, f])),
            "not_applicable": sorted(f for f in scored if not applicable.at[iid, f]),
            "insufficient_subscores": [g for g in SUBSCORES if pd.isna(subscores.at[iid, g])],
            "coverage": {g: round(float(coverage.at[iid, g]), 3) for g in SUBSCORES},
        }
        for iid in scores.index
    ]

    # Long factor table, including informational (unscored) columns.
    records = []
    for f in matrix.columns:
        is_scored = f in scored
        for iid in matrix.index:
            rv = raw.at[iid, f]
            if is_scored:
                if not applicable.at[iid, f]:
                    flag = "not_applicable"
                elif invalid.at[iid, f]:
                    flag = "invalid"
                elif pd.isna(rv):
                    flag = "missing"
                elif winsorized.at[iid, f] != rv:
                    flag = "winsorized"
                else:
                    flag = "ok"
                wv, nv = winsorized.at[iid, f], normalized.at[iid, f]
            else:
                flag, wv, nv = ("info" if pd.notna(rv) else "missing"), np.nan, np.nan
            records.append((iid, f, rv, wv, nv, flag))
    factor_values = pd.DataFrame(records, columns=["instrument_id", "factor", "raw", "winsorized",
                                                   "normalized", "flag"])

    diagnostics = {
        "n_instruments": int(len(scores)),
        "n_eligible": int(scores["eligible"].sum()),
        "normalization_levels": {
            f: norm_level[f].value_counts().to_dict() for f in scored if f in norm_level
        },
    }
    return ScoreResult(scores, factor_values, config.model_version, config.config_hash, diagnostics)
