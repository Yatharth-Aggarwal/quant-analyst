import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import LineChart from "@/components/charts/LineChart";
import RankingTable, { type QueryState } from "@/components/RankingTable";
import { Card, PageHeader, Skeleton, Stat, SubscoreBars } from "@/components/ui";
import { api } from "@/lib/api";
import { crore, date, num, pct, SUBSCORE_LABEL } from "@/lib/format";
import { SUBSCORES, type RankingRow, type SectorRow } from "@/lib/types";

export const metadata: Metadata = { title: "Sector" };

type Props = PageProps<"/sectors/[sector]">;

export default function SectorPage(props: Props) {
  return (
    <>
      <div className="mb-2 text-xs">
        <Link href="/sectors" className="link">
          ← All sectors
        </Link>
      </div>
      <Suspense fallback={<Skeleton h={300} />}>
        <Summary params={props.params} />
      </Suspense>
      <div className="mt-5">
        <Suspense fallback={<Skeleton h={600} />}>
          <Constituents params={props.params} searchParams={props.searchParams} />
        </Suspense>
      </div>
    </>
  );
}

async function sectorName(params: Props["params"]) {
  return decodeURIComponent((await params).sector);
}

async function Summary({ params }: { params: Props["params"] }) {
  const sector = await sectorName(params);
  const [{ data, meta }, hist] = await Promise.all([
    api<SectorRow[]>("/quant/sectors", { top_k: 5 }),
    api<Record<string, number | string | null>[]>("/quant/sectors/history", { start: "2019-01-01" }),
  ]);
  const row = data.find((r) => r.sector === sector);
  if (!row) notFound();
  const hasHistory = hist.data.some((r) => r[sector] !== undefined && r[sector] !== null);
  return (
    <>
      <PageHeader title={sector} subtitle={`${row.n_eligible} eligible stocks in the Nifty 500 · as of ${date(meta.as_of)}`} />
      <div className="grid gap-5 xl:grid-cols-[2fr_3fr]">
        <Card title="Sector profile">
          <div className="mb-5 grid grid-cols-2 gap-4 sm:grid-cols-4">
            <Stat label="Median score" value={num(row.median_overall, 1)} />
            <Stat label="In overall top 50" value={row.in_top_n} />
            <Stat label="Median 12M return" value={pct(row.median_ret_12m, 1, true)} />
            <Stat label="Market cap" value={crore(row.market_cap_cr)} />
          </div>
          <SubscoreBars items={SUBSCORES.map((k) => ({ key: k, label: SUBSCORE_LABEL[k], score: row[`median_${k}`] }))} />
          <p className="mt-3 text-xs text-ink-3">Median sub-scores of the sector&apos;s eligible stocks (50 = peer median).</p>
        </Card>
        <Card title="Score trend" subtitle="Weekly median overall score · this sector vs all sectors · LIQUID_500 research snapshots">
          {hasHistory ? (
            <LineChart
              data={hist.data}
              x="date"
              y="score"
              refY={50}
              domain={[20, 80]}
              series={[
                { key: sector, label: sector, color: "var(--series-1)" },
                { key: "All sectors", label: "All sectors", color: "var(--reference)", dashed: true },
              ]}
            />
          ) : (
            <p className="text-sm text-ink-3">No weekly history for this sector.</p>
          )}
        </Card>
      </div>
    </>
  );
}

async function Constituents({ params, searchParams }: { params: Props["params"]; searchParams: Props["searchParams"] }) {
  const sector = await sectorName(params);
  const sp = await searchParams;
  const q: QueryState = {};
  for (const k of ["sort", "desc"]) {
    const v = sp[k];
    if (typeof v === "string") q[k] = v;
  }
  const { data, meta } = await api<RankingRow[]>("/quant/rankings", {
    sector,
    limit: 500,
    sort: q.sort ?? "rank",
    descending: q.desc === undefined ? undefined : q.desc === "1",
  });
  return (
    <Card title="Constituents" subtitle={`${String(meta.total)} eligible stocks ranked across the whole Nifty 500 · model ${meta.model_version}`}>
      <RankingTable rows={data} base={`/sectors/${encodeURIComponent(sector)}`} q={q} showSector={false} />
    </Card>
  );
}
