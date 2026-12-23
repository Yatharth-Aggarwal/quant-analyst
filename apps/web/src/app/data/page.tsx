import type { Metadata } from "next";
import { Suspense } from "react";
import { Badge, Card, PageHeader, Skeleton, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { date, title } from "@/lib/format";

export const metadata: Metadata = { title: "Data & method" };

export default function DataPage() {
  return (
    <>
      <PageHeader title="Data & method" subtitle="Where the numbers come from, how fresh they are, and the known limitations." />
      <div className="grid gap-5 xl:grid-cols-2">
        <Suspense fallback={<Skeleton h={360} />}>
          <Freshness />
        </Suspense>
        <Method />
      </div>
      <div className="mt-5">
        <Suspense fallback={<Skeleton h={300} />}>
          <Issues />
        </Suspense>
      </div>
    </>
  );
}

type Fresh = {
  latest_price_date: string;
  instruments_on_latest_date: number;
  benchmarks: Record<string, string>;
  fundamentals_last_ingested_at: string;
  latest_scoring_run: { as_of_date: string; model_version: string; finished_at: string } | null;
  last_jobs: Record<string, { status: string; finished_at: string }>;
};

async function Freshness() {
  const { data } = await api<Fresh>("/system/freshness");
  return (
    <Card title="Freshness">
      <dl className="grid grid-cols-[180px_1fr] gap-x-4 gap-y-1.5 text-sm">
        <dt className="text-ink-3">Latest prices</dt>
        <dd>
          {date(data.latest_price_date)} · {data.instruments_on_latest_date.toLocaleString("en-IN")} instruments
        </dd>
        {Object.entries(data.benchmarks).map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-ink-3">{k.replace(/_/g, " ")}</dt>
            <dd>{date(v)}</dd>
          </div>
        ))}
        <dt className="text-ink-3">Latest scoring run</dt>
        <dd>{data.latest_scoring_run ? `${date(data.latest_scoring_run.as_of_date)} · ${data.latest_scoring_run.model_version}` : "—"}</dd>
        <dt className="text-ink-3">Fundamentals ingested</dt>
        <dd>{date(data.fundamentals_last_ingested_at)}</dd>
      </dl>
      <h3 className="mt-5 mb-2 text-xs font-semibold uppercase tracking-wide text-ink-3">Recent jobs</h3>
      <table className="w-full text-sm">
        <tbody>
          {Object.entries(data.last_jobs).map(([k, j]) => (
            <tr key={k} className="border-b border-line last:border-0">
              <td className="py-1 pr-2 text-ink-2">{title(k)}</td>
              <td className="py-1 pr-2">{j.status === "success" ? <Badge tone="good">success</Badge> : <Badge tone="critical">{j.status}</Badge>}</td>
              <td className="num py-1 text-right text-xs text-ink-3">{date(j.finished_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function Method() {
  const items: [string, string][] = [
    ["Prices", "NSE bhavcopy for every EQ/BE/BZ stock since Nov 2016, including later-delisted names; adjusted for splits, bonuses and demergers without overwriting raw prices."],
    ["Fundamentals", "Quarterly and annual statements (yfinance values). 94% of statements are dated by their actual NSE broadcast time (usable the same day before 15:30 IST, otherwise the next day); the rest use estimated dates and are labelled."],
    ["Quant Score", "multi_factor_v1: six sub-scores (quality 25, momentum 20, technical 15, growth 15, valuation 10, risk 15) built from industry-relative percentiles after winsorising. Banks and financials drop leverage and EV-based factors."],
    ["Universes", "Current rankings use today's Nifty 500. Weekly research history and backtests use LIQUID_500: the 500 most-traded stocks on each date, a survivorship-free proxy for historical Nifty 500 membership."],
    ["Regime", "Bullish when Nifty 50 is >2% above its 200-day average with a rising 50-day average; bearish when >2% below with a falling 50-day; otherwise sideways. Volatility state from the 3-year percentile of 20-day realised volatility."],
    ["Benchmarks", "Nifty 50 and Nifty 500 Total Return Indices (dividends included) for strategy comparison; price indices for regime and breadth."],
    ["Limitations", "Fundamental history is about 3.5 years; delisted companies have no fundamentals; statement values may be restated rather than as first reported; true historical Nifty 500 membership is not freely available."],
  ];
  return (
    <Card title="Method in brief" subtitle="Full detail in docs/quant_methodology and docs/plans in the repository">
      <dl className="space-y-3 text-sm">
        {items.map(([k, v]) => (
          <div key={k}>
            <dt className="font-medium">{k}</dt>
            <dd className="mt-0.5 text-ink-2">{v}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

type Issue = { id: number; symbol: string; trade_date: string; check: string; severity: string; detail: Record<string, unknown> };

async function Issues() {
  const { data } = await api<Issue[]>("/system/data-quality");
  return (
    <Card title="Open data-quality issues" subtitle="Flagged by validation; a critical issue blocks a stock from ranking">
      {data.length === 0 ? (
        <p className="text-sm text-ink-3">None open.</p>
      ) : (
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-surface-1">
              <tr className="border-b border-line">
                <Th>Stock</Th>
                <Th>Date</Th>
                <Th>Check</Th>
                <Th>Severity</Th>
                <Th>Detail</Th>
              </tr>
            </thead>
            <tbody>
              {data.map((i) => (
                <tr key={i.id} className="border-b border-line last:border-0">
                  <td className="py-1 pr-2 font-medium">{i.symbol}</td>
                  <td className="num py-1 pr-2 text-ink-2">{date(i.trade_date)}</td>
                  <td className="py-1 pr-2">{title(i.check)}</td>
                  <td className="py-1 pr-2">
                    <Badge tone={i.severity === "critical" ? "critical" : "warning"}>{i.severity}</Badge>
                  </td>
                  <td className="py-1 text-xs text-ink-3">{JSON.stringify(i.detail)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
