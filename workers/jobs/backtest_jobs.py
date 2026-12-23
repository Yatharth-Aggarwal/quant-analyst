"""Phase 4 jobs: backtests, experiment grid, factor research, walk-forward validation.

Every run records: strategy spec + hash, cost model + hash, snapshot manifest (model
version, config hash, digest), price-dataset fingerprint and git commit, so results can
be reproduced exactly; and a data-quality section that marks results EXPLORATORY when
the inputs do not yet meet the validation rules.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import subprocess
import time
from datetime import date, timedelta
from functools import lru_cache

import numpy as np
import pandas as pd
from sqlalchemy import func, select

from backtesting.engine.simulator import MarketData, rebalance_signal_dates, run_backtest
from backtesting.metrics.performance import summarize
from backtesting.portfolio.costs import ZERO_COSTS, CostModel, load_cost_model
from backtesting.research import factor_ic as fic
from backtesting.research import walk_forward as wf
from backtesting.strategies.spec import (
    DOC_WEIGHTS,
    SignalSpec,
    StrategySpec,
    composite,
    list_strategies,
    load_strategy,
    resolve_weights,
    strategy_scores,
)
from common.settings import PROJECT_ROOT, get_settings
from database.models import CorporateAction, DataQualityIssue, FinancialStatement
from database.repositories import backtests as bt_repo
from database.repositories import instruments as inst_repo
from database.repositories import prices as price_repo
from database.repositories import snapshots
from database.session import session_scope
from quant_engine.regime import classify_regime
from quant_engine.scoring import SUBSCORES, load_scoring_config
from workers.jobs.history_jobs import historical_universe_config

log = logging.getLogger(__name__)
BENCHMARK_PREFERENCE = [("NIFTY_50_TRI", "TRI"), ("NIFTY_50", "price"), ("NIFTY_500_TRI", "TRI"),
                        ("NIFTY_500", "price")]


def code_version() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_ROOT, capture_output=True,
                             text=True, timeout=10).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=PROJECT_ROOT,
                               capture_output=True, text=True, timeout=10).stdout.strip()
        return f"{sha}{'-dirty' if dirty else ''}" or "unknown"
    except Exception:
        return "unknown"


# ------------------------------------------------------------------ market data


def load_benchmarks(s, start: date, end: date) -> tuple[dict[str, pd.Series], dict[str, str]]:
    benches, types = {}, {}
    for code, kind in BENCHMARK_PREFERENCE:
        b = price_repo.load_benchmark(s, code, start - timedelta(days=800), end)
        if not b.empty:
            benches[code], types[code] = b, kind
    return benches, types


def build_market(long: pd.DataFrame, sectors: pd.Series, benches: dict[str, pd.Series],
                 types: dict[str, str]) -> MarketData:
    """Wide backtest matrices from the long return panel (``load_return_panel``). Pure: the live
    research context and the frozen quant baseline build their market data through this one path."""
    tr = long.pivot_table(index="date", columns="instrument_id", values="tr", aggfunc="first")
    tv = long.pivot_table(index="date", columns="instrument_id", values="traded_value", aggfunc="first")
    tr = tr.reindex(columns=sorted(tr.columns))
    tv = tv.reindex(index=tr.index, columns=tr.columns)
    adv20 = tv.rolling(20, min_periods=10).mean()
    vol = tr.ffill().pct_change(fill_method=None).rolling(60, min_periods=20).std()
    return MarketData(tr=tr, adv20=adv20, vol=vol, sectors=sectors, benchmarks=benches, benchmark_types=types)


def regimes_for(market: MarketData, dates: list) -> pd.Series:
    """``regime_rules_v1`` on the Nifty 50 price index at each snapshot date."""
    bench_price = market.benchmarks.get("NIFTY_50", pd.Series(dtype=float))
    if bench_price.empty:
        return pd.Series(dtype=object)
    return pd.Series({d: classify_regime(bench_price, d)["regime"] for d in dates})


# ------------------------------------------------------------------ research context


class ResearchContext:
    """Market data + snapshot panel loaded once and reused for many backtests."""

    def __init__(self, model: str = "multi_factor_v1", start: date | None = None, end: date | None = None,
                 market: MarketData | None = None, universe: str | None = None):
        """``market`` given (e.g. the frozen quant baseline's inputs) replaces the database load."""
        t0 = time.monotonic()
        self.config = load_scoring_config(model)
        self.universe = universe or historical_universe_config()["code"]
        long = snapshots.load_panel(self.universe, self.config.model_version, self.config.config_hash, start, end)
        if long.empty:
            raise RuntimeError("no historical snapshots: run `qa score-history` first")
        long["date"] = pd.to_datetime(long["date"])
        self.panel = {d: g.drop(columns=["date"]).set_index("instrument_id") for d, g in long.groupby("date")}
        self.dates = sorted(self.panel)
        self.manifest = snapshots.manifest(self.universe, self.config.model_version, self.config.config_hash)
        with session_scope() as s:
            self.fingerprint = bt_repo.dataset_fingerprint(s)
            if market is None:
                market = self._market(s, self.dates[0] - timedelta(days=120), end or date.today())
            self.market = market
            self.instruments = inst_repo.instruments_frame(s).set_index("instrument_id")
            self.pit_counts = self._pit_counts(s)
            self.action_counts = dict(s.execute(select(CorporateAction.source, func.count())
                                                .group_by(CorporateAction.source)).all())
            self.open_jump_issues = s.scalar(select(func.count()).where(
                DataQualityIssue.status == "open", DataQualityIssue.check_name == "price_jump")) or 0
        self.regimes = regimes_for(self.market, self.dates)
        self.code_version = code_version()
        self.load_seconds = round(time.monotonic() - t0, 1)
        log.info("research context: %d snapshots, %d instruments, %.1fs", len(self.dates),
                 self.market.tr.shape[1], self.load_seconds)

    def with_panel(self, panel: dict, config, label: str) -> ResearchContext:
        """Same market data, regimes and data-quality context with a rescored snapshot panel
        (research variants of the scoring model). Shallow copy: nothing is reloaded."""
        other = copy.copy(self)
        other.panel = panel
        other.dates = sorted(panel)
        other.config = config
        other.manifest = {**self.manifest, "variant": label, "model_version": config.model_version,
                          "config_hash": config.config_hash, "rescored_from": self.manifest.get("digest")}
        return other

    def _market(self, s, start: date, end: date) -> MarketData:
        key = hashlib.sha256(json.dumps([self.fingerprint, str(start), str(end)], default=str).encode()).hexdigest()[:16]
        cache_dir = get_settings().cache_dir
        path = cache_dir / f"returns_{key}.parquet"
        if path.exists():
            long = pd.read_parquet(path)
        else:
            long = price_repo.load_return_panel(s, start, end)
            cache_dir.mkdir(parents=True, exist_ok=True)
            long.to_parquet(path, index=False)
        sectors = inst_repo.instruments_frame(s).set_index("instrument_id")["sector"]
        benches, types = load_benchmarks(s, start, end)
        return build_market(long, sectors, benches, types)

    def _pit_counts(self, s) -> dict:
        rows = s.execute(select(FinancialStatement.pit_quality, func.count())
                         .group_by(FinancialStatement.pit_quality)).all()
        return {k: int(v) for k, v in rows}

    def primary_benchmark(self) -> tuple[str | None, pd.Series | None]:
        """First preferred benchmark whose history covers the whole research window, so a TRI
        imported only for recent years never silently replaces the price index for early backtests."""
        need_from = pd.Timestamp(self.dates[0]) + pd.Timedelta(days=10)
        need_to = pd.Timestamp(self.dates[-1]) - pd.Timedelta(days=10)
        for code, _ in BENCHMARK_PREFERENCE:
            b = self.market.benchmarks.get(code)
            if b is not None and not b.empty and b.index.min() <= need_from and b.index.max() >= need_to:
                return code, b
        return None, None

    def coverage(self, spec: StrategySpec, min_share: float = 0.5) -> pd.Series:
        """Share of eligible names with a usable signal, per snapshot date."""
        out = {}
        for d in self.dates:
            snap = self.panel[d]
            elig = snap[snap["eligible"].fillna(False).astype(bool)]
            if elig.empty:
                continue
            if spec.signal.type == "composite" and spec.signal.weights == "walk_forward":
                out[d] = 1.0
                continue
            if spec.signal.type == "filter_only" and spec.filters:
                from quant_engine.ranking import FILTERS

                fields = [FILTERS[f].field for f in spec.filters if f in FILTERS]
                present = [f for f in fields if f in elig]
                out[d] = float(elig[present].notna().all(axis=1).mean()) if len(present) == len(fields) else 0.0
            else:
                out[d] = len(strategy_scores(elig, spec)) / len(elig)
        return pd.Series(out)

    def effective_start(self, spec: StrategySpec, min_share: float = 0.5) -> pd.Timestamp | None:
        cov = self.coverage(spec)
        ok = cov[cov >= min_share]
        return ok.index[0] if len(ok) else None

    def fundamental_coverage_by_year(self) -> dict:
        rows = {}
        for d in self.dates:
            snap = self.panel[d]
            elig = snap[snap["eligible"].fillna(False).astype(bool)]
            if len(elig):
                rows.setdefault(d.year, []).append(float(elig["quality"].notna().mean()))
        return {y: round(float(np.mean(v)), 3) for y, v in rows.items()}

    def data_quality(self, uses_fundamentals: bool, start, end, benchmark: str | None) -> dict:
        est = self.pit_counts.get("estimated", 0)
        rep = self.pit_counts.get("reported", 0)
        est_share = est / (est + rep) if (est + rep) else None
        fyears = [y for y, v in self.fundamental_coverage_by_year().items()
                  if v >= 0.5 and pd.Timestamp(start).year <= y <= pd.Timestamp(end).year]
        reasons = []
        if uses_fundamentals and est_share:
            reasons.append(f"fundamental publication dates are ESTIMATED for {est_share:.0%} of statements "
                           "(period end + 45/60 days), not verified filing timestamps")
        if uses_fundamentals:
            reasons.append("fundamental signals exist only for currently listed companies (yfinance has no "
                           "data for delisted stocks; ~77% universe coverage), so survivorship bias remains for "
                           "fundamental strategies")
        if uses_fundamentals and len(fyears) < 3:
            reasons.append(f"fundamental sample covers only {len(fyears)} calendar year(s) with >=50% coverage")
        btype = self.market.benchmark_types.get(benchmark or "", None)
        return {
            "classification": "exploratory" if reasons else "standard",
            "exploratory_reasons": reasons,
            "universe_method": f"{self.universe}: top-{historical_universe_config()['size']} by 126-session median "
                               "traded value, includes later-delisted stocks (survivorship-free proxy; NOT true "
                               "historical Nifty 500 membership)",
            "benchmark": benchmark, "benchmark_type": btype,
            "benchmark_note": None if btype == "TRI" else
            "price index (excludes dividends, roughly 1.2-1.5%/yr); import TRI with `qa import-benchmark`",
            "fundamental_estimated_share": est_share,
            "fundamental_coverage_by_year": self.fundamental_coverage_by_year(),
            "corporate_actions_by_source": self.action_counts,
            "open_price_jump_issues": self.open_jump_issues,
            "historical_data_quality_blocks": "not applied (data-quality issues are current-state only)",
            "sector_classification": "current NSE / Yahoo classification applied to history; delisted stocks "
                                     "without a classification are normalised against the whole universe",
        }


@lru_cache(maxsize=2)
def get_context(model: str = "multi_factor_v1") -> ResearchContext:
    return ResearchContext(model)


def reset_context() -> None:
    get_context.cache_clear()


# ------------------------------------------------------------------ single backtest


def _spec(strategy: str | StrategySpec | dict) -> StrategySpec:
    if isinstance(strategy, StrategySpec):
        return strategy
    if isinstance(strategy, dict):
        from backtesting.strategies.spec import spec_from_dict

        return spec_from_dict(strategy)
    return load_strategy(strategy)


def run_strategy(strategy, start: date | None = None, end: date | None = None, cost: str | CostModel = "india_delivery_v1",
                 capital: float = 1e7, experiment: str | None = None, save: bool = True,
                 ctx: ResearchContext | None = None, score_fn=None, respect_coverage: bool = True,
                 cash_rate: float = 0.0, rules: str = "rules_v1", rule_options: dict | None = None) -> dict:
    """``rules``: ``rules_v1`` is the original simulator (pinned by quant_baseline_v1); ``rules_v2`` is the
    corrected one (docs/plans/phase-4.6-corrected-backtests.md), with optional ``rule_options``."""
    if rules not in ("rules_v1", "rules_v2"):
        raise ValueError(f"unknown backtest rules {rules!r}")
    ctx = ctx or get_context()
    spec = _spec(strategy)
    if spec.signal.type == "composite" and spec.signal.weights == "walk_forward" and score_fn is None:
        raise ValueError("optimized_multi_factor is only defined out-of-sample; run `qa walk-forward`")
    cost_model = cost if isinstance(cost, CostModel) else load_cost_model(cost)
    start_ts = pd.Timestamp(start) if start else ctx.dates[0]
    end_ts = pd.Timestamp(end) if end else ctx.market.sessions[-1]
    eff = ctx.effective_start(spec) if respect_coverage else start_ts
    notes = []
    if eff is None:
        raise ValueError(f"{spec.name}: the signal never reaches 50% coverage of the universe")
    if eff > start_ts:
        notes.append(f"start moved from {start_ts.date()} to {eff.date()}: signal coverage < 50% before")
        start_ts = eff
    if rules == "rules_v2":
        from backtesting.engine.simulator_v2 import run_backtest_v2

        result = run_backtest_v2(spec, ctx.market, ctx.panel, cost_model, start_ts, end_ts, capital,
                                 score_fn=score_fn, regimes=ctx.regimes, cash_rate=cash_rate, **(rule_options or {}))
    else:
        result = run_backtest(spec, ctx.market, ctx.panel, cost_model, start_ts, end_ts, capital, score_fn=score_fn,
                              regimes=ctx.regimes, cash_rate=cash_rate)
    if cash_rate:
        notes.append(f"uninvested weight earns {cash_rate:.1%} a year")
    if result.nav.empty:
        raise ValueError(f"{spec.name}: empty backtest between {start_ts.date()} and {end_ts.date()}")
    rf = get_settings().risk_free_rate
    bcode, bseries = ctx.primary_benchmark()
    bench_nav = None
    if bseries is not None:
        b = bseries.reindex(result.nav.index).ffill().dropna()
        bench_nav = b / b.iloc[0] * capital if len(b) else None
    regimes = ctx.regimes
    metrics = summarize(result.nav, bench_nav, rf, result.stints, result.trades, result.turnover, result.costs,
                        regimes, result.n_holdings, result.cash)
    metrics["notes"] = notes + result.notes[:20]
    bench_metrics = summarize(bench_nav, None, rf, regimes=regimes) if bench_nav is not None else None
    dq = ctx.data_quality(spec.uses_fundamentals, start_ts, end_ts, bcode)
    fingerprint = {"snapshots": ctx.manifest, "prices": ctx.fingerprint, "cost_model_hash": cost_model.hash}
    out = {"strategy": spec.name, "spec_hash": spec.hash, "rebalance": spec.rebalance,
           "top_n": spec.portfolio.top_n, "weighting": spec.portfolio.weighting, "metrics": metrics,
           "benchmark": bcode, "benchmark_metrics": bench_metrics, "data_quality": dq, "result": result,
           "benchmark_nav": bench_nav}
    if save:
        with session_scope() as s:
            out["run_id"] = bt_repo.save_backtest(
                s, result=result, metrics=metrics, benchmark_metrics=bench_metrics, cost_model=cost_model.to_dict(),
                start=start_ts, end=end_ts, universe=ctx.universe, benchmark=bcode, benchmark_nav=bench_nav,
                fingerprint=fingerprint, code_version=ctx.code_version, data_quality=dq, experiment=experiment)
    return out


def headline(row: dict) -> dict:
    m = row["metrics"]
    keys = ["start", "end", "years", "cagr", "volatility", "sharpe", "sortino", "max_drawdown", "calmar", "alpha",
            "beta", "information_ratio", "tracking_error", "monthly_hit_rate", "annual_turnover", "cost_drag_annual",
            "win_rate", "profit_factor", "avg_holdings"]
    return {"strategy": row["strategy"], "rebalance": row["rebalance"], "top_n": row["top_n"],
            "weighting": row["weighting"], **{k: m.get(k) for k in keys},
            "classification": row["data_quality"]["classification"], "run_id": row.get("run_id")}


# ------------------------------------------------------------------ experiment grid


def run_grid(strategies: list[str] | None = None, rebalances=("W", "M", "Q"), top_ns=(10, 20, 30, 50),
             weightings=("equal", "inverse_vol"), experiment: str | None = None,
             cost: str = "india_delivery_v1") -> dict:
    """Every strategy x rebalance x top-N x weighting, each from its own effective start."""
    ctx = get_context()
    specs = [s for s in list_strategies() if s.role == "strategy" and s.signal.weights != "walk_forward"]
    if strategies:
        specs = [s for s in specs if s.name in strategies]
    experiment = experiment or f"grid_{date.today():%Y%m%d}"
    rows = []
    for spec in specs:
        for reb in rebalances:
            for n in top_ns:
                for wgt in weightings:
                    try:
                        rows.append(headline(run_strategy(spec.variant(rebalance=reb, top_n=n, weighting=wgt),
                                                          cost=cost, experiment=experiment, ctx=ctx)))
                    except ValueError as exc:
                        log.warning("%s %s/%s/%s skipped: %s", spec.name, reb, n, wgt, exc)
        log.info("grid: %s done", spec.name)
    return {"experiment": experiment, "rows": rows}


FUNDAMENTAL_WINDOW_ANCHORS = ["quality_only", "value_only"]


def fundamental_window_start(ctx: ResearchContext) -> pd.Timestamp:
    """First snapshot where quality AND valuation sub-scores cover >= 50% of the universe."""
    anchors = [ctx.effective_start(load_strategy(n)) for n in FUNDAMENTAL_WINDOW_ANCHORS]
    anchors = [a for a in anchors if a is not None]
    return max(anchors) if anchors else ctx.dates[0]


def headline_comparison(rebalance: str = "M", top_n: int = 20, weighting: str = "equal",
                        cost: str = "india_delivery_v1", experiment: str | None = None) -> dict:
    """Side-by-side headline configuration on two windows:
    * long        - full history (price-based signals; fundamental ones start when their data does)
    * fundamental - common start once quality/valuation coverage exists, so every strategy and
                    baseline is compared on IDENTICAL dates
    """
    ctx = get_context()
    experiment = experiment or f"headline_{date.today():%Y%m%d}"
    specs = [s for s in list_strategies() if s.signal.weights != "walk_forward"]
    fund_start = fundamental_window_start(ctx)
    windows = {"long": None, "fundamental": fund_start}
    out = {"experiment": experiment, "config": {"rebalance": rebalance, "top_n": top_n, "weighting": weighting},
           "windows": {k: (v.date().isoformat() if v is not None else "full") for k, v in windows.items()},
           "tables": {}}
    for wname, wstart in windows.items():
        rows = []
        for spec in specs:
            v = spec if spec.role == "baseline" else spec.variant(rebalance=rebalance, top_n=top_n,
                                                                  weighting=weighting)
            v = v.variant(rebalance=rebalance)
            costm = ZERO_COSTS if spec.name == "universe_equal_weight" else cost
            try:
                row = headline(run_strategy(v, start=wstart, cost=costm, experiment=f"{experiment}_{wname}",
                                            ctx=ctx))
                row["window"] = wname
                row["same_window_as_peers"] = wstart is None or row["start"] == wstart.date().isoformat()
                rows.append(row)
            except ValueError as exc:
                rows.append({"strategy": spec.name, "window": wname, "skipped": str(exc)})
        bcode, bser = ctx.primary_benchmark()
        out["tables"][wname] = rows
    out["benchmark"] = bcode
    return out


# ------------------------------------------------------------------ factor research


def factor_research(horizons=(5, 21, 63), save: bool = True) -> dict:
    ctx = get_context()
    cfg = ctx.config
    factor_cols = [f for f in cfg.factors]
    directions = {f: spec.higher_is_better for f, spec in cfg.factors.items()}
    columns = [*SUBSCORES, "overall", *factor_cols]
    out: dict = {"horizons": {}, "snapshots": ctx.manifest}
    years = pd.Series({d: d.year for d in ctx.dates})
    monthly = rebalance_signal_dates(ctx.dates, "M")
    monthly_panel = {d: ctx.panel[d] for d in monthly}
    for h in horizons:
        fwd = fic.forward_returns(ctx.market.tr, ctx.dates, h)
        ic = fic.rank_ic(ctx.panel, fwd, columns, directions)
        summary = fic.summarize_ic(ic, h)
        neutral = fic.summarize_ic(fic.rank_ic(ctx.panel, fwd, [*SUBSCORES, "overall"], sector_neutral=True), h)
        out["horizons"][str(h)] = {
            "ic_summary": summary.round(4).reset_index().to_dict(orient="records"),
            "sector_neutral_ic": neutral.round(4).reset_index().to_dict(orient="records"),
            "ic_by_year": fic.ic_by_group(ic[[*SUBSCORES, "overall"]], years).round(4).to_dict(orient="index"),
            "ic_by_regime": fic.ic_by_group(ic[[*SUBSCORES, "overall"]], ctx.regimes).round(4).to_dict(orient="index"),
        }
        if h == 21:
            mfwd = fwd.loc[fwd.index.isin(monthly)]
            out["quintiles_21d"] = [fic.quantile_returns(monthly_panel, mfwd, c) for c in [*SUBSCORES, "overall"]]
            out["drop_one_21d"] = fic.drop_one_attribution(ctx.panel, fwd, SUBSCORES, "doc").round(4) \
                .reset_index(names="variant").to_dict(orient="records")
    out["subscore_correlation"] = fic.subscore_correlation(ctx.panel, SUBSCORES).round(3).to_dict()
    out["sector_concentration"] = sector_concentration(ctx)
    dq = ctx.data_quality(True, ctx.dates[0], ctx.dates[-1], ctx.primary_benchmark()[0])
    if save:
        with session_scope() as s:
            out["research_id"] = bt_repo.save_research(s, "factor_ic", {"horizons": list(horizons)}, out, dq,
                                                       ctx.code_version)
    out["data_quality"] = dq
    return out


def sector_concentration(ctx: ResearchContext, top_n: int = 20) -> dict:
    """Sector weights of the multi-factor top-N vs the universe, by snapshot month."""
    spec = load_strategy("multi_factor_v1").variant(top_n=top_n)
    eff = ctx.effective_start(spec)
    port, univ = [], []
    for d in rebalance_signal_dates([d for d in ctx.dates if eff is not None and d >= eff], "M"):
        snap = ctx.panel[d]
        elig = snap[snap["eligible"].fillna(False).astype(bool)]
        sc = strategy_scores(elig, spec).sort_values(ascending=False).head(top_n)
        sec = elig["sector"].fillna("Unknown")
        port.append(sec.reindex(sc.index).value_counts(normalize=True).rename(d))
        univ.append(sec.value_counts(normalize=True).rename(d))
    if not port:
        return {}
    p = pd.DataFrame(port).fillna(0).mean().sort_values(ascending=False)
    u = pd.DataFrame(univ).fillna(0).mean()
    table = pd.DataFrame({"top20_weight": p, "universe_weight": u.reindex(p.index)}).fillna(0)
    table["overweight"] = table["top20_weight"] - table["universe_weight"]
    fin = pd.DataFrame(port).fillna(0).get("Financial Services")
    return {"average": table.round(4).reset_index(names="sector").to_dict(orient="records"),
            "financials_top20_weight_by_year": fin.groupby(fin.index.year).mean().round(3).to_dict()
            if fin is not None else {}}


# ------------------------------------------------------------------ walk-forward


def walk_forward(variant: str = "price_only", train_months: int | None = None, test_months: int | None = None,
                 horizon: int = 21, top_n: int = 20, rebalance: str = "M", cost: str = "india_delivery_v1",
                 save: bool = True, ctx: ResearchContext | None = None, doc_weights: dict | None = None,
                 label: str | None = None) -> dict:
    """Out-of-sample comparison of doc / equal / ic_robust weightings.

    ``doc_weights`` is the model's own fixed weighting (default: v1's); sub-scores with zero weight
    there are left out of all three candidates, so a merged model is compared like for like.
    """
    ctx = ctx or get_context()
    base_weights = doc_weights or DOC_WEIGHTS
    if variant == "price_only":
        subs = [g for g in ["momentum", "technical", "risk"] if base_weights.get(g, 0) > 0]
        train_months, test_months = train_months or 36, test_months or 12
        start = ctx.dates[0]
    else:
        subs = [g for g in SUBSCORES if base_weights.get(g, 0) > 0]
        train_months, test_months = train_months or 12, test_months or 6
        # the full model only exists once fundamental sub-scores do
        start = fundamental_window_start(ctx)
    dates = [d for d in rebalance_signal_dates(ctx.dates, "M") if d >= start]
    # weight estimation uses every weekly snapshot in the train window (more observations);
    # the leakage guard still drops any date whose forward window reaches the test period
    ic_dates = [d for d in ctx.dates if d >= start]
    fwd = fic.forward_returns(ctx.market.tr, ic_dates, horizon)
    ic = fic.rank_ic({d: ctx.panel[d] for d in ic_dates}, fwd, subs)
    windows = wf.make_windows(dates, train_months=train_months, test_months=test_months, start=start)
    if not windows:
        raise ValueError(f"not enough history for {train_months}m train / {test_months}m test windows")
    schedule = wf.window_weights(ic, windows, ctx.market.sessions, horizon, subs)
    lookup = wf.weights_lookup(schedule)
    oos_start, oos_end = windows[0].test_start, windows[-1].test_end
    doc = resolve_weights({g: base_weights[g] for g in subs}, subs)
    equal = resolve_weights("equal", subs)
    candidates = {"doc_weights": doc, "equal_weights": equal, "ic_robust": None}
    experiment = f"walk_forward_{label + '_' if label else ''}{variant}_{date.today():%Y%m%d}"
    results, per_window = {}, {}
    for name, fixed in candidates.items():
        spec = StrategySpec(name=f"wf_{label + '_' if label else ''}{variant}_{name}",
                            signal=SignalSpec("composite", weights=fixed or "equal"),
                            rebalance=rebalance).variant(top_n=top_n)

        def score_fn(elig, spec, s, fixed=fixed):
            w = fixed or lookup(s) or equal
            return composite(elig, w).dropna()

        r = run_strategy(spec, oos_start, oos_end, cost=cost, experiment=experiment, ctx=ctx, score_fn=score_fn,
                         respect_coverage=False, save=save)
        results[name] = headline(r)
        nav, bnav = r["result"].nav, r["benchmark_nav"]
        rows = []
        for w in windows:
            seg = nav[(nav.index >= w.test_start) & (nav.index <= w.test_end)]
            if len(seg) < 5:
                continue
            ret = float(seg.iloc[-1] / seg.iloc[0] - 1)
            bseg = bnav.reindex(seg.index).ffill() if bnav is not None else None
            bret = float(bseg.iloc[-1] / bseg.iloc[0] - 1) if bseg is not None and bseg.notna().all() else np.nan
            rows.append({"test_start": w.test_start.date().isoformat(), "test_end": w.test_end.date().isoformat(),
                         "return": ret, "benchmark_return": bret, "excess": ret - bret})
        per_window[name] = rows
    stability = {}
    doc_ex = pd.Series([r["return"] for r in per_window["doc_weights"]])
    for name, rows in per_window.items():
        ex = pd.Series([r["excess"] for r in rows])
        rets = pd.Series([r["return"] for r in rows])
        stability[name] = {
            "windows": len(rows), "mean_window_excess": float(ex.mean()), "std_window_excess": float(ex.std(ddof=1))
            if len(ex) > 1 else np.nan, "worst_window_excess": float(ex.min()) if len(ex) else np.nan,
            "pct_windows_beating_benchmark": float((ex > 0).mean()) if len(ex) else np.nan,
            "pct_windows_beating_doc_weights": float((rets.values > doc_ex.values).mean())
            if name != "doc_weights" and len(rets) == len(doc_ex) else None,
        }
    out = {
        "variant": variant, "subscores": subs, "horizon": horizon, "train_months": train_months,
        "test_months": test_months, "oos_start": oos_start.date().isoformat(), "oos_end": oos_end.date().isoformat(),
        "n_windows": len(windows), "candidates": results, "per_window": per_window, "stability": stability,
        "ic_robust_weights": [{"test_start": s["window"].test_start.date().isoformat(),
                               "train_dates": s["train_dates"], **{k: round(v, 4) for k, v in s["weights"].items()}}
                              for s in schedule],
        "small_sample": len(windows) < 4,
        "objective": "robustness across windows and regimes, not maximum historical return",
    }
    dq = ctx.data_quality(variant != "price_only", oos_start, oos_end, ctx.primary_benchmark()[0])
    if save:
        with session_scope() as s:
            out["research_id"] = bt_repo.save_research(s, f"walk_forward_{label + '_' if label else ''}{variant}",
                                                       {k: out[k] for k in ("variant", "horizon", "train_months",
                                                                            "test_months")}, out, dq,
                                                       ctx.code_version)
    out["data_quality"] = dq
    return out
