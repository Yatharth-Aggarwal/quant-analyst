"use client";

import { ColorType, createChart, LineSeries, type IChartApi, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useRef, useState } from "react";

type Point = { date: string; close: number };

const RANGES = [
  { label: "6M", days: 182 },
  { label: "1Y", days: 365 },
  { label: "3Y", days: 365 * 3 },
  { label: "5Y", days: 365 * 5 },
  { label: "All", days: 0 },
];

function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

/** Adjusted close (splits, bonuses, demergers) via Lightweight Charts, with a range selector. */
export default function PriceChart({ data, height = 300 }: { data: Point[]; height?: number }) {
  const el = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const [range, setRange] = useState("1Y");

  useEffect(() => {
    if (!el.current) return;
    const chart = createChart(el.current, {
      height,
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: "transparent" },
        textColor: cssVar("--text-muted", "#8a8a8a"),
        fontSize: 11,
        attributionLogo: false,
      },
      grid: { vertLines: { visible: false }, horzLines: { color: cssVar("--border", "#e2e2dd") } },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false },
      crosshair: { mode: 0 },
      localization: { priceFormatter: (p: number) => `₹${p.toLocaleString("en-IN", { maximumFractionDigits: 2 })}` },
    });
    const series = chart.addSeries(LineSeries, {
      color: cssVar("--series-1", "#257de0"),
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
    });
    series.setData(
      data.map((p) => ({ time: (Date.parse(`${p.date.slice(0, 10)}T00:00:00Z`) / 1000) as UTCTimestamp, value: p.close })),
    );
    chartRef.current = chart;
    return () => {
      chart.remove();
      chartRef.current = null;
    };
  }, [data, height]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || data.length === 0) return;
    const r = RANGES.find((x) => x.label === range);
    if (!r || r.days === 0) {
      chart.timeScale().fitContent();
      return;
    }
    const last = Date.parse(`${data[data.length - 1].date.slice(0, 10)}T00:00:00Z`) / 1000;
    chart.timeScale().setVisibleRange({ from: (last - r.days * 86400) as UTCTimestamp, to: last as UTCTimestamp });
  }, [range, data]);

  return (
    <div>
      <div className="mb-2 flex gap-1" role="group" aria-label="Price range">
        {RANGES.map((r) => (
          <button
            key={r.label}
            type="button"
            onClick={() => setRange(r.label)}
            aria-pressed={range === r.label}
            className={`rounded-md px-2 py-0.5 text-xs ${range === r.label ? "bg-surface-2 font-medium text-ink" : "text-ink-3 hover:text-ink"}`}
          >
            {r.label}
          </button>
        ))}
      </div>
      <div ref={el} style={{ height }} />
    </div>
  );
}
