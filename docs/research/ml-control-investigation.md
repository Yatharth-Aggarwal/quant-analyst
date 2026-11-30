# Investigation: the Phase 5a shuffled-target control

> **POST-HOC research record, 2026-11-30.** This document changes nothing about Phase 5a. The control failed as registered (seed 0, t = −2.03, against the rule |t| < 2). The verdict for `ml_price_v1` stays **NOT ACCEPTED**, and no criterion is reinterpreted. The purpose here is to understand the control's behaviour before any new ML pre-registration.

- **Code:** `workers/jobs/ml_control_investigation.py`.
- **Output:** `data/logs/ml_control_investigation.json` (local).
- **Inputs:** the frozen `quant_baseline_v1` inputs only, digest-checked. No data after 2026-11-20 is used.

## The question
In Phase 5a:
- The registered control for GB-21 (shuffled targets, seed 0) gave a residual-IC t of **−2.03**.
- A first post-hoc rerun with seeds 1–10 gave a mean t of −0.57.
- **10 of the 11** control t values were negative. Under a correct control that has a probability of about 0.01.

The candidate explanations were:
- a bias in the permutation;
- a bias from the ranks or the residualisation;
- Newey-West misbehaving on shuffled targets;
- a tail draw at seed 0;
- a control that does not behave like a null across permutations.

## Why a correct control cannot be biased
In the control, each date's targets are permuted across its stocks, independently for each date. Take a test date *d* in fold *k*:
- Fold *k*'s model is fitted only on dates before *d*, so it never sees *d*'s permutation.
- The residual *e* (from an OLS of *p* on q1 and q2) is therefore fixed before *d*'s permutation is drawn.
- For any fixed *e*, Spearman(*e*, π(*y*)) under a uniform random permutation π has the exact permutation null, which has mean 0.

The same holds date by date and seed by seed. Every per-date residual IC is a conditionally null draw, and control t values from different seeds are independent. A **directional** bias can therefore only come from a bug that breaks this independence, for example the test-date labels leaking into training. That would show up as a *positive* bias, not a negative one. The checks below test that argument empirically.

## Results

### 1. Does the permutation create a systematic relationship? No.
These checks cover seeds 0–20, both horizons, and all 469 dates.
- **Exact permutation:** every shuffled date is an exact permutation of its own defined targets, with the same values and the same missing positions.
- **No leftover relationship:** across 2,268 date × seed pairs (month-end dates, `y21`), the mean Spearman of the shuffled target is:
  - **−0.0005** with the original target (iid t −0.54);
  - **−0.0006** with q1 (t −0.61);
  - **−0.0009** with q2 (t −0.85).

### 2. Do the ranks or the residualisation create a directional bias? No.
**Method: evaluation-only permutation nulls.**
- The predictions are held fixed, and each test date's targets are permuted afresh 2,000 times.
- Each replicate goes through the registered pipeline unchanged: percentiles within the sample, the OLS residual on q1 and q2, Spearman, and the pooled Newey-West t.
- This uses GB-21's registered 66 evaluation dates.

| Fixed predictions | Null mean t | Null sd | Share negative | \|t\| ≥ 2 |
|---|---|---|---|---|
| Real GB-21 walk-forward predictions | −0.04 | 1.04 | 0.51 | 0.052 |
| Seed-0 noise model, permuting the original targets | −0.01 | 1.03 | 0.50 | 0.053 |
| Seed-0 noise model, permuting the seed-0 targets | −0.00 | 1.03 | 0.50 | 0.051 |
| Pure random predictions | +0.03 | 1.02 | 0.50 | 0.046 |
| Real GB-63 predictions | +0.03 | 1.04 | 0.49 | 0.056 |
| Real RL-21 predictions | −0.03 | 1.03 | 0.52 | 0.051 |

Every null is centred on zero and symmetric. The registered ranking, residualisation and pooling introduce no direction. In the full control below, the raw-IC t (no residualisation) behaves exactly like the residual-IC t: GB-21 means of −0.08 and −0.10. So residualisation is not the source of anything either.

### 3. Does Newey-West behave correctly? Yes. It is symmetric, and slightly liberal on 66 dates.
The check uses 200,000 iid N(0,1) series of length 66 (GB-21's number of dates):

| Lags | sd of t | \|t\| ≥ 2 |
|---|---|---|
| L = 0 | 1.02 | 5.2% |
| L = 1 (21-day head) | 1.04 | 5.6% |
| L = 3 (63-day head) | 1.08 | 6.5% |

The Bartlett estimator underestimates the standard error a little in short samples. That inflates both tails equally, so it cannot produce a negative drift.

### 4. Was seed 0 a tail event? Yes.
- Against its own exact permutation null (the seed-0 noise model, 2,000 fresh permutations), seed 0's t of −2.03 sits at the **2.3rd percentile**.
- Among the 61 full-pipeline control seeds below, it sits at the **4.9th percentile**.

### 5. Does the control behave as expected across independent permutations? Yes.
In the full control, each seed shuffles the targets, refits the whole walk-forward, and evaluates as registered.
- Seed 0 reproduces t = −2.0288 exactly.
- Seeds 1–10 reproduce the earlier diagnostic exactly.

| Control | Seeds | Mean t | sd | Share negative | Sign-test p | \|t\| ≥ 2 |
|---|---|---|---|---|---|---|
| GB-21, all | 0–60 | −0.10 | 1.12 | 0.62 | 0.07 | 9.8% |
| GB-21, new seeds only | 11–60 | **+0.03** | 1.12 | **0.56** | 0.48 | 8.0% |
| RL-21 | 0–100 | −0.01 | 1.01 | 0.49 | 0.84 | 6.9% |
| RL-63 | 0–100 | −0.06 | 1.04 | 0.55 | 0.32 | 5.9% |

- **The cluster was chance.** The 50 new GB-21 seeds are centred on zero with 56% negative. The 10-of-11 cluster does not persist.
- **The ridge heads agree.** Across 101 seeds each, they are centred on zero.
- **One open point:** the GB-21 spread is slightly wide, with sd 1.12 and |t| ≥ 2 in 6 of 61 seeds against about 3.4 expected at the 5.6% rate. That is a p of roughly 0.15, which this many seeds cannot resolve. It is symmetric (3 runs ≤ −2 and 3 runs ≥ +2), so it is not a directional bias.

## Conclusion
- **No bias found.** The control procedure is sound. Neither the permutation, the ranks, the residualisation nor Newey-West shows any directional bias.
- **Chance explains the failure.** Seed 0's t of −2.03 was a tail draw, about the 2nd–5th percentile. The 10-of-11 negative cluster came from chance, and it disappears with more seeds.
- **The real flaw is the rule.** The registered rule judges a single random draw against |t| < 2. A correct pipeline fails it in about 5–10% of runs, so it cannot tell a sound pipeline from a broken one.
- **Phase 5a is unchanged.** Its control is recorded as failed, as registered. The verdict did not depend on it anyway: both portfolio criteria failed on their own.

## A finding that matters more: noise models can look like signals on real returns
The investigation also took each model trained **only on shuffled labels** and scored it against the **real** returns, with the residual IC computed exactly as in Phase 5a.

| Noise models | Seeds | Mean t vs real returns | sd | Max | Share ≥ 2 |
|---|---|---|---|---|---|
| GB-21 | 61 | −0.14 | **1.27** | **3.43** | 4.9% |
| RL-21 | 101 | −0.22 | **1.32** | 2.84 | 4.0% |
| RL-63 | 101 | +0.12 | 1.15 | 2.22 | 2.0% |

- **Wider than the permutation null.** These t values spread more widely than the permutation null's sd of about 1.03. The seed-0 noise model alone reaches t = 2.00 against real returns, at the 97.5th percentile of its permutation null.
- **Likely cause.** A model that learned nothing is still a function of the price features. Its residual after removing q1 and q2 can carry exposure to other factors (volatility, size, short-term reversal), and those factors had persistent returns in 2021–2026. Real returns are not exchangeable across stocks the way permuted ones are.
- **Effect on the real result.** GB-21's t of **3.12** passes an exact permutation test (p = 0.0025 with 2,000 permutations, consistent with the registered Holm p of 0.004). Against the noise-model distribution it is less decisive: **1 of 61** noise models (t = 3.43) matched or beat it, and the next highest was 2.24.
- **What it doesn't mean.** This does not mean GB-21's signal is spurious. It means the right null for "information beyond the quant score" is wider than the one Phase 5a used, and that part of an apparent residual IC can come from incidental factor exposure.

## Implications for the next ML pre-registration (on hold)
These are recommendations for the design. They are not decisions, and they do not change Phase 5a.
1. **Multi-seed control.** Run at least 50 seeds and judge them as a distribution:
   - a mean t consistent with zero, for example |mean t| < 3 × sd/√n;
   - a two-sided sign test that is not rejected;
   - a share with |t| ≥ 2 that stays under a fixed binomial bound.

   A single seed against |t| < 2 has a false-failure rate of about 5–10%.
2. **A noise-model null for the real result.** Compare the real residual-IC t with the distribution of noise models scored on real returns, using the same seeds, and register the percentile it must exceed. Keep the exact permutation test as a second, cheaper check.
3. **Residualise on known factors, not only on q1 and q2.** Examples are volatility, size (liquidity), beta and 1-month reversal, so that incidental factor exposure is not counted as new information. Register the factor list in advance.
4. **Account for Newey-West being liberal on short samples.** Use a fixed critical value from simulation, or report the permutation p next to the t.
5. **Choose one universe for both training and scoring.** See Phase 5b, deviation 1.
6. **Keep the user's other conditions:** a clearly defined portfolio objective, fixed portfolio sizes and rebalance frequencies, regime-specific evaluation, and strictly forward-only validation on post-freeze data.
