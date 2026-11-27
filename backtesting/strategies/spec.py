"""Versioned strategy specifications and signal construction."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from quant_engine.ranking import screen
from quant_engine.scoring import SUBSCORES

DOC_WEIGHTS = {"quality": 25, "momentum": 20, "technical": 15, "growth": 15, "valuation": 10, "risk": 15}
FUNDAMENTAL_SUBSCORES = {"quality", "growth", "valuation"}


@dataclass(frozen=True)
class SignalSpec:
    type: str = "subscore"               # subscore | factor | composite | filter_only
    column: str | None = "overall"
    higher_is_better: bool = True
    weights: dict | str | None = None    # composite: dict, 'equal' or 'doc'
    sector_neutral: bool = False
    min_weight_coverage: float = 0.5


@dataclass(frozen=True)
class PortfolioSpec:
    top_n: int | None = 20               # None = hold every stock that passes (filter strategies)
    weighting: str = "equal"             # equal | inverse_vol
    buffer: float = 1.5                  # keep holdings while rank <= buffer * top_n
    max_position: float = 0.10
    max_sector_weight: float = 0.35
    regime_exposure: dict | None = None  # e.g. {"bearish": 0.5}: equity exposure by regime at the signal date


@dataclass(frozen=True)
class StrategySpec:
    name: str
    description: str = ""
    signal: SignalSpec = field(default_factory=SignalSpec)
    portfolio: PortfolioSpec = field(default_factory=PortfolioSpec)
    rebalance: str = "M"                 # W | M | Q
    filters: dict = field(default_factory=dict)
    requires_fundamentals: bool = False
    universe: str = "LIQUID_500"
    priority: int = 99
    role: str = "strategy"               # strategy | baseline

    def to_dict(self) -> dict:
        d = asdict(self)
        if d["portfolio"].get("regime_exposure") is None:   # keeps hashes of pre-overlay specs unchanged
            d["portfolio"].pop("regime_exposure", None)
        return d

    @property
    def hash(self) -> str:
        return hashlib.sha256(json.dumps(self.to_dict(), sort_keys=True, default=str).encode()).hexdigest()[:16]

    def variant(self, **overrides) -> StrategySpec:
        """Copy with overrides: rebalance=, top_n=, weighting=, name=."""
        port = self.portfolio
        p_over = {k: overrides.pop(k) for k in list(overrides) if k in PortfolioSpec.__dataclass_fields__}
        if p_over:
            port = replace(port, **p_over)
        sig_over = overrides.pop("signal", None)
        sig = replace(self.signal, **sig_over) if isinstance(sig_over, dict) else (sig_over or self.signal)
        return replace(self, portfolio=port, signal=sig, **overrides)

    @property
    def uses_fundamentals(self) -> bool:
        s = self.signal
        if self.filters or self.requires_fundamentals:
            return True
        if s.type == "subscore":
            return s.column in FUNDAMENTAL_SUBSCORES or s.column == "overall"
        if s.type == "composite":
            w = resolve_weights(s.weights)
            return any(w.get(g, 0) > 0 for g in FUNDAMENTAL_SUBSCORES)
        return False


def spec_from_dict(raw: dict) -> StrategySpec:
    raw = dict(raw)
    sig = SignalSpec(**raw.pop("signal", {}))
    port = PortfolioSpec(**raw.pop("portfolio", {}))
    return StrategySpec(signal=sig, portfolio=port, **raw)


def strategies_dir() -> Path:
    from common.settings import get_settings

    return get_settings().config_dir / "strategies"


def load_strategy(name: str, directory: Path | None = None) -> StrategySpec:
    path = (directory or strategies_dir()) / f"{name}.yaml"
    if not path.exists():
        raise KeyError(f"unknown strategy {name!r}; available: {[s.name for s in list_strategies(directory)]}")
    with open(path, encoding="utf-8") as fh:
        return spec_from_dict(yaml.safe_load(fh))


def list_strategies(directory: Path | None = None) -> list[StrategySpec]:
    d = directory or strategies_dir()
    specs = []
    for p in sorted(d.glob("*.yaml")):
        with open(p, encoding="utf-8") as fh:
            specs.append(spec_from_dict(yaml.safe_load(fh)))
    return sorted(specs, key=lambda s: (s.priority, s.name))


# ------------------------------------------------------------------ signals


def resolve_weights(weights: dict | str | None, subscores: list[str] = SUBSCORES) -> dict[str, float]:
    if weights is None or weights == "doc":
        w = DOC_WEIGHTS
    elif weights == "equal":
        w = {g: 1.0 for g in subscores}
    else:
        w = weights
    total = sum(float(v) for v in w.values() if v and v > 0)
    return {g: float(w.get(g, 0) or 0) / total for g in subscores} if total else {g: 0.0 for g in subscores}


def composite(panel: pd.DataFrame, weights: dict[str, float], min_weight_coverage: float = 0.5) -> pd.Series:
    """Weighted mean of available sub-scores, renormalised (same rule as the live score)."""
    cols = [g for g, w in weights.items() if w > 0 and g in panel]
    if not cols:
        return pd.Series(np.nan, index=panel.index)
    w = pd.Series({g: weights[g] for g in cols})
    present = panel[cols].notna()
    w_present = present.mul(w, axis=1).sum(axis=1)
    out = panel[cols].fillna(0).mul(w, axis=1).sum(axis=1) / w_present.replace(0, np.nan)
    return out.where(w_present / w.sum() >= min_weight_coverage)


def sector_neutralise(score: pd.Series, sectors: pd.Series) -> pd.Series:
    """Percentile of the score within its sector (unknown sectors pooled together)."""
    sec = sectors.reindex(score.index).fillna("Unknown")
    return score.groupby(sec).rank(pct=True).where(score.notna())


def strategy_scores(snapshot: pd.DataFrame, spec: StrategySpec) -> pd.Series:
    """Higher = more attractive. ``snapshot`` is one date of the panel (index instrument_id)."""
    sig = spec.signal
    table = snapshot
    if spec.filters:
        t = table.copy()
        t["not_applicable"] = t.get("not_applicable", pd.Series("", index=t.index)).fillna("").map(
            lambda s: set(s.split(",")) if s else set())
        table, _ = screen(t, spec.filters, eligible_only=False)
    if sig.type == "filter_only":
        score = pd.Series(1.0, index=table.index)
    elif sig.type == "composite":
        score = composite(table, resolve_weights(sig.weights), sig.min_weight_coverage)
    else:
        score = table[sig.column] if sig.column in table else pd.Series(np.nan, index=table.index)
        score = score if sig.higher_is_better else -score
    if sig.sector_neutral and "sector" in table:
        score = sector_neutralise(score, table["sector"])
    return score.dropna()
