"""Execution simulator under ``rules_v2`` (docs/plans/phase-4.6-corrected-backtests.md).

A copy of ``simulator.run_backtest`` with two corrections; that module is pinned by
``quant_baseline_v1`` and must not change. Same timing, costs and accounting. The differences:

  * position and sector limits hold together (``construction_v2``)
  * nothing is bought or sold without a price that day: a holding without one keeps its weight at a
    rebalance, is sold at its next price if it is no longer wanted, and is closed at its last price
    after DELIST_SESSIONS sessions in a row without one. Later prices are never consulted.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from backtesting.engine.simulator import BacktestResult, MarketData, rebalance_signal_dates
from backtesting.portfolio.construction import target_weights
from backtesting.portfolio.construction_v2 import target_weights_v2
from backtesting.portfolio.costs import CostModel
from backtesting.strategies.spec import StrategySpec, strategy_scores

DELIST_SESSIONS = 20


def run_backtest_v2(spec: StrategySpec, market: MarketData, panel: dict, cost_model: CostModel, start, end,
                 capital: float = 1e7, score_fn=None, regimes: pd.Series | None = None,
                 cash_rate: float = 0.0, *, joint_limits: bool = True, price_only_trades: bool = True,
                 delist_loss: float = 0.0) -> BacktestResult:
    """``panel``: {snapshot date (Timestamp): DataFrame indexed by instrument_id}.

    ``score_fn(snapshot, spec, date)`` overrides signal construction (walk-forward weights).
    ``regimes`` (signal date -> regime label) drives ``spec.portfolio.regime_exposure``; the label
    for a signal date uses only index data up to that date. Uninvested weight earns ``cash_rate``
    (annual, default 0 = conservative).

    ``joint_limits`` and ``price_only_trades`` switch corrections 2 and 3 on separately, only to show
    what each one does. ``delist_loss`` is the loss taken when a holding is closed as delisted.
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
    pending: set = set()        # unwanted holdings waiting for their next price
    no_price: dict = {}         # holding -> sessions in a row without a price

    def close_stint(iid, t, exit_cost):
        st = open_stints.pop(iid, None)
        if st:
            st["exit"], st["pnl"] = t, st["pnl"] - exit_cost
            stints_closed.append(st)

    def sell_all(iid, t, weights, nav, reason, loss=0.0):
        """Sell one holding at today's (or, for a delisting, its last) price; proceeds go to cash."""
        value = weights[iid] * nav * (1 - loss)
        c = cost_model.trade_cost("sell", value)
        lost = weights[iid] * nav * loss
        if iid in open_stints:
            open_stints[iid]["pnl"] -= lost
        trades.append({"trade_date": t, "instrument_id": iid, "side": "sell", "weight_before": weights[iid],
                       "weight_after": 0.0, "trade_value": value, "cost": c, "reason": reason})
        close_stint(iid, t, c)
        new_nav = nav - lost - c
        rest = weights.drop(iid)
        return (rest * (nav / (nav - lost)) if lost else rest), new_nav

    def close_untraded(t, weights, nav):
        """Correction 3: a sale needs a price. Unwanted holdings are sold at their first price after the
        rebalance; one without any price for DELIST_SESSIONS in a row is closed at its last price."""
        row = market.row_pos[t]
        for iid in list(weights.index):
            if market.traded_np[row, market.col_pos[iid]]:
                no_price.pop(iid, None)
                if iid in pending and t not in exec_for:
                    pending.discard(iid)
                    weights, nav = sell_all(iid, t, weights, nav, "delayed exit")
            else:
                no_price[iid] = no_price.get(iid, 0) + 1
                if no_price[iid] >= DELIST_SESSIONS:
                    weights, nav = sell_all(iid, t, weights, nav, "delisted", delist_loss)
                    no_price.pop(iid, None)
                    pending.discard(iid)
        return weights, nav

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

            # 2) holdings that stopped trading
            if price_only_trades:
                weights, nav = close_untraded(t, weights, nav)
            else:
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
            tradable = market.traded_np[market.row_pos[t], market.cols(elig.index)]
            held = weights.index[~market.traded_np[market.row_pos[t], market.cols(weights.index)]] \
                if price_only_trades and len(weights) else weights.index[:0]
            elig = elig[tradable | elig.index.isin(held)]      # a held stock without a price can still be wanted
            scores = score_fn(elig, spec, s) if score_fn else strategy_scores(elig, spec)
            adv_t, vol_t = row_series(adv_np, market.adv20, s), row_series(vol_np, market.vol, s)
            exposure = float(exposure_rule.get(regimes.get(s), 1.0)) if exposure_rule and regimes is not None else 1.0
            locked = weights.reindex(held)
            sec = elig["sector"] if "sector" in elig else market.sectors
            if len(held):
                extra = market.sectors.reindex(held.difference(sec.index))
                sec = pd.concat([sec, extra]) if len(extra) else sec
            vol_arg = vol_t.reindex(scores.index) if len(vol_t) else None
            adv_arg = adv_t if len(adv_t) else None
            if joint_limits or len(held):
                tgt, wanted, diag = target_weights_v2(
                    scores, weights.index, spec.portfolio, sec, vol_arg, adv_arg, nav, cost_model.max_participation,
                    locked / exposure if exposure > 0 else locked)
            else:
                tgt, diag = target_weights(scores, weights.index, spec.portfolio, sec, vol_arg, adv_arg, nav,
                                           cost_model.max_participation)
                wanted = held
            if exposure < 1.0:
                tgt = tgt * exposure
                notes.append(f"{s.date()}: {regimes.get(s)} regime, equity exposure {exposure:.0%}")
            if len(held):
                pending = set(held.difference(wanted))
                tgt = pd.concat([tgt, locked])                 # no price today: the weight stays as it is
                notes.append(f"{s.date()}: {len(held)} holding(s) without a price kept")
            else:
                pending = set()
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
