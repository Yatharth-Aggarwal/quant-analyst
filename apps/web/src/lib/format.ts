/** Display formatting only. No financial calculations live in the frontend. */

const DASH = "—";

export function isNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

export function num(v: unknown, dp = 1): string {
  return isNum(v) ? v.toLocaleString("en-IN", { minimumFractionDigits: dp, maximumFractionDigits: dp }) : DASH;
}

/** v is a fraction (0.123 -> 12.3%). */
export function pct(v: unknown, dp = 1, signed = false): string {
  if (!isNum(v)) return DASH;
  const s = (v * 100).toFixed(dp);
  return `${signed && v > 0 ? "+" : ""}${s}%`;
}

export function signed(v: unknown, dp = 1): string {
  if (!isNum(v)) return DASH;
  return `${v > 0 ? "+" : ""}${v.toFixed(dp)}`;
}

export function int(v: unknown): string {
  return isNum(v) ? Math.round(v).toLocaleString("en-IN") : DASH;
}

/** Market cap already in crore. */
export function crore(v: unknown): string {
  if (!isNum(v)) return DASH;
  if (v >= 1e5) return `₹${(v / 1e5).toFixed(2)} L cr`;
  return `₹${Math.round(v).toLocaleString("en-IN")} cr`;
}

/** Rupee amounts in absolute INR (statements) shown in crore. */
export function inrToCrore(v: unknown): string {
  return isNum(v) ? crore(v / 1e7) : DASH;
}

export function price(v: unknown): string {
  return isNum(v) ? `₹${v.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : DASH;
}

export function date(v: unknown): string {
  if (typeof v !== "string" || !v) return DASH;
  const d = new Date(v.length === 10 ? `${v}T00:00:00Z` : v);
  if (Number.isNaN(d.getTime())) return v;
  return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
}

export function title(s: string): string {
  return s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export const SUBSCORE_LABEL: Record<string, string> = {
  quality: "Quality",
  growth: "Growth",
  momentum: "Momentum",
  technical: "Technical",
  valuation: "Valuation",
  risk: "Risk",
  overall: "Overall",
};

export const SUBSCORE_SHORT: Record<string, string> = {
  quality: "Qual",
  growth: "Grow",
  momentum: "Mom",
  technical: "Tech",
  valuation: "Val",
  risk: "Risk",
};
