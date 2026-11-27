"""Pre-registered multi_factor_v2 study (docs/plans/multi-factor-v2.md).

    python -m workers.jobs.v2_study            # ~20-30 min; writes data/logs/v2_study.json

Every variant is evaluated with the same backtest settings and IC tests, the decision rule is
applied mechanically, and the combined v2 is then built from the adopted changes only and
tested against v1 and the baselines. Nothing is tuned on the results.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import date

import numpy as np
import pandas as pd
import yaml

from backtesting.research import factor_ic as fic
from backtesting.research import variants as V
from backtesting.strategies.spec import PortfolioSpec, SignalSpec, StrategySpec
from common.settings import PROJECT_ROOT
from database.repositories import backtests as bt_repo
from database.session import session_scope
from quant_engine.scoring import SUBSCORES
from workers.jobs.backtest_jobs import (
    fundamental_window_start,
    get_context,
    headline,
    run_strategy,
    walk_forward,
)

log = logging.getLogger(__name__)
STAMP = f"{date.today():%Y%m%d}"
YEARS = list(range(2018, 2027))
GRID = [(rb, n, w) for rb in ("M", "Q") for n in (10, 20, 30, 50) for w in ("equal", "inverse_vol")]


def spec_for(name: str, overlay: dict | None = None, rebalance: str = "M", top_n: int = 20,
             weighting: str = "equal") -> StrategySpec:
    return StrategySpec(name=name, signal=SignalSpec("subscore", column="model_score"), rebalance=rebalance,
                        requires_fundamentals=True,
                        portfolio=PortfolioSpec(top_n=top_n, weighting=weighting, regime_exposure=overlay))


def yearly_returns(nav: pd.Series) -> dict[int, float]:
    nav = nav.dropna()
    ends = nav.groupby(nav.index.year).last()
    out = {}
    for y in YEARS:
        if y in ends.index:
            prev = ends.get(y - 1, nav.iloc[0])
            out[y] = float(ends[y] / prev - 1)
    return out


def ic_block(ctx, fwd: dict, columns: list[str], start=None) -> dict:
    out = {}
    for h, f in fwd.items():
        panel = {d: p for d, p in ctx.panel.items() if start is None or d >= start}
        ic = fic.rank_ic(panel, f.loc[f.index.isin(panel.keys())], columns)
        s = fic.summarize_ic(ic, h)
        out[str(h)] = {
            "summary": s.round(4).reset_index().to_dict(orient="records"),
            "by_regime": fic.ic_by_group(ic, ctx.regimes).round(4).to_dict(orient="index"),
            "series": ic,   # dropped before writing JSON
        }
    return out


def t_of(block: dict, h: int, col: str) -> float:
    for r in block[str(h)]["summary"]:
        if r["column"] == col:
            return float(r["t_stat"])
    return float("nan")


def mean_of(block: dict, h: int, col: str) -> float:
    for r in block[str(h)]["summary"]:
        if r["column"] == col:
            return float(r["mean_ic"])
    return float("nan")


def evaluate(ctx, key: str, windows: dict, overlay: dict | None = None, cash_rate: float = 0.0,
             experiment: str | None = None) -> dict:
    out = {}
    for wname, start in windows.items():
        r = run_strategy(spec_for(f"v2study_{key}", overlay), start=start.date(), ctx=ctx, cash_rate=cash_rate,
                         experiment=f"{experiment or 'v2study_' + STAMP}_{wname}")
        m = r["metrics"]
        out[wname] = {**headline(r), "run_id": r.get("run_id"), "by_regime": m.get("by_regime"),
                      "yearly": yearly_returns(r["result"].nav),
                      "bench_yearly": yearly_returns(r["benchmark_nav"]) if r["benchmark_nav"] is not None else {}}
    return out


def decide_structural(cand: dict, base: dict, ic_c: dict, ic_b: dict) -> dict:
    lc, lb = cand["long"], base["long"]
    beats = sum(1 for y in YEARS if y in lc["yearly"] and y in lb["yearly"] and lc["yearly"][y] > lb["yearly"][y])
    checks = {
        "ir_not_lower": (lc["information_ratio"] or -9) >= (lb["information_ratio"] or -9),
        "ic63_t_within_0.5": t_of(ic_c, 63, "overall") >= t_of(ic_b, 63, "overall") - 0.5,
        "beats_v1_in_5_of_9_years": beats >= 5,
    }
    return {"adopt": all(checks.values()), "checks": checks, "years_beaten": beats,
            "ir": lc["information_ratio"], "ir_v1": lb["information_ratio"],
            "ic63_t": t_of(ic_c, 63, "overall"), "ic63_t_v1": t_of(ic_b, 63, "overall")}


def halves_positive(series: pd.Series) -> bool:
    s = series.dropna()
    if len(s) < 8:
        return False
    mid = len(s) // 2
    return bool(s.iloc[:mid].mean() > 0 and s.iloc[mid:].mean() > 0)


def decide_quality(ic_v1: dict, ic_q2: dict) -> dict:
    q2_t21, q2_t63 = t_of(ic_q2, 21, "quality"), t_of(ic_q2, 63, "quality")
    q2_m21, q2_m63 = mean_of(ic_q2, 21, "quality"), mean_of(ic_q2, 63, "quality")
    q2_halves = halves_positive(ic_q2["21"]["series"]["quality"]) and halves_positive(ic_q2["63"]["series"]["quality"])
    q2_ok = q2_m21 > 0 and q2_m63 > 0 and q2_t21 >= 2 and q2_t63 >= 2 and q2_halves
    v1_t21, v1_t63 = t_of(ic_v1, 21, "quality"), t_of(ic_v1, 63, "quality")
    v1_m21, v1_m63 = mean_of(ic_v1, 21, "quality"), mean_of(ic_v1, 63, "quality")
    v1_sig_pos = (v1_m21 > 0 and v1_t21 >= 2) and (v1_m63 > 0 and v1_t63 >= 2)
    choice = "Q2" if q2_ok else ("Q1" if not v1_sig_pos else None)
    return {"choice": choice, "q2": {"t21": q2_t21, "t63": q2_t63, "mean21": q2_m21, "mean63": q2_m63,
                                      "both_halves_positive": q2_halves, "passes": q2_ok},
            "v1_quality": {"t21": v1_t21, "t63": v1_t63, "mean21": v1_m21, "mean63": v1_m63,
                           "significantly_positive": v1_sig_pos},
            "exploratory": True}


def decide_overlay(b0: dict, base: dict) -> dict:
    lc, lb = b0["long"], base["long"]
    checks = {
        "max_dd_improves_5pp": (lc["max_drawdown"] - lb["max_drawdown"]) >= 0.05,
        "cagr_cost_le_1.5pp": (lb["cagr"] - lc["cagr"]) <= 0.015,
        "sharpe_not_lower": lc["sharpe"] >= lb["sharpe"],
    }
    return {"adopt": all(checks.values()), "checks": checks,
            "max_dd": lc["max_drawdown"], "max_dd_v1": lb["max_drawdown"], "cagr": lc["cagr"], "cagr_v1": lb["cagr"],
            "sharpe": lc["sharpe"], "sharpe_v1": lb["sharpe"]}


def grid(ctx, key: str, windows: dict, overlay: dict | None) -> list[dict]:
    rows = []
    for wname, start in windows.items():
        for rb, n, w in GRID:
            r = run_strategy(spec_for(f"v2study_{key}", overlay, rb, n, w), start=start.date(), ctx=ctx,
                             experiment=f"v2study_{STAMP}_grid_{wname}")
            rows.append({"window": wname, "rebalance": rb, "top_n": n, "weighting": w, **headline(r)})
    return rows


def clean(obj):
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items() if k != "series"}
    if isinstance(obj, list | tuple):
        return [clean(v) for v in obj]
    if isinstance(obj, float | np.floating):
        return None if not np.isfinite(obj) else round(float(obj), 6)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, pd.Timestamp | date):
        return obj.isoformat()[:10]
    return obj


def study(save: bool = True) -> dict:
    t0 = time.monotonic()
    ctx = get_context("multi_factor_v1")
    base_raw = ctx.config.raw
    windows = {"long": ctx.dates[0], "fundamental": fundamental_window_start(ctx)}
    fwd = {h: fic.forward_returns(ctx.market.tr, ctx.dates, h) for h in (21, 63)}
    cols = ["overall", "model_score", *SUBSCORES]
    out: dict = {"stamp": STAMP, "windows": {k: v.date().isoformat() for k, v in windows.items()},
                 "pre_registration": "docs/plans/multi-factor-v2.md (commit 3874208)", "variants": {}}

    ctxs, ics = {}, {}
    for key, changes in {"v1": [], "S": ["S"], "T": ["T"], "Q1": ["Q1"], "Q2": ["Q2"]}.items():
        cfg = V.build(base_raw, changes, f"v2study_{key}")
        panel = V.rescore_panel(ctx.panel, cfg)
        vctx = ctx.with_panel(panel, cfg, key)
        if key == "v1":   # identity guard: rescoring v1 must reproduce the stored scores
            d = max(float(np.nanmax(np.abs(panel[t]["overall"] - ctx.panel[t]["overall"]))) for t in list(panel)[::50])
            out["identity_max_abs_diff"] = d
            assert d < 1e-9, f"v1 rescoring drifted by {d}"
        ctxs[key] = vctx
        ics[key] = {"full": ic_block(vctx, fwd, cols), "fundamental": ic_block(vctx, fwd, cols, windows["fundamental"])}
        out["variants"][key] = {"changes": changes, "description": [V.CHANGES[c][0] for c in changes],
                                "config_hash": cfg.config_hash, "weights": cfg.weights,
                                "backtest": evaluate(vctx, key, windows), "ic": ics[key]}
        log.info("variant %s done (%.0fs)", key, time.monotonic() - t0)

    for cr in V.CASH_RATES:
        key = f"B_cash{int(cr * 1000)}"
        out["variants"][key] = {"changes": ["B"], "description": [f"bear overlay {V.BEAR_EXPOSURE}, cash {cr:.1%}"],
                                "backtest": evaluate(ctxs["v1"], key, windows, V.BEAR_EXPOSURE, cr)}

    v = out["variants"]
    decisions = {
        "S": decide_structural(v["S"]["backtest"], v["v1"]["backtest"], ics["S"]["full"], ics["v1"]["full"]),
        "T": decide_structural(v["T"]["backtest"], v["v1"]["backtest"], ics["T"]["full"], ics["v1"]["full"]),
        "quality": decide_quality(ics["v1"]["fundamental"], ics["Q2"]["fundamental"]),
        "B": decide_overlay(v["B_cash0"]["backtest"], v["v1"]["backtest"]),
    }
    adopted = [k for k in ("S", "T") if decisions[k]["adopt"]]
    if decisions["quality"]["choice"]:
        adopted.append(decisions["quality"]["choice"])
    overlay = V.BEAR_EXPOSURE if decisions["B"]["adopt"] else None
    out["decisions"], out["adopted_score_changes"], out["adopted_overlay"] = decisions, adopted, overlay

    # ---- combined v2
    v2_raw = V.variant_raw(base_raw, adopted, "multi_factor_v2")
    v2_cfg = V.build(base_raw, adopted, "multi_factor_v2")
    v2_ctx = ctx.with_panel(V.rescore_panel(ctx.panel, v2_cfg), v2_cfg, "v2")
    ic_v2 = {"full": ic_block(v2_ctx, fwd, cols), "fundamental": ic_block(v2_ctx, fwd, cols, windows["fundamental"])}
    combined = {"changes": adopted, "overlay": overlay, "config_hash": v2_cfg.config_hash, "weights": v2_cfg.weights,
                "backtest": evaluate(v2_ctx, "v2", windows, overlay), "ic": ic_v2}
    if overlay:
        combined["backtest_cash65"] = evaluate(v2_ctx, "v2_cash65", windows, overlay, 0.065)
    combined["grid"] = grid(v2_ctx, "v2", windows, overlay)
    v1_grid = grid(ctxs["v1"], "v1", windows, None)
    out["v1_grid"] = v1_grid
    wf = {}
    pct_w = {g: w * 100 for g, w in v2_cfg.weights.items()}
    for variant in ("price_only", "full"):
        try:
            r = walk_forward(variant, ctx=v2_ctx, doc_weights=pct_w, label="v2", save=save)
            wf[variant] = {k: r[k] for k in ("oos_start", "oos_end", "n_windows", "candidates", "stability",
                                              "ic_robust_weights")}
        except ValueError as exc:
            wf[variant] = {"error": str(exc)}
    combined["walk_forward"] = wf

    def med_ir(rows, wname):
        vals = [r["information_ratio"] for r in rows if r["window"] == wname and r["information_ratio"] is not None]
        return float(np.median(vals)) if vals else float("nan")

    b1, b2 = v["v1"]["backtest"], combined["backtest"]
    acceptance = {
        "ir_long_not_lower": b2["long"]["information_ratio"] >= b1["long"]["information_ratio"],
        "ir_fundamental_not_lower": b2["fundamental"]["information_ratio"] >= b1["fundamental"]["information_ratio"],
        "grid_median_ir_not_lower": all(med_ir(combined["grid"], w) >= med_ir(v1_grid, w) for w in windows),
        "grid_median_ir": {w: {"v2": med_ir(combined["grid"], w), "v1": med_ir(v1_grid, w)} for w in windows},
    }
    acceptance["accepted_for_forward_tracking"] = all(
        acceptance[k] for k in ("ir_long_not_lower", "ir_fundamental_not_lower", "grid_median_ir_not_lower"))
    combined["acceptance"] = acceptance
    out["v2"] = combined
    out["v2_config"] = v2_raw
    out["seconds"] = round(time.monotonic() - t0)

    result = clean(out)
    path = PROJECT_ROOT / "data" / "logs" / "v2_study.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    (PROJECT_ROOT / "data" / "logs" / "multi_factor_v2.proposed.yaml").write_text(
        yaml.safe_dump(v2_raw, sort_keys=False), encoding="utf-8")
    if save:
        dq = ctx.data_quality(True, ctx.dates[0], ctx.dates[-1], ctx.primary_benchmark()[0])
        with session_scope() as s:
            result["research_id"] = bt_repo.save_research(s, "v2_study", {"stamp": STAMP}, result, dq,
                                                          ctx.code_version)
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    res = study(save="--no-save" not in sys.argv)
    print(json.dumps({"decisions": res["decisions"], "adopted": res["adopted_score_changes"],
                      "overlay": res["adopted_overlay"], "acceptance": res["v2"]["acceptance"],
                      "seconds": res["seconds"]}, indent=1, default=str))
