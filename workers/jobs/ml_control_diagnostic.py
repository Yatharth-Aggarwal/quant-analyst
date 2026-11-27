"""POST-HOC diagnostic, not used for any decision: the pre-registered shuffled-target control for
ml_price_v1 GB-21 (seed 0) gave residual-IC t = -2.03, failing |t| < 2. This re-runs the same
control with seeds 1..10 to check whether the pipeline's null distribution is centred on zero
(a pipeline bias) or seed 0 was a tail draw. The verdict of the study does not change either way.

Run: ``python -m workers.jobs.ml_control_diagnostic`` -> data/logs/ml_price_v1_control_diagnostic.json
"""

from __future__ import annotations

import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import json
import logging

import numpy as np
import pandas as pd

from backtesting.ml import protocol as P
from backtesting.ml.dataset import build_dataset, shuffle_targets
from backtesting.ml.folds import make_folds
from backtesting.ml.walkforward import evaluate_dates, summarize, walk_forward
from backtesting.research.factor_ic import forward_returns
from common.settings import PROJECT_ROOT
from quant_engine.regime import classify_regime
from workers.jobs.ml_jobs import frozen_contexts

log = logging.getLogger(__name__)
SEEDS = range(1, 11)


def main() -> dict:
    _, _, market, ctx1, ctx2 = frozen_contexts()
    cutoff = pd.Timestamp(P.DATA_CUTOFF)
    tr = market.tr[market.tr.index <= cutoff]
    dates = [d for d in ctx1.dates if d <= cutoff]
    fwd = {h: forward_returns(tr, dates, h, lag=P.ENTRY_LAG) for h in P.HORIZONS}
    bench = market.benchmarks["NIFTY_50"]
    bench = bench[bench.index <= cutoff]
    regimes = {d: classify_regime(bench, d) for d in dates}
    data = build_dataset({d: ctx1.panel[d] for d in dates}, {d: ctx2.panel[d] for d in dates}, fwd, regimes)
    folds = make_folds()
    out = {}
    for seed in SEEDS:
        noise = shuffle_targets(data, seed=seed)
        p, _ = walk_forward(noise, "GB", 21, folds, tr.index)
        s = summarize(evaluate_dates(noise, p, 21, folds), 21, folds)
        out[seed] = {"mean": s["residual_ic"]["mean"], "t": s["residual_ic"]["t"]}
        log.info("seed %d: residual IC %.4f t %.2f", seed, out[seed]["mean"], out[seed]["t"])
    ts = np.array([v["t"] for v in out.values()])
    res = {"label": "POST-HOC diagnostic of the shuffled-target control; not used for any decision",
           "registered_seed_0_t": -2.0288, "seeds": out, "mean_t": float(ts.mean()), "sd_t": float(ts.std(ddof=1)),
           "share_abs_t_ge_2": float((np.abs(ts) >= 2).mean())}
    path = PROJECT_ROOT / "data" / "logs" / "ml_price_v1_control_diagnostic.json"
    path.write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print(json.dumps(main(), indent=1))
