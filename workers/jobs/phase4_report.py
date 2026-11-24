"""Run the Phase 4 research suite in one process and write a JSON report.

    python -m workers.jobs.phase4_report [--grid]
"""

from __future__ import annotations

import json
import logging
import sys
import time

from common.settings import PROJECT_ROOT
from workers.jobs import backtest_jobs as bj


def main(grid: bool = False) -> dict:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("yfinance", "urllib3", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    t0 = time.monotonic()
    ctx = bj.get_context()
    out = {"context": {"snapshots": ctx.manifest, "load_seconds": ctx.load_seconds,
                       "instruments": int(ctx.market.tr.shape[1]), "sessions": int(ctx.market.tr.shape[0]),
                       "benchmarks": ctx.market.benchmark_types, "code_version": ctx.code_version}}
    steps = [("headline", lambda: bj.headline_comparison()),
             ("factor_research", lambda: bj.factor_research()),
             ("walk_forward_price_only", lambda: bj.walk_forward("price_only")),
             ("walk_forward_full", lambda: bj.walk_forward("full"))]
    if grid:
        steps.append(("grid", lambda: bj.run_grid()))
    for name, fn in steps:
        t = time.monotonic()
        try:
            out[name] = fn()
        except Exception as exc:  # keep the rest of the suite running
            logging.exception("%s failed", name)
            out[name] = {"error": f"{exc.__class__.__name__}: {exc}"}
        out.setdefault("timing_s", {})[name] = round(time.monotonic() - t, 1)
        _write(out)
    out["timing_s"]["total"] = round(time.monotonic() - t0, 1)
    _write(out)
    return out


def _write(out: dict) -> None:
    path = PROJECT_ROOT / "data" / "logs" / "phase4_report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main(grid="--grid" in sys.argv)
