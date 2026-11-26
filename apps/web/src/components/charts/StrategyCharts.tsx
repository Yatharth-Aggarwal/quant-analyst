"use client";

import { useState } from "react";
import LineChart, { type Series } from "./LineChart";

/** Growth-of-1 and drawdown for the same strategies, sharing one show/hide selection (click the legend). */
export default function StrategyCharts({
  growth,
  drawdown,
  series,
  initiallyHidden,
}: {
  growth: Record<string, unknown>[];
  drawdown: Record<string, unknown>[];
  series: Series[];
  initiallyHidden: string[];
}) {
  const [hidden, setHidden] = useState(() => new Set(initiallyHidden));
  const toggle = (k: string) =>
    setHidden((h) => {
      const n = new Set(h);
      if (n.has(k)) n.delete(k);
      else n.add(k);
      return n;
    });
  return (
    <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
      <div>
        <div className="mb-1 text-xs font-medium text-ink-2">Growth of ₹1 (log scale, after costs)</div>
        <LineChart data={growth} x="month" series={series} y="growth" log height={320} hidden={hidden} onLegendClick={toggle} />
      </div>
      <div>
        <div className="mb-1 text-xs font-medium text-ink-2">Drawdown from previous peak</div>
        <LineChart data={drawdown} x="month" series={series} y="pct" height={320} hidden={hidden} onLegendClick={toggle} domain={["auto", 0]} />
      </div>
    </div>
  );
}
