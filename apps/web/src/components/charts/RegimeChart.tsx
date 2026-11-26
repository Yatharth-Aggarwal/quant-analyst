"use client";

import LineChart, { type Band } from "./LineChart";
import type { RegimePoint } from "@/lib/types";

const FILL: Record<string, string> = {
  bullish: "color-mix(in oklab, var(--good) 14%, transparent)",
  bearish: "color-mix(in oklab, var(--critical) 16%, transparent)",
};

/** Nifty 50 weekly close with the regime shaded behind it (state, labelled in the legend below). */
export default function RegimeChart({ data, height = 260 }: { data: RegimePoint[]; height?: number }) {
  const bands: Band[] = [];
  let start = 0;
  for (let i = 1; i <= data.length; i++) {
    if (i === data.length || data[i].regime !== data[start].regime) {
      const r = data[start].regime;
      if (FILL[r]) bands.push({ x1: data[start].date, x2: data[i - 1].date, color: FILL[r] });
      start = i;
    }
  }
  return (
    <div>
      <LineChart data={data} x="date" series={[{ key: "close", label: "Nifty 50", color: "var(--series-1)" }]} bands={bands} height={height} />
      <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-2">
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-3 w-4 rounded-sm" style={{ background: FILL.bullish }} /> Bullish (above 200DMA, 50DMA rising)
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-3 w-4 rounded-sm" style={{ background: FILL.bearish }} /> Bearish (below 200DMA, 50DMA falling)
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-3 w-4 rounded-sm border border-line" /> Sideways
        </span>
      </div>
    </div>
  );
}
