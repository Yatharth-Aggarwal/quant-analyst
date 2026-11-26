import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import Spark from "@/components/charts/Spark";
import { Card, PageHeader, Skeleton, StockLink, Th, scoreTint } from "@/components/ui";
import { api } from "@/lib/api";
import { crore, date, num, pct, SUBSCORE_LABEL } from "@/lib/format";
import { SUBSCORES, type SectorRow } from "@/lib/types";

export const metadata: Metadata = { title: "Sectors" };

export default function SectorsPage() {
  return (
    <>
      <PageHeader
        title="Sector comparison"
        subtitle="Median sub-scores of eligible Nifty 500 stocks per sector. Scores are industry-relative, so a sector median near 50 means its stocks rank like their peers."
      />
      <Suspense fallback={<Skeleton h={640} />}>
        <SectorTable />
      </Suspense>
      <div className="mt-5">
        <Suspense fallback={<Skeleton h={480} />}>
          <SectorTrends />
        </Suspense>
      </div>
    </>
  );
}

async function SectorTable() {
  const { data, meta } = await api<SectorRow[]>("/quant/sectors", { top_k: 3 });
  const all = data.find((r) => r.sector === "All sectors");
  const rows = data.filter((r) => r.sector !== "All sectors").sort((a, b) => (b.median_overall ?? 0) - (a.median_overall ?? 0));
  return (
    <Card title="Sector scorecard" subtitle={`${String(meta.universe)} · as of ${date(meta.as_of)} · returns are medians of constituents · "Top 50" counts stocks ranked in the overall top 50`}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line">
              <Th>Sector</Th>
              <Th className="text-right">Stocks</Th>
              <Th className="text-right">Overall</Th>
              {SUBSCORES.map((k) => (
                <Th key={k} className="text-right">
                  {SUBSCORE_LABEL[k]}
                </Th>
              ))}
              <Th className="text-right">1M</Th>
              <Th className="text-right">3M</Th>
              <Th className="text-right">12M</Th>
              <Th className="text-right">Top 50</Th>
              <Th className="text-right">Mcap</Th>
              <Th>Leaders</Th>
            </tr>
          </thead>
          <tbody>
            {all && <Row r={all} bold />}
            {rows.map((r) => (
              <Row key={r.sector} r={r} />
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-xs text-ink-3">Cell shading: blue above the peer median of 50, red below, grey near 50. Values are always printed.</p>
    </Card>
  );
}

async function SectorTrends() {
  const { data, meta } = await api<Record<string, number | string | null>[]>("/quant/sectors/history", { start: "2019-01-01" });
  const last = data[data.length - 1] ?? {};
  const sectors = Object.keys(last)
    .filter((k) => k !== "date" && k !== "All sectors")
    .sort((a, b) => Number(last[b] ?? 0) - Number(last[a] ?? 0));
  return (
    <Card
      title="Sector score trends"
      subtitle={`Weekly median overall score per sector since 2019 · LIQUID_500 research snapshots · latest ${date(meta.as_of)} · dashed line = 50`}
    >
      <div className="grid grid-cols-2 gap-x-5 gap-y-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
        {sectors.map((s) => (
          <div key={s}>
            <div className="flex justify-between gap-2 text-xs">
              <Link href={`/sectors/${encodeURIComponent(s)}`} className="truncate text-ink-2 hover:text-ink" title={s}>
                {s}
              </Link>
              <span className="num font-medium">{num(last[s], 0)}</span>
            </div>
            <Spark data={data} dataKey={s} domain={[20, 80]} />
          </div>
        ))}
      </div>
    </Card>
  );
}

function Row({ r, bold = false }: { r: SectorRow; bold?: boolean }) {
  return (
    <tr className={`border-b border-line ${bold ? "font-semibold" : ""}`}>
      <td className="py-1.5 pr-3">
        {bold ? (
          r.sector
        ) : (
          <Link href={`/sectors/${encodeURIComponent(r.sector)}`} className="link">
            {r.sector}
          </Link>
        )}
      </td>
      <td className="num px-2 py-1.5 text-right text-ink-2">{r.n_eligible}</td>
      <td className="num px-2 py-1.5 text-right" style={{ background: scoreTint(r.median_overall) }}>
        {num(r.median_overall, 1)}
      </td>
      {SUBSCORES.map((k) => (
        <td key={k} className="num px-2 py-1.5 text-right" style={{ background: scoreTint(r[`median_${k}`]) }}>
          {num(r[`median_${k}`], 0)}
        </td>
      ))}
      <td className="num px-2 py-1.5 text-right">{pct(r.median_ret_1m, 1, true)}</td>
      <td className="num px-2 py-1.5 text-right">{pct(r.median_ret_3m, 1, true)}</td>
      <td className="num px-2 py-1.5 text-right">{pct(r.median_ret_12m, 1, true)}</td>
      <td className="num px-2 py-1.5 text-right">{r.in_top_n}</td>
      <td className="num px-2 py-1.5 text-right text-ink-2">{crore(r.market_cap_cr)}</td>
      <td className="px-2 py-1.5 text-xs">
        {!bold &&
          r.top.map((t, i) => (
            <span key={t.symbol}>
              {i > 0 && ", "}
              <StockLink symbol={t.symbol} />
            </span>
          ))}
      </td>
    </tr>
  );
}
