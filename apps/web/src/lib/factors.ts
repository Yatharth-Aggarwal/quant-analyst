/** Display metadata for factors: label + how to format the raw value. Formulas live in docs/quant_methodology. */

import { crore, num, pct, price } from "./format";

type Kind = "pct" | "ratio" | "x" | "num" | "price" | "days" | "cr" | "crore";

const META: Record<string, [string, Kind]> = {
  roe: ["Return on equity", "pct"],
  roce: ["Return on capital employed", "pct"],
  roa: ["Return on assets", "pct"],
  operating_margin: ["Operating margin", "pct"],
  net_margin: ["Net margin", "pct"],
  cash_conversion: ["Cash conversion (OCF / net income)", "x"],
  debt_to_equity: ["Debt / equity", "x"],
  interest_coverage: ["Interest coverage", "x"],
  current_ratio: ["Current ratio", "x"],
  revenue_cagr_3y: ["Revenue CAGR 3y", "pct"],
  revenue_cagr_5y: ["Revenue CAGR 5y", "pct"],
  profit_cagr_3y: ["Profit CAGR 3y", "pct"],
  eps_growth: ["EPS growth (YoY)", "pct"],
  ocf_growth: ["Operating cash flow growth", "pct"],
  pe: ["Price / earnings", "x"],
  pb: ["Price / book", "x"],
  ev_ebitda: ["EV / EBITDA", "x"],
  ps: ["Price / sales", "x"],
  fcf_yield: ["Free cash flow yield", "pct"],
  ret_3m: ["Return 3m", "pct"],
  ret_6m: ["Return 6m", "pct"],
  mom_12_1: ["Momentum 12-1", "pct"],
  vol_adj_mom: ["Volatility-adjusted momentum", "num"],
  market_relative_6m: ["Relative to market 6m", "pct"],
  sector_relative_6m: ["Relative to sector 6m", "pct"],
  ma_alignment: ["Moving-average alignment", "num"],
  price_vs_sma200: ["Price vs 200-day average", "pct"],
  adx_trend: ["ADX trend strength", "num"],
  dist_52w_high: ["Distance to 52-week high", "pct"],
  rs_vs_nifty_3m: ["Relative strength vs Nifty 3m", "pct"],
  rel_volume: ["Relative volume", "x"],
  macd_hist_norm: ["MACD histogram (normalised)", "num"],
  rsi_14: ["RSI 14", "num"],
  volatility_1y: ["Volatility 1y", "pct"],
  beta_1y: ["Beta 1y", "num"],
  max_drawdown_1y: ["Max drawdown 1y", "pct"],
  sharpe_1y: ["Sharpe 1y", "num"],
  sortino_1y: ["Sortino 1y", "num"],
  var_95: ["Value at risk 95% (1d)", "pct"],
  gap_risk: ["Gap risk", "pct"],
  liquidity: ["Liquidity (log ADV)", "num"],
  downside_dev_1y: ["Downside deviation 1y", "pct"],
  return_1y: ["Return 1y", "pct"],
  ret_1m: ["Return 1m", "pct"],
  ret_12m: ["Return 12m", "pct"],
  adv_value_20: ["Avg daily traded value 20d", "cr"],
  sma_20: ["20-day average", "price"],
  sma_50: ["50-day average", "price"],
  sma_200: ["200-day average", "price"],
  price_vs_sma50: ["Price vs 50-day average", "pct"],
  adx_14: ["ADX 14", "num"],
  range_breakout: ["Range breakout", "num"],
  roc_20: ["Rate of change 20d", "pct"],
  atr_pct: ["ATR (% of price)", "pct"],
  bb_position: ["Bollinger position", "num"],
  obv_change_3m: ["OBV change 3m", "pct"],
  market_cap_cr: ["Market cap", "crore"],
  fcf_margin: ["FCF margin", "pct"],
};

export function factorLabel(f: string): string {
  return META[f]?.[0] ?? f.replace(/_/g, " ");
}

export function factorValue(f: string, v: number | null | undefined): string {
  const kind = META[f]?.[1] ?? "num";
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  switch (kind) {
    case "pct":
      return pct(v, 1);
    case "x":
      return `${num(v, 2)}x`;
    case "price":
      return price(v);
    case "cr":
      return `₹${num(v / 1e7, 0)} cr`;
    case "crore":
      return crore(v);
    case "days":
      return `${num(v, 0)} d`;
    default:
      return num(v, 2);
  }
}
