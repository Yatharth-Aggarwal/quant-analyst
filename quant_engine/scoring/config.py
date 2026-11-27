"""Scoring model configuration (versioned YAML -> dataclass + stable hash)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class FactorSpec:
    name: str
    group: str
    higher_is_better: bool


@dataclass(frozen=True)
class ScoringConfig:
    model_version: str
    weights: dict[str, float]
    factors: dict[str, FactorSpec]
    winsor_limits: tuple[float, float] = (0.01, 0.99)
    min_winsor_obs: int = 10
    min_group_size: int = 5
    min_subscore_coverage: float = 0.6
    min_weight_coverage: float = 0.5
    min_history_days: int = 252
    min_adv_value_inr: float = 5e7
    max_price_age_days: int = 7
    block_on_critical_issues: bool = True
    critical_issue_lookback_days: int = 30
    not_applicable_by_sector: dict[str, frozenset[str]] = field(default_factory=dict)
    rank_within: str | None = None       # None = rank on the overall score; "sector" = within-sector percentile
    raw: dict = field(default_factory=dict, compare=False, repr=False)

    @property
    def config_hash(self) -> str:
        canonical = json.dumps(self.raw, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]

    def factors_in(self, group: str) -> list[str]:
        return [f.name for f in self.factors.values() if f.group == group]

    def not_applicable_for(self, sector: str | None) -> frozenset[str]:
        return self.not_applicable_by_sector.get(sector or "", frozenset())


def config_from_dict(raw: dict) -> ScoringConfig:
    weights = {k: float(v) for k, v in raw["weights"].items()}
    total = sum(weights.values())
    if abs(total - 100) > 1e-6:
        raise ValueError(f"sub-score weights must sum to 100, got {total}")
    factors = {
        name: FactorSpec(name, spec["group"], spec.get("direction", "higher") == "higher")
        for name, spec in raw["factors"].items()
    }
    unknown = {f.group for f in factors.values()} - set(weights)
    if unknown:
        raise ValueError(f"factors reference groups without weights: {unknown}")

    na_by_sector: dict[str, frozenset[str]] = {}
    for rule in (raw.get("sector_overrides") or {}).values():
        for sector in rule.get("sectors", []):
            na_by_sector[sector] = frozenset(rule.get("not_applicable", [])) | na_by_sector.get(sector, frozenset())

    elig = raw.get("eligibility", {})
    rank_within = (raw.get("ranking") or {}).get("within")
    if rank_within not in (None, "sector"):
        raise ValueError(f"ranking.within must be 'sector' or absent, got {rank_within!r}")
    return ScoringConfig(
        model_version=raw["model_version"],
        weights={k: v / 100.0 for k, v in weights.items()},
        factors=factors,
        winsor_limits=tuple(raw.get("winsor_limits", (0.01, 0.99))),
        min_winsor_obs=int(raw.get("min_winsor_obs", 10)),
        min_group_size=int(raw.get("min_group_size", 5)),
        min_subscore_coverage=float(raw.get("min_subscore_coverage", 0.6)),
        min_weight_coverage=float(raw.get("min_weight_coverage", 0.5)),
        min_history_days=int(elig.get("min_history_days", 252)),
        min_adv_value_inr=float(elig.get("min_adv_value_inr", 5e7)),
        max_price_age_days=int(elig.get("max_price_age_days", 7)),
        block_on_critical_issues=bool(elig.get("block_on_critical_issues", True)),
        critical_issue_lookback_days=int(elig.get("critical_issue_lookback_days", 30)),
        not_applicable_by_sector=na_by_sector,
        rank_within=rank_within,
        raw=raw,
    )


def load_scoring_config(path_or_version: str | Path, config_dir: Path | None = None) -> ScoringConfig:
    path = Path(path_or_version)
    if not path.suffix:
        if config_dir is None:
            from common.settings import get_settings

            config_dir = get_settings().config_dir
        path = Path(config_dir) / "scoring" / f"{path_or_version}.yaml"
    with open(path, encoding="utf-8") as fh:
        return config_from_dict(yaml.safe_load(fh))
