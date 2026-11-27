"""Pre-registered multi_factor_v2 variants (docs/plans/multi-factor-v2.md) and panel rescoring.

Each variant is a single structural change to the v1 scoring config. Nothing here is fitted:
every number mirrors the pre-registration table. Rescoring uses the production scoring steps
(``quant_engine.scoring.pipeline.score_frame``) on the raw factors stored in the weekly
research snapshots; rescoring v1 itself reproduces the stored v1 scores exactly.
"""

from __future__ import annotations

import copy

import pandas as pd

from quant_engine.ranking.rank import within_group_percentile
from quant_engine.scoring import SUBSCORES
from quant_engine.scoring.config import ScoringConfig, config_from_dict
from quant_engine.scoring.pipeline import COVERAGE_REASON, score_frame

# T: one trend sub-score. Kept in the score (momentum group):
TREND_FACTORS = ["mom_12_1", "vol_adj_mom", "ret_6m", "market_relative_6m", "sector_relative_6m",
                 "dist_52w_high", "price_vs_sma200", "ma_alignment"]
# dropped from the score, still shown (technical group at weight 0):
OSCILLATORS = ["ret_3m", "rs_vs_nifty_3m", "adx_trend", "rel_volume", "macd_hist_norm", "rsi_14"]
# Q2: quality = profitability + earnings quality + safety
QUALITY_Q2 = ["roe", "roa", "cash_conversion", "debt_to_equity", "interest_coverage"]
QUALITY_DROPPED_Q2 = ["operating_margin", "net_margin", "roce", "current_ratio"]
BEAR_EXPOSURE = {"bearish": 0.5}
CASH_RATES = (0.0, 0.065)


def apply_sector_neutral(raw: dict) -> dict:
    raw = copy.deepcopy(raw)
    raw["ranking"] = {"within": "sector"}
    return raw


def apply_trend_merge(raw: dict) -> dict:
    raw = copy.deepcopy(raw)
    w = raw["weights"]
    w["momentum"] = w.get("momentum", 0) + w.get("technical", 0)
    w["technical"] = 0
    for f in TREND_FACTORS:
        raw["factors"][f]["group"] = "momentum"
    for f in OSCILLATORS:
        raw["factors"][f]["group"] = "technical"
    return raw


def apply_quality_halved(raw: dict) -> dict:
    """Quality weight halved; the freed weight goes to the other sub-scores pro rata to their weight."""
    raw = copy.deepcopy(raw)
    w = {k: float(v) for k, v in raw["weights"].items()}
    freed = w["quality"] / 2
    w["quality"] -= freed
    others = {k: v for k, v in w.items() if k != "quality" and v > 0}
    total = sum(others.values())
    for k, v in others.items():
        w[k] = v + freed * v / total
    raw["weights"] = w
    return raw


def apply_quality_redefined(raw: dict) -> dict:
    raw = copy.deepcopy(raw)
    for f in QUALITY_DROPPED_Q2:
        raw["factors"].pop(f, None)
    for na in (raw.get("sector_overrides") or {}).values():
        na["not_applicable"] = [f for f in na.get("not_applicable", []) if f in raw["factors"]]
    assert sorted(f for f, s in raw["factors"].items() if s["group"] == "quality") == sorted(QUALITY_Q2)
    return raw


CHANGES = {
    "S": ("sector-neutral ranking", apply_sector_neutral),
    "T": ("momentum + technical merged into one trend sub-score", apply_trend_merge),
    "Q1": ("quality weight halved", apply_quality_halved),
    "Q2": ("quality redefined as profitability + safety", apply_quality_redefined),
}


def variant_raw(base_raw: dict, changes: list[str], model_version: str) -> dict:
    """Base config with the changes applied in a fixed order (T before Q1, so Q1 redistributes over
    the merged weights)."""
    raw = copy.deepcopy(base_raw)
    for key in ["T", "Q2", "Q1", "S"]:
        if key in changes:
            raw = CHANGES[key][1](raw)
    raw["model_version"] = model_version
    return raw


def rescore_panel(panel: dict, config: ScoringConfig) -> dict:
    """{date: snapshot} -> {date: snapshot with sub-scores, overall, rank and ``model_score`` replaced}.

    ``model_score`` is the ranking basis (overall, or its within-sector mid-rank percentile x 100),
    so a strategy that sorts on it holds exactly the names the model ranks highest.
    """
    factors = list(config.factors)
    out = {}
    for d, snap in panel.items():
        m = snap.reindex(columns=factors)
        scored = score_frame(m, snap["sector"], snap.get("industry", pd.Series(index=snap.index, dtype=object)),
                             config, base_eligible(snap))
        new = snap.copy()
        for c in [*SUBSCORES, "overall", "rank", "eligible"]:
            new[c] = scored[c]
        if "eligibility_reasons" in snap:
            kept = snap["eligibility_reasons"].fillna("").map(
                lambda s: [r for r in str(s).split(",") if r and r != COVERAGE_REASON])
            kept = kept.where(scored["overall"].notna(), kept.map(lambda r: [*r, COVERAGE_REASON]))
            new["eligibility_reasons"] = kept.map(",".join)
        new["model_score"] = model_score(scored["overall"], scored["eligible"], snap["sector"], config)
        out[d] = new
    return out


def base_eligible(snap: pd.DataFrame) -> pd.Series:
    """Eligibility before the model-dependent score-coverage test (history, liquidity, stale price,
    data quality): a variant with different weights can gain or lose ``insufficient_score_coverage``,
    so ``score_frame`` re-applies that test on the rescored overall."""
    if "eligibility_reasons" not in snap:
        return snap["eligible"]
    other = snap["eligibility_reasons"].fillna("").map(
        lambda s: [r for r in str(s).split(",") if r and r != COVERAGE_REASON])
    return other.map(len) == 0


def model_score(overall: pd.Series, eligible: pd.Series, sector: pd.Series, config: ScoringConfig) -> pd.Series:
    if config.rank_within != "sector":
        return overall
    ok = eligible.fillna(False).astype(bool) & overall.notna()
    # ties on the within-sector percentile fall back to the overall score, as in rank_scores
    return within_group_percentile(overall.where(ok), sector) * 100 + overall.where(ok) * 1e-6


def build(base_raw: dict, changes: list[str], model_version: str) -> ScoringConfig:
    return config_from_dict(variant_raw(base_raw, changes, model_version))
