import Link from "next/link";
import type { ReactNode } from "react";
import { isNum, num } from "@/lib/format";
import { helpKey } from "@/lib/glossary";
import Help from "./Help";

export function Card({ title, subtitle, right, children, className = "" }: {
  title?: ReactNode;
  subtitle?: ReactNode;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-lg border border-line bg-surface-1 ${className}`}>
      {(title || right) && (
        <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line px-4 py-3">
          <div>
            {title && (
              <h2 className="text-sm font-semibold">
                {title}
                <Help k={helpKey(title)} />
              </h2>
            )}
            {subtitle && <div className="mt-0.5 text-xs text-ink-3">{subtitle}</div>}
          </div>
          {right}
        </div>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

type Tone = "neutral" | "good" | "warning" | "critical" | "info";

const TONE: Record<Tone, string> = {
  neutral: "border-line text-ink-2",
  good: "border-[color-mix(in_oklab,var(--good)_45%,transparent)] text-[var(--good-text)]",
  warning: "border-[color-mix(in_oklab,var(--warning)_70%,transparent)] text-ink",
  critical: "border-[color-mix(in_oklab,var(--critical)_55%,transparent)] text-[var(--critical)]",
  info: "border-[color-mix(in_oklab,var(--accent)_45%,transparent)] text-accent",
};

const DOT: Record<Tone, string> = {
  neutral: "var(--text-muted)",
  good: "var(--good)",
  warning: "var(--warning)",
  critical: "var(--critical)",
  info: "var(--accent)",
};

/** Status badge: always a dot + label, never colour alone. */
export function Badge({ tone = "neutral", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium ${TONE[tone]}`}>
      <span aria-hidden className="size-1.5 rounded-full" style={{ background: DOT[tone] }} />
      {children}
    </span>
  );
}

export function Stat({ label, value, sub, help }: { label: ReactNode; value: ReactNode; sub?: ReactNode; help?: string }) {
  return (
    <div>
      <div className="text-xs text-ink-3">
        {label}
        <Help k={help ?? helpKey(label)} />
      </div>
      <div className="num mt-0.5 text-xl font-semibold tracking-tight">{value}</div>
      {sub && <div className="num mt-0.5 text-xs text-ink-2">{sub}</div>}
    </div>
  );
}

/**
 * Diverging tint for a 0-100 percentile-style score: 50 is the neutral midpoint (grey),
 * above tints toward the positive pole, below toward the negative pole. Text stays in text ink.
 */
export function scoreTint(v: number | null | undefined): string | undefined {
  if (!isNum(v)) return undefined;
  const d = Math.max(-1, Math.min(1, (v - 50) / 50));
  const strength = Math.round(Math.abs(d) * 42);
  if (strength < 4) return "var(--mid)";
  return `color-mix(in oklab, ${d > 0 ? "var(--pos)" : "var(--neg)"} ${strength}%, var(--surface-1))`;
}

export function ScoreCell({ v, className = "" }: { v: number | null | undefined; className?: string }) {
  return (
    <td className={`num px-2 py-1.5 text-right ${className}`} style={{ background: scoreTint(v) }}>
      {isNum(v) ? v.toFixed(0) : "—"}
    </td>
  );
}

/** Signed change with an arrow so direction is never colour-only. */
export function Delta({ v, dp = 1, suffix = "" }: { v: number | null | undefined; dp?: number; suffix?: string }) {
  if (!isNum(v)) return <span className="text-ink-3">—</span>;
  const up = v > 0;
  const flat = Math.abs(v) < 10 ** -dp / 2;
  return (
    <span className="num whitespace-nowrap" style={{ color: flat ? "var(--text-secondary)" : up ? "var(--pos)" : "var(--neg)" }}>
      {flat ? "■" : up ? "▲" : "▼"} {up ? "+" : ""}
      {v.toFixed(dp)}
      {suffix}
    </span>
  );
}

/** Horizontal 0-100 bar, single hue (magnitude). */
export function Bar({ v, max = 100, color = "var(--series-1)" }: { v: number | null | undefined; max?: number; color?: string }) {
  const w = isNum(v) ? Math.max(0, Math.min(100, (v / max) * 100)) : 0;
  return (
    <div className="relative h-2 w-full rounded-full bg-surface-2" role="presentation">
      <div className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${w}%`, background: color }} />
      <div className="absolute inset-y-[-3px] left-1/2 w-px bg-[var(--text-muted)] opacity-40" />
    </div>
  );
}

export function SubscoreBars({ items }: { items: { key: string; label: string; score: number | null; weight?: number }[] }) {
  return (
    <div className="space-y-2.5">
      {items.map((it) => (
        <div key={it.key} className="grid grid-cols-[110px_1fr_44px] items-center gap-3 text-sm">
          <div className="text-ink-2">
            {it.label}
            <Help k={helpKey(it.key)} />
            {it.weight !== undefined && <span className="ml-1 text-[11px] text-ink-3">{Math.round(it.weight * 100)}%</span>}
          </div>
          <Bar v={it.score} />
          <div className="num text-right font-medium">{num(it.score, 0)}</div>
        </div>
      ))}
    </div>
  );
}

export function Caveat({ children, tone = "warning" }: { children: ReactNode; tone?: "warning" | "info" }) {
  return (
    <div
      className="rounded-lg border px-4 py-3 text-sm"
      style={{
        borderColor: `color-mix(in oklab, var(${tone === "warning" ? "--warning" : "--accent"}) 50%, transparent)`,
        background: `color-mix(in oklab, var(${tone === "warning" ? "--warning" : "--accent"}) 9%, var(--surface-1))`,
      }}
    >
      {children}
    </div>
  );
}

export function PageHeader({ title, subtitle, right }: { title: ReactNode; subtitle?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <div className="mt-1 text-sm text-ink-2">{subtitle}</div>}
      </div>
      {right}
    </div>
  );
}

export function MetaLine({ items }: { items: (ReactNode | null | undefined | false)[] }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-3">
      {items.filter(Boolean).map((it, i) => (
        <span key={i}>{it}</span>
      ))}
    </div>
  );
}

export function StockLink({ symbol, children }: { symbol: string; children?: ReactNode }) {
  return (
    <Link href={`/stocks/${encodeURIComponent(symbol)}`} className="link font-medium">
      {children ?? symbol}
    </Link>
  );
}

export function Skeleton({ h = 160, className = "" }: { h?: number; className?: string }) {
  return <div className={`animate-pulse rounded-lg border border-line bg-surface-1 ${className}`} style={{ height: h }} />;
}

export function Th({ children, className = "", title, help }: { children?: ReactNode; className?: string; title?: string; help?: string }) {
  return (
    <th title={title} className={`whitespace-nowrap px-2 py-2 text-left text-[11px] font-medium uppercase tracking-wide text-ink-3 ${className}`}>
      {children}
      <Help k={help ?? helpKey(children)} />
    </th>
  );
}

export function regimeTone(regime: string | undefined | null): Tone {
  return regime === "bullish" ? "good" : regime === "bearish" ? "critical" : "neutral";
}
