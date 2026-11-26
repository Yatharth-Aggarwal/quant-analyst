"use client";

import { Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, YAxis } from "recharts";

/** Small single-series chart for small multiples (one entity per panel, shared 0-100 scale). */
export default function Spark({
  data,
  dataKey,
  color = "var(--series-1)",
  height = 56,
  domain = [0, 100],
  refY = 50,
  xKey = "date",
}: {
  data: Record<string, unknown>[];
  dataKey: string;
  color?: string;
  height?: number;
  domain?: [number, number];
  refY?: number;
  xKey?: string;
}) {
  return (
    <div style={{ width: "100%", height }}>
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 4, right: 2, bottom: 2, left: 2 }}>
          <YAxis hide domain={domain} />
          <ReferenceLine y={refY} stroke="var(--text-muted)" strokeDasharray="2 3" strokeOpacity={0.6} />
          <Tooltip
            cursor={{ stroke: "var(--text-muted)", strokeWidth: 1 }}
            contentStyle={{ background: "var(--surface-1)", border: "1px solid var(--border)", borderRadius: 6, fontSize: 11, padding: "4px 8px" }}
            labelFormatter={(_, p) => String((p?.[0]?.payload as Record<string, unknown> | undefined)?.[xKey] ?? "")}
            formatter={(v) => [typeof v === "number" ? v.toFixed(1) : "—", ""]}
            separator=""
          />
          <Line type="linear" dataKey={dataKey} stroke={color} strokeWidth={1.75} dot={false} isAnimationActive={false} connectNulls={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
