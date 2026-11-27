"""Read-side aggregations for the research dashboard (Phase 3).

Routers stay thin: they parse parameters and wrap results in the standard envelope. This module
combines repository reads; the only model logic it calls is ``quant_engine`` (regime rules)
and the scoring config (weights), so every number shown has a single source of truth.
"""

from __future__ import annotations

import threading
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import Instrument, ScoringRun
from database.repositories import backtests as bt_repo
from database.repositories import prices as price_repo
from database.repositories import scores as score_repo
from database.repositories import snapshots
from quant_engine.regime import classify_regime
from quant_engine.scoring import SUBSCORES, load_scoring_config

RANKING_INFO = ["market_cap_cr", "last_close", "ret_1m", "ret_3m", "ret_6m", "ret_12m", "adv_value_20", "pe", "pb",
                "roe"]
SORTABLE = {"rank", "overall", *SUBSCORES, "market_cap_cr", "ret_1m", "ret_3m", "ret_12m", "pe", "symbol"}
CHANGE_WINDOWS = {"1M": 4, "3M": 13, "6M": 26, "12M": 52}


def _records(df: pd.DataFrame) -> list[dict]:
    return df.replace({np.nan: None}).to_dict(orient="records")


# ------------------------------------------------------------------ rankings / screener


def ranking_table(session: Session, run: ScoringRun) -> pd.DataFrame:
    t = score_repo.run_table(session, run.id, factors=RANKING_INFO)
    if t.empty:
        return t
    for c in RANKING_INFO:
        if c not in t.columns:
            t[c] = np.nan
    t["eligibility_reasons"] = t["eligibility_reasons"].map(lambda v: v or [])
    return t.drop(columns=["missing_factors", "not_applicable"], errors="ignore")


def screen(table: pd.DataFrame, *, sector: str | None = None, industry: str | None = None, q: str | None = None,
           min_overall: float | None = None, min_sub: dict[str, float] | None = None,
           min_mcap_cr: float | None = None, eligible_only: bool = True, sort: str = "rank",
           descending: bool | None = None, offset: int = 0, limit: int = 50) -> dict:
    t = table
    if eligible_only:
        t = t[t["eligible"].fillna(False).astype(bool)]
    if sector:
        t = t[t["sector"] == sector]
    if industry:
        t = t[t["industry"] == industry]
    if q:
        ql = q.strip().lower()
        t = t[t["symbol"].str.lower().str.contains(ql, regex=False)
              | t["name"].fillna("").str.lower().str.contains(ql, regex=False)]
    if min_overall is not None:
        t = t[t["overall"] >= min_overall]
    for g, v in (min_sub or {}).items():
        if v is not None:
            t = t[t[g] >= v]
    if min_mcap_cr is not None:
        t = t[t["market_cap_cr"] >= min_mcap_cr]
    sort = sort if sort in SORTABLE else "rank"
    desc = (sort not in ("rank", "symbol", "pe")) if descending is None else descending
    t = t.sort_values(sort, ascending=not desc, na_position="last")
    page = t.iloc[offset:offset + limit].reset_index()
    return {"rows": _records(page), "total": int(len(t))}


# ------------------------------------------------------------------ sectors


def sector_summary(table: pd.DataFrame, top_k: int = 5, top_n: int = 50) -> list[dict]:
    elig = table[table["eligible"].fillna(False).astype(bool)]
    out = []
    groups = [("All sectors", elig)] + list(elig.groupby("sector", dropna=True))
    for sector, g in groups:
        if g.empty:
            continue
        top = g.sort_values("rank").head(top_k)
        out.append({
            "sector": sector, "n_eligible": int(len(g)),
            "n_total": int(len(table) if sector == "All sectors" else (table["sector"] == sector).sum()),
            **{f"median_{c}": _med(g[c]) for c in ["overall", *SUBSCORES]},
            **{f"median_{c}": _med(g[c]) for c in ["ret_1m", "ret_3m", "ret_12m"]},
            "market_cap_cr": float(g["market_cap_cr"].sum()) if g["market_cap_cr"].notna().any() else None,
            "in_top_n": int((g["rank"] <= top_n).sum()),
            "top": _records(top[["symbol", "name", "rank", "overall"]]),
        })
    return out


def _med(s: pd.Series) -> float | None:
    s = pd.to_numeric(s, errors="coerce").dropna()
    return float(s.median()) if len(s) else None


# ------------------------------------------------------------------ weekly snapshot history (cached)

_lock = threading.Lock()
_panels: dict[tuple, pd.DataFrame] = {}


def _snapshot_key(model: str) -> tuple[str, str, str, str]:
    from workers.jobs.history_jobs import historical_universe_config

    cfg = load_scoring_config(model)
    universe = historical_universe_config()["code"]
    man = snapshots.manifest(universe, cfg.model_version, cfg.config_hash)
    return universe, cfg.model_version, cfg.config_hash, str(man.get("digest"))


def snapshot_panel(model: str = "multi_factor_v1", full: bool = False) -> tuple[pd.DataFrame, dict]:
    """Weekly LIQUID_500 research snapshots. ``full`` adds every raw factor column.

    Cached in memory per snapshot-store digest, so a re-run of ``qa score-history`` is picked up.
    """
    universe, mv, ch, digest = _snapshot_key(model)
    key = (universe, mv, ch, digest, full)
    with _lock:
        if key not in _panels:
            cols = None if full else ["sector", "symbol", "rank", "eligible", "overall", *SUBSCORES]
            p = snapshots.load_panel(universe, mv, ch, columns=cols)
            if not p.empty:
                p["date"] = pd.to_datetime(p["date"])
            for k in [k for k in _panels if k[:4] != key[:4]]:
                del _panels[k]
            _panels[key] = p
        p = _panels[key]
    return p, {"universe": universe, "model_version": mv, "config_hash": ch, "digest": digest}


def sector_history(model: str = "multi_factor_v1", start: date | None = None) -> tuple[list[dict], dict]:
    p, meta = snapshot_panel(model)
    if p.empty:
        return [], meta
    p = p[p["eligible"].fillna(False).astype(bool)]
    if start:
        p = p[p["date"] >= pd.Timestamp(start)]
    wide = p.groupby(["date", "sector"])["overall"].median().unstack("sector")
    wide.insert(0, "All sectors", p.groupby("date")["overall"].median())
    wide = wide.round(1)
    wide.index = wide.index.date
    return _records(wide.reset_index(names="date")), meta


def stock_history(instrument_id: int, model: str = "multi_factor_v1", factors: list[str] | None = None,
                  start: date | None = None) -> dict:
    """Weekly scores + optional raw factors for one stock, and 'what changed' decompositions."""
    p, meta = snapshot_panel(model)
    if p.empty:
        return {"series": [], "changes": {}, "snapshot": meta}
    n_elig = p[p["eligible"].fillna(False).astype(bool)].groupby("date").size()
    s = p[p["instrument_id"] == instrument_id].sort_values("date").copy()
    s["n_eligible"] = s["date"].map(n_elig)
    s["rank_percentile"] = np.where(s["rank"].notna(), 100 * (1 - (s["rank"] - 1) / s["n_eligible"]), np.nan)
    if factors:
        full, _ = snapshot_panel(model, full=True)
        cols = [f for f in factors if f in full.columns]
        if cols:
            f = full.loc[full["instrument_id"] == instrument_id, ["date", *cols]]
            s = s.merge(f, on="date", how="left")
    if start:
        s = s[s["date"] >= pd.Timestamp(start)]
    weights = load_scoring_config(model).weights
    changes = score_changes(s, weights)
    if factors:
        changes = {k: {**v, "factor_changes": _factor_changes(s, v["from"], v["to"], factors)}
                   for k, v in changes.items()}
    out = s.drop(columns=["instrument_id", "sector", "symbol"], errors="ignore")
    out["date"] = out["date"].dt.date
    return {"series": _records(out), "changes": changes, "weights": weights, "snapshot": meta,
            "in_universe_weeks": int(len(s)), "first": str(s["date"].min().date()) if len(s) else None,
            "last": str(s["date"].max().date()) if len(s) else None}


def _effective_weights(row: pd.Series, weights: dict[str, float]) -> dict[str, float]:
    present = {g: w for g, w in weights.items() if pd.notna(row.get(g))}
    total = sum(present.values())
    return {g: (w / total if total else 0.0) for g, w in present.items()}


def score_changes(s: pd.DataFrame, weights: dict[str, float]) -> dict:
    """Change of the overall score over 1/3/6/12 months, split exactly into sub-score contributions.

    overall = sum_g a_g * score_g with a_g = w_g / (sum of weights of sub-scores present), so
    delta overall = sum_g (a_g,new * score_g,new - a_g,old * score_g,old). A sub-score that appears or
    disappears contributes its whole term; ``coverage_changed`` flags that case.
    """
    s = s.dropna(subset=["overall"]).sort_values("date")
    if s.empty:
        return {}
    last = s.iloc[-1]
    out = {}
    for label, weeks in CHANGE_WINDOWS.items():
        target = last["date"] - pd.Timedelta(weeks=weeks)
        prior = s[s["date"] <= target + pd.Timedelta(days=3)]
        if prior.empty:
            continue
        old = prior.iloc[-1]
        a_new, a_old = _effective_weights(last, weights), _effective_weights(old, weights)
        contrib = {}
        for g in SUBSCORES:
            term_new = a_new.get(g, 0.0) * (last[g] if pd.notna(last.get(g)) else 0.0)
            term_old = a_old.get(g, 0.0) * (old[g] if pd.notna(old.get(g)) else 0.0)
            contrib[g] = {"from": _f(old.get(g)), "to": _f(last.get(g)),
                          "change": _f(last[g] - old[g]) if pd.notna(last.get(g)) and pd.notna(old.get(g)) else None,
                          "contribution": round(term_new - term_old, 2)}
        d_overall = float(last["overall"] - old["overall"])
        out[label] = {
            "from": str(old["date"].date()), "to": str(last["date"].date()),
            "overall_from": _f(old["overall"]), "overall_to": _f(last["overall"]), "overall_change": round(d_overall, 2),
            "rank_from": _i(old.get("rank")), "rank_to": _i(last.get("rank")),
            "subscores": contrib,
            "coverage_changed": set(a_new) != set(a_old),
            "residual": round(d_overall - sum(c["contribution"] for c in contrib.values()), 2),
        }
    return out


def _factor_changes(s: pd.DataFrame, d_from: str, d_to: str, factors: list[str]) -> list[dict]:
    a = s[s["date"] == pd.Timestamp(d_from)]
    b = s[s["date"] == pd.Timestamp(d_to)]
    if a.empty or b.empty:
        return []
    cfg = load_scoring_config("multi_factor_v1")
    rows = []
    for f in factors:
        if f not in s.columns:
            continue
        x, y = a.iloc[0][f], b.iloc[0][f]
        group = next((g for g in SUBSCORES if f in cfg.factors_in(g)), None)
        hib = cfg.factors[f].higher_is_better if f in cfg.factors else None
        rows.append({"factor": f, "subscore": group, "from": _f(x, 4), "to": _f(y, 4),
                     "change": _f(y - x, 4) if pd.notna(x) and pd.notna(y) else None, "higher_is_better": hib})
    return rows


def _f(v, nd: int = 2):
    try:
        return None if v is None or pd.isna(v) else round(float(v), nd)
    except (TypeError, ValueError):
        return None


def _i(v):
    return None if v is None or pd.isna(v) else int(v)


# ------------------------------------------------------------------ peers


def peers(table: pd.DataFrame, instrument_id: int, limit: int = 15) -> dict:
    if instrument_id not in table.index:
        return {"basis": None, "rows": []}
    me = table.loc[instrument_id]
    basis, key = ("industry", me["industry"]) if pd.notna(me.get("industry")) else ("sector", me["sector"])
    group = table[table[basis] == key]
    if len(group) < 4 and basis == "industry":
        basis, key = "sector", me["sector"]
        group = table[table["sector"] == key]
    group = group.sort_values("rank", na_position="last").head(limit)
    if instrument_id not in group.index:
        group = pd.concat([group, table.loc[[instrument_id]]])
    cols = ["symbol", "name", "industry", "rank", "overall", *SUBSCORES, "market_cap_cr", "pe", "pb", "roe",
            "ret_12m", "eligible"]
    return {"basis": basis, "group": key, "n_in_group": int((table[basis] == key).sum()),
            "rows": _records(group.reset_index()[[c for c in ["instrument_id", *cols] if c in group.reset_index()]])}


# ------------------------------------------------------------------ regime history (cached)

_regime_cache: dict[tuple, list[dict]] = {}


def regime_history(session: Session, index_code: str = "NIFTY_50", start: date | None = None) -> list[dict]:
    bench = price_repo.load_benchmark(session, index_code)
    if bench.empty:
        return []
    key = (index_code, str(bench.index[-1].date()), len(bench))
    if key not in _regime_cache:
        weekly = bench.groupby(bench.index.to_period("W")).tail(1)
        rows = []
        for d, close in weekly.items():
            r = classify_regime(bench, d)
            rows.append({"date": d.date(), "close": float(close), "regime": r["regime"], "vol_state": r["vol_state"],
                         "pct_vs_sma200": _f((r.get("inputs") or {}).get("pct_vs_sma200"), 4)})
        _regime_cache.clear()
        _regime_cache[key] = rows
    rows = _regime_cache[key]
    return [r for r in rows if start is None or r["date"] >= start]


# ------------------------------------------------------------------ strategy performance (Phase 4 results)


def latest_headline(session: Session) -> dict:
    """Latest headline experiment (both windows): one run per strategy, with monthly growth-of-1,
    drawdowns and the benchmark on the same dates."""
    exps = session.scalars(select(bt_repo.BacktestRun.experiment).where(
        bt_repo.BacktestRun.experiment.like("headline_%")).distinct()).all()
    if not exps:
        return {}
    stamp = max(e.split("_")[1] for e in exps)
    out = {}
    for window in ("long", "fundamental"):
        runs = bt_repo.list_runs(session, experiment=f"headline_{stamp}_{window}", limit=200)
        latest = {}
        for r in runs:                       # newest first
            latest.setdefault(r.strategy_name, r)
        rows, curves, bench_curve = [], {}, None
        for name, r in latest.items():
            rows.append(_run_row(r))
            nav = bt_repo.nav_frame(session, r.id)
            if nav.empty:
                continue
            nav["date"] = pd.to_datetime(nav["date"])
            m = nav.groupby(nav["date"].dt.to_period("M")).last()
            curves[name] = (m["nav"] / m["nav"].iloc[0])
            if bench_curve is None and m["benchmark_nav"].notna().any():
                b = m["benchmark_nav"].ffill().bfill()
                bench_curve = b / b.iloc[0]
        frame = pd.DataFrame(curves)
        if bench_curve is not None:
            frame["benchmark"] = bench_curve
        dd = frame / frame.cummax() - 1
        frame.index = frame.index.astype(str)
        dd.index = dd.index.astype(str)
        rows.sort(key=lambda x: (x["too_short"], -(x.get("cagr") or -9)))   # sub-1-year runs last
        out[window] = {"experiment": f"headline_{stamp}_{window}", "runs": rows,
                       "benchmark": rows[0]["benchmark"] if rows else None,
                       "growth_of_1": _records(frame.round(4).reset_index(names="month")),
                       "drawdown": _records(dd.round(4).reset_index(names="month"))}
    return out


def _run_row(r) -> dict:
    m = r.metrics or {}
    dq = r.data_quality or {}
    keys = ["cagr", "volatility", "sharpe", "sortino", "max_drawdown", "alpha", "beta", "information_ratio",
            "monthly_hit_rate", "annual_turnover", "cost_drag_annual", "years"]
    return {"run_id": r.id, "strategy": r.strategy_name, "start": r.start_date, "end": r.end_date,
            "benchmark": r.benchmark, **{k: m.get(k) for k in keys},
            "classification": dq.get("classification"), "exploratory_reasons": dq.get("exploratory_reasons", []),
            "benchmark_type": dq.get("benchmark_type"),
            "too_short": (m.get("years") or 0) < 1}


def research_summary(session: Session) -> dict:
    out = {}
    ic = bt_repo.latest_research(session, "factor_ic")
    if ic is not None:
        hz = (ic.results or {}).get("horizons", {})
        out["factor_ic"] = {
            h: {"ic_summary": [r for r in v.get("ic_summary", []) if r.get("column") in ("overall", *SUBSCORES)],
                "ic_by_regime": v.get("ic_by_regime")}
            for h, v in hz.items()}
        out["factor_ic"]["drop_one_21d"] = (ic.results or {}).get("drop_one_21d")
        out["factor_ic_as_of"] = ic.created_at
    for variant in ("price_only", "full"):
        wf = bt_repo.latest_research(session, f"walk_forward_{variant}")
        if wf is None:
            continue
        r = wf.results or {}
        out[f"walk_forward_{variant}"] = {
            "oos_start": r.get("oos_start"), "oos_end": r.get("oos_end"), "n_windows": r.get("n_windows"),
            "train_months": r.get("train_months"), "test_months": r.get("test_months"),
            "candidates": {k: {kk: v.get(kk) for kk in ("cagr", "sharpe", "max_drawdown", "alpha",
                                                        "information_ratio", "annual_turnover")}
                           for k, v in (r.get("candidates") or {}).items()},
            "stability": r.get("stability"), "ic_robust_weights": r.get("ic_robust_weights"),
            "data_quality": wf.data_quality}
    return out


# ------------------------------------------------------------------ models


def tracked_models(session: Session) -> list[dict]:
    from common.settings import universe_config
    from workers.jobs.common import default_index

    names = universe_config().get("tracked_models") or ["multi_factor_v1"]
    out = []
    for i, name in enumerate(names):
        cfg = load_scoring_config(name)
        run = score_repo.latest_run(session, name, None, default_index())
        from workers.jobs.history_jobs import historical_universe_config

        man = snapshots.manifest(historical_universe_config()["code"], cfg.model_version, cfg.config_hash)
        history = ({"n_dates": man.get("n_dates"), "first": man.get("first"), "last": man.get("last")}
                   if man.get("n_dates") else None)
        out.append({
            "model_version": cfg.model_version, "config_hash": cfg.config_hash,
            "role": "default" if i == 0 else "candidate",
            "weights": {g: round(w * 100, 2) for g, w in cfg.weights.items()},
            "rank_within": cfg.rank_within,
            "latest_run": {"as_of_date": run.as_of_date.isoformat(), "universe": run.universe,
                           "n_eligible": run.n_eligible} if run else None,
            "history": history,
        })
    return out


# ------------------------------------------------------------------ misc


def sectors_and_industries(session: Session) -> dict:
    rows = session.execute(select(Instrument.sector, Instrument.industry)
                           .where(Instrument.status == "active", Instrument.sector.is_not(None))).all()
    out: dict[str, set] = {}
    for sec, ind in rows:
        out.setdefault(sec, set())
        if ind:
            out[sec].add(ind)
    return {k: sorted(v) for k, v in sorted(out.items())}


def week_ago(d: date, weeks: int) -> date:
    return d - timedelta(weeks=weeks)
