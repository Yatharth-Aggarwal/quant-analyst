import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import StrategyCharts from "@/components/charts/StrategyCharts";
import type { Series } from "@/components/charts/LineChart";
import { Badge, Card, Caveat, PageHeader, Skeleton, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { date, num, pct, SUBSCORE_LABEL, title } from "@/lib/format";
import type { HeadlineWindow, StrategyPerformance, WalkForward } from "@/lib/types";

export const metadata: Metadata = { title: "Strategies" };

/** Colour follows the entity, fixed across windows and charts (categorical slots in order). */
const STRATEGY_COLOR: Record<string, string> = {
  multi_factor_v1: "var(--series-1)",
  universe_equal_weight: "var(--series-2)",
  momentum_only: "var(--series-3)",
  multi_factor_sector_neutral: "var(--series-4)",
  equal_weight_factors: "var(--series-5)",
  quality_only: "var(--series-6)",
  value_only: "var(--series-7)",
  low_volatility: "var(--series-8)",
};
const DEFAULT_VISIBLE = new Set(["multi_factor_v1", "universe_equal_weight", "momentum_only", "multi_factor_sector_neutral", "benchmark"]);

const LABEL: Record<string, string> = {
  multi_factor_v1: "Multi-factor v1 (doc weights)",
  universe_equal_weight: "Universe equal weight",
  momentum_only: "Momentum only",
  multi_factor_sector_neutral: "Multi-factor, sector-neutral",
  equal_weight_factors: "Equal-weighted factors",
  quality_only: "Quality only",
  value_only: "Value only",
  low_volatility: "Low volatility",
  growth_only: "Growth only",
  basic_screener: "Basic screener",
};

export default function StrategiesPage(props: PageProps<"/strategies">) {
  return (
    <>
      <PageHeader
        title="Strategy research"
        subtitle="Phase 4 backtests: survivorship-free LIQUID_500 universe, monthly rebalance, top 20 equal weight, Indian delivery costs, benchmark Nifty 50 TRI."
      />
      <div className="mb-5">
        <Caveat>
          <b>Research results, not recommendations.</b> Fundamental-factor results cover only about 3.5 years (one mostly bullish phase) and lack
          fundamentals for delisted companies, so they are <b>exploratory</b>. Price-factor results span 9 years. No weights were tuned to these
          backtests; any change becomes a new model version validated out of sample.
        </Caveat>
      </div>
      <div className="mb-5">
        <Caveat>
          <b>Original backtest rules.</b> These figures come from before the December 2026 correction, which removed ETFs from the stock list, fixed the
          10% position limit and stopped sales on days without a price. Corrected top-20 results since 2017: v1 17.5% a year (shown before as 16.7%),
          v2 16.9% (16.7%), Nifty 50 TRI 12.3%. Details: docs/plans/phase-4.6-corrected-backtests.md.
        </Caveat>
      </div>
      <Suspense fallback={<Skeleton h={900} />}>
        <Content searchParams={props.searchParams} />
      </Suspense>
    </>
  );
}

async function Content({ searchParams }: { searchParams: PageProps<"/strategies">["searchParams"] }) {
  const sp = await searchParams;
  const win = sp.window === "long" ? "long" : "fundamental";
  const { data } = await api<StrategyPerformance>("/strategies/performance");
  const w = data.headline[win];
  return (
    <div className="space-y-5">
      <div className="flex gap-1 text-sm" role="tablist" aria-label="Backtest window">
        {(["fundamental", "long"] as const).map((k) => (
          <Link
            key={k}
            href={k === "fundamental" ? "/strategies" : "/strategies?window=long"}
            role="tab"
            aria-selected={win === k}
            className={`rounded-md border px-3 py-1.5 ${win === k ? "border-accent bg-surface-1 font-medium" : "border-line text-ink-2 hover:text-ink"}`}
          >
            {k === "fundamental" ? "Fundamental window (2023 →)" : "Long window (2017 →)"}
          </Link>
        ))}
      </div>
      {w ? <Window w={w} win={win} /> : <p className="text-sm text-ink-3">No results for this window.</p>}
      <div className="grid gap-5 xl:grid-cols-2">
        {data.walk_forward_price_only && <WalkForwardCard title="Walk-forward · price factors only" wf={data.walk_forward_price_only} />}
        {data.walk_forward_full && <WalkForwardCard title="Walk-forward · all six factors" wf={data.walk_forward_full} />}
      </div>
      {data.factor_ic && <FactorIc ic={data.factor_ic} />}
    </div>
  );
}

function Window({ w, win }: { w: HeadlineWindow; win: string }) {
  const charted = w.runs.filter((r) => !r.too_short && STRATEGY_COLOR[r.strategy]);
  const series: Series[] = [
    ...charted.map((r) => ({ key: r.strategy, label: LABEL[r.strategy] ?? r.strategy, color: STRATEGY_COLOR[r.strategy] })),
    { key: "benchmark", label: `${(w.benchmark ?? "Benchmark").replace(/_/g, " ")}`, color: "var(--reference)", dashed: true },
  ];
  const hidden = series.map((s) => s.key).filter((k) => !DEFAULT_VISIBLE.has(k));
  const start = w.runs.find((r) => !r.too_short)?.start;
  return (
    <>
      <Card
        title={win === "fundamental" ? "Common fundamental window" : "Long window"}
        subtitle={`${date(start)} → ${date(w.runs[0]?.end)} · ${w.experiment} · alpha and information ratio are against ${(w.benchmark ?? "").replace(/_/g, " ")}`}
      >
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line">
                <Th>Strategy</Th>
                <Th className="text-right">Years</Th>
                <Th className="text-right">CAGR</Th>
                <Th className="text-right">Volatility</Th>
                <Th className="text-right">Sharpe</Th>
                <Th className="text-right">Max DD</Th>
                <Th className="text-right">Alpha</Th>
                <Th className="text-right">Info ratio</Th>
                <Th className="text-right">Hit rate</Th>
                <Th className="text-right">Turnover</Th>
                <Th className="text-right">Cost drag</Th>
                <Th>Status</Th>
              </tr>
            </thead>
            <tbody>
              {w.runs.map((r) => (
                <tr key={r.run_id} className={`border-b border-line last:border-0 ${r.too_short ? "text-ink-3" : ""}`}>
                  <td className="py-1.5 pr-2">
                    <span className="mr-2 inline-block h-0.5 w-3 align-middle" style={{ background: STRATEGY_COLOR[r.strategy] ?? "transparent" }} />
                    {LABEL[r.strategy] ?? r.strategy}
                  </td>
                  <td className="num px-2 py-1.5 text-right">{num(r.years, 1)}</td>
                  <td className="num px-2 py-1.5 text-right font-medium">{pct(r.cagr, 1)}</td>
                  <td className="num px-2 py-1.5 text-right">{pct(r.volatility, 1)}</td>
                  <td className="num px-2 py-1.5 text-right">{num(r.sharpe, 2)}</td>
                  <td className="num px-2 py-1.5 text-right">{pct(r.max_drawdown, 0)}</td>
                  <td className="num px-2 py-1.5 text-right">{pct(r.alpha, 1, true)}</td>
                  <td className="num px-2 py-1.5 text-right">{num(r.information_ratio, 2)}</td>
                  <td className="num px-2 py-1.5 text-right">{pct(r.monthly_hit_rate, 0)}</td>
                  <td className="num px-2 py-1.5 text-right">{num(r.annual_turnover, 1)}x</td>
                  <td className="num px-2 py-1.5 text-right">{pct(r.cost_drag_annual, 1)}</td>
                  <td className="px-2 py-1.5">
                    {r.too_short ? (
                      <Badge tone="warning" title="Under a year of data: annualised figures are not meaningful">
                        too short
                      </Badge>
                    ) : r.classification === "exploratory" ? (
                      <Badge tone="warning" title={r.exploratory_reasons.join("\n")}>
                        exploratory
                      </Badge>
                    ) : (
                      <Badge tone="neutral">{r.classification ?? "—"}</Badge>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-xs text-ink-3">
          Universe equal weight holds every eligible stock (no costs) and is the fairest baseline: same stock pool, no selection. Hover a status
          badge for its data-quality reasons.
        </p>
      </Card>
      <Card title="Performance paths" subtitle="Monthly · click legend entries to show or hide strategies · strategies with under a year of data are not charted">
        <StrategyCharts growth={w.growth_of_1} drawdown={w.drawdown} series={series} initiallyHidden={hidden} />
      </Card>
    </>
  );
}

function WalkForwardCard({ title: t, wf }: { title: string; wf: WalkForward }) {
  const names: Record<string, string> = { doc_weights: "Doc weights (v1)", equal_weights: "Equal weights", ic_robust: "IC-robust (shrunk)" };
  return (
    <Card
      title={t}
      subtitle={`Out of sample ${date(wf.oos_start)} → ${date(wf.oos_end)} · ${wf.n_windows} windows · ${wf.train_months}m train / ${wf.test_months}m test`}
    >
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-line">
            <Th>Weights</Th>
            <Th className="text-right">CAGR</Th>
            <Th className="text-right">Sharpe</Th>
            <Th className="text-right">Alpha</Th>
            <Th className="text-right">Beat benchmark</Th>
            <Th className="text-right">Beat doc weights</Th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(wf.candidates).map(([k, c]) => {
            const st = wf.stability?.[k];
            return (
              <tr key={k} className="border-b border-line last:border-0">
                <td className="py-1.5 pr-2">{names[k] ?? k}</td>
                <td className="num px-2 py-1.5 text-right font-medium">{pct(c.cagr, 1)}</td>
                <td className="num px-2 py-1.5 text-right">{num(c.sharpe, 2)}</td>
                <td className="num px-2 py-1.5 text-right">{pct(c.alpha, 1, true)}</td>
                <td className="num px-2 py-1.5 text-right">{st ? `${Math.round(st.pct_windows_beating_benchmark * st.windows)}/${st.windows}` : "—"}</td>
                <td className="num px-2 py-1.5 text-right">
                  {st && st.pct_windows_beating_doc_weights !== null ? `${Math.round(st.pct_windows_beating_doc_weights * st.windows)}/${st.windows}` : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {wf.ic_robust_weights?.length > 0 && (
        <details className="mt-3 text-xs">
          <summary className="cursor-pointer text-ink-2">IC-robust weights chosen in each training window</summary>
          <table className="mt-2 w-full">
            <thead>
              <tr className="border-b border-line">
                <Th>Test from</Th>
                {Object.keys(wf.ic_robust_weights[0])
                  .filter((k) => !["test_start", "train_dates"].includes(k))
                  .map((k) => (
                    <Th key={k} className="text-right">
                      {SUBSCORE_LABEL[k] ?? title(k)}
                    </Th>
                  ))}
              </tr>
            </thead>
            <tbody>
              {wf.ic_robust_weights.map((row) => (
                <tr key={String(row.test_start)} className="border-b border-line last:border-0">
                  <td className="py-1">{date(String(row.test_start))}</td>
                  {Object.entries(row)
                    .filter(([k]) => !["test_start", "train_dates"].includes(k))
                    .map(([k, v]) => (
                      <td key={k} className="num py-1 text-right">
                        {pct(v, 0)}
                      </td>
                    ))}
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </Card>
  );
}

function FactorIc({ ic }: { ic: NonNullable<StrategyPerformance["factor_ic"]> }) {
  const h21 = ic["21"];
  const h63 = ic["63"];
  if (!h21) return null;
  const order = ["overall", "quality", "growth", "momentum", "technical", "valuation", "risk"];
  const byCol = (h: typeof h21 | undefined) => new Map((h?.ic_summary ?? []).map((r) => [r.column, r]));
  const a = byCol(h21);
  const b = byCol(h63);
  const regimes = ["bullish", "sideways", "bearish"];
  return (
    <Card
      title="Factor research · rank information coefficient"
      subtitle="Spearman correlation of each score with forward returns across stocks, averaged over weekly dates; t-statistics use non-overlapping dates. |t| above 2 is conventionally significant."
    >
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line">
              <Th>Score</Th>
              <Th className="text-right">IC 21d</Th>
              <Th className="text-right">t 21d</Th>
              <Th className="text-right">IC 63d</Th>
              <Th className="text-right">t 63d</Th>
              {regimes.map((r) => (
                <Th key={r} className="text-right">
                  IC 21d {r}
                </Th>
              ))}
              <Th className="text-right">Sample</Th>
            </tr>
          </thead>
          <tbody>
            {order
              .filter((k) => a.has(k))
              .map((k) => {
                const x = a.get(k)!;
                const y = b.get(k);
                return (
                  <tr key={k} className="border-b border-line last:border-0">
                    <td className="py-1.5 pr-2 font-medium">{SUBSCORE_LABEL[k] ?? k}</td>
                    <td className="num px-2 py-1.5 text-right">{num(x.mean_ic, 3)}</td>
                    <td className="num px-2 py-1.5 text-right">
                      {num(x.t_stat, 1)} {Math.abs(x.t_stat) >= 2 && <span title="|t| ≥ 2">★</span>}
                    </td>
                    <td className="num px-2 py-1.5 text-right">{num(y?.mean_ic, 3)}</td>
                    <td className="num px-2 py-1.5 text-right">
                      {num(y?.t_stat, 1)} {y && Math.abs(y.t_stat) >= 2 && <span title="|t| ≥ 2">★</span>}
                    </td>
                    {regimes.map((r) => (
                      <td key={r} className="num px-2 py-1.5 text-right">
                        {num(h21.ic_by_regime?.[r]?.[k], 3)}
                      </td>
                    ))}
                    <td className="px-2 py-1.5 text-right text-xs text-ink-3">
                      {date(x.first)} – {date(x.last)} · {x.n_independent} indep.
                    </td>
                  </tr>
                );
              })}
          </tbody>
        </table>
      </div>
      {ic.drop_one_21d && (
        <p className="mt-3 text-xs text-ink-2">
          Drop-one (21d IC of the composite without each sub-score):{" "}
          {ic.drop_one_21d
            .filter((d) => d.variant !== "all")
            .map((d) => `${SUBSCORE_LABEL[d.variant.replace("without_", "")] ?? d.variant} ${d.ic_change_vs_all > 0 ? "+" : ""}${d.ic_change_vs_all.toFixed(3)}`)
            .join(" · ")}
          . A positive change means the composite predicts better without that sub-score.
        </p>
      )}
    </Card>
  );
}
