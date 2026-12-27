import Link from "next/link";
import { crore, num, pct } from "@/lib/format";
import { SUBSCORES, type RankingRow } from "@/lib/types";
import { SUBSCORE_SHORT } from "@/lib/format";
import { helpKey } from "@/lib/glossary";
import { ScoreCell, StockLink, Th } from "./ui";

export type QueryState = Record<string, string | undefined>;

export function href(base: string, q: QueryState, patch: QueryState): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries({ ...q, ...patch })) if (v !== undefined && v !== "") p.set(k, v);
  const s = p.toString();
  return s ? `${base}?${s}` : base;
}

function SortTh({ col, label, base, q, className = "", title }: { col: string; label: string; base: string; q: QueryState; className?: string; title?: string }) {
  const active = (q.sort ?? "rank") === col;
  const defaultDesc = !["rank", "symbol", "pe"].includes(col);
  const desc = q.desc === undefined ? defaultDesc : q.desc === "1";
  const nextDesc = active ? !desc : defaultDesc;
  return (
    <Th className={className} title={title} help={helpKey(col in SUBSCORE_SHORT ? col : label)}>
      <Link href={href(base, q, { sort: col, desc: nextDesc === defaultDesc ? undefined : nextDesc ? "1" : "0", page: undefined })} className={active ? "text-ink" : "hover:text-ink"}>
        {label}
        {active && <span aria-hidden> {desc ? "↓" : "↑"}</span>}
      </Link>
    </Th>
  );
}

export default function RankingTable({ rows, base, q, showSector = true }: { rows: RankingRow[]; base: string; q: QueryState; showSector?: boolean }) {
  if (rows.length === 0) return <p className="py-8 text-center text-sm text-ink-3">No stocks match these filters.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-separate border-spacing-0 text-sm">
        <thead className="sticky top-0 bg-surface-1">
          <tr className="[&>th]:border-b [&>th]:border-line">
            <SortTh col="rank" label="#" base={base} q={q} className="text-right" />
            <SortTh col="symbol" label="Stock" base={base} q={q} />
            {showSector && <Th>Sector</Th>}
            <SortTh col="overall" label="Score" base={base} q={q} className="text-right" />
            {SUBSCORES.map((s) => (
              <SortTh key={s} col={s} label={SUBSCORE_SHORT[s]} base={base} q={q} className="text-right" title={`${s} sub-score (0-100, industry-relative percentile)`} />
            ))}
            <SortTh col="market_cap_cr" label="Mcap" base={base} q={q} className="text-right" />
            <SortTh col="ret_1m" label="1M" base={base} q={q} className="text-right" />
            <SortTh col="ret_12m" label="12M" base={base} q={q} className="text-right" />
            <SortTh col="pe" label="P/E" base={base} q={q} className="text-right" />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.symbol} className="hover:bg-surface-2 [&>td]:border-b [&>td]:border-line">
              <td className="num px-2 py-1.5 text-right text-ink-2">{r.rank ?? "—"}</td>
              <td className="px-2 py-1.5">
                <StockLink symbol={r.symbol} />
                <div className="max-w-[260px] truncate text-xs text-ink-3">{r.name}</div>
              </td>
              {showSector && <td className="max-w-[180px] truncate px-2 py-1.5 text-xs text-ink-2">{r.sector ?? "—"}</td>}
              <td className="num px-2 py-1.5 text-right font-semibold">{num(r.overall, 1)}</td>
              {SUBSCORES.map((s) => (
                <ScoreCell key={s} v={r[s]} />
              ))}
              <td className="num px-2 py-1.5 text-right text-ink-2">{crore(r.market_cap_cr)}</td>
              <td className="num px-2 py-1.5 text-right">{pct(r.ret_1m, 1, true)}</td>
              <td className="num px-2 py-1.5 text-right">{pct(r.ret_12m, 1, true)}</td>
              <td className="num px-2 py-1.5 text-right text-ink-2">{num(r.pe, 1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
