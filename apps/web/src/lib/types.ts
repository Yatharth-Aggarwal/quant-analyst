export const SUBSCORES = ["quality", "growth", "momentum", "technical", "valuation", "risk"] as const;
export type Subscore = (typeof SUBSCORES)[number];

export type RankingRow = {
  instrument_id: number;
  symbol: string;
  name: string | null;
  sector: string | null;
  industry: string | null;
  rank: number | null;
  overall: number | null;
  eligible: boolean;
  eligibility_reasons: string[];
  market_cap_cr: number | null;
  last_close: number | null;
  ret_1m: number | null;
  ret_3m: number | null;
  ret_12m: number | null;
  pe: number | null;
  pb: number | null;
  roe: number | null;
} & Record<Subscore, number | null>;

export type SectorRow = {
  sector: string;
  n_eligible: number;
  n_total: number;
  market_cap_cr: number | null;
  in_top_n: number;
  top: { symbol: string; name: string; rank: number; overall: number }[];
} & Record<`median_${Subscore | "overall" | "ret_1m" | "ret_3m" | "ret_12m"}`, number | null>;

export type FactorItem = {
  factor: string;
  raw: number | null;
  percentile: number | null;
  flag: string;
  higher_is_better: boolean;
};

export type StockScore = {
  symbol: string;
  name: string;
  sector: string | null;
  industry: string | null;
  overall: number | null;
  rank: number | null;
  eligible: boolean;
  eligibility_reasons: string[];
  subscores: Record<Subscore, { score: number | null; weight: number; factors: FactorItem[] }>;
  context_metrics: Record<string, number | null>;
};

export type StockProfile = {
  symbol: string;
  name: string;
  isin: string;
  sector: string | null;
  industry: string | null;
  series: string;
  listing_date: string | null;
  status: string;
  index_memberships: { index_code: string; since: string }[];
  latest_price: { date: string; close: number; adjusted_close: number; volume: number; source: string } | null;
};

export type HistoryPoint = {
  date: string;
  overall: number | null;
  rank: number | null;
  rank_percentile: number | null;
  n_eligible: number | null;
  eligible: boolean | null;
} & Record<Subscore, number | null> &
  Record<string, number | string | boolean | null>;

export type ChangeWindow = {
  from: string;
  to: string;
  overall_from: number | null;
  overall_to: number | null;
  overall_change: number;
  rank_from: number | null;
  rank_to: number | null;
  coverage_changed: boolean;
  residual: number;
  subscores: Record<Subscore, { from: number | null; to: number | null; change: number | null; contribution: number }>;
  factor_changes?: { factor: string; subscore: Subscore | null; from: number | null; to: number | null; change: number | null; higher_is_better: boolean | null }[];
};

export type StockHistory = {
  symbol: string;
  name: string;
  series: HistoryPoint[];
  changes: Partial<Record<"1M" | "3M" | "6M" | "12M", ChangeWindow>>;
  weights: Record<Subscore, number>;
  first: string | null;
  last: string | null;
  in_universe_weeks: number;
};

export type PricePoint = { date: string; open: number; high: number; low: number; close: number; volume: number; raw_close: number };

export type Statement = Record<string, number | string | null> & { published_date: string; pit_quality: string };

export type Announcement = { announced_at: string; subject: string | null; detail: string | null; url: string | null; kind: string; routine: boolean; text: string | null };

export type RegimePoint = { date: string; close: number; regime: string; vol_state: string; pct_vs_sma200: number | null };

export type RunRow = {
  run_id: string;
  strategy: string;
  start: string;
  end: string;
  benchmark: string | null;
  years: number | null;
  cagr: number | null;
  volatility: number | null;
  sharpe: number | null;
  sortino: number | null;
  max_drawdown: number | null;
  alpha: number | null;
  beta: number | null;
  information_ratio: number | null;
  monthly_hit_rate: number | null;
  annual_turnover: number | null;
  cost_drag_annual: number | null;
  classification: string | null;
  exploratory_reasons: string[];
  benchmark_type: string | null;
  too_short: boolean;
};

export type HeadlineWindow = {
  experiment: string;
  runs: RunRow[];
  benchmark: string | null;
  growth_of_1: Record<string, number | string | null>[];
  drawdown: Record<string, number | string | null>[];
};

export type IcRow = { column: string; mean_ic: number; t_stat: number; pct_positive: number; n_dates: number; n_independent: number; first: string; last: string };

export type WalkForward = {
  oos_start: string;
  oos_end: string;
  n_windows: number;
  train_months: number;
  test_months: number;
  candidates: Record<string, { cagr: number; sharpe: number; max_drawdown: number; alpha: number; information_ratio: number; annual_turnover: number }>;
  stability: Record<string, { windows: number; pct_windows_beating_benchmark: number; pct_windows_beating_doc_weights: number | null; mean_window_excess: number }>;
  ic_robust_weights: Record<string, number | string>[];
};

export type StrategyPerformance = {
  headline: { long?: HeadlineWindow; fundamental?: HeadlineWindow };
  factor_ic?: Record<string, { ic_summary: IcRow[]; ic_by_regime: Record<string, Record<string, number | null>> }> & {
    drop_one_21d?: { variant: string; mean_ic: number; ic_change_vs_all: number }[];
  };
  walk_forward_price_only?: WalkForward;
  walk_forward_full?: WalkForward;
};
