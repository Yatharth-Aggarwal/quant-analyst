"""Transaction-cost model (versioned YAML)."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class CostModel:
    version: str = "zero"
    brokerage_pct: float = 0.0
    brokerage_cap_inr: float | None = None
    stt_buy: float = 0.0
    stt_sell: float = 0.0
    exchange_txn: float = 0.0
    sebi_fee: float = 0.0
    stamp_duty_buy: float = 0.0
    gst: float = 0.0
    slippage_base_bps: float = 0.0
    impact_coefficient: float = 0.0
    max_slippage: float = 0.02
    max_participation: float | None = None

    @property
    def hash(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        return {**asdict(self), "hash": self.hash}

    def statutory(self, side: str, value: float) -> float:
        """Brokerage + taxes + exchange fees for one order of ``value`` INR."""
        if value <= 0:
            return 0.0
        brokerage = value * self.brokerage_pct
        if self.brokerage_cap_inr is not None:
            brokerage = min(brokerage, self.brokerage_cap_inr)
        exchange = value * self.exchange_txn
        sebi = value * self.sebi_fee
        gst = self.gst * (brokerage + exchange + sebi)
        if side == "buy":
            taxes = value * (self.stt_buy + self.stamp_duty_buy)
        else:
            taxes = value * self.stt_sell
        return brokerage + exchange + sebi + gst + taxes

    def slippage_rate(self, value: float, adv: float | None, daily_vol: float | None) -> float:
        base = self.slippage_base_bps / 1e4
        if self.impact_coefficient == 0:
            return base
        if not adv or adv <= 0 or daily_vol is None or not math.isfinite(daily_vol) or not math.isfinite(adv):
            return min(base + 0.005, self.max_slippage) if base else 0.0  # unknown liquidity: penalise
        return min(base + self.impact_coefficient * daily_vol * math.sqrt(value / adv), self.max_slippage)

    def trade_cost(self, side: str, value: float, adv: float | None = None, daily_vol: float | None = None) -> float:
        return self.statutory(side, value) + value * self.slippage_rate(value, adv, daily_vol)


ZERO_COSTS = CostModel()


def load_cost_model(name_or_path: str = "india_delivery_v1", config_dir: Path | None = None) -> CostModel:
    path = Path(name_or_path)
    if not path.suffix:
        if config_dir is None:
            from common.settings import get_settings

            config_dir = get_settings().config_dir
        path = Path(config_dir) / "costs" / f"{name_or_path}.yaml"
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return CostModel(**{k: v for k, v in raw.items() if k in CostModel.__dataclass_fields__})
