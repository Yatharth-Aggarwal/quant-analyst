"""Phase 5a: the pre-registered price-based ML study (docs/plans/phase-5-ml-preregistration.md).

Runs exclusively on the frozen quant baseline's inputs (refuses if their digests or the snapshot
digests differ from the baseline lock) and uses no data after 2026-11-20 in any fit or evaluation.
Applies the decision rule mechanically. ML predictions and combined rankings are written to their
own versioned stores under data/ml/; nothing touches the quant snapshots, scores or configs.

Run: ``python -m workers.jobs.ml_jobs`` (or ``qa ml-study``).
"""

from __future__ import annotations

import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")   # per-thread BLAS buffers exhaust memory here; also deterministic

import json
import logging
import sys
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from backtesting.ml import protocol as P
from backtesting.ml.dataset import build_dataset, fitted_target, shuffle_targets
from backtesting.ml.folds import make_folds, purged_train_dates
from backtesting.ml.stats import midrank_pct
from backtesting.ml.walkforward import (
    decide_tests,
    design,
    evaluate_dates,
    feature_columns,
    summarize,
    walk_forward,
)
from backtesting.research.factor_ic import exit_date, forward_returns
from backtesting.strategies.spec import PortfolioSpec, SignalSpec, StrategySpec, load_strategy
from common.settings import PROJECT_ROOT
from database.repositories import backtests as bt_repo
from database.session import session_scope
from quant_engine.regime import classify_regime
from quant_engine.scoring import SUBSCORES, load_scoring_config
from workers.jobs.backtest_jobs import ResearchContext, code_version, run_strategy
from workers.jobs.baseline_jobs import (
    canon,
    input_digests,
    inputs_dir,
    load_definition,
    load_frozen_inputs,
    lock_path,
    market_from_inputs,
    snapshot_digest,
    strategy_spec,
)

log = logging.getLogger(__name__)
ML_ROOT = PROJECT_ROOT / "data" / "ml"


# ------------------------------------------------------------------ frozen inputs


def frozen_contexts():
    """v1 and v2 research contexts on the frozen baseline inputs, after checking every digest."""
    defn = load_definition(P.BASELINE_ID)
    lock = json.loads(lock_path(P.BASELINE_ID).read_text(encoding="utf-8"))
    inputs = load_frozen_inputs(inputs_dir(P.BASELINE_ID))
    if inputs is None or input_digests(inputs) != lock["inputs"]:
        raise RuntimeError("frozen baseline inputs missing or changed: run `qa baseline verify`")
    w = defn["window"]
    for m, h in defn["models"].items():
        if load_scoring_config(m).config_hash != h:
            raise RuntimeError(f"{m} config hash changed; the baseline pins {h}")
        if snapshot_digest(defn["universe"], m, h, w["start"], w["snapshot_end"]) != lock["snapshots"][m]:
            raise RuntimeError(f"{m} snapshots differ from the baseline lock")
    if str(w["snapshot_end"]) != P.DATA_CUTOFF:
        raise RuntimeError(f"baseline snapshot_end {w['snapshot_end']} != ML data cutoff {P.DATA_CUTOFF}")
    market = market_from_inputs(inputs)
    ctx1 = ResearchContext("multi_factor_v1", w["start"], w["snapshot_end"], market=market)
    ctx2 = ResearchContext("multi_factor_v2", w["start"], w["snapshot_end"], market=market)
    if ctx1.dates != ctx2.dates:
        raise RuntimeError("v1 and v2 snapshot dates differ inside the baseline window")
    return defn, lock, market, ctx1, ctx2


def check_purge(info: list[dict], tr_index: pd.DatetimeIndex, horizon: int, train_dates_by_fold: dict) -> bool:
    """Runtime leakage check: every training date's target window closes before its fold's test start."""
    for rec in info:
        for d in train_dates_by_fold.get(rec["fold"], []):
            e = exit_date(tr_index, d, horizon, P.ENTRY_LAG)
            if e is None or not e < rec["test_start"]:
                return False
    return True


# ------------------------------------------------------------------ portfolios


def ranking_panel(data: pd.DataFrame, preds: pd.DataFrame, v1_panel: dict | None = None) -> dict:
    """{date: frame} for every weekly test date: p (ML percentile), combined (0.5 q1 + 0.5 p),
    combined_v2 (0.5 q2 + 0.5 p), over the eligible-in-both stocks (no target needed: trading
    never looks at future data)."""
    m = data[["date", "instrument_id", "q1", "q2", "sector"]].merge(
        preds[["date", "instrument_id", "prediction"]], on=["date", "instrument_id"])
    out = {}
    for d, g in m.groupby("date", sort=True):
        g = g.set_index("instrument_id")
        p = midrank_pct(g["prediction"])
        out[pd.Timestamp(d)] = pd.DataFrame({
            "ml": p, "q1": g["q1"], "q2": g["q2"],
            "combined": (1 - P.BLEND_ML) * g["q1"] + P.BLEND_ML * p,
            "combined_v2": (1 - P.BLEND_ML) * g["q2"] + P.BLEND_ML * p,
            "sector": g["sector"], "eligible": True})
        if v1_panel is not None:   # v1 sub-scores: the data-quality labelling of fundamental-using strategies
            out[pd.Timestamp(d)] = out[pd.Timestamp(d)].join(v1_panel[pd.Timestamp(d)][SUBSCORES])
    return out


def ranked_spec(name: str, column: str) -> StrategySpec:
    return StrategySpec(name=name, signal=SignalSpec("subscore", column=column), rebalance="M",
                        requires_fundamentals=True, portfolio=PortfolioSpec(top_n=20, weighting="equal"))


def fold_returns(nav: pd.Series, folds, valid_ids) -> dict:
    out = {}
    for f in folds:
        if f.id not in valid_ids:
            continue
        before = nav[nav.index < f.test_start]
        base = before.iloc[-1] if len(before) else nav.iloc[0]
        inside = nav[nav.index <= f.test_end]
        out[f.id] = float(inside.iloc[-1] / base - 1)
    return out


def portfolio_tests(defn, ctx1, ctx2, data, preds, folds, valid_ids) -> dict:
    w = defn["window"]
    start = pd.Timestamp(P.FIRST_TEST).date()
    kw = {"start": start, "end": w["session_end"], "cost": defn["cost_model"], "capital": float(defn["capital"]),
          "save": False, "cash_rate": float(defn["cash_rate"])}
    panel = ranking_panel(data, preds, ctx1.panel)
    ctx_c = ctx1.with_panel(panel, ctx1.config, P.COMBINED_VERSION)
    v1_spec = load_strategy("multi_factor_v1")
    v2_spec = strategy_spec(next(e for e in defn["strategies"] if e["id"] == "v2_top20"))
    comb_spec = ranked_spec("combined_v1_top20", "combined")
    runs = {
        "combined": run_strategy(comb_spec, ctx=ctx_c, **kw),
        "v1_top20": run_strategy(v1_spec, ctx=ctx1, **kw),
        "ml_only": run_strategy(ranked_spec("ml_only_top20", "ml"), ctx=ctx_c, **kw),
        "combined_v2": run_strategy(ranked_spec("combined_v2_top20", "combined_v2"), ctx=ctx_c, **kw),
        "v2_top20": run_strategy(v2_spec, ctx=ctx2, **kw),
    }
    for name, r in runs.items():
        if r["metrics"].get("notes"):
            log.info("%s notes: %s", name, r["metrics"]["notes"][:3])
    fr_c = fold_returns(runs["combined"]["result"].nav, folds, valid_ids)
    fr_q = fold_returns(runs["v1_top20"]["result"].nav, folds, valid_ids)
    wins = sum(fr_c[k] > fr_q[k] for k in fr_c)

    grid = []
    for n, reb, wt in P.GRID:
        rc = run_strategy(comb_spec.variant(top_n=n, rebalance=reb, weighting=wt, name=f"combined_{n}_{reb}_{wt}"),
                          ctx=ctx_c, **kw)
        rq = run_strategy(v1_spec.variant(top_n=n, rebalance=reb, weighting=wt, name=f"v1_{n}_{reb}_{wt}"),
                          ctx=ctx1, **kw)
        grid.append({"top_n": n, "rebalance": reb, "weighting": wt,
                     "combined_ir": rc["metrics"].get("information_ratio"),
                     "v1_ir": rq["metrics"].get("information_ratio"),
                     "combined_cagr": rc["metrics"].get("cagr"), "v1_cagr": rq["metrics"].get("cagr")})
    med_c = float(np.nanmedian([g["combined_ir"] for g in grid]))
    med_q = float(np.nanmedian([g["v1_ir"] for g in grid]))
    keys = ["start", "end", "years", "cagr", "volatility", "sharpe", "max_drawdown", "information_ratio",
            "tracking_error", "alpha", "annual_turnover", "cost_drag_annual", "by_year", "by_regime"]
    return {"fold_returns": {"combined": fr_c, "v1_top20": fr_q}, "folds_won": wins, "folds_compared": len(fr_c),
            "most_folds": wins > len(fr_c) / 2, "grid": grid,
            "grid_median_ir": {"combined": med_c, "v1_top20": med_q}, "grid_median_better": med_c > med_q,
            "headline": {k: {m: r["metrics"].get(m) for m in keys} | {"benchmark": r["benchmark"]}
                         for k, r in runs.items()}}


# ------------------------------------------------------------------ importance


def permutation_importance_gb(data, info, horizon, valid_ids) -> dict:
    from sklearn.inspection import permutation_importance

    y_fit = fitted_target(data, horizon)
    cols = feature_columns("GB")
    acc = {c: [] for c in cols}
    for rec in info:
        if rec["fold"] not in valid_ids or "model" not in rec:
            continue
        rows = (data["date"] >= rec["test_start"]) & (data["date"] <= rec["test_end"]) & y_fit.notna()
        res = permutation_importance(rec["model"], design(data.loc[rows], "GB"), y_fit.loc[rows].to_numpy(float),
                                     n_repeats=P.IMPORTANCE_REPEATS, random_state=0)
        for c, v in zip(cols, res.importances_mean, strict=True):
            acc[c].append(float(v))
    return dict(sorted(((c, float(np.mean(v))) for c, v in acc.items() if v), key=lambda kv: -kv[1]))


# ------------------------------------------------------------------ study


def study(save: bool = True) -> dict:
    import sklearn

    t0 = datetime.now(UTC)
    sk = sklearn.__version__
    phash = P.protocol_hash(sk)
    defn, lock, market, ctx1, ctx2 = frozen_contexts()
    cutoff = pd.Timestamp(P.DATA_CUTOFF)
    tr = market.tr[market.tr.index <= cutoff]                    # targets never see sessions after the cutoff
    dates = [d for d in ctx1.dates if d <= cutoff]
    fwd = {h: forward_returns(tr, dates, h, lag=P.ENTRY_LAG) for h in P.HORIZONS}
    bench = market.benchmarks["NIFTY_50"]
    bench = bench[bench.index <= cutoff]
    regimes = {d: classify_regime(bench, d) for d in dates}
    data = build_dataset({d: ctx1.panel[d] for d in dates}, {d: ctx2.panel[d] for d in dates}, fwd, regimes)
    folds = make_folds()
    if len(folds) != P.N_FOLDS:
        raise RuntimeError(f"{len(folds)} folds, the protocol registers {P.N_FOLDS}")
    log.info("ML dataset: %d rows, %d dates; %d folds; sklearn %s; protocol %s", len(data), data["date"].nunique(),
             len(folds), sk, phash)

    summaries, preds, infos, per_dates, purge_ok = {}, {}, {}, {}, {}
    for kind, h in P.TESTS:
        key = f"{kind}-{h}"
        p, info = walk_forward(data, kind, h, folds, tr.index, keep_models=(kind == "GB"))
        tdates = {f.id: purged_train_dates(sorted(data["date"].unique()), f, tr.index, h) for f in folds}
        purge_ok[key] = check_purge(info, tr.index, h, tdates)
        per_dates[key] = evaluate_dates(data, p, h, folds)
        summaries[key] = summarize(per_dates[key], h, folds)
        preds[key], infos[key] = p, info
        s = summaries[key]
        log.info("%s: valid folds %d, residual IC %.4f, t %.2f", key, s["valid_folds"], s["residual_ic"]["mean"],
                 s["residual_ic"]["t"])
    tests = decide_tests(summaries)
    candidate = tests["candidate"]
    focus = candidate or "GB-21"
    fk, fh = focus.split("-")[0], int(focus.split("-")[1])

    shuffled = shuffle_targets(data)
    sp, _ = walk_forward(shuffled, fk, fh, folds, tr.index)
    s_sum = summarize(evaluate_dates(shuffled, sp, fh, folds), fh, folds)
    control_t = s_sum["residual_ic"]["t"]
    control_ok = bool(control_t is not None and np.isfinite(control_t) and abs(control_t) < P.T_MIN)
    log.info("shuffled-target control (%s): residual IC t %.2f", focus, control_t)

    valid_ids = summaries[focus]["valid_fold_ids"]
    port = portfolio_tests(defn, ctx1, ctx2, data, preds[focus], folds, valid_ids)
    importance = permutation_importance_gb(data, infos[focus], fh, valid_ids) if fk == "GB" else None

    criteria = {
        "1_validity": {"purge_checks": purge_ok, "shuffled_control_t": control_t, "shuffled_control_ok": control_ok,
                       "passes": all(purge_ok.values()) and control_ok},
        "2_valid_folds": {"test": focus, "valid_folds": summaries[focus]["valid_folds"],
                          "required": P.MIN_VALID_FOLDS, "passes": summaries[focus]["enough_folds"]},
        "3_residual_ic": {"test": focus, **tests["tests"][focus]},
        "4_most_folds": {"won": port["folds_won"], "compared": port["folds_compared"], "passes": port["most_folds"]},
        "5_grid_median_ir": {**port["grid_median_ir"], "passes": port["grid_median_better"]},
    }
    accepted = candidate is not None and all(c["passes"] for c in criteria.values())
    decision = {"candidate": candidate, "focus": focus, "accepted": accepted,
                "note": None if candidate else "no test passed the residual-IC criterion; criteria 4-5 are reported "
                                               "for the primary GB-21 and are not decisive"}

    # ---- versioned stores (separate from the quant scores)
    pred_dir = ML_ROOT / P.MODEL_VERSION / phash
    comb_dir = ML_ROOT / P.COMBINED_VERSION / phash
    pred_dir.mkdir(parents=True, exist_ok=True)
    comb_dir.mkdir(parents=True, exist_ok=True)
    allp = []
    for key, p in preds.items():
        q = p.copy()
        q["test"] = key
        q["prediction_pct"] = q.groupby("date")["prediction"].transform(midrank_pct)
        allp.append(q)
    pd.concat(allp, ignore_index=True).to_parquet(pred_dir / "predictions.parquet", index=False)
    rank_rows = []
    for d, f in ranking_panel(data, preds[focus]).items():
        rank_rows.append(f.drop(columns=["eligible"]).reset_index().assign(date=d))
    rankings = pd.concat(rank_rows, ignore_index=True).assign(
        ml_model_version=P.MODEL_VERSION, ml_test=focus, ml_protocol_hash=phash,
        quant_v1_config_hash=ctx1.config.config_hash, quant_v2_config_hash=ctx2.config.config_hash,
        status="accepted_candidate" if accepted else "not_accepted")
    rankings.to_parquet(comb_dir / "rankings.parquet", index=False)
    fold_info = {k: [{kk: vv for kk, vv in r.items() if kk != "model"} for r in v] for k, v in infos.items()}

    result = canon({
        "model_version": P.MODEL_VERSION, "protocol_hash": phash, "protocol": P.protocol(sk),
        "run_at": t0.isoformat(timespec="seconds"), "code_version": code_version(),
        "baseline": {"id": P.BASELINE_ID, "inputs": lock["inputs"]["returns"]["digest"],
                     "snapshots": {m: s["digest"] for m, s in lock["snapshots"].items()}},
        "dataset": {"rows": len(data), "dates": int(data["date"].nunique()),
                    "first": data["date"].min(), "last": data["date"].max(),
                    "max_target_session": tr.index.max()},
        "folds": [{"id": f.id, "test_start": f.test_start, "test_end": f.test_end} for f in folds],
        "fold_training": fold_info, "tests": summaries, "holm": tests, "shuffled_control": s_sum,
        "portfolio": port, "importance": importance, "criteria": criteria, "decision": decision,
        "stores": {"predictions": str(pred_dir.relative_to(PROJECT_ROOT)),
                   "combined": str(comb_dir.relative_to(PROJECT_ROOT))},
        "per_date": {k: v.to_dict(orient="records") for k, v in per_dates.items()},
    })
    path = PROJECT_ROOT / "data" / "logs" / f"{P.MODEL_VERSION}.json"
    path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    (pred_dir / "run.json").write_text(json.dumps({k: result[k] for k in ("model_version", "protocol_hash", "protocol",
                                                                           "run_at", "code_version", "fold_training")},
                                                  indent=1), encoding="utf-8")
    if save:
        with session_scope() as s:
            result["research_id"] = bt_repo.save_research(s, P.MODEL_VERSION, {"protocol_hash": phash},
                                                          {k: result[k] for k in result if k != "per_date"},
                                                          {"baseline": P.BASELINE_ID}, result["code_version"])
    log.info("decision: candidate %s, accepted %s", candidate, accepted)
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    res = study(save="--no-save" not in sys.argv)
    print(json.dumps({"decision": res["decision"], "criteria": res["criteria"], "holm": res["holm"]}, indent=1))
