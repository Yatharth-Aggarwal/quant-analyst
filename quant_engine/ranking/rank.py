"""Ranking and screening over scored universes."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


def rank_scores(overall: pd.Series, eligible: pd.Series, groups: pd.Series | None = None) -> pd.Series:
    """1 = best. Only eligible instruments with a score are ranked.

    With ``groups`` (e.g. sectors) the ranking basis is the mid-rank percentile of the score within
    its group, (rank - 0.5) / n, so every group contributes its best names and a one-member group
    sits at the neutral 0.5 rather than the top. Ties on the basis fall back to the overall score.
    """
    ok = eligible.reindex(overall.index).fillna(False).astype(bool) & overall.notna()
    if groups is None:
        return overall.where(ok).rank(ascending=False, method="min").astype("Int64")
    basis = within_group_percentile(overall.where(ok), groups)
    order = pd.DataFrame({"basis": basis, "overall": overall.where(ok)}).dropna()
    order = order.sort_values(["basis", "overall"], ascending=False)
    ranks = pd.Series(range(1, len(order) + 1), index=order.index, dtype="float64")
    return ranks.reindex(overall.index).astype("Int64")


def within_group_percentile(score: pd.Series, groups: pd.Series) -> pd.Series:
    """Mid-rank percentile (rank - 0.5) / n of ``score`` within each group (unknown groups pooled)."""
    g = groups.reindex(score.index).fillna("Unknown")
    valid = score.notna()
    r = score[valid].groupby(g[valid]).rank(method="average")
    n = score[valid].groupby(g[valid]).transform("count")
    return ((r - 0.5) / n).reindex(score.index)


@dataclass(frozen=True)
class FilterSpec:
    field: str
    op: str          # '>=' | '<='
    scale: float     # multiply user value by this to get the stored unit


# User-facing units: market cap in INR crore, ratios/growth in percent, scores 0-100.
FILTERS: dict[str, FilterSpec] = {
    "min_market_cap": FilterSpec("market_cap_cr", ">=", 1.0),
    "max_market_cap": FilterSpec("market_cap_cr", "<=", 1.0),
    "min_roe": FilterSpec("roe", ">=", 0.01),
    "min_roce": FilterSpec("roce", ">=", 0.01),
    "min_operating_margin": FilterSpec("operating_margin", ">=", 0.01),
    "min_revenue_growth": FilterSpec("revenue_cagr_3y", ">=", 0.01),
    "min_profit_growth": FilterSpec("profit_cagr_3y", ">=", 0.01),
    "max_debt_to_equity": FilterSpec("debt_to_equity", "<=", 1.0),
    "min_interest_coverage": FilterSpec("interest_coverage", ">=", 1.0),
    "max_pe": FilterSpec("pe", "<=", 1.0),
    "max_pb": FilterSpec("pb", "<=", 1.0),
    "max_volatility": FilterSpec("volatility_1y", "<=", 0.01),
    "min_return_6m": FilterSpec("ret_6m", ">=", 0.01),
    "min_adv_value_cr": FilterSpec("adv_value_20", ">=", 1e7),
    "min_quant_score": FilterSpec("overall", ">=", 1.0),
    "min_quality_score": FilterSpec("quality", ">=", 1.0),
    "min_growth_score": FilterSpec("growth", ">=", 1.0),
    "min_momentum_score": FilterSpec("momentum", ">=", 1.0),
    "min_technical_score": FilterSpec("technical", ">=", 1.0),
    "min_valuation_score": FilterSpec("valuation", ">=", 1.0),
    "min_risk_score": FilterSpec("risk", ">=", 1.0),
}


def screen(table: pd.DataFrame, filters: dict, sectors: list[str] | None = None,
           sort_by: str = "overall", descending: bool = True,
           eligible_only: bool = True, limit: int | None = None) -> tuple[pd.DataFrame, dict]:
    """Apply user filters to a per-instrument table (scores + raw factor values).

    ``table`` may carry a ``not_applicable`` column (set of factor names); a filter on a
    factor that is N/A for that instrument (e.g. D/E for a bank) is treated as passed.
    A filter on a metric that is merely *missing* fails, and is counted in the report.
    """
    unknown = set(filters) - set(FILTERS)
    if unknown:
        raise ValueError(f"unknown filters: {sorted(unknown)}")
    mask = pd.Series(True, index=table.index)
    report = {"excluded_by_filter": {}, "excluded_missing_metric": {}}

    if eligible_only and "eligible" in table:
        mask &= table["eligible"].fillna(False).astype(bool)
        report["excluded_ineligible"] = int((~table["eligible"].fillna(False).astype(bool)).sum())
    if sectors:
        in_sector = table["sector"].isin(sectors)
        report["excluded_by_sector"] = int((~in_sector & mask).sum())
        mask &= in_sector

    na_sets = table["not_applicable"] if "not_applicable" in table else pd.Series([set()] * len(table),
                                                                                  index=table.index)
    for name, value in filters.items():
        if value is None:
            continue
        spec = FILTERS[name]
        if spec.field not in table:
            col = pd.Series(float("nan"), index=table.index)
        else:
            col = pd.to_numeric(table[spec.field], errors="coerce")
        threshold = float(value) * spec.scale
        passed = col >= threshold if spec.op == ">=" else col <= threshold
        not_applicable = na_sets.map(lambda s, f=spec.field: f in (s or ()))
        missing = col.isna() & ~not_applicable
        passed = passed | not_applicable
        report["excluded_missing_metric"][name] = int((missing & mask).sum())
        report["excluded_by_filter"][name] = int((~passed & ~missing & mask).sum())
        mask &= passed

    out = table[mask]
    if sort_by in out:
        out = out.sort_values(sort_by, ascending=not descending, na_position="last")
    if limit:
        out = out.head(limit)
    report["matched"] = int(mask.sum())
    return out, report
