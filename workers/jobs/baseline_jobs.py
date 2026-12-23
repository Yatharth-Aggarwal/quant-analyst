"""Phase 4.5: the frozen, reproducible quantitative baseline (docs/plans/phase-4.5-baseline.md).

``freeze`` pins a window, copies the market inputs of that window out of the database, runs every
baseline strategy twice (the two runs must be identical) and writes a lock file with the input
digests and the full results. ``verify`` re-runs on the frozen inputs and requires bit-identical
results. Separately, it reports whether the live database still yields the frozen inputs (data
drift), so a later vendor restatement is never mistaken for a code change, or the reverse.

Nothing here writes to the database, the snapshot store or the scoring configs: the baseline reads
v1's and the frozen v2's weekly snapshots and leaves forward tracking untouched.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from backtesting.portfolio.costs import load_cost_model
from backtesting.strategies.spec import StrategySpec, load_strategy, spec_from_dict
from common.settings import PROJECT_ROOT, get_settings
from database.repositories import backtests as bt_repo
from database.repositories import instruments as inst_repo
from database.repositories import prices as price_repo
from database.repositories import snapshots
from database.session import session_scope
from quant_engine.scoring import load_scoring_config
from workers.jobs.backtest_jobs import (
    ResearchContext,
    build_market,
    code_version,
    load_benchmarks,
    run_strategy,
)
from workers.jobs.history_jobs import CORRECTED_UNIVERSE, historical_universe_config

log = logging.getLogger(__name__)

DEFAULT_BASELINE = "quant_baseline_v1"
MARKET_LOOKBACK_DAYS = 120          # as ResearchContext: market data starts 120 days before the first snapshot
WINDOWS = ("long", "fundamental")
HEADLINE = ["start", "end", "years", "cagr", "volatility", "sharpe", "sortino", "max_drawdown", "calmar", "alpha",
            "beta", "information_ratio", "tracking_error", "annual_turnover", "cost_drag_annual"]
RETURNS_EQUIVALENT_TOL = 1e-12      # data-drift check: tr levels rescaled by a later corporate action


# ------------------------------------------------------------------ paths and definition


def definition_path(baseline_id: str, config_dir: Path | None = None) -> Path:
    return Path(config_dir or get_settings().config_dir) / "baselines" / f"{baseline_id}.yaml"


def lock_path(baseline_id: str, config_dir: Path | None = None) -> Path:
    return Path(config_dir or get_settings().config_dir) / "baselines" / f"{baseline_id}.lock.json"


def inputs_dir(baseline_id: str, data_root: Path | None = None) -> Path:
    return Path(data_root or PROJECT_ROOT / "data" / "baselines") / baseline_id


def load_definition(baseline_id: str, config_dir: Path | None = None) -> dict:
    path = definition_path(baseline_id, config_dir)
    if not path.exists():
        raise FileNotFoundError(f"no baseline definition at {path}")
    with open(path, encoding="utf-8") as fh:
        defn = yaml.safe_load(fh)
    if defn.get("baseline_id") != baseline_id:
        raise ValueError(f"{path}: baseline_id is {defn.get('baseline_id')!r}, expected {baseline_id!r}")
    defn["window"] = {k: _as_date(v) for k, v in defn["window"].items()}
    return defn


def _as_date(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def strategy_spec(entry: dict) -> StrategySpec:
    if "strategy" in entry:
        return load_strategy(entry["strategy"])
    return spec_from_dict(entry["spec"])


# ------------------------------------------------------------------ canonical values and digests


def canon(obj):
    """JSON-ready value with full float precision; non-finite floats become strings so that two
    canonical values are equal exactly when the underlying results are bit-identical."""
    if isinstance(obj, dict):
        return {str(k): canon(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [canon(v) for v in obj]
    if isinstance(obj, bool | np.bool_):
        return bool(obj)
    if isinstance(obj, int | np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        f = float(obj)
        return f if math.isfinite(f) else repr(f)
    if isinstance(obj, pd.Timestamp | datetime | date):
        return obj.isoformat()
    if obj is None or isinstance(obj, str):
        return obj
    return str(obj)


def canon_json(obj) -> str:
    return json.dumps(canon(obj), sort_keys=True)


def frame_digest(df: pd.DataFrame | pd.Series | None, index: bool = False) -> str | None:
    if df is None:
        return None
    if isinstance(df, pd.Series):
        df = df.to_frame(df.name if df.name is not None else "value")
    h = hashlib.sha256()
    h.update(json.dumps([[str(c) for c in df.columns], [str(t) for t in df.dtypes], len(df)]).encode())
    if len(df):
        h.update(pd.util.hash_pandas_object(df, index=index).to_numpy().tobytes())
    return h.hexdigest()[:16]


def snapshot_digest(universe: str, model: str, config_hash: str, start: date, end: date) -> dict:
    """Content digest (file names and bytes) of the weekly snapshots inside the window."""
    d = snapshots.snapshot_dir(universe, model, config_hash)
    files = sorted(f for f in d.glob("*.parquet") if start <= date.fromisoformat(f.stem) <= end) if d.exists() else []
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return {"n_dates": len(files), "first": files[0].stem if files else None,
            "last": files[-1].stem if files else None, "digest": h.hexdigest()[:16]}


# ------------------------------------------------------------------ inputs


def load_live_inputs(defn: dict) -> dict:
    w = defn["window"]
    start = w["start"] - timedelta(days=MARKET_LOOKBACK_DAYS)
    with session_scope() as s:
        returns = price_repo.load_return_panel(s, start, w["session_end"])
        sectors = inst_repo.instruments_frame(s)[["instrument_id", "sector"]]
        benches, types = load_benchmarks(s, start, w["session_end"])
    return _canonical_inputs(returns, sectors, benches, types)


def _canonical_inputs(returns: pd.DataFrame, sectors: pd.DataFrame, benches: dict, types: dict) -> dict:
    returns = returns.sort_values(["instrument_id", "date"], kind="mergesort").reset_index(drop=True)
    sectors = sectors.sort_values("instrument_id", kind="mergesort").reset_index(drop=True)
    rows = [pd.DataFrame({"code": code, "kind": types[code], "date": s.index, "close": s.to_numpy()})
            for code, s in sorted(benches.items())]
    bench = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["code", "kind", "date", "close"])
    # through parquet once, so live inputs carry exactly the dtypes the frozen copy is read back with
    return {n: _parquet_roundtrip(df) for n, df in
            {"returns": returns, "sectors": sectors, "benchmarks": bench}.items()}


def _parquet_roundtrip(df: pd.DataFrame) -> pd.DataFrame:
    buf = io.BytesIO()
    df.to_parquet(buf, index=False)
    buf.seek(0)
    return pd.read_parquet(buf)


def save_inputs(inputs: dict, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, df in inputs.items():
        df.to_parquet(directory / f"{name}.parquet", index=False)


def load_frozen_inputs(directory: Path) -> dict | None:
    paths = {n: directory / f"{n}.parquet" for n in ("returns", "sectors", "benchmarks")}
    if not all(p.exists() for p in paths.values()):
        return None
    return {n: pd.read_parquet(p) for n, p in paths.items()}


def input_digests(inputs: dict) -> dict:
    r, b = inputs["returns"], inputs["benchmarks"]
    out = {"returns": {"digest": frame_digest(r), "rows": len(r), "instruments": int(r["instrument_id"].nunique()),
                       "first": canon(r["date"].min()), "last": canon(r["date"].max())},
           "sectors": {"digest": frame_digest(inputs["sectors"]), "rows": len(inputs["sectors"])},
           "benchmarks": {}}
    for code, g in b.groupby("code", sort=True):
        out["benchmarks"][code] = {"digest": frame_digest(g.reset_index(drop=True)), "kind": g["kind"].iloc[0],
                                   "first": canon(g["date"].min()), "last": canon(g["date"].max()), "rows": len(g)}
    return out


def market_from_inputs(inputs: dict):
    b = inputs["benchmarks"]
    benches, types = {}, {}
    for code, g in b.groupby("code", sort=True):
        benches[code] = pd.Series(g["close"].astype(float).to_numpy(), index=pd.DatetimeIndex(g["date"]), name="close")
        types[code] = g["kind"].iloc[0]
    sectors = inputs["sectors"].set_index("instrument_id")["sector"]
    return build_market(inputs["returns"], sectors, benches, types)


# ------------------------------------------------------------------ running


def run_all(defn: dict, inputs: dict) -> dict:
    """{strategy id: {window: result record}} on the given inputs. Nothing is saved."""
    w = defn["window"]
    market = market_from_inputs(inputs)
    ctxs: dict[str, ResearchContext] = {}
    out: dict = {}
    for entry in defn["strategies"]:
        model = entry["model"]
        if model not in ctxs:
            ctxs[model] = ResearchContext(model, w["start"], w["snapshot_end"], market=market,
                                          universe=defn["universe"])
        ctx, spec = ctxs[model], strategy_spec(entry)
        out[entry["id"]] = {}
        for window in WINDOWS:
            start = w["start"] if window == "long" else w["fundamental_start"]
            res = run_strategy(spec, start=start, end=w["session_end"], cost=defn["cost_model"],
                               capital=float(defn["capital"]), save=False, ctx=ctx, cash_rate=float(defn["cash_rate"]),
                               rules=rules_of(defn))
            r = res["result"]
            out[entry["id"]][window] = canon({
                "spec_hash": spec.hash, "benchmark": res["benchmark"], "metrics": res["metrics"],
                "digests": {"nav": frame_digest(r.nav, index=True), "holdings": frame_digest(r.holdings),
                            "trades": frame_digest(r.trades), "cash": frame_digest(r.cash, index=True),
                            "benchmark_nav": frame_digest(res["benchmark_nav"], index=True)},
                "signal_dates": len(r.signal_dates)})
            log.info("baseline %s %s: CAGR %.4f IR %s", entry["id"], window, res["metrics"]["cagr"],
                     res["metrics"].get("information_ratio"))
    return out


def summary(results: dict) -> dict:
    return {sid: {win: {k: rec["metrics"].get(k) for k in HEADLINE} for win, rec in wins.items()}
            for sid, wins in results.items()}


def rules_of(defn: dict) -> str:
    """Backtest rules of a baseline; definitions older than the setting use the original simulator."""
    return defn.get("rules", "rules_v1")


def pinned_state(defn: dict) -> dict:
    """Everything outside the inputs that a result depends on, read from the current code/config."""
    # only corrected baselines may name another universe; the original one must match the live setting
    universe = CORRECTED_UNIVERSE if rules_of(defn) == "rules_v2" else historical_universe_config()["code"]
    return {"universe": universe,
            "models": {m: load_scoring_config(m).config_hash for m in defn["models"]},
            "cost_model_hash": load_cost_model(defn["cost_model"]).hash,
            "risk_free_rate": get_settings().risk_free_rate,
            "spec_hashes": {e["id"]: strategy_spec(e).hash for e in defn["strategies"]}}


def _check_models(defn: dict, state: dict) -> None:
    if state["universe"] != defn["universe"]:
        raise ValueError(f"historical universe is {state['universe']}, the baseline pins {defn['universe']}")
    for m, h in defn["models"].items():
        if state["models"][m] != h:
            raise ValueError(f"{m}: config hash is {state['models'][m]}, the baseline pins {h}; "
                             "scoring configs are frozen and must not change")


# ------------------------------------------------------------------ freeze


def freeze(baseline_id: str = DEFAULT_BASELINE, force: bool = False, config_dir: Path | None = None,
           data_root: Path | None = None) -> dict:
    defn = load_definition(baseline_id, config_dir)
    lp = lock_path(baseline_id, config_dir)
    if lp.exists() and not force:
        raise FileExistsError(f"{lp} exists: a frozen baseline is never overwritten (use a new baseline_id)")
    state = pinned_state(defn)
    _check_models(defn, state)
    w = defn["window"]

    source = defn.get("market_inputs_from")     # corrected baselines keep the original's market data
    live = load_frozen_inputs(inputs_dir(source, data_root)) if source else load_live_inputs(defn)
    if live is None:
        raise FileNotFoundError(f"frozen inputs of {source} are missing")
    d = inputs_dir(baseline_id, data_root)
    save_inputs(live, d)
    frozen = load_frozen_inputs(d)
    live_dig, frozen_dig = input_digests(live), input_digests(frozen)
    if live_dig != frozen_dig:
        raise RuntimeError("frozen inputs do not round-trip exactly through parquet")

    first = run_all(defn, frozen)
    second = run_all(defn, load_frozen_inputs(d))
    if canon_json(first) != canon_json(second):
        raise RuntimeError("two runs on the same frozen inputs differ: the backtest is not deterministic")

    with session_scope() as s:
        fingerprint = bt_repo.dataset_fingerprint(s)
    lock = {
        "baseline_id": baseline_id,
        "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "code_version": code_version(),
        "definition": canon(defn),
        "pinned": state,
        "inputs": live_dig,
        "inputs_location": str(d.relative_to(PROJECT_ROOT) if d.is_relative_to(PROJECT_ROOT) else d),
        "snapshots": {m: snapshot_digest(defn["universe"], m, h, w["start"], w["snapshot_end"])
                      for m, h in defn["models"].items()},
        "dataset_fingerprint_at_freeze": canon(fingerprint),
        "reproducibility": "bit-identical on the frozen inputs; checked by two runs at freeze",
        "summary": summary(first),
        "results": first,
    }
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(json.dumps(lock, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return lock


# ------------------------------------------------------------------ verify


def _diff_keys(a, b, prefix="") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += _diff_keys(a.get(k), b.get(k), f"{prefix}.{k}" if prefix else k)
        return out
    return [] if json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True) else [prefix]


def _returns_equivalent(live: pd.DataFrame, frozen: pd.DataFrame) -> tuple[bool, str]:
    """Same rows and the same daily returns (levels may be rescaled by a later corporate action)."""
    if len(live) != len(frozen) or not live[["instrument_id", "date"]].equals(frozen[["instrument_id", "date"]]):
        return False, f"rows differ: live {len(live)} vs frozen {len(frozen)}"
    def daily(df):
        return df.groupby("instrument_id", sort=False)["tr"].pct_change(fill_method=None)
    dr = (daily(live) - daily(frozen)).abs()
    tv = (live["traded_value"] - frozen["traded_value"]).abs()
    worst, n = float(dr.max(skipna=True) or 0.0), int((dr > RETURNS_EQUIVALENT_TOL).sum())
    n_tv = int((tv > 0).sum())
    ok = n == 0 and n_tv == 0
    return ok, f"daily returns: {n} rows differ by > {RETURNS_EQUIVALENT_TOL:g} (max {worst:.3g}); traded value: {n_tv} rows differ"


def verify(baseline_id: str = DEFAULT_BASELINE, check_data: bool = True, config_dir: Path | None = None,
           data_root: Path | None = None) -> dict:
    lp = lock_path(baseline_id, config_dir)
    if not lp.exists():
        raise FileNotFoundError(f"no lock file at {lp}: run `qa baseline freeze` first")
    lock = json.loads(lp.read_text(encoding="utf-8"))
    defn = load_definition(baseline_id, config_dir)
    checks: list[dict] = []

    def add(name: str, status: str, detail: str = "", kind: str = "reproducibility") -> None:
        checks.append({"check": name, "status": status, "detail": detail, "kind": kind})

    same_defn = canon(defn) == lock["definition"]
    add("definition unchanged", "PASS" if same_defn else "FAIL",
        "" if same_defn else f"{definition_path(baseline_id, config_dir).name} differs from the lock: "
        + ", ".join(_diff_keys(canon(defn), lock["definition"])[:8]))
    state = canon(pinned_state(defn))
    for key in ("universe", "models", "cost_model_hash", "risk_free_rate", "spec_hashes"):
        ok = state[key] == lock["pinned"][key]
        add(f"pinned {key}", "PASS" if ok else "FAIL", "" if ok else f"now {state[key]}, locked {lock['pinned'][key]}")

    w = defn["window"]
    for m, h in defn["models"].items():
        now = snapshot_digest(defn["universe"], m, h, w["start"], w["snapshot_end"])
        ok = now == lock["snapshots"][m]
        add(f"snapshots {m}", "PASS" if ok else "FAIL",
            f"{now['n_dates']} dates {now['first']} -> {now['last']}" + ("" if ok else f"; locked {lock['snapshots'][m]}"))

    d = inputs_dir(baseline_id, data_root)
    frozen = load_frozen_inputs(d)
    live = load_live_inputs(defn) if (check_data or frozen is None) else None
    live_dig = input_digests(live) if live is not None else None
    if frozen is not None:
        fd = input_digests(frozen)
        ok = fd == lock["inputs"]
        add("frozen inputs intact", "PASS" if ok else "FAIL",
            f"{fd['returns']['rows']} return rows, {fd['returns']['instruments']} instruments"
            + ("" if ok else "; differs from the lock: " + ", ".join(_diff_keys(fd, lock["inputs"])[:8])))
        run_on, source = (frozen if ok else None), "frozen inputs"
    elif live_dig == lock["inputs"]:
        add("frozen inputs intact", "WARN", f"{d} not found; the live database yields identical inputs, using those")
        run_on, source = live, "live inputs (identical to the frozen digests)"
    else:
        add("frozen inputs intact", "FAIL", f"{d} not found and the live database inputs differ from the lock")
        run_on, source = None, None

    if run_on is not None and all(c["status"] != "FAIL" for c in checks):
        results = run_all(defn, run_on)
        for sid, wins in lock["results"].items():
            for win, rec in wins.items():
                got = results.get(sid, {}).get(win)
                diffs = _diff_keys(got or {}, rec)
                add(f"results {sid} {win}", "PASS" if not diffs else "FAIL",
                    f"bit-identical on {source}" if not diffs else "differs: " + ", ".join(diffs[:8]))
    else:
        add("results", "FAIL", "not re-run: an input or pinned-state check failed")

    if check_data and live_dig is not None:
        for name in ("sectors", "benchmarks"):
            ok = live_dig[name] == lock["inputs"][name]
            add(f"live data {name}", "PASS" if ok else "WARN",
                "matches the frozen inputs" if ok else "differs: " + ", ".join(_diff_keys(live_dig[name], lock["inputs"][name])[:6]),
                kind="data drift")
        if live_dig["returns"] == lock["inputs"]["returns"]:
            add("live data returns", "PASS", "matches the frozen inputs", kind="data drift")
        elif frozen is not None:
            ok, detail = _returns_equivalent(live["returns"], frozen["returns"])
            add("live data returns", "PASS" if ok else "WARN",
                ("equivalent: levels rescaled, returns unchanged; " if ok else "") + detail, kind="data drift")
        else:
            add("live data returns", "WARN", "differs from the lock", kind="data drift")

    failed = [c for c in checks if c["status"] == "FAIL"]
    drift = [c for c in checks if c["kind"] == "data drift" and c["status"] == "WARN"]
    return {"baseline_id": baseline_id, "status": "FAIL" if failed else "PASS", "data_drift": bool(drift),
            "code_version": code_version(), "locked_code_version": lock["code_version"],
            "checked_at": datetime.now(UTC).isoformat(timespec="seconds"), "checks": checks,
            "summary": lock["summary"]}
