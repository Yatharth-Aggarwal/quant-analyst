import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import LineChart from "@/components/charts/LineChart";
import PriceChart from "@/components/charts/PriceChart";
import Spark from "@/components/charts/Spark";
import { Badge, Bar, Card, Delta, MetaLine, Skeleton, Stat, StockLink, SubscoreBars, Th, ScoreCell } from "@/components/ui";
import { apiOrNull } from "@/lib/api";
import Help from "@/components/Help";
import { factorLabel, factorValue } from "@/lib/factors";
import { helpKey } from "@/lib/glossary";
import { crore, date, int, isNum, num, pct, price, SUBSCORE_LABEL, title } from "@/lib/format";
import { SUBSCORES, type Announcement, type PricePoint, type RankingRow, type Statement, type StockHistory, type StockProfile, type StockScore, type Subscore } from "@/lib/types";

export const metadata: Metadata = { title: "Stock research" };

type P = PageProps<"/stocks/[symbol]">["params"];

async function sym(params: P): Promise<string> {
  return decodeURIComponent((await params).symbol).toUpperCase();
}

export default function StockPage(props: PageProps<"/stocks/[symbol]">) {
  const params = props.params;
  return (
    <div className="space-y-5">
      <Suspense fallback={<Skeleton h={96} />}>
        <Header params={params} />
      </Suspense>
      <div className="grid gap-5 xl:grid-cols-[2fr_3fr]">
        <Suspense fallback={<Skeleton h={360} />}>
          <ScoreCard params={params} />
        </Suspense>
        <Suspense fallback={<Skeleton h={360} />}>
          <PriceCard params={params} />
        </Suspense>
      </div>
      <Suspense fallback={<Skeleton h={200} />}>
        <Announcements params={params} />
      </Suspense>
      <Suspense fallback={<Skeleton h={420} />}>
        <History params={params} />
      </Suspense>
      <Suspense fallback={<Skeleton h={520} />}>
        <FactorBreakdown params={params} />
      </Suspense>
      <div className="grid gap-5 xl:grid-cols-2">
        <Suspense fallback={<Skeleton h={360} />}>
          <Fundamentals params={params} period="A" />
        </Suspense>
        <Suspense fallback={<Skeleton h={360} />}>
          <Fundamentals params={params} period="Q" />
        </Suspense>
      </div>
      <Suspense fallback={<Skeleton h={260} />}>
        <TechRisk params={params} />
      </Suspense>
      <Suspense fallback={<Skeleton h={320} />}>
        <Peers params={params} />
      </Suspense>
    </div>
  );
}

// ------------------------------------------------------------------ header

async function Header({ params }: { params: P }) {
  const s = await sym(params);
  const res = await apiOrNull<StockProfile & { quant_score: Record<string, number | null> | null }>(`/stocks/${encodeURIComponent(s)}`);
  if (!res) notFound();
  const p = res.data;
  const fresh = res.meta.data_freshness as { is_current?: boolean; instrument_last_price_date?: string };
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <div className="text-xs text-ink-3">
          {p.sector ? (
            <Link href={`/sectors/${encodeURIComponent(p.sector)}`} className="link">
              {p.sector}
            </Link>
          ) : (
            "Sector n/a"
          )}
          {p.industry && <> · {p.industry}</>}
        </div>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">
          {p.name} <span className="text-base font-normal text-ink-3">{p.symbol}</span>
        </h1>
        <MetaLine
          items={[
            `ISIN ${p.isin}`,
            p.listing_date && `listed ${date(p.listing_date)}`,
            p.index_memberships.length > 0 && p.index_memberships.map((m) => m.index_code.replace(/_/g, " ")).join(", "),
            p.status !== "active" && <Badge tone="warning">{p.status}</Badge>,
          ]}
        />
      </div>
      <div className="flex items-end gap-6">
        {p.latest_price && (
          <Stat
            label={`Close · ${date(p.latest_price.date)}`}
            value={price(p.latest_price.close)}
            sub={fresh?.is_current === false ? <Badge tone="warning">stale price</Badge> : `source ${p.latest_price.source.replace(/_/g, " ")}`}
          />
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ score

async function ScoreCard({ params }: { params: P }) {
  const s = await sym(params);
  const res = await apiOrNull<StockScore>(`/quant/${encodeURIComponent(s)}/score`);
  if (!res)
    return (
      <Card title="Quant Score">
        <p className="text-sm text-ink-2">
          {s} is not in the current {`NIFTY_500`} scoring run, so it has no current score. Weekly research history below may still cover it.
        </p>
      </Card>
    );
  const d = res.data;
  const n = Number(res.meta.n_eligible ?? 0) || undefined;
  const v2 = await apiOrNull<StockScore>(`/quant/${encodeURIComponent(s)}/score`, { model: "multi_factor_v2" });
  return (
    <Card
      title="Quant Score"
      subtitle={`${res.meta.model_version} · ${String(res.meta.universe)} · as of ${date(res.meta.as_of)}`}
      right={d.eligible ? <Badge tone="good">eligible</Badge> : <Badge tone="warning">not ranked</Badge>}
    >
      <div className="mb-5 flex items-end gap-6">
        <Stat label="Overall (0–100)" value={<span className="text-3xl">{num(d.overall, 1)}</span>} />
        <Stat label="Rank" value={d.rank ? `#${d.rank}` : "—"} sub={n ? `of ${n}` : undefined} />
        {v2 && (
          <Stat
            help="v2"
            label={
              <Link href="/models" className="hover:text-ink" title="multi_factor_v2: forward-tracked candidate model">
                v2 candidate ↗
              </Link>
            }
            value={<span className="text-ink-2">{num(v2.data.overall, 1)}</span>}
            sub={v2.data.rank ? `#${v2.data.rank} (sector-neutral)` : "not ranked"}
          />
        )}
      </div>
      <SubscoreBars items={SUBSCORES.map((k) => ({ key: k, label: SUBSCORE_LABEL[k], score: d.subscores[k]?.score ?? null, weight: d.subscores[k]?.weight }))} />
      <p className="mt-4 text-xs text-ink-3">
        Sub-scores are percentiles against industry peers (sector when the industry has fewer than 5 names); 50 = peer median. Overall = weighted
        sub-scores, re-weighted over the ones available.
      </p>
      {d.eligibility_reasons?.length > 0 && (
        <div className="mt-3 text-xs">
          <span className="text-ink-3">Not ranked because: </span>
          {d.eligibility_reasons.map((r) => title(r)).join(", ")}
        </div>
      )}
      {res.meta.unavailable_metrics.length > 0 && (
        <div className="mt-2 text-xs text-ink-3">Unavailable: {res.meta.unavailable_metrics.map(factorLabel).join(", ")}</div>
      )}
    </Card>
  );
}

async function PriceCard({ params }: { params: P }) {
  const s = await sym(params);
  const res = await apiOrNull<PricePoint[]>(`/stocks/${encodeURIComponent(s)}/prices`);
  const rows = res?.data ?? [];
  return (
    <Card title="Price" subtitle="Adjusted for splits, bonuses and demergers (NSE bhavcopy)">
      {rows.length ? <PriceChart data={rows.map((r) => ({ date: r.date, close: r.close }))} /> : <p className="text-sm text-ink-3">No prices.</p>}
    </Card>
  );
}

// ------------------------------------------------------------------ history + what changed

async function History({ params }: { params: P }) {
  const s = await sym(params);
  const res = await apiOrNull<StockHistory>(`/quant/${encodeURIComponent(s)}/history`, { factors: "all" });
  const h = res?.data;
  if (!h || h.series.length === 0)
    return (
      <Card title="Score history">
        <p className="text-sm text-ink-2">No weekly research history: {s} has not been in the LIQUID_500 research universe.</p>
      </Card>
    );
  const series = h.series;
  const windows = (["1M", "3M", "6M", "12M"] as const).filter((w) => h.changes[w]);
  const six = h.changes["6M"] ?? h.changes["3M"];
  const drivers = six
    ? (Object.entries(six.subscores) as [Subscore, { contribution: number }][])
        .sort((a, b) => Math.abs(b[1].contribution) - Math.abs(a[1].contribution))
        .slice(0, 2)
        .map(([k]) => k)
    : [];
  return (
    <Card
      title="Score history"
      subtitle={`Weekly research snapshots, ${date(h.first)} – ${date(h.last)} · LIQUID_500 peer group (survivorship-free proxy; differs slightly from today's Nifty 500 ranking)`}
    >
      <div className="grid gap-6 xl:grid-cols-[3fr_2fr]">
        <div>
          <LineChart
            data={series}
            x="date"
            y="score"
            domain={[0, 100]}
            refY={50}
            series={[
              { key: "overall", label: "Overall score", color: "var(--series-1)" },
              { key: "rank_percentile", label: "Rank percentile (100 = top)", color: "var(--series-2)" },
            ]}
          />
        </div>
        <div className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
          {SUBSCORES.map((k) => (
            <div key={k}>
              <div className="flex justify-between text-xs">
                <span className="text-ink-2">{SUBSCORE_LABEL[k]}</span>
                <span className="num font-medium">{num(series[series.length - 1]?.[k], 0)}</span>
              </div>
              <Spark data={series} dataKey={k} />
            </div>
          ))}
        </div>
      </div>

      <h3 className="mt-6 mb-2 text-sm font-semibold">What changed</h3>
      <p className="mb-3 text-xs text-ink-3">
        Change in the overall score split into each sub-score&apos;s exact contribution (weight × change, with weights re-normalised over available
        sub-scores). Contributions add up to the overall change.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line">
              <Th>Window</Th>
              <Th className="text-right">Score</Th>
              <Th className="text-right">Change</Th>
              <Th className="text-right">Rank</Th>
              {SUBSCORES.map((k) => (
                <Th key={k} className="text-right">
                  {SUBSCORE_LABEL[k]}
                </Th>
              ))}
            </tr>
          </thead>
          <tbody>
            {windows.map((w) => {
              const c = h.changes[w]!;
              return (
                <tr key={w} className="border-b border-line last:border-0">
                  <td className="py-1.5 pr-2">
                    <span className="font-medium">{w}</span> <span className="text-xs text-ink-3">since {date(c.from)}</span>
                    {c.coverage_changed && (
                      <span className="ml-1">
                        <Badge tone="warning" title="A sub-score appeared or disappeared in this window">
                          coverage changed
                        </Badge>
                      </span>
                    )}
                  </td>
                  <td className="num py-1.5 pr-2 text-right text-ink-2">
                    {num(c.overall_from, 1)} → {num(c.overall_to, 1)}
                  </td>
                  <td className="py-1.5 pr-2 text-right">
                    <Delta v={c.overall_change} />
                  </td>
                  <td className="num py-1.5 pr-2 text-right text-ink-2">
                    {c.rank_from ?? "—"} → {c.rank_to ?? "—"}
                  </td>
                  {SUBSCORES.map((k) => (
                    <td key={k} className="py-1.5 pr-2 text-right" title={`${SUBSCORE_LABEL[k]}: ${num(c.subscores[k].from, 0)} → ${num(c.subscores[k].to, 0)}`}>
                      <Delta v={c.subscores[k].contribution} />
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {six?.factor_changes && drivers.length > 0 && (
        <div className="mt-5">
          <h4 className="mb-2 text-xs font-semibold text-ink-2">
            Biggest drivers over {h.changes["6M"] ? "6 months" : "3 months"}: {drivers.map((d) => SUBSCORE_LABEL[d]).join(" and ")} — raw factor values
          </h4>
          <div className="grid gap-x-8 gap-y-1 text-sm md:grid-cols-2">
            {six.factor_changes
              .filter((f) => f.subscore && drivers.includes(f.subscore))
              .map((f) => (
                <div key={f.factor} className="flex justify-between gap-3 border-b border-line py-1">
                  <span className="text-ink-2">
                    {factorLabel(f.factor)} <span className="text-[11px] text-ink-3">({f.higher_is_better ? "higher better" : "lower better"})</span>
                    <Help k={helpKey(f.factor)} />
                  </span>
                  <span className="num whitespace-nowrap">
                    {factorValue(f.factor, f.from)} → {factorValue(f.factor, f.to)}
                  </span>
                </div>
              ))}
          </div>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ factors

async function FactorBreakdown({ params }: { params: P }) {
  const s = await sym(params);
  const res = await apiOrNull<StockScore>(`/quant/${encodeURIComponent(s)}/score`);
  if (!res) return null;
  const d = res.data;
  return (
    <Card title="Six-factor breakdown" subtitle="Raw value and percentile against industry peers for every factor in the model. Percentiles are direction-adjusted: 100 is always best.">
      <div className="grid gap-x-8 gap-y-6 lg:grid-cols-2 2xl:grid-cols-3">
        {SUBSCORES.map((k) => {
          const g = d.subscores[k];
          return (
            <div key={k}>
              <div className="mb-2 flex items-baseline justify-between border-b border-line pb-1.5">
                <h3 className="text-sm font-semibold">
                  {SUBSCORE_LABEL[k]} <span className="text-xs font-normal text-ink-3">weight {Math.round(g.weight * 100)}%</span>
                  <Help k={helpKey(k)} />
                </h3>
                <span className="num text-sm font-semibold">{num(g.score, 0)}</span>
              </div>
              <div className="space-y-1.5">
                {g.factors.map((f) => (
                  <div key={f.factor} className="grid grid-cols-[1fr_84px_70px_28px] items-center gap-2 text-[13px]">
                    <span className="flex min-w-0 items-center text-ink-2">
                      <span className="truncate" title={`${factorLabel(f.factor)} · ${f.higher_is_better ? "higher is better" : "lower is better"}`}>
                        {factorLabel(f.factor)} <span className="text-ink-3">{f.higher_is_better ? "↑" : "↓"}</span>
                      </span>
                      <Help k={helpKey(f.factor)} />
                    </span>
                    <span className="num text-right">
                      {f.flag === "not_applicable" ? <span className="text-xs text-ink-3">n/a (sector)</span> : f.flag === "missing" ? <span className="text-xs text-ink-3">missing</span> : factorValue(f.factor, f.raw)}
                    </span>
                    <Bar v={isNum(f.percentile) ? f.percentile * 100 : null} />
                    <span className="num text-right text-xs text-ink-2">{isNum(f.percentile) ? Math.round(f.percentile * 100) : ""}</span>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------ fundamentals

const LINES: [string, string, "cr" | "eps"][] = [
  ["revenue", "Revenue", "cr"],
  ["ebitda", "EBITDA", "cr"],
  ["operating_income", "Operating income", "cr"],
  ["net_income", "Net income", "cr"],
  ["eps_diluted", "EPS (diluted)", "eps"],
  ["operating_cash_flow", "Operating cash flow", "cr"],
  ["free_cash_flow", "Free cash flow", "cr"],
  ["total_debt", "Total debt", "cr"],
  ["total_equity", "Total equity", "cr"],
];

async function Fundamentals({ params, period }: { params: P; period: "A" | "Q" }) {
  const s = await sym(params);
  const res = await apiOrNull<{ statements: Record<string, Statement> }>(`/stocks/${encodeURIComponent(s)}/fundamentals`, { period_type: period });
  const st = res?.data.statements ?? {};
  const periods = Object.keys(st).sort().slice(period === "A" ? -5 : -6);
  return (
    <Card
      title={period === "A" ? "Annual financials" : "Quarterly financials"}
      subtitle="₹ crore · point-in-time: 'available' is when the numbers became public (NSE broadcast; next day if after 15:30)"
    >
      {periods.length === 0 ? (
        <p className="text-sm text-ink-3">No statements available.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line">
                <Th />
                {periods.map((p) => (
                  <Th key={p} className="text-right">
                    {date(p)}
                  </Th>
                ))}
              </tr>
            </thead>
            <tbody>
              {LINES.map(([k, label, kind]) => (
                <tr key={k} className="border-b border-line">
                  <td className="py-1.5 pr-2 text-ink-2">
                    {label}
                    <Help k={helpKey(k)} />
                  </td>
                  {periods.map((p) => {
                    const v = st[p][k];
                    return (
                      <td key={p} className="num py-1.5 pl-2 text-right">
                        {kind === "eps" ? num(v, 2) : isNum(v) ? int(v / 1e7) : "—"}
                      </td>
                    );
                  })}
                </tr>
              ))}
              <tr>
                <td className="py-1.5 pr-2 text-xs text-ink-3">Available</td>
                {periods.map((p) => (
                  <td key={p} className="py-1.5 pl-2 text-right text-xs">
                    <div className="num text-ink-2">{date(st[p].published_date)}</div>
                    <div className="mt-0.5">
                      {st[p].pit_quality === "reported" ? <Badge tone="good">filed</Badge> : <Badge tone="warning">{st[p].pit_quality}</Badge>}
                    </div>
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ technicals + risk

async function TechRisk({ params }: { params: P }) {
  const s = await sym(params);
  const [tech, risk] = await Promise.all([
    apiOrNull<{ snapshot: Record<string, number | null> } | null>(`/stocks/${encodeURIComponent(s)}/technicals`, { series_days: 1 }),
    apiOrNull<{ risk: Record<string, number | null>; momentum: Record<string, number | null> } | null>(`/stocks/${encodeURIComponent(s)}/risk`),
  ]);
  const t = tech?.data?.snapshot ?? {};
  const r = risk?.data?.risk ?? {};
  const m = risk?.data?.momentum ?? {};
  const group = (title: string, obj: Record<string, number | null>, keys: string[]) => (
    <div>
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-3">{title}</h3>
      <dl className="space-y-1 text-sm">
        {keys.map((k) => (
          <div key={k} className="flex justify-between gap-3 border-b border-line py-1">
            <dt className="text-ink-2">
              {factorLabel(k)}
              <Help k={helpKey(k)} />
            </dt>
            <dd className="num">{factorValue(k, obj[k])}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
  return (
    <Card title="Momentum, technicals and risk" subtitle={`Computed from adjusted daily prices · as of ${date(risk?.meta.as_of ?? tech?.meta.as_of)}`}>
      <div className="grid gap-6 md:grid-cols-3">
        {group("Momentum", m, ["ret_1m", "ret_3m", "ret_6m", "ret_12m", "mom_12_1", "market_relative_6m"])}
        {group("Technicals", t, ["price_vs_sma50", "price_vs_sma200", "dist_52w_high", "rsi_14", "adx_14", "rel_volume"])}
        {group("Risk", r, ["volatility_1y", "beta_1y", "max_drawdown_1y", "sharpe_1y", "var_95", "adv_value_20"])}
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------ announcements

function AnnouncementList({ rows }: { rows: Announcement[] }) {
  return (
    <ul className="text-sm">
      {rows.map((a, i) => {
        const day = a.announced_at.slice(0, 10); // exchange time: no zone, already IST
        const sameDay = i > 0 && rows[i - 1].announced_at.slice(0, 10) === day;
        return (
          <li key={i} className="grid gap-x-4 gap-y-0.5 border-b border-line py-2.5 last:border-0 sm:grid-cols-[7rem_1fr]">
            <div className="num text-xs leading-5 text-ink-3">
              <span className={sameDay ? "sm:hidden" : "text-ink-2"}>{date(day)} </span>
              <span className={sameDay ? "" : "sm:block"}>{a.announced_at.slice(11, 16)}</span>
            </div>
            <div className="min-w-0">
              <div className="font-medium">{a.kind}</div>
              {a.text && <p className="mt-0.5 break-words text-ink-2">{a.text}</p>}
              {a.url && (
                <a href={a.url} target="_blank" rel="noopener noreferrer" className="link text-xs">
                  Read the filing
                </a>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function MoreAnnouncements({ label, rows }: { label: string; rows: Announcement[] }) {
  if (!rows.length) return null;
  return (
    <details className="mt-2 text-sm">
      <summary className="link cursor-pointer py-1">
        {label} ({rows.length})
      </summary>
      <AnnouncementList rows={rows} />
    </details>
  );
}

/** For reading only. If it cannot be loaded, the rest of the page still shows. */
async function Announcements({ params }: { params: P }) {
  const s = await sym(params);
  const res = await apiOrNull<Announcement[]>(`/stocks/${encodeURIComponent(s)}/announcements`, { limit: 100 }).catch(() => null);
  const main = (res?.data ?? []).filter((a) => !a.routine);
  const routine = (res?.data ?? []).filter((a) => a.routine);
  const since = res?.meta.collected_since as string | null | undefined;
  return (
    <Card title="Company news" subtitle={`What the company told NSE${since ? ` · saved since ${date(since.slice(0, 10))}` : ""} · times in IST · not used in the scores`}>
      {!res ? (
        <p className="text-sm text-ink-3">Company news could not be loaded.</p>
      ) : main.length + routine.length === 0 ? (
        <p className="text-sm text-ink-3">{since ? `Nothing saved for ${s} yet. Most companies don't have news every day.` : "Nothing saved yet. News is saved every night around 11 PM."}</p>
      ) : (
        <>
          {main.length === 0 && <p className="text-sm text-ink-3">Only routine paperwork so far.</p>}
          <AnnouncementList rows={main.slice(0, 6)} />
          <MoreAnnouncements label="Older news" rows={main.slice(6)} />
          <MoreAnnouncements label="Routine paperwork" rows={routine} />
        </>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ peers

async function Peers({ params }: { params: P }) {
  const s = await sym(params);
  const res = await apiOrNull<{ basis: string | null; group: string; n_in_group: number; rows: RankingRow[] }>(`/quant/${encodeURIComponent(s)}/peers`, { limit: 12 });
  if (!res || !res.data.basis) return null;
  const d = res.data;
  return (
    <Card title={`Peers · ${d.group}`} subtitle={`${d.n_in_group} stocks in this ${d.basis} · ranked by overall score · as of ${date(res.meta.as_of)}`}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line">
              <Th className="text-right">#</Th>
              <Th>Stock</Th>
              <Th className="text-right">Score</Th>
              {SUBSCORES.map((k) => (
                <Th key={k} className="text-right">
                  {SUBSCORE_LABEL[k]}
                </Th>
              ))}
              <Th className="text-right">Mcap</Th>
              <Th className="text-right">P/E</Th>
              <Th className="text-right">ROE</Th>
              <Th className="text-right">12M</Th>
            </tr>
          </thead>
          <tbody>
            {d.rows.map((r) => (
              <tr key={r.symbol} className={`border-b border-line last:border-0 ${r.symbol === s ? "bg-surface-2 font-medium" : ""}`}>
                <td className="num px-2 py-1.5 text-right text-ink-2">{r.rank ?? "—"}</td>
                <td className="px-2 py-1.5">
                  <StockLink symbol={r.symbol} />
                </td>
                <td className="num px-2 py-1.5 text-right font-semibold">{num(r.overall, 1)}</td>
                {SUBSCORES.map((k) => (
                  <ScoreCell key={k} v={r[k]} />
                ))}
                <td className="num px-2 py-1.5 text-right text-ink-2">{crore(r.market_cap_cr)}</td>
                <td className="num px-2 py-1.5 text-right">{num(r.pe, 1)}</td>
                <td className="num px-2 py-1.5 text-right">{pct(r.roe, 1)}</td>
                <td className="num px-2 py-1.5 text-right">{pct(r.ret_12m, 1, true)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

