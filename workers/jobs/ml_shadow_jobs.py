"""Phase 5b: ml_price_v1 shadow forward-tracking (docs/plans/phase-5b-ml-shadow.md).

  freeze  fit the shadow heads once on the frozen quant baseline (twice, must be identical), pickle
          them under data/ml/shadow/ml_price_v1/models/ and write config/ml/ml_price_v1_shadow.lock.json
  verify  refit from the frozen inputs and require bit-identical reference predictions; check the
          stored model files against the lock
  score   nightly, after the v1 and v2 runs: one shadow frame per date in the shadow store
  report  descriptive forward tracking: residual IC, stability, agreement, research portfolios

Shadow predictions never reach scoring_runs, quant_scores, the snapshot store, the API or the
dashboard rankings. No model is refitted after the freeze.
"""

from __future__ import annotations

import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import hashlib
import json
import logging
import pickle
import platform
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backtesting.ml import protocol as P
from backtesting.ml import shadow as S
from backtesting.ml.dataset import build_dataset
from backtesting.ml.walkforward import design
from backtesting.research.factor_ic import forward_returns
from common.settings import PROJECT_ROOT, get_settings
from data_engine.calendar import scored_late
from workers.jobs.baseline_jobs import canon, canon_json, frame_digest

log = logging.getLogger(__name__)

SHADOW_ROOT = PROJECT_ROOT / "data" / "ml" / "shadow" / P.MODEL_VERSION
MODEL_DIR = SHADOW_ROOT / "models"
REPORT_PATH = PROJECT_ROOT / "data" / "logs" / "ml_price_v1_shadow_report.json"
SHADOW_MODELS = ("ml_price_v1",)


def lock_path() -> Path:
    return Path(get_settings().config_dir) / "ml" / "ml_price_v1_shadow.lock.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _versions() -> dict:
    import sklearn

    return {"sklearn": sklearn.__version__, "numpy": np.__version__, "pandas": pd.__version__,
            "python": platform.python_version()}


# ------------------------------------------------------------------ freeze / verify


def frozen_dataset():
    """The Phase 5a dataset, exactly as ``ml_jobs.study`` builds it, on the checked frozen inputs."""
    from quant_engine.regime import classify_regime
    from workers.jobs.ml_jobs import frozen_contexts

    _, _, market, ctx1, ctx2 = frozen_contexts()
    cutoff = pd.Timestamp(P.DATA_CUTOFF)
    tr = market.tr[market.tr.index <= cutoff]
    dates = [d for d in ctx1.dates if d <= cutoff]
    fwd = {h: forward_returns(tr, dates, h, lag=P.ENTRY_LAG) for h in P.HORIZONS}
    bench = market.benchmarks["NIFTY_50"]
    bench = bench[bench.index <= cutoff]
    regimes = {d: classify_regime(bench, d) for d in dates}
    data = build_dataset({d: ctx1.panel[d] for d in dates}, {d: ctx2.panel[d] for d in dates}, fwd, regimes)
    return data, tr


def _fit_all(data: pd.DataFrame, tr: pd.DataFrame) -> dict:
    dates = sorted(data["date"].unique())
    ref = data[data["date"] == max(dates)]
    out = {}
    for kind, h in S.HEADS:
        name = S.head_name(kind, h)
        train_dates = S.final_train_dates(dates, tr.index, h)
        model, info = S.fit_head(data, kind, h, train_dates)
        pred = model.predict(design(ref, kind))
        out[name] = {"model": model, "info": info, "reference_digest": S.prediction_digest(pred),
                     "reference_rows": len(ref), "reference_date": str(pd.Timestamp(max(dates)).date())}
        log.info("%s: %d rows on %d dates (%s .. %s)", name, info["train_rows"], info["train_dates"],
                 info["train_start"], info["train_end"])
    return out


def freeze(force: bool = False) -> dict:
    path = lock_path()
    if path.exists() and not force:
        raise RuntimeError(f"{path} exists: the shadow model is frozen (a new fit is a new model version)")
    vers = _versions()
    data, tr = frozen_dataset()
    first, second = _fit_all(data, tr), _fit_all(data, tr)
    for name in first:
        if first[name]["reference_digest"] != second[name]["reference_digest"]:
            raise RuntimeError(f"{name}: two fits on identical inputs disagree; refusing to freeze")
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    heads = {}
    for name, rec in first.items():
        blob = pickle.dumps(rec["model"], protocol=5)
        sha = hashlib.sha256(blob).hexdigest()
        file = MODEL_DIR / f"{name}-{sha[:12]}.pkl"
        file.write_bytes(blob)
        heads[name] = {"file": file.relative_to(PROJECT_ROOT).as_posix(), "sha256": sha, **rec["info"],
                       "reference_date": rec["reference_date"], "reference_rows": rec["reference_rows"],
                       "reference_prediction_digest": rec["reference_digest"]}
    from workers.jobs.backtest_jobs import code_version
    from workers.jobs.baseline_jobs import load_definition

    defn = load_definition(P.BASELINE_ID)
    body = {"model_version": P.MODEL_VERSION, "shadow_version": S.SHADOW_VERSION,
            "plan": "docs/plans/phase-5b-ml-shadow.md", "protocol_hash": P.protocol_hash(vers["sklearn"]),
            "baseline": P.BASELINE_ID, "data_cutoff": P.DATA_CUTOFF,
            "block_start": str(S.freeze_block_start().date()), "primary_head": S.PRIMARY,
            "quant_models": defn["models"], "heads": heads, "versions": vers}
    lock = {"shadow_id": hashlib.sha256(canon_json(body).encode()).hexdigest()[:16], **body,
            "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"), "code_version": code_version()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8", newline="\n")
    log.info("shadow model frozen: %s", lock["shadow_id"])
    return lock


def load_lock() -> dict:
    path = lock_path()
    if not path.exists():
        raise RuntimeError(f"no shadow lock at {path}: run `qa ml-shadow freeze`")
    return json.loads(path.read_text(encoding="utf-8"))


def load_models(lock: dict) -> dict:
    """The frozen heads, each checked against its SHA-256 in the lock before it is unpickled."""
    out = {}
    for name, h in lock["heads"].items():
        file = PROJECT_ROOT / h["file"]
        if not file.exists():
            raise RuntimeError(f"{name}: model file {file} missing (restore it or run `qa ml-shadow verify`)")
        if _sha256(file) != h["sha256"]:
            raise RuntimeError(f"{name}: model file {file} does not match the lock")
        out[name] = pickle.loads(file.read_bytes())   # noqa: S301 - our own file, digest-checked above
    return out


def verify() -> dict:
    """Refit from the frozen inputs (reference predictions must be bit-identical) and check the
    stored model files. ``status`` is PASS only if every check passes."""
    lock = load_lock()
    checks = []
    vers = _versions()
    if vers["sklearn"] != lock["versions"]["sklearn"]:
        checks.append({"check": "sklearn version", "status": "FAIL",
                       "detail": f"{vers['sklearn']} != locked {lock['versions']['sklearn']}"})
    ph = P.protocol_hash(vers["sklearn"])
    checks.append({"check": "protocol hash", "status": "PASS" if ph == lock["protocol_hash"] else "FAIL",
                   "detail": ph})
    data, tr = frozen_dataset()
    refit = _fit_all(data, tr)
    ref = data[data["date"] == data["date"].max()]
    try:
        stored = load_models(lock)
    except RuntimeError as exc:
        stored = {}
        checks.append({"check": "model files", "status": "FAIL", "detail": str(exc)})
    for name, h in lock["heads"].items():
        r = refit[name]
        same_dates = {k: r["info"][k] for k in ("train_rows", "train_dates", "train_start", "train_end")} == \
            {k: h[k] for k in ("train_rows", "train_dates", "train_start", "train_end")}
        checks.append({"check": f"{name} training set", "status": "PASS" if same_dates else "FAIL",
                       "detail": f"{r['info']['train_rows']} rows, {r['info']['train_start']} .. {r['info']['train_end']}"})
        ok = r["reference_digest"] == h["reference_prediction_digest"]
        checks.append({"check": f"{name} refit", "status": "PASS" if ok else "FAIL",
                       "detail": "reference predictions bit-identical" if ok else "reference predictions differ"})
        if name in stored:
            kind = name.split("-")[0]
            ok = S.prediction_digest(stored[name].predict(design(ref, kind))) == h["reference_prediction_digest"]
            checks.append({"check": f"{name} stored model", "status": "PASS" if ok else "FAIL",
                           "detail": "file digest and reference predictions match" if ok else "predictions differ"})
    status = "PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL"
    return {"shadow_id": lock["shadow_id"], "status": status, "checks": checks}


# ------------------------------------------------------------------ nightly scoring


def store_dir(shadow_id: str) -> Path:
    return SHADOW_ROOT / shadow_id


def write_frame(directory: Path, d: date, frame: pd.DataFrame, meta: dict) -> str:
    """Write one scored date. An existing date is never overwritten: identical content is
    'unchanged'; different content is kept as it was ('kept_existing', the point-in-time record)."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{d.isoformat()}.parquet"
    if path.exists():
        old = pd.read_parquet(path)
        tmp = directory / f".{d.isoformat()}.tmp.parquet"
        frame.to_parquet(tmp)
        new = pd.read_parquet(tmp)
        tmp.unlink()
        same = frame_digest(old, index=True) == frame_digest(new, index=True)
        return "unchanged" if same else "kept_existing"
    frame.to_parquet(path)
    (directory / f"{d.isoformat()}.json").write_text(json.dumps(canon(meta), indent=1) + "\n", encoding="utf-8",
                                                    newline="\n")
    return "written"


def score(as_of: date | None = None, model: str = "ml_price_v1") -> dict:
    """Shadow-score one date from the nightly v1 and v2 runs of that date (default: the latest
    date both have). Refuses if either run's config hash is not the one the baseline pins."""
    from database.repositories import scores as score_repo
    from database.session import session_scope
    from workers.jobs.backtest_jobs import code_version
    from workers.jobs.common import default_index

    if model not in SHADOW_MODELS:
        raise ValueError(f"unknown shadow model {model!r}")
    lock = load_lock()
    models = load_models(lock)
    universe = default_index()
    with session_scope() as s:
        r1 = score_repo.latest_run(s, "multi_factor_v1", as_of, universe)
        if r1 is None:
            raise RuntimeError(f"no nightly multi_factor_v1 run on {universe}")
        d = as_of or r1.as_of_date
        if r1.as_of_date != d:
            raise RuntimeError(f"no multi_factor_v1 run for {d} (latest {r1.as_of_date})")
        r2 = score_repo.latest_run(s, "multi_factor_v2", d, universe)
        if r2 is None or r2.as_of_date != d:
            raise RuntimeError(f"no multi_factor_v2 run for {d}: the shadow needs both nightly runs")
        for run in (r1, r2):
            pinned = lock["quant_models"][run.model_version]
            if run.config_hash != pinned:
                raise RuntimeError(f"{run.model_version} run {run.id} has config {run.config_hash}, pinned {pinned}")
        if pd.Timestamp(d) < S.freeze_block_start():
            raise RuntimeError(f"{d} is inside the Phase 5a data (cutoff {P.DATA_CUTOFF}); shadow dates start after it")
        t1, t2 = score_repo.run_table(s, r1.id), score_repo.run_table(s, r2.id)
        diag = r1.diagnostics or {}
        ids = {"v1": r1.id, "v2": r2.id}
        late = any(scored_late(d, t) for t in (r1.started_at, r2.started_at, datetime.now(UTC)))
    regime, vol = diag.get("regime", "unknown"), diag.get("vol_state", "unknown")
    frame = S.shadow_frame(d, t1, t2, regime, vol, models)
    n_trade = int(frame["in_trade_set"].sum())
    if n_trade < P.MIN_STOCKS:
        raise RuntimeError(f"{d}: only {n_trade} stocks eligible in both v1 and v2")
    meta = {"date": d.isoformat(), "shadow_id": lock["shadow_id"], "model_version": P.MODEL_VERSION,
            "runs": ids, "universe": universe, "regime": regime, "vol_state": vol, "n_rows": len(frame),
            "n_trade_set": n_trade, "scored_late": late, "versions": _versions(), "code_version": code_version(),
            "created_at": datetime.now(UTC).isoformat(timespec="seconds")}
    status = write_frame(store_dir(lock["shadow_id"]), d, frame, meta)
    if status == "kept_existing":
        log.warning("%s already shadow-scored from different inputs; the first record is kept", d)
    top = frame[frame["in_trade_set"]].sort_values("ml_rank").head(10)
    return {"date": d.isoformat(), "status": status, "shadow_id": lock["shadow_id"], "runs": ids,
            "regime": regime, "vol_state": vol, "n_trade_set": n_trade,
            "top10_ml": top[["symbol", "sector", "ml", "v1_rank", "v2_rank"]].round(3).to_dict(orient="records")}


# ------------------------------------------------------------------ report


def load_store(shadow_id: str) -> dict:
    directory = store_dir(shadow_id)
    if not directory.exists():
        return {}
    return {pd.Timestamp(p.stem): pd.read_parquet(p) for p in sorted(directory.glob("[0-9]*.parquet"))}


def late_dates(shadow_id: str) -> list[str]:
    """Stored dates that were scored late (``scored_late`` in their metadata), so reviews can split them out."""
    return [p.stem for p in sorted(store_dir(shadow_id).glob("[0-9]*.json"))
            if json.loads(p.read_text(encoding="utf-8")).get("scored_late")]


def _market(start: date, end: date):
    from database.repositories import instruments as inst_repo
    from database.repositories import prices as price_repo
    from database.session import session_scope
    from workers.jobs.backtest_jobs import build_market, load_benchmarks

    with session_scope() as s:
        long = price_repo.load_return_panel(s, start, end)
        sectors = inst_repo.instruments_frame(s).set_index("instrument_id")["sector"]
        benches, types = load_benchmarks(s, start, end)
    return build_market(long, sectors, benches, types)


def _portfolios(frames: dict, market) -> dict:
    from backtesting.engine.simulator import run_backtest
    from backtesting.metrics.performance import monthly_returns, summarize
    from backtesting.portfolio.costs import load_cost_model
    from backtesting.strategies.spec import load_strategy
    from workers.jobs.backtest_jobs import BENCHMARK_PREFERENCE, regimes_for
    from workers.jobs.baseline_jobs import load_definition, strategy_spec
    from workers.jobs.ml_jobs import ranked_spec

    defn = load_definition(P.BASELINE_ID)
    cost = load_cost_model(defn["cost_model"])
    dates = sorted(frames)
    start, end = dates[0], market.sessions[-1]
    if (market.sessions > start).sum() < 2:
        return {"status": "not enough sessions after the first shadow date"}
    panels = S.portfolio_panels(frames)
    by_id = {e["id"]: e for e in defn["strategies"]}
    specs = {"ml_top20": (ranked_spec("ml_price_v1_top20", "ml"), "ml"),
             "combined_top20": (ranked_spec("combined_v1_top20", "combined"), "ml"),
             "v1_top20": (load_strategy("multi_factor_v1"), "v1"),
             "v2_top20": (strategy_spec(by_id["v2_top20"]), "v2"),
             "v2_top20_bear": (strategy_spec(by_id["v2_top20_bear"]), "v2")}
    regimes = regimes_for(market, dates)
    # the research context's rule: the first preferred benchmark covering the window to within 10 days
    # (the TRI comes from manual downloads and can lag the price index by a few sessions)
    tol = pd.Timedelta(days=10)
    bcode = next((c for c, _ in BENCHMARK_PREFERENCE if c in market.benchmarks and len(market.benchmarks[c])
                  and market.benchmarks[c].index.min() <= start + tol
                  and market.benchmarks[c].index.max() >= end - tol), None)
    rf = get_settings().risk_free_rate
    out = {"benchmark": bcode, "start": str(start.date()), "end": str(end.date()),
           "benchmark_last_date": str(market.benchmarks[bcode].index.max().date()) if bcode else None,
           "strategies": {}}
    bench_nav = None
    for name, (spec, panel) in specs.items():
        res = run_backtest(spec, market, panels[panel], cost, start, end, float(defn["capital"]),
                           regimes=regimes, cash_rate=float(defn["cash_rate"]))
        if bcode and bench_nav is None:
            b = market.benchmarks[bcode].reindex(res.nav.index).ffill().dropna()
            bench_nav = b / b.iloc[0] * float(defn["capital"])
        m = summarize(res.nav, bench_nav, rf, res.stints, res.trades, res.turnover, res.costs, regimes,
                      res.n_holdings, res.cash)
        keep = ("start", "end", "years", "total_return", "cagr", "volatility", "sharpe", "max_drawdown",
                "information_ratio", "tracking_error", "alpha", "annual_turnover")
        out["strategies"][name] = {k: m.get(k) for k in keep} | {
            "monthly_returns": {str(k.date()): float(v) for k, v in monthly_returns(res.nav).items()},
            "signal_dates": [str(pd.Timestamp(x).date()) for x in res.signal_dates]}
    if bench_nav is not None:
        out["benchmark_total_return"] = float(bench_nav.iloc[-1] / bench_nav.iloc[0] - 1)
        out["benchmark_monthly_returns"] = {str(k.date()): float(v) for k, v in monthly_returns(bench_nav).items()}
    return out


def _records(df: pd.DataFrame) -> list:
    if df is None or not len(df):
        return []
    d = df.copy()
    for c in ("date", "previous"):
        if c in d:
            d[c] = d[c].map(lambda x: str(pd.Timestamp(x).date()))
    return canon(d.to_dict(orient="records"))


def report(save: bool = True) -> dict:
    """Descriptive forward tracking of the shadow store. Nothing here decides anything."""
    lock = load_lock()
    frames = load_store(lock["shadow_id"])
    out = {"label": "ml_price_v1 SHADOW tracking: descriptive only, never used for promotion",
           "shadow_id": lock["shadow_id"], "plan": lock["plan"], "n_dates": len(frames),
           "late_dates": late_dates(lock["shadow_id"]),
           "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    if not frames:
        return out | {"status": "no shadow predictions yet"}
    dates = sorted(frames)
    market = _market(dates[0].date() - timedelta(days=120), date.today())
    tr = market.tr
    out.update({"first_date": str(dates[0].date()), "last_date": str(dates[-1].date()),
                "last_session": str(tr.index[-1].date())})
    month_ends, weeks = S.month_end_dates(dates), S.weekly_dates(dates)
    ic = {}
    for kind, h in S.HEADS:
        name = S.head_name(kind, h)
        fwd = forward_returns(tr, dates, h, lag=P.ENTRY_LAG)
        table = S.ic_table(frames, fwd, h)
        ic[name] = {"month_end": S.ic_summary(table, h, month_ends),
                    "weekly_report_only": S.ic_summary(table, h, weeks),
                    "per_date": _records(table[table["n"] >= P.MIN_STOCKS]) if len(table) else []}
    out["residual_ic"] = ic
    nightly, monthly = S.stability(frames, dates), S.stability(frames, month_ends)
    agree = S.agreement(frames)
    out["stability"] = {
        "nightly": {"n": len(nightly), "mean_pred_spearman": _mean(nightly, "pred_spearman"),
                    "mean_top20_retention": _mean(nightly, "top20_retention")},
        "month_end": {"n": len(monthly), "mean_pred_spearman": _mean(monthly, "pred_spearman"),
                      "mean_top20_retention": _mean(monthly, "top20_retention"), "per_date": _records(monthly)}}
    out["agreement"] = {"mean_spearman_ml_q1": _mean(agree, "spearman_ml_q1"),
                        "mean_spearman_ml_q2": _mean(agree, "spearman_ml_q2"),
                        "mean_top20_overlap_v1": _mean(agree, "top20_overlap_v1"),
                        "mean_top20_overlap_v2": _mean(agree, "top20_overlap_v2"),
                        "latest": _records(agree.tail(1))}
    out["portfolios"] = _portfolios(frames, market)
    out = canon(out)
    if save:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
    return out


def _mean(df: pd.DataFrame, col: str):
    return float(df[col].mean()) if len(df) and col in df and df[col].notna().any() else None
