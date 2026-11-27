"""Daily execution simulator (weight-based, total-return prices).

Timing (no look-ahead):
  * a signal is formed from the snapshot dated s (scores use data up to close of s)
  * trades execute at the close of the NEXT session after s
  * returns on day t accrue to the weights held at the close of t-1

Costs: statutory charges + slippage per order, deducted from NAV at execution.
Delisting: a holding whose price series has ended is sold at its last price.
Suspension: a missing price inside a live series is carried forward (zero return).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from backtesting.portfolio.construction import target_weights
from backtesting.portfolio.costs import CostModel
from backtesting.strategies.spec import StrategySpec, strategy_scores


@dataclass
class MarketData:
    """Wide (session x instrument_id) matrices for the whole backtest period."""

    tr: pd.DataFrame            # total-return price index (CA + dividend adjusted); NaN = no trade
    adv20: pd.DataFrame         # 20-session average traded value (INR)
    vol: pd.DataFrame           # 60-session daily return volatility
    sectors: pd.Series          # instrument_id -> sector
    benchmarks: dict[str, pd.Series] = field(default_factory=dict)
    benchmark_types: dict[str, str] = field(default_factory=dict)  # code -> 'TRI' | 'price'

    def __post_init__(self):
        self.returns = self.tr.ffill().pct_change(fill_method=None)
        self.last_valid = self.tr.apply(lambda c: c.last_valid_index())
        # positional arrays for the simulator's hot path (label lookups on wide frames are slow)
        self.ret_np = np.nan_to_num(self.returns.to_numpy(dtype=float), nan=0.0)
        self.traded_np = self.tr.notna().to_numpy()
        self.col_pos = {c: j for j, c in enumerate(self.tr.columns)}
        self.row_pos = {t: i for i, t in enumerate(self.tr.index)}
        self.last_valid_map = {k: v for k, v in self.last_valid.items() if pd.notna(v)}

    def cols(self, ids) -> np.ndarray:
        return np.fromiter((self.col_pos[i] for i in ids), dtype=np.int64, count=len(ids))

    @property
    def sessions(self) -> pd.DatetimeIndex:
        return self.tr.index


@dataclass
class BacktestResult:
    spec: StrategySpec
    nav: pd.Series
    cash: pd.Series
    n_holdings: pd.Series
    turnover: pd.Series            # one-way turnover per execution date
    costs: pd.Series               # INR costs per execution date
    trades: pd.DataFrame
    holdings: pd.DataFrame
    stints: pd.DataFrame
    signal_dates: list
    notes: list = field(default_factory=list)


def rebalance_signal_dates(snapshot_dates: list, freq: str, invest_at_start: bool = False) -> list:
    """Last snapshot of each period. With ``invest_at_start`` the first snapshot is also a signal,
    so a backtest is invested from its first available date instead of sitting in cash until the
    first period end (which made results depend on where the start fell within the month)."""
    s = pd.Series(pd.to_datetime(sorted(snapshot_dates)))
    if s.empty or freq == "W":
        return list(s)
    out = list(s.groupby(s.dt.to_period(freq)).max())
    if invest_at_start and s.iloc[0] < out[0]:
        out.insert(0, s.iloc[0])
    return out


def run_backtest(spec: StrategySpec, market: MarketData, panel: dict, cost_model: CostModel, start, end,
                 capital: float = 1e7, score_fn=None, regimes: pd.Series | None = None,
                 cash_rate: float = 0.0) -> BacktestResult:
    """``panel``: {snapshot date (Timestamp): DataFrame indexed by instrument_id}.

    ``score_fn(snapshot, spec, date)`` overrides signal construction (walk-forward weights).
    ``regimes`` (signal date -> regime label) drives ``spec.portfolio.regime_exposure``; the label
    for a signal date uses only index data up to that date. Uninvested weight earns ``cash_rate``
    (annual, default 0 = conservative).
    """
    exposure_rule = spec.portfolio.regime_exposure or {}
    cash_daily = (1 + cash_rate) ** (1 / 252) - 1 if cash_rate else 0.0
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    sessions = market.sessions[(market.sessions >= start) & (market.sessions <= end)]
    signals = rebalance_signal_dates([d for d in panel if start <= d <= end], spec.rebalance, invest_at_start=True)
    exec_for = {}
    for s in signals:
        nxt = sessions[sessions > s]
        if len(nxt):
            exec_for.setdefault(nxt[0], s)

    weights = pd.Series(dtype=float)
    nav = capital
    adv_np, vol_np = market.adv20.to_numpy(), market.vol.to_numpy()
    same_shape = market.adv20.index.equals(market.tr.index) and market.adv20.columns.equals(market.tr.columns)

    def row_series(arr, frame, t):
        i = market.row_pos.get(t)
        if i is None:
            return pd.Series(dtype=float)
        if same_shape:
            return pd.Series(arr[i], index=frame.columns)
        return frame.loc[t] if t in frame.index else pd.Series(dtype=float)
    navs, cash_w, n_hold = {}, {}, {}
    turnover, costs = {}, {}
    trades, holdings, stints_closed = [], [], []
    open_stints: dict = {}
    notes: list = []

    def close_stint(iid, t, exit_cost):
        st = open_stints.pop(iid, None)
        if st:
            st["exit"], st["pnl"] = t, st["pnl"] - exit_cost
            stints_closed.append(st)

    for t in sessions:
        # 1) mark to market (an all-cash book only earns the cash rate)
        if weights.empty and cash_daily and navs:
            nav *= 1 + cash_daily
        if not weights.empty:
            ids = weights.index
            w = weights.to_numpy()
            r = market.ret_np[market.row_pos[t], market.cols(ids)]
            contrib = w * r
            port_r = float(contrib.sum()) + max(0.0, 1.0 - float(w.sum())) * cash_daily
            for iid, pnl in zip(ids, contrib * nav, strict=True):
                st = open_stints.get(iid)
                if st is not None:
                    st["pnl"] += pnl
            nav *= 1 + port_r
            weights = pd.Series(w * (1 + r) / (1 + port_r), index=ids)

            # 2) delistings: series ended before t -> sold at last price
            ended = [i for i in ids if i in market.last_valid_map and market.last_valid_map[i] < t]
            for iid in ended:
                value = weights[iid] * nav
                c = cost_model.trade_cost("sell", value)
                nav -= c
                trades.append({"trade_date": t, "instrument_id": iid, "side": "sell",
                               "weight_before": weights[iid], "weight_after": 0.0, "trade_value": value,
                               "cost": c, "reason": "delisted"})
                close_stint(iid, t, c)
                weights = weights.drop(iid)

        # 3) rebalance at today's close if a signal was formed on the previous session
        if t in exec_for:
            s = exec_for[t]
            snap = panel[s]
            elig = snap[snap["eligible"].fillna(False).astype(bool)] if "eligible" in snap else snap
            # must be tradable today (price exists)
            elig = elig[elig.index.isin(market.col_pos.keys())]
            elig = elig[market.traded_np[market.row_pos[t], market.cols(elig.index)]]
            scores = score_fn(elig, spec, s) if score_fn else strategy_scores(elig, spec)
            adv_t, vol_t = row_series(adv_np, market.adv20, s), row_series(vol_np, market.vol, s)
            tgt, diag = target_weights(scores, weights.index, spec.portfolio,
                                       elig["sector"] if "sector" in elig else market.sectors,
                                       vol_t.reindex(scores.index) if len(vol_t) else None,
                                       adv_t if len(adv_t) else None, nav, cost_model.max_participation)
            if exposure_rule and regimes is not None:
                exposure = float(exposure_rule.get(regimes.get(s), 1.0))
                if exposure < 1.0:
                    tgt = tgt * exposure
                    notes.append(f"{s.date()}: {regimes.get(s)} regime, equity exposure {exposure:.0%}")
            all_ids = weights.index.union(tgt.index)
            before = weights.reindex(all_ids).fillna(0.0)
            after = tgt.reindex(all_ids).fillna(0.0)
            delta = after - before
            total_cost = 0.0
            for iid, d in delta.items():
                if abs(d) < 1e-9:
                    continue
                value = abs(d) * nav
                side = "buy" if d > 0 else "sell"
                c = cost_model.trade_cost(side, value, adv_t.get(iid), vol_t.get(iid))
                total_cost += c
                trades.append({"trade_date": t, "instrument_id": iid, "side": side, "weight_before": before[iid],
                               "weight_after": after[iid], "trade_value": value, "cost": c,
                               "reason": "rebalance"})
                if side == "buy" and iid not in open_stints:
                    open_stints[iid] = {"instrument_id": iid, "entry": t, "pnl": -c}
                elif side == "buy":
                    open_stints[iid]["pnl"] -= c
                elif after[iid] == 0:
                    close_stint(iid, t, c)
                else:
                    open_stints[iid]["pnl"] -= c
            nav -= total_cost
            weights = after[after > 0]
            turnover[t] = float(delta.abs().sum() / 2)
            costs[t] = total_cost
            ranks = scores.rank(ascending=False, method="first")
            for iid, w in weights.items():
                holdings.append({"rebalance_date": s, "instrument_id": iid, "target_weight": float(w),
                                 "score": float(scores.get(iid, np.nan)),
                                 "rank": int(ranks[iid]) if iid in ranks.index else None,
                                 "sector": (elig["sector"].get(iid) if "sector" in elig else None)})
            if diag["selected"] == 0:
                notes.append(f"{s.date()}: no eligible candidates")

        navs[t] = nav
        cash_w[t] = float(max(0.0, 1 - weights.sum()))
        n_hold[t] = int(len(weights))

    for iid in list(open_stints):
        st = open_stints.pop(iid)
        st["exit"], st["open"] = None, True
        stints_closed.append(st)

    return BacktestResult(
        spec=spec, nav=pd.Series(navs, dtype=float), cash=pd.Series(cash_w, dtype=float),
        n_holdings=pd.Series(n_hold, dtype=int), turnover=pd.Series(turnover, dtype=float),
        costs=pd.Series(costs, dtype=float), trades=pd.DataFrame(trades), holdings=pd.DataFrame(holdings),
        stints=pd.DataFrame(stints_closed), signal_dates=list(exec_for.values()), notes=notes,
    )
