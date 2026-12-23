import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import RankingTable, { href, type QueryState } from "@/components/RankingTable";
import { Card, MetaLine, PageHeader, Skeleton } from "@/components/ui";
import { api } from "@/lib/api";
import { date, SUBSCORE_LABEL } from "@/lib/format";
import { SUBSCORES, type RankingRow } from "@/lib/types";

export const metadata: Metadata = { title: "Rankings" };

const PAGE = 50;
const MODELS = [
  { id: "multi_factor_v1", label: "v1 (default)" },
  { id: "multi_factor_v2", label: "v2 (candidate)" },
];
const KEYS = ["model", "q", "sector", "min_overall", ...SUBSCORES.map((s) => `min_${s}`), "min_mcap_cr", "sort", "desc", "page", "all"];

function pick(sp: Record<string, string | string[] | undefined>): QueryState {
  const out: QueryState = {};
  for (const k of KEYS) {
    const v = sp[k];
    const s = Array.isArray(v) ? v[0] : v;
    if (s !== undefined && s !== "") out[k] = s;
  }
  return out;
}

export default function RankingsPage(props: PageProps<"/rankings">) {
  return (
    <>
      <PageHeader title="Rankings & screener" subtitle="Nifty 500 ranked by the multi-factor Quant Score. Sub-scores are industry-relative percentiles (0–100, 50 = peer median)." />
      <Suspense fallback={<Skeleton h={600} />}>
        <Screener searchParams={props.searchParams} />
      </Suspense>
    </>
  );
}

async function Screener({ searchParams }: { searchParams: PageProps<"/rankings">["searchParams"] }) {
  const q = pick(await searchParams);
  const page = Math.max(1, Number(q.page ?? 1) || 1);
  const params: Record<string, string | number | boolean | undefined> = {
    model: q.model,
    q: q.q,
    sector: q.sector,
    min_overall: q.min_overall,
    min_mcap_cr: q.min_mcap_cr,
    sort: q.sort ?? "rank",
    descending: q.desc === undefined ? undefined : q.desc === "1",
    eligible_only: q.all === "1" || q.q ? false : true,
    limit: PAGE,
    offset: (page - 1) * PAGE,
  };
  for (const s of SUBSCORES) params[`min_${s}`] = q[`min_${s}`];
  const { data, meta } = await api<RankingRow[]>("/quant/rankings", params);
  const total = Number(meta.total ?? 0);
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const weights = meta.weights as Record<string, number>;
  const sectors = (meta.sectors as string[]) ?? [];
  const active = Object.keys(q).some((k) => !["sort", "desc", "page", "model"].includes(k));
  const model = q.model ?? "multi_factor_v1";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-sm" role="tablist" aria-label="Scoring model">
        {MODELS.map((m) => (
          <Link
            key={m.id}
            role="tab"
            aria-selected={model === m.id}
            href={href("/rankings", q, { model: m.id === "multi_factor_v1" ? undefined : m.id, page: undefined })}
            className={`rounded-md border px-3 py-1.5 ${model === m.id ? "border-accent bg-surface-1 font-medium" : "border-line text-ink-2 hover:text-ink"}`}
          >
            {m.label}
          </Link>
        ))}
        {model !== "multi_factor_v1" && (
          <span className="text-xs text-ink-3">
            Candidate model: ranks are within-sector percentiles; it did not pass its acceptance test and is tracked forward.{" "}
            <Link href="/models" className="link">
              Why
            </Link>
          </span>
        )}
      </div>
      <Card>
        <form className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[2fr_2fr_repeat(8,1fr)_auto]" action="/rankings">
          <Field label="Search">
            <input name="q" defaultValue={q.q} placeholder="Symbol or name" className={INPUT} />
          </Field>
          <Field label="Sector">
            <select name="sector" defaultValue={q.sector ?? ""} className={INPUT}>
              <option value="">All sectors</option>
              {sectors.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Min score">
            <input name="min_overall" type="number" min={0} max={100} defaultValue={q.min_overall} className={INPUT} />
          </Field>
          {SUBSCORES.map((s) => (
            <Field key={s} label={`Min ${SUBSCORE_LABEL[s].toLowerCase()}`}>
              <input name={`min_${s}`} type="number" min={0} max={100} defaultValue={q[`min_${s}`]} className={INPUT} />
            </Field>
          ))}
          <Field label="Min mcap (₹ cr)">
            <input name="min_mcap_cr" type="number" min={0} step={1000} defaultValue={q.min_mcap_cr} className={INPUT} />
          </Field>
          <div className="flex items-end gap-2">
            {q.model && <input type="hidden" name="model" value={q.model} />}
            {q.sort && <input type="hidden" name="sort" value={q.sort} />}
            {q.desc && <input type="hidden" name="desc" value={q.desc} />}
            <button type="submit" className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white hover:opacity-90">
              Apply
            </button>
            {active && (
              <Link href="/rankings" className="rounded-md px-2 py-1.5 text-sm text-ink-2 hover:text-ink">
                Reset
              </Link>
            )}
          </div>
        </form>
      </Card>

      <Card
        title={`${total.toLocaleString("en-IN")} stocks`}
        subtitle={
          <MetaLine
            items={[
              `${String(meta.universe)} · ${String(meta.n_eligible)} of ${String(meta.n_scored)} eligible`,
              `as of ${date(meta.as_of)}${meta.scored_late ? " (scored late, not a live prediction)" : ""}`,
              `model ${meta.model_version} (${String(meta.config_hash)})`,
              `weights ${SUBSCORES.map((s) => `${SUBSCORE_LABEL[s]} ${Math.round((weights?.[s] ?? 0) * 100)}`).join(" · ")}`,
            ]}
          />
        }
        right={
          <Link href={href("/rankings", q, { all: q.all === "1" ? undefined : "1", page: undefined })} className="link text-xs">
            {q.all === "1" ? "Eligible only" : "Include ineligible"}
          </Link>
        }
      >
        <RankingTable rows={data} base="/rankings" q={q} />
        {pages > 1 && (
          <nav className="mt-4 flex items-center justify-between text-sm" aria-label="Pages">
            <span className="text-ink-3">
              Page {page} of {pages}
            </span>
            <div className="flex gap-2">
              {page > 1 && (
                <Link className="link" href={href("/rankings", q, { page: String(page - 1) })}>
                  ← Previous
                </Link>
              )}
              {page < pages && (
                <Link className="link" href={href("/rankings", q, { page: String(page + 1) })}>
                  Next →
                </Link>
              )}
            </div>
          </nav>
        )}
      </Card>
    </div>
  );
}

const INPUT = "w-full rounded-md border border-line bg-surface-0 px-2.5 py-1.5 text-sm outline-none focus:border-accent";

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[11px] text-ink-3">{label}</span>
      {children}
    </label>
  );
}
