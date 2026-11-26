"use client";

import {
  CartesianGrid,
  Legend,
  Line,
  LineChart as RLineChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { num, pct } from "@/lib/format";

export type Series = { key: string; label: string; color: string; dashed?: boolean; width?: number };
export type Band = { x1: string; x2: string; color: string; label?: string };
export type YKind = "num" | "pct" | "score" | "x" | "growth";

function fmt(kind: YKind, v: unknown, axis = false): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  switch (kind) {
    case "pct":
      return pct(v, axis ? 0 : 1);
    case "score":
      return v.toFixed(axis ? 0 : 1);
    case "x":
      return `${v.toFixed(2)}x`;
    case "growth":
      return axis ? `${v.toFixed(1)}x` : `${v.toFixed(2)}x`;
    default:
      return num(v, axis ? 0 : 1);
  }
}

function shortDate(v: unknown): string {
  if (typeof v !== "string") return "";
  if (/^\d{4}-\d{2}$/.test(v)) {
    const [y, m] = v.split("-");
    return `${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][Number(m) - 1]} ${y.slice(2)}`;
  }
  const d = new Date(`${v.slice(0, 10)}T00:00:00Z`);
  return Number.isNaN(d.getTime()) ? v : d.toLocaleDateString("en-GB", { month: "short", year: "2-digit", timeZone: "UTC" });
}

export default function LineChart({
  data,
  x,
  series,
  y = "num",
  height = 280,
  domain,
  bands,
  refY,
  log = false,
  hidden,
  onLegendClick,
}: {
  data: Record<string, unknown>[];
  x: string;
  series: Series[];
  y?: YKind;
  height?: number;
  domain?: [number | "auto" | "dataMin" | "dataMax", number | "auto" | "dataMin" | "dataMax"];
  bands?: Band[];
  refY?: number;
  log?: boolean;
  hidden?: Set<string>;
  onLegendClick?: (key: string) => void;
}) {
  const showLegend = series.length >= 2;
  return (
    <div style={{ width: "100%", height }}>
      <ResponsiveContainer>
        <RLineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
          <CartesianGrid stroke="var(--border)" strokeOpacity={0.6} vertical={false} />
          {bands?.map((b, i) => (
            <ReferenceArea key={i} x1={b.x1} x2={b.x2} fill={b.color} fillOpacity={1} strokeOpacity={0} ifOverflow="hidden" />
          ))}
          <XAxis
            dataKey={x}
            tickFormatter={shortDate}
            minTickGap={48}
            tick={{ fill: "var(--text-muted)", fontSize: 11 }}
            axisLine={{ stroke: "var(--border)" }}
            tickLine={false}
          />
          <YAxis
            scale={log ? "log" : "auto"}
            domain={domain ?? (log ? ["auto", "auto"] : ["auto", "auto"])}
            tickFormatter={(v) => fmt(y, v, true)}
            tick={{ fill: "var(--text-muted)", fontSize: 11 }}
            axisLine={false}
            tickLine={false}
            width={52}
            allowDataOverflow={false}
          />
          {refY !== undefined && <ReferenceLine y={refY} stroke="var(--text-muted)" strokeDasharray="3 3" strokeOpacity={0.7} />}
          <Tooltip
            cursor={{ stroke: "var(--text-muted)", strokeWidth: 1 }}
            contentStyle={{
              background: "var(--surface-1)",
              border: "1px solid var(--border)",
              borderRadius: 8,
              fontSize: 12,
              color: "var(--text-primary)",
            }}
            labelStyle={{ color: "var(--text-secondary)", marginBottom: 4 }}
            labelFormatter={(l) => (typeof l === "string" ? l : String(l))}
            formatter={(value, name) => [fmt(y, value), name]}
            itemSorter={(item) => -(typeof item.value === "number" ? item.value : 0)}
          />
          {showLegend && (
            <Legend
              iconType="plainline"
              wrapperStyle={{ fontSize: 12, color: "var(--text-secondary)", paddingTop: 6, cursor: onLegendClick ? "pointer" : "default" }}
              onClick={(e) => onLegendClick?.(String((e as { dataKey?: unknown }).dataKey))}
              formatter={(value, entry) => {
                const key = String((entry as { dataKey?: unknown }).dataKey);
                return <span style={{ color: hidden?.has(key) ? "var(--text-muted)" : "var(--text-secondary)", textDecoration: hidden?.has(key) ? "line-through" : "none" }}>{value}</span>;
              }}
            />
          )}
          {series.map((s) => (
            <Line
              key={s.key}
              type="linear"
              dataKey={s.key}
              name={s.label}
              stroke={s.color}
              strokeWidth={s.width ?? 2}
              strokeDasharray={s.dashed ? "5 4" : undefined}
              dot={false}
              activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--surface-1)" }}
              connectNulls={false}
              hide={hidden?.has(s.key)}
              isAnimationActive={false}
            />
          ))}
        </RLineChart>
      </ResponsiveContainer>
    </div>
  );
}
