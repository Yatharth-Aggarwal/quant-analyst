import Link from "next/link";
import { Suspense } from "react";
import RegimeChart from "@/components/charts/RegimeChart";
import { Badge, Caveat, Card, PageHeader, Skeleton, Stat, StockLink, Th, regimeTone, scoreTint } from "@/components/ui";
import { api } from "@/lib/api";
import { date, num, pct } from "@/lib/format";
import type { RankingRow, RegimePoint, SectorRow } from "@/lib/types";

export default function OverviewPage() {
  return (
    <>
      <PageHeader title="Market overview" subtitle="Nifty benchmarks, market regime, breadth, sectors and the current top-ranked stocks." />
      <div className="mb-5">
        <Caveat>
          <b>Research view.</b> Rankings use <code>multi_factor_v1</code>, whose weights were <b>not supported out of sample</b> in Phase 4 validation
          (price factors carry the signal; quality had negative IC). Treat scores as a structured starting point for research, not as recommendations.{" "}
          <Link href="/strategies" className="link">
            See the evidence
          </Link>
          .
        </Caveat>
      </div>
      <Suspense fallback={<Skeleton h={120} className="mb-5" />}>
        <MarketTiles />
      </Suspense>
      <div className="mt-5 grid items-start gap-5 xl:grid-cols-[3fr_2fr]">
        <Suspense fallback={<Skeleton h={360} />}>
          <RegimeHistory />
        </Suspense>
        <Suspense fallback={<Skeleton h={360} />}>
          <TopRanked />
        </Suspense>
      </div>
      <div className="mt-5">
        <Suspense fallback={<Skeleton h={420} />}>
          <SectorSnapshot />
        </Suspense>
      </div>
    </>
  );
}

type Overview = {
  benchmarks: Record<string, { date: string; close: number; ret_1d: number; ret_1m: number; ret_3m: number; ret_1y: number }>;
  regime: { regime: string; vol_state: string; as_of: string; inputs: Record<string, number> } | null;
  breadth: {
    advancers: number;
    decliners: number;
    advance_decline_ratio: number;
    pct_above_200dma: number;
    sector_performance: { sector: string; ret_1d: number; ret_1m: number; constituents: number }[];
  } | null;
};

async function MarketTiles() {
  const { data: o, meta } = await api<Overview>("/market/overview");
  const n50 = o.benchmarks.NIFTY_50;
  const n500 = o.benchmarks.NIFTY_500;
  const r = o.regime;
  return (
    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <Card title="Market regime" right={r && <Badge tone={regimeTone(r.regime)}>{r.regime}</Badge>}>
        {r ? (
          <div className="grid grid-cols-2 gap-3">
            <Stat label="Nifty vs 200DMA" value={pct(r.inputs.pct_vs_sma200, 1, true)} />
            <Stat label="Volatility" help="volstate" value={<span className="capitalize">{r.vol_state}</span>} sub={`${pct(r.inputs.vol_percentile_3y, 0)} pctile (3y)`} />
          </div>
        ) : (
          <p className="text-sm text-ink-3">Not available</p>
        )}
      </Card>
      {[
        ["Nifty 50", n50],
        ["Nifty 500", n500],
      ].map(([label, b]) => {
        const bb = b as Overview["benchmarks"][string] | undefined;
        return (
          <Card key={label as string} title={label as string} subtitle={bb ? `Price index · ${date(bb.date)}` : undefined}>
            {bb ? (
              <div className="grid grid-cols-2 gap-3">
                <Stat label="Close" value={num(bb.close, 0)} sub={`1D ${pct(bb.ret_1d, 2, true)}`} />
                <Stat label="1M · 1Y" value={pct(bb.ret_1m, 1, true)} sub={`1Y ${pct(bb.ret_1y, 1, true)}`} />
              </div>
            ) : (
              <p className="text-sm text-ink-3">Not available</p>
            )}
          </Card>
        );
      })}
      <Card title="Breadth" subtitle="Nifty 500 constituents">
        {o.breadth ? (
          <div className="grid grid-cols-2 gap-3">
            <Stat label="Advancing / declining" value={`${o.breadth.advancers} / ${o.breadth.decliners}`} sub={`A/D ${num(o.breadth.advance_decline_ratio, 2)}`} />
            <Stat label="Above 200DMA" value={pct(o.breadth.pct_above_200dma, 0)} />
          </div>
        ) : (
          <p className="text-sm text-ink-3">Not available</p>
        )}
      </Card>
      <p className="col-span-full -mt-1 text-xs text-ink-3">Prices as of {date(meta.as_of)}.</p>
    </div>
  );
}

async function RegimeHistory() {
  const { data, meta } = await api<RegimePoint[]>("/market/regime/history", { start: "2017-01-01" });
  return (
    <Card title="Nifty 50 and market regime" subtitle={`Weekly, since 2017 · rules: ${String(meta.model_version)}`}>
      <RegimeChart data={data} />
      <p className="mt-3 text-xs text-ink-3">
        Phase 4 found every price-based sub-score loses its edge in bearish regimes — the composite is pro-cyclical.
      </p>
    </Card>
  );
}

async function TopRanked() {
  const { data, meta } = await api<RankingRow[]>("/quant/rankings", { limit: 12 });
  return (
    <Card
      title="Top ranked"
      subtitle={`${String(meta.universe)} · ${String(meta.n_eligible)} eligible · as of ${date(meta.as_of)}`}
      right={
        <Link href="/rankings" className="link text-xs">
          All rankings →
        </Link>
      }
    >
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-line">
            <Th>#</Th>
            <Th>Stock</Th>
            <Th>Sector</Th>
            <Th className="text-right">Score</Th>
          </tr>
        </thead>
        <tbody>
          {data.map((r) => (
            <tr key={r.symbol} className="border-b border-line last:border-0">
              <td className="num py-1.5 pr-2 text-ink-2">{r.rank}</td>
              <td className="py-1.5 pr-2">
                <StockLink symbol={r.symbol} />
              </td>
              <td className="max-w-40 truncate py-1.5 pr-2 text-xs text-ink-2">{r.sector}</td>
              <td className="num py-1.5 text-right font-semibold">{num(r.overall, 1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

async function SectorSnapshot() {
  const [{ data: sectors, meta }, { data: o }] = await Promise.all([api<SectorRow[]>("/quant/sectors", { top_k: 3 }), api<Overview>("/market/overview")]);
  const perf = new Map((o.breadth?.sector_performance ?? []).map((s) => [s.sector, s]));
  const rows = sectors.filter((s) => s.sector !== "All sectors").sort((a, b) => (b.median_overall ?? 0) - (a.median_overall ?? 0));
  return (
    <Card
      title="Sectors"
      subtitle={`Median scores of eligible stocks · returns are equal-weighted constituent averages · as of ${date(meta.as_of)}`}
      right={
        <Link href="/sectors" className="link text-xs">
          Sector comparison →
        </Link>
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line">
              <Th>Sector</Th>
              <Th className="text-right">Stocks</Th>
              <Th className="text-right">Median score</Th>
              <Th className="text-right">1D</Th>
              <Th className="text-right">1M</Th>
              <Th className="text-right">In top 50</Th>
              <Th>Leaders</Th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => {
              const p = perf.get(s.sector);
              return (
                <tr key={s.sector} className="border-b border-line last:border-0">
                  <td className="py-1.5 pr-2">
                    <Link href={`/sectors/${encodeURIComponent(s.sector)}`} className="link">
                      {s.sector}
                    </Link>
                  </td>
                  <td className="num py-1.5 pr-2 text-right text-ink-2">{s.n_eligible}</td>
                  <td className="num px-2 py-1.5 text-right" style={{ background: scoreTint(s.median_overall) }}>
                    {num(s.median_overall, 1)}
                  </td>
                  <td className="num py-1.5 pr-2 text-right">{pct(p?.ret_1d, 2, true)}</td>
                  <td className="num py-1.5 pr-2 text-right">{pct(p?.ret_1m, 1, true)}</td>
                  <td className="num py-1.5 pr-2 text-right">{s.in_top_n}</td>
                  <td className="py-1.5 text-xs">
                    {s.top.map((t, i) => (
                      <span key={t.symbol}>
                        {i > 0 && ", "}
                        <StockLink symbol={t.symbol} />
                      </span>
                    ))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
