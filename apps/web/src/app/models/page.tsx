import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { Badge, Caveat, Card, PageHeader, Skeleton, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { date, num, pct, SUBSCORE_LABEL } from "@/lib/format";
import { SUBSCORES } from "@/lib/types";

export const metadata: Metadata = { title: "Models" };

type ModelInfo = {
  model_version: string;
  config_hash: string;
  role: "default" | "candidate";
  weights: Record<string, number>;
  rank_within: string | null;
  latest_run: { as_of_date: string; universe: string; n_eligible: number } | null;
  history: { n_dates: number; first: string; last: string } | null;
};

type Bt = {
  cagr: number;
  sharpe: number;
  max_drawdown: number;
  information_ratio: number;
  alpha: number;
  annual_turnover: number;
  yearly: Record<string, number>;
  bench_yearly: Record<string, number>;
};
type Variant = { changes: string[]; description: string[]; backtest: { long: Bt; fundamental: Bt } };
type Study = {
  stamp: string;
  windows: { long: string; fundamental: string };
  pre_registration: string;
  identity_max_abs_diff: number;
  variants: Record<string, Variant>;
  decisions: {
    S: { adopt: boolean; checks: Record<string, boolean>; years_beaten: number; ic63_t: number; ic63_t_v1: number };
    T: { adopt: boolean; checks: Record<string, boolean>; years_beaten: number; ic63_t: number; ic63_t_v1: number };
    quality: {
      choice: string | null;
      q2: { t21: number; t63: number; passes: boolean };
      v1_quality: { t21: number; t63: number; mean21: number; mean63: number };
    };
    B: { adopt: boolean; checks: Record<string, boolean> };
  };
  adopted_score_changes: string[];
  adopted_overlay: Record<string, number> | null;
  v2: {
    weights: Record<string, number>;
    backtest: { long: Bt; fundamental: Bt };
    backtest_cash65?: { long: Bt; fundamental: Bt };
    grid: GridRow[];
    acceptance: {
      ir_long_not_lower: boolean;
      ir_fundamental_not_lower: boolean;
      grid_median_ir_not_lower: boolean;
      grid_median_ir: Record<string, { v1: number; v2: number }>;
      accepted_for_forward_tracking: boolean;
    };
    walk_forward: Record<string, { oos_start: string; oos_end: string; n_windows: number; candidates: Record<string, { cagr: number; information_ratio: number }> }>;
  };
  v1_grid: GridRow[];
  posthoc: { label: string; grid_median_ir: Record<string, { v2_no_overlay: number; v1: number }>; backtest: Record<string, { information_ratio: number; max_drawdown: number }> } | null;
};
type GridRow = { window: string; rebalance: string; top_n: number; weighting: string; cagr: number; information_ratio: number; max_drawdown: number };

const VARIANT_LABEL: Record<string, string> = {
  v1: "v1 (rescored, identity check)",
  S: "S · sector-neutral ranking",
  T: "T · momentum + technical merged into trend",
  Q1: "Q1 · quality weight halved",
  Q2: "Q2 · quality redefined (profitability + safety)",
  B_cash0: "B · 50% equity in bearish regimes (cash 0%)",
  B_cash65: "B · same, cash earning 6.5%",
};

export default function ModelsPage() {
  return (
    <>
      <PageHeader
        title="Models"
        subtitle="The production model (multi_factor_v1) and the forward-tracked candidate (multi_factor_v2): how v2 was designed, tested and judged."
      />
      <Suspense fallback={<Skeleton h={260} />}>
        <ModelCards />
      </Suspense>
      <div className="mt-5">
        <Suspense fallback={<Skeleton h={900} />}>
          <StudySection />
        </Suspense>
      </div>
    </>
  );
}

async function ModelCards() {
  const { data } = await api<ModelInfo[]>("/quant/models");
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      {data.map((m) => (
        <Card
          key={m.model_version}
          title={m.model_version}
          subtitle={`config ${m.config_hash} · ranking ${m.rank_within ? `within ${m.rank_within}` : "on the overall score"}`}
          right={m.role === "default" ? <Badge tone="info">default</Badge> : <Badge tone="warning">candidate · forward-tracked</Badge>}
        >
          <div className="space-y-1.5">
            {SUBSCORES.map((g) => (
              <div key={g} className="grid grid-cols-[110px_1fr_48px] items-center gap-3 text-sm">
                <span className="text-ink-2">{SUBSCORE_LABEL[g]}</span>
                <div className="h-2 rounded-full bg-surface-2">
                  <div className="h-2 rounded-full" style={{ width: `${(m.weights[g] ?? 0) * 2}%`, background: "var(--series-1)" }} />
                </div>
                <span className="num text-right">{num(m.weights[g], 1)}%</span>
              </div>
            ))}
          </div>
          <p className="mt-3 text-xs text-ink-3">
            Latest run {m.latest_run ? `${date(m.latest_run.as_of_date)} · ${m.latest_run.universe} · ${m.latest_run.n_eligible} eligible` : "—"} · weekly history{" "}
            {m.history ? `${date(m.history.first)} – ${date(m.history.last)} (${m.history.n_dates} dates)` : "being built"}
          </p>
          <Link href={`/rankings${m.role === "default" ? "" : `?model=${m.model_version}`}`} className="link mt-2 inline-block text-xs">
            Rankings under {m.model_version} →
          </Link>
        </Card>
      ))}
    </div>
  );
}

function Check({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  return (
    <li className="flex items-start gap-2">
      <span aria-hidden className="mt-0.5 font-semibold" style={{ color: ok ? "var(--good-text)" : "var(--critical)" }}>
        {ok ? "✓" : "✗"}
      </span>
      <span>
        <span className="sr-only">{ok ? "Pass: " : "Fail: "}</span>
        {children}
      </span>
    </li>
  );
}

async function StudySection() {
  const { data: s } = await api<Study>("/research/v2-study");
  const acc = s.v2.acceptance;
  const v1 = s.variants.v1.backtest;
  const v2 = s.v2.backtest;
  const years = Object.keys(v2.long.yearly).sort();
  const rows: [string, { long: Bt; fundamental: Bt }, string | null][] = [
    ["v1", v1, null],
    ["S", s.variants.S.backtest, s.decisions.S.adopt ? "adopted" : "rejected"],
    ["T", s.variants.T.backtest, s.decisions.T.adopt ? "adopted" : "rejected"],
    ["Q1", s.variants.Q1.backtest, s.decisions.quality.choice === "Q1" ? "adopted" : "rejected"],
    ["Q2", s.variants.Q2.backtest, s.decisions.quality.choice === "Q2" ? "adopted" : "rejected"],
    ["B_cash0", s.variants.B_cash0.backtest, s.decisions.B.adopt ? "adopted (overlay)" : "rejected"],
    ["B_cash65", s.variants.B_cash65.backtest, null],
  ];
  return (
    <div className="space-y-5">
      <Caveat tone={acc.accepted_for_forward_tracking ? "info" : "warning"}>
        <b>Verdict: v2 {acc.accepted_for_forward_tracking ? "passed" : "did not pass"} the pre-registered acceptance test.</b> Every single change
        passed its own test, but combined they were not robustly better than v1 across portfolio configurations. v1 remains the default; v2 is scored
        nightly beside it so the comparison continues on data neither model has seen. The design and the decision rule were committed before any
        experiment ran ({s.pre_registration}). Study run {s.stamp}; rescoring v1 reproduced its stored scores exactly (max difference{" "}
        {s.identity_max_abs_diff}).
      </Caveat>
      <Caveat>
        <b>Original backtest rules.</b> The study figures on this page come from before the December 2026 correction (ETFs in the stock list, a 10%
        position limit that could be broken, sales without a price). Corrected, v2 with its overlay is still not accepted. The nightly scores were
        never affected. Details: docs/plans/phase-4.6-corrected-backtests.md.
      </Caveat>

      <Card title="Acceptance test (pre-registered)" subtitle="v2 = v1 + the adopted changes; judged against v1 with the same costs and universe">
        <ul className="space-y-1.5 text-sm">
          <Check ok={acc.ir_long_not_lower}>
            Information ratio, long window: v2 {num(v2.long.information_ratio, 2)} vs v1 {num(v1.long.information_ratio, 2)}
          </Check>
          <Check ok={acc.ir_fundamental_not_lower}>
            Information ratio, fundamental window: v2 {num(v2.fundamental.information_ratio, 2)} vs v1 {num(v1.fundamental.information_ratio, 2)}
          </Check>
          <Check ok={acc.grid_median_ir_not_lower}>
            Median information ratio across 16 portfolio configurations (top 10/20/30/50 × monthly/quarterly × equal/inverse-vol):{" "}
            {Object.entries(acc.grid_median_ir)
              .map(([w, x]) => `${w} v2 ${num(x.v2, 2)} vs v1 ${num(x.v1, 2)}`)
              .join(" · ")}
          </Check>
        </ul>
        <p className="mt-3 text-xs text-ink-3">
          Known flaw, recorded rather than fixed after the fact: the bear overlay was judged on absolute risk (drawdown, Sharpe) but the final test uses
          information ratio against a fully invested benchmark, which penalises holding cash by construction.
        </p>
        {s.posthoc && (
          <p className="mt-2 text-xs text-ink-2">
            <Badge tone="neutral">post-hoc, not used for the verdict</Badge>{" "}
            The same score changes without the overlay: median information ratio{" "}
            {Object.entries(s.posthoc.grid_median_ir)
              .map(([w, x]) => `${w} ${num(x.v2_no_overlay, 2)} vs v1 ${num(x.v1, 2)}`)
              .join(" · ")}
            . The nightly v2 score is exactly these score changes; the overlay is a portfolio rule tested separately in forward tracking.
          </p>
        )}
      </Card>

      <Card title="Variants" subtitle={`Monthly · top 20 · equal weight · after costs · long window from ${date(s.windows.long)}, fundamental window from ${date(s.windows.fundamental)}`}>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line">
                <Th>Variant</Th>
                <Th className="text-right">CAGR</Th>
                <Th className="text-right">Sharpe</Th>
                <Th className="text-right">Max DD</Th>
                <Th className="text-right">Info ratio</Th>
                <Th className="text-right">Fund. CAGR</Th>
                <Th className="text-right">Fund. IR</Th>
                <Th className="text-right">Turnover</Th>
                <Th>Decision</Th>
              </tr>
            </thead>
            <tbody>
              {rows.map(([k, b, dec]) => (
                <tr key={k} className="border-b border-line last:border-0">
                  <td className="py-1.5 pr-2">{VARIANT_LABEL[k] ?? k}</td>
                  <td className="num px-2 text-right">{pct(b.long.cagr, 1)}</td>
                  <td className="num px-2 text-right">{num(b.long.sharpe, 2)}</td>
                  <td className="num px-2 text-right">{pct(b.long.max_drawdown, 0)}</td>
                  <td className="num px-2 text-right">{num(b.long.information_ratio, 2)}</td>
                  <td className="num px-2 text-right">{pct(b.fundamental.cagr, 1)}</td>
                  <td className="num px-2 text-right">{num(b.fundamental.information_ratio, 2)}</td>
                  <td className="num px-2 text-right">{num(b.long.annual_turnover, 1)}x</td>
                  <td className="px-2 py-1.5">{dec && <Badge tone={dec.startsWith("adopted") ? "good" : "neutral"}>{dec}</Badge>}</td>
                </tr>
              ))}
              <tr className="border-t-2 border-line font-semibold">
                <td className="py-1.5 pr-2">v2 = v1 + {s.adopted_score_changes.join(" + ")}{s.adopted_overlay ? " + B" : ""}</td>
                <td className="num px-2 text-right">{pct(v2.long.cagr, 1)}</td>
                <td className="num px-2 text-right">{num(v2.long.sharpe, 2)}</td>
                <td className="num px-2 text-right">{pct(v2.long.max_drawdown, 0)}</td>
                <td className="num px-2 text-right">{num(v2.long.information_ratio, 2)}</td>
                <td className="num px-2 text-right">{pct(v2.fundamental.cagr, 1)}</td>
                <td className="num px-2 text-right">{num(v2.fundamental.information_ratio, 2)}</td>
                <td className="num px-2 text-right">{num(v2.long.annual_turnover, 1)}x</td>
                <td className="px-2 py-1.5">
                  <Badge tone={acc.accepted_for_forward_tracking ? "good" : "warning"}>{acc.accepted_for_forward_tracking ? "accepted" : "not accepted"}</Badge>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div className="mt-4 grid gap-4 text-xs text-ink-2 md:grid-cols-2">
          <div>
            <b>S and T rule:</b> information ratio ≥ v1, 63-day IC t within 0.5 of v1, and beats v1 in ≥ 5 of 9 years. S beat v1 in {s.decisions.S.years_beaten} years, T in{" "}
            {s.decisions.T.years_beaten} (IC t {num(s.decisions.T.ic63_t, 2)} vs {num(s.decisions.T.ic63_t_v1, 2)}).
          </div>
          <div>
            <b>Quality rule (exploratory, 3.5 years):</b> v1 quality IC t {num(s.decisions.quality.v1_quality.t21, 1)} (21d) / {num(s.decisions.quality.v1_quality.t63, 1)} (63d), not
            positive, so its weight is halved (Q1). The redefined quality (Q2) needed t ≥ 2 and got {num(s.decisions.quality.q2.t21, 1)} / {num(s.decisions.quality.q2.t63, 1)}.
          </div>
        </div>
      </Card>

      <div className="grid gap-5 xl:grid-cols-2">
        <Card title="Calendar years · v1 vs v2" subtitle="Long window, monthly top 20, after costs; Nifty 50 TRI for reference">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line">
                <Th>Year</Th>
                <Th className="text-right">v1</Th>
                <Th className="text-right">v2</Th>
                <Th className="text-right">v2 − v1</Th>
                <Th className="text-right">Nifty 50 TRI</Th>
              </tr>
            </thead>
            <tbody>
              {years.map((y) => {
                const a = v1.long.yearly[y];
                const b = v2.long.yearly[y];
                return (
                  <tr key={y} className="border-b border-line last:border-0">
                    <td className="py-1.5">{y === "2026" ? "2026 (to Nov)" : y}</td>
                    <td className="num text-right">{pct(a, 1, true)}</td>
                    <td className="num text-right">{pct(b, 1, true)}</td>
                    <td className="num text-right font-medium">{pct(b - a, 1, true)}</td>
                    <td className="num text-right text-ink-2">{pct(v2.long.bench_yearly[y], 1, true)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
        <Card title="Robustness grid · information ratio" subtitle="Same model, 16 portfolio configurations per window">
          <div className="max-h-[420px] overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-surface-1">
                <tr className="border-b border-line">
                  <Th>Window</Th>
                  <Th>Config</Th>
                  <Th className="text-right">v1 IR</Th>
                  <Th className="text-right">v2 IR</Th>
                  <Th className="text-right">v1 CAGR</Th>
                  <Th className="text-right">v2 CAGR</Th>
                </tr>
              </thead>
              <tbody>
                {s.v1_grid.map((r) => {
                  const x = s.v2.grid.find((g) => g.window === r.window && g.rebalance === r.rebalance && g.top_n === r.top_n && g.weighting === r.weighting);
                  return (
                    <tr key={`${r.window}${r.rebalance}${r.top_n}${r.weighting}`} className="border-b border-line last:border-0">
                      <td className="py-1 text-xs text-ink-2">{r.window}</td>
                      <td className="py-1 text-xs">
                        {r.rebalance === "M" ? "monthly" : "quarterly"} · top {r.top_n} · {r.weighting === "equal" ? "equal" : "inv-vol"}
                      </td>
                      <td className="num text-right">{num(r.information_ratio, 2)}</td>
                      <td className="num text-right" style={{ fontWeight: x && x.information_ratio > r.information_ratio ? 600 : 400 }}>
                        {num(x?.information_ratio, 2)}
                      </td>
                      <td className="num text-right text-ink-2">{pct(r.cagr, 1)}</td>
                      <td className="num text-right text-ink-2">{pct(x?.cagr, 1)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-xs text-ink-3">Bold: v2 higher. With 10 names the 10% position cap forces equal weights, so the two top-10 rows match.</p>
        </Card>
      </div>

      <Card title="Forward tracking" subtitle="The only test neither model has seen">
        <p className="text-sm text-ink-2">
          Both models are scored every trading evening on the Nifty 500 (tracked_models in config/universe.yaml). Reviews are due on 27 May 2027 and
          27 Nov 2027, comparing the two models&apos; top-ranked portfolios on data after the freeze date. Any further change becomes a new model version
          with its own pre-registration; the 2017–2026 history has now been used and cannot validate another round of changes.
        </p>
      </Card>
    </div>
  );
}
