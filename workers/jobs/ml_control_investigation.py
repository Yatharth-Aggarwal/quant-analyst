"""POST-HOC investigation of the Phase 5a shuffled-target control (docs/research/ml-control-investigation.md).

The registered control (GB-21, seed 0) gave residual-IC t = -2.03, failing |t| < 2, and a first
diagnostic (seeds 1-10) put 10 of the 11 control t values below zero. This module asks why. It
changes nothing about Phase 5a: its results, criteria and verdict stand as recorded.

  A  permutation integrity: is each date's shuffled target an exact permutation of its targets,
     and is it unrelated to the original target, q1 and q2?
  B  evaluation-only permutation nulls: fixed predictions (the real GB-21 walk-forward predictions,
     the seed-0 noise model's, and pure noise) against thousands of fresh permutations of the
     test-date targets, through the registered residualisation, Spearman and Newey-West
  C  Newey-West size on synthetic iid series of the same length
  D  the full control (refit on shuffled targets) for many more seeds: GB-21 seeds 0-60, and
     the ridge heads RL-21 / RL-63 for seeds 0-100;
     every noise model is also scored against the real targets

Run: ``python -m workers.jobs.ml_control_investigation [--quick]`` -> data/logs/ml_control_investigation.json
"""

from __future__ import annotations

import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import json
import logging
import sys
import time

import numpy as np
import pandas as pd

from backtesting.ml import protocol as P
from backtesting.ml.dataset import shuffle_targets
from backtesting.ml.folds import make_folds, month_end_dates
from backtesting.ml.stats import midrank_pct, newey_west_t, ols_residual, spearman
from backtesting.ml.walkforward import evaluate_dates, summarize, walk_forward
from common.settings import PROJECT_ROOT
from workers.jobs.baseline_jobs import canon

log = logging.getLogger(__name__)
OUT = PROJECT_ROOT / "data" / "logs" / "ml_control_investigation.json"
LABEL = "POST-HOC investigation of the Phase 5a shuffled-target control; not used for any decision"
REGISTERED_T = -2.0288
EVAL_PERMS = 2000
SYNTH_REPS = 200_000


# ------------------------------------------------------------------ vectorised statistics


def nw_t_rows(X: np.ndarray, lags: int) -> np.ndarray:
    """Row-wise ``stats.newey_west_t`` (Bartlett) for a (replicates x T) matrix."""
    T = X.shape[1]
    m = X.mean(axis=1, keepdims=True)
    d = X - m
    S = (d * d).sum(axis=1) / T
    for lag in range(1, min(lags, T - 1) + 1):
        S += 2 * (1 - lag / (lags + 1)) * (d[:, lag:] * d[:, :-lag]).sum(axis=1) / T
    se = np.sqrt(S / T)
    return m[:, 0] / se


def describe_t(t: np.ndarray) -> dict:
    t = np.asarray(t, dtype=float)
    t = t[np.isfinite(t)]
    n = len(t)
    neg = int((t < 0).sum())
    return {"n": n, "mean": float(t.mean()), "sd": float(t.std(ddof=1)), "median": float(np.median(t)),
            "se_mean": float(t.std(ddof=1) / np.sqrt(n)), "share_negative": neg / n,
            "share_le_-2": float((t <= -2).mean()), "share_ge_2": float((t >= 2).mean()),
            "share_abs_ge_2": float((np.abs(t) >= 2).mean()), "q05": float(np.quantile(t, 0.05)),
            "q95": float(np.quantile(t, 0.95)), "sign_test_p_two_sided": sign_test(neg, n)}


def sign_test(k: int, n: int) -> float:
    from scipy.stats import binomtest

    return float(binomtest(k, n, 0.5).pvalue) if n else float("nan")


# ------------------------------------------------------------------ A: permutation integrity


def permutation_integrity(data: pd.DataFrame, seeds) -> dict:
    me = set(month_end_dates(data["date"].unique()))
    rows = data["date"].isin(me)
    by_date = data.loc[rows].groupby("date").indices
    exact, corr = True, {"y_orig": [], "q1": [], "q2": []}
    for seed in seeds:
        sh = shuffle_targets(data, seed=seed)
        for h in P.HORIZONS:
            col = f"y{h}"
            a, b = data[col].to_numpy(), sh[col].to_numpy()
            if not (np.array_equal(np.isnan(a), np.isnan(b))):
                exact = False
            for _, pos in data.groupby("date").indices.items():
                va, vb = a[pos], b[pos]
                ok = ~np.isnan(va)
                if not np.array_equal(np.sort(va[ok]), np.sort(vb[ok])):
                    exact = False
        y0 = data.loc[rows, "y21"]
        ys = sh.loc[rows, "y21"]
        sub = data.loc[rows]
        for pos in by_date.values():
            idx = sub.index[pos]
            corr["y_orig"].append(spearman(ys.loc[idx], y0.loc[idx]))
            corr["q1"].append(spearman(ys.loc[idx], sub.loc[idx, "q1"]))
            corr["q2"].append(spearman(ys.loc[idx], sub.loc[idx, "q2"]))
    out = {"seeds": len(list(seeds)), "exact_permutation_every_date_and_horizon": exact}
    for k, v in corr.items():
        v = np.asarray(v, dtype=float)
        out[f"spearman_shuffled_y21_vs_{k}"] = {"n_date_seed": len(v), "mean": float(np.nanmean(v)),
                                                 "t_iid": float(np.nanmean(v) / (np.nanstd(v, ddof=1) / np.sqrt(len(v))))}
    return out


# ------------------------------------------------------------------ B: evaluation-only nulls


def eval_dates(per_date: pd.DataFrame, summary: dict) -> list:
    usable = per_date[(per_date["n"] >= P.MIN_STOCKS) & per_date["fold"].isin(summary["valid_fold_ids"])]
    return sorted(usable["date"])


def residual_ranks(data: pd.DataFrame, preds: pd.DataFrame, horizon: int, dates: list) -> list:
    """Per evaluation date: centred ranks of the residual e and of the target y (the registered
    sample: trade-set stocks with a defined target)."""
    y = f"y{horizon}"
    merged = data.merge(preds[["date", "instrument_id", "prediction"]], on=["date", "instrument_id"])
    out = []
    for d in dates:
        g = merged[(merged["date"] == d) & merged[y].notna()]
        p, q1, q2 = midrank_pct(g["prediction"]), midrank_pct(g["q1"]), midrank_pct(g["q2"])
        e = ols_residual(p, pd.DataFrame({"q1": q1, "q2": q2}))
        ok = e.notna() & g[y].notna()
        re = e[ok].rank().to_numpy(float)
        ry = g.loc[ok, y].rank().to_numpy(float)
        re, ry = re - re.mean(), ry - ry.mean()
        out.append((re / np.linalg.norm(re), ry / np.linalg.norm(ry), spearman(e, g[y])))
    return out


def permutation_null(samples: list, horizon: int, n_perm: int, seed: int) -> dict:
    """Each replicate permutes every date's targets afresh; the residual-IC series goes through the
    registered Newey-West t. Also the observed t of the unpermuted series."""
    rng = np.random.default_rng(seed)
    ic = np.empty((n_perm, len(samples)))
    for j, (re, ry, _) in enumerate(samples):
        perm = np.argsort(rng.random((n_perm, len(ry))), axis=1)
        ic[:, j] = ry[perm] @ re
    observed = np.array([s[2] for s in samples])
    t_obs = newey_west_t(observed, P.nw_lags(horizon))["t"]
    t_null = nw_t_rows(ic, P.nw_lags(horizon))
    return {"dates": len(samples), "observed_t": float(t_obs), "observed_mean": float(observed.mean()),
            "null_t": describe_t(t_null), "null_mean_ic": float(ic.mean()),
            "null_sd_ic_per_date": float(ic.std()),
            "permutation_p_one_sided": float((1 + (t_null >= t_obs).sum()) / (1 + n_perm)),
            "observed_t_percentile": float((t_null <= t_obs).mean())}


# ------------------------------------------------------------------ C: Newey-West size


def nw_size(T: int, lags: int, reps: int = SYNTH_REPS, seed: int = 0) -> dict:
    X = np.random.default_rng(seed).standard_normal((reps, T))
    t = nw_t_rows(X, lags)
    iid = X.mean(axis=1) / (X.std(axis=1, ddof=1) / np.sqrt(T))
    return {"T": T, "lags": lags, "nw": describe_t(t), "iid_se": describe_t(iid)}


# ------------------------------------------------------------------ D: full control


def full_control(data, folds, tr_index, kind: str, horizon: int, seeds, store: dict, key: str, save) -> None:
    done = store.setdefault(key, {})
    for seed in seeds:
        if str(seed) in done:
            continue
        t0 = time.monotonic()
        noise = shuffle_targets(data, seed=seed)
        p, _ = walk_forward(noise, kind, horizon, folds, tr_index)
        s = summarize(evaluate_dates(noise, p, horizon, folds), horizon, folds)
        # the same noise model scored against the REAL targets: how large a residual IC a model that
        # learned nothing reaches on real returns (the null the real result should be compared with)
        r = summarize(evaluate_dates(data, p, horizon, folds), horizon, folds)
        done[str(seed)] = {"t": s["residual_ic"]["t"], "mean": s["residual_ic"]["mean"], "n": s["n_dates"],
                           "valid_folds": s["valid_folds"], "ic_p_t": s["ic_p"]["t"], "ic_p_mean": s["ic_p"]["mean"],
                           "t_vs_real_targets": r["residual_ic"]["t"], "mean_vs_real_targets": r["residual_ic"]["mean"]}
        log.info("%s seed %d: residual IC t %.2f (ic_p t %.2f; vs real targets t %.2f) %.0fs", key, seed,
                 done[str(seed)]["t"], done[str(seed)]["ic_p_t"], done[str(seed)]["t_vs_real_targets"],
                 time.monotonic() - t0)
        if seed == 0 and key == "GB-21":
            if abs(done["0"]["t"] - REGISTERED_T) > 5e-4:
                raise RuntimeError(f"seed 0 t {done['0']['t']:.4f} does not reproduce the registered {REGISTERED_T}")
        save()


def main(quick: bool = False) -> dict:
    from workers.jobs.ml_shadow_jobs import frozen_dataset

    gb_seeds = range(0, 3 if quick else 61)
    rl_seeds = range(0, 5 if quick else 101)
    n_perm = 200 if quick else EVAL_PERMS
    res = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() and not quick else {}
    res["label"] = LABEL
    out_path = OUT.with_suffix(".quick.json") if quick else OUT

    def save():
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(canon(res), indent=1) + "\n", encoding="utf-8", newline="\n")

    t0 = time.monotonic()
    data, tr = frozen_dataset()
    folds = make_folds()
    log.info("dataset %s in %.0fs", data.shape, time.monotonic() - t0)

    # A
    res["A_permutation_integrity"] = permutation_integrity(data, range(0, 3 if quick else 21))
    log.info("A: %s", res["A_permutation_integrity"])
    save()

    # B: the registered evaluation dates of each test
    real = pd.read_parquet(next((PROJECT_ROOT / "data" / "ml" / "ml_price_v1").glob("*/predictions.parquet")))
    B = {}
    for kind, h in (("GB", 21), ("GB", 63), ("RL", 21)):
        key = f"{kind}-{h}"
        preds = real[real["test"] == key]
        per_date = evaluate_dates(data, preds, h, folds)
        summ = summarize(per_date, h, folds)
        dates = eval_dates(per_date, summ)
        samples = residual_ranks(data, preds, h, dates)
        B[f"real_predictions_{key}"] = permutation_null(samples, h, n_perm, seed=1000 + h)
        B[f"real_predictions_{key}"]["registered_t"] = summ["residual_ic"]["t"]
        log.info("B real %s: observed t %.2f, null %s", key, B[f"real_predictions_{key}"]["observed_t"],
                 B[f"real_predictions_{key}"]["null_t"])
        if key == "GB-21":
            noise0 = shuffle_targets(data, seed=0)
            p0, _ = walk_forward(noise0, "GB", 21, folds, tr.index)
            B["seed0_noise_model_vs_original_targets"] = permutation_null(
                residual_ranks(data, p0, 21, dates), 21, n_perm, seed=2000)
            B["seed0_noise_model_vs_seed0_targets"] = permutation_null(
                residual_ranks(noise0, p0, 21, dates), 21, n_perm, seed=2001)
            rnd = preds[["date", "instrument_id"]].copy()
            rnd["prediction"] = np.random.default_rng(3000).standard_normal(len(rnd))
            B["random_predictions"] = permutation_null(residual_ranks(data, rnd, 21, dates), 21, n_perm, seed=3001)
            res["registered_dates_GB-21"] = len(dates)
    res["B_evaluation_only_nulls"] = B
    save()

    # C
    n21 = res["registered_dates_GB-21"]
    res["C_newey_west_size"] = {f"L{L}": nw_size(n21, L, SYNTH_REPS // (10 if quick else 1)) for L in (0, 1, 3)}
    save()

    # D
    store = res.setdefault("D_full_control", {})
    full_control(data, folds, tr.index, "GB", 21, gb_seeds, store, "GB-21", save)
    full_control(data, folds, tr.index, "RL", 21, rl_seeds, store, "RL-21", save)
    full_control(data, folds, tr.index, "RL", 63, rl_seeds, store, "RL-63", save)
    summary = {}
    for key, runs in store.items():
        if key.startswith("summary"):
            continue
        t = np.array([v["t"] for v in runs.values()])
        tp = np.array([v["ic_p_t"] for v in runs.values()])
        tr_ = np.array([v["t_vs_real_targets"] for v in runs.values()])
        summary[key] = {"residual_ic_t": describe_t(t), "ic_p_t": describe_t(tp),
                        "noise_model_vs_real_targets_t": describe_t(tr_)}
        real_key = f"real_predictions_{key}"
        if real_key in res.get("B_evaluation_only_nulls", {}):
            obs = res["B_evaluation_only_nulls"][real_key]["registered_t"]
            summary[key]["real_t"] = obs
            summary[key]["share_noise_models_vs_real_at_or_above_real_t"] = float((tr_ >= obs).mean())
        if key == "GB-21":
            t_new = np.array([v["t"] for k, v in runs.items() if int(k) > 10])
            summary[key]["seeds_11_plus_residual_ic_t"] = describe_t(t_new) if len(t_new) > 1 else None
            summary[key]["seed0_percentile"] = float((t <= runs["0"]["t"]).mean())
    res["D_summary"] = summary
    res["seconds"] = round(time.monotonic() - t0)
    save()
    return res


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    out = main(quick="--quick" in sys.argv)
    print(json.dumps({k: v for k, v in canon(out).items() if k != "D_full_control"}, indent=1))
