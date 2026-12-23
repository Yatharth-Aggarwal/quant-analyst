"""Corrected backtests against quant_baseline_v1 (docs/plans/phase-4.6-corrected-backtests.md).

    python -m workers.jobs.corrected_study        # writes data/logs/corrected_study.json

Runs on the frozen market inputs of quant_baseline_v1. Saves nothing to the database. Every corrected
run is audited (limits, funds, trades without a price) and any violation stops the study.
"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from backtesting.research import factor_ic as fic
from common.settings import PROJECT_ROOT
from quant_engine.universe import is_ordinary_share
from workers.jobs import baseline_jobs as B
from workers.jobs.backtest_jobs import ResearchContext, run_strategy
from workers.jobs.history_jobs import CORRECTED_UNIVERSE

log = logging.getLogger(__name__)
OLD = "LIQUID_500"
CASES = {   # name: (universe, rules, options)
    "old": (OLD, "rules_v1", None),
    "funds_only": (CORRECTED_UNIVERSE, "rules_v1", None),
    "limits_only": (OLD, "rules_v2", {"joint_limits": True, "price_only_trades": False}),
    "prices_only": (OLD, "rules_v2", {"joint_limits": False, "price_only_trades": True}),
    "corrected": (CORRECTED_UNIVERSE, "rules_v2", None),
    "corrected_delist_loss_30": (CORRECTED_UNIVERSE, "rules_v2", {"delist_loss": 0.3}),
}
GRID = [(rb, n, w) for rb in ("M", "Q") for n in (10, 20, 30, 50) for w in ("equal", "inverse_vol")]
KEEP = [*B.HEADLINE, "avg_holdings"]


def _yearly(nav: pd.Series) -> dict:
    ends = nav.groupby(nav.index.year).last()
    prev = ends.shift(1).fillna(nav.iloc[0])
    return {int(y): float(ends[y] / prev[y] - 1) for y in ends.index}


def audit(res: dict, ctx, spec, isin: dict) -> dict:
    """Required check 4: counts of what the corrected rules forbid."""
    r, m, p = res["result"], ctx.market, spec.portfolio
    traded = lambda d, i: bool(m.traded_np[m.row_pos[d], m.col_pos[i]])  # noqa: E731
    t, h = r.trades, r.holdings
    nxt = {s: m.sessions[m.sessions > s][0] for s in h["rebalance_date"].unique()}
    set_today = pd.Series([traded(nxt[d], i) for d, i in zip(h["rebalance_date"], h["instrument_id"], strict=True)],
                          index=h.index)          # a holding without a price keeps whatever weight it had
    sec = h["sector"].where(h["sector"].notna(), "Unknown")
    clean = h[~h["rebalance_date"].isin(h.loc[~set_today, "rebalance_date"])]
    sector_w = clean.groupby(["rebalance_date", sec.loc[clean.index]])["target_weight"].sum()
    no_price = [not traded(d, i) for d, i in zip(t["trade_date"], t["instrument_id"], strict=True)]
    return {"over_position_limit": int((h.loc[set_today, "target_weight"] > p.max_position + 1e-9).sum()),
            "over_sector_limit": int((sector_w > p.max_sector_weight + 1e-9).sum()),
            "fund_holdings": int(sum(not is_ordinary_share(isin.get(i)) for i in h["instrument_id"])),
            "trades_without_price": int(sum(x and why != "delisted" for x, why in zip(no_price, t["reason"], strict=True))),
            "delisted_closures": int((t["reason"] == "delisted").sum()),
            "delayed_exits": int((t["reason"] == "delayed exit").sum()),
            "max_position": float(h["target_weight"].max())}


def _record(res: dict) -> dict:
    return {**{k: res["metrics"].get(k) for k in KEEP}, "yearly": _yearly(res["result"].nav),
            "benchmark": res["benchmark"]}


def model_block(model: str) -> dict:
    """All runs of one scoring model (one process per model)."""
    from sqlalchemy import text

    from database.session import session_scope

    defn = B.load_definition("quant_baseline_v2")
    w, cost, cap = defn["window"], defn["cost_model"], float(defn["capital"])
    market = B.market_from_inputs(B.load_frozen_inputs(B.inputs_dir("quant_baseline_v1")))
    ctx = {u: ResearchContext(model, w["start"], w["snapshot_end"], market=market, universe=u)
           for u in (OLD, CORRECTED_UNIVERSE)}
    with session_scope() as s:
        isin = dict(s.execute(text("select id, isin from instruments")).all())
    starts = {"long": w["start"], "fundamental": w["fundamental_start"]}

    def run(spec, case, window):
        u, rules, opt = CASES[case]
        return run_strategy(spec, start=starts[window], end=w["session_end"], cost=cost, capital=cap, save=False,
                            ctx=ctx[u], cash_rate=0.0, rules=rules, rule_options=opt)

    out: dict = {"model": model, "strategies": {}, "grid": [], "ic": {}, "engine_parity": {}, "audit": []}
    for e in (x for x in defn["strategies"] if x["model"] == model):
        spec = B.strategy_spec(e)
        out["strategies"][e["id"]] = {}
        for window in starts:
            rec = {}
            for case in CASES:
                r = run(spec, case, window)
                rec[case] = _record(r)
                if case.startswith("corrected") or case == "old":
                    a = audit(r, ctx[CASES[case][0]], spec, isin)
                    out["audit"].append({"strategy": e["id"], "window": window, "case": case, **a})
                if case == "old":
                    base_nav = r["result"].nav
            # required check 3: the new engine with both corrections off is the old engine
            same = run_strategy(spec, start=starts[window], end=w["session_end"], cost=cost, capital=cap, save=False,
                                ctx=ctx[OLD], rules="rules_v2",
                                rule_options={"joint_limits": False, "price_only_trades": False})["result"].nav
            out["engine_parity"][f"{e['id']} {window}"] = float((same / base_nav - 1).abs().max())
            out["strategies"][e["id"]][window] = rec
            log.info("%s %s done", e["id"], window)
    base = B.strategy_spec(next(x for x in defn["strategies"] if x["model"] == model))
    for window in starts:
        for rb, n, wt in GRID:
            spec = base.variant(rebalance=rb, top_n=n, weighting=wt)
            for case in ("old", "corrected"):
                r = run(spec, case, window)
                out["grid"].append({"window": window, "case": case, "rebalance": rb, "top_n": n, "weighting": wt,
                                    **{k: r["metrics"].get(k) for k in ("cagr", "sharpe", "max_drawdown", "information_ratio")}})
                if case == "corrected":
                    out["audit"].append({"strategy": f"grid {rb}/{n}/{wt}", "window": window, "case": case,
                                         **audit(r, ctx[CORRECTED_UNIVERSE], spec, isin)})
        log.info("%s grid %s done", model, window)
    for u, c in ctx.items():
        for d in c.panel.values():
            d["rank_score"] = -d["rank"]
        for hz in (21, 63):
            ic = fic.rank_ic(c.panel, fic.forward_returns(market.tr, c.dates, hz), ["overall", "rank_score"])
            out["ic"][f"{u} {hz}"] = fic.summarize_ic(ic, hz).reset_index().to_dict(orient="records")
    return out


def study() -> dict:
    t0 = time.monotonic()
    with ProcessPoolExecutor(max_workers=2) as pool:
        blocks = list(pool.map(model_block, ["multi_factor_v1", "multi_factor_v2"]))
    out = {"plan": "docs/plans/phase-4.6-corrected-backtests.md", "models": {b["model"]: b for b in blocks}}
    forbidden = ("over_position_limit", "over_sector_limit", "fund_holdings", "trades_without_price")
    out["violations"] = [a for b in blocks for a in b["audit"]
                         if a["case"] != "old" and any(a[k] for k in forbidden)]
    out["max_engine_difference"] = max(v for b in blocks for v in b["engine_parity"].values())
    med = {}
    for b in blocks:
        for window in ("long", "fundamental"):
            for case in ("old", "corrected"):
                med[f"{b['model']} {window} {case}"] = float(np.median(
                    [g["information_ratio"] for g in b["grid"] if g["window"] == window and g["case"] == case]))
    out["grid_median_ir"] = med
    out["seconds"] = round(time.monotonic() - t0)
    path = PROJECT_ROOT / "data" / "logs" / "corrected_study.json"
    path.write_text(json.dumps(B.canon(out), indent=1) + "\n", encoding="utf-8", newline="\n")
    if out["violations"] or out["max_engine_difference"] > 1e-9:
        raise RuntimeError(f"checks failed: {len(out['violations'])} violations, engine difference "
                           f"{out['max_engine_difference']:.2e}; see {path}")
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(processName)s %(message)s")
    r = study()
    print(json.dumps({"grid_median_ir": r["grid_median_ir"], "engine": r["max_engine_difference"],
                      "seconds": r["seconds"]}, indent=1))
