# Manual data downloads: TRI benchmarks and actual filing dates

Two inputs can't be fetched automatically, because those sites need a normal browser session. You download them in your browser, and the project imports, checks and applies them.

| What | Why it matters | Where it goes |
|---|---|---|
| Nifty 50 TRI, Nifty 500 TRI | The price index ignores dividends (~1.2–1.5%/yr), which flatters every strategy's alpha | `data/manual/tri/nifty50/`, `data/manual/tri/nifty500/` |
| NSE financial-results filings | Replaces *estimated* publication dates (period end + 45/60 days) with the real broadcast timestamps | `data/manual/filings/` |

`data/` is git-ignored, so the downloads stay local. Site labels may differ slightly from the descriptions below, and the importers locate columns by keyword, not exact name.

---

## Part A: Nifty 50 / Nifty 500 Total Returns Index

**Range needed:** 1 Jan 2016 → today. Backtests start in Dec 2017; the extra year serves the regime model.

1. Open **https://www.niftyindices.com/reports/historical-data** in your browser.
2. Choose the **Total Returns Index** option, not "Price Index". Files named `..._Historical_TR_...` are correct. `..._Historical_PR_...` files (Open/High/Low/Close columns) are the price index, and the importer refuses to mix them in.
3. Index: **NIFTY 50**.
4. Set the From / To dates.
   - The site usually caps one request at about **1 year**, so download in yearly chunks: 01-Jan-2016 → 31-Dec-2016, 01-Jan-2017 → 31-Dec-2017, … up to today.
   - Overlapping chunks are fine; the importer de-duplicates by date.
5. Click **Submit**, then **Download (CSV)**. Save each file into `data/manual/tri/nifty50/` (any file names).
6. Repeat steps 3–5 with index **NIFTY 500**, saving into `data/manual/tri/nifty500/`.

Each CSV should have a *Date* column and a *Total Returns Index* column (other columns are ignored).

**Partial history is safe.** A backtest uses a TRI only if it covers the backtest's whole window. Otherwise it falls back to the price index and says so in `benchmark_note`. The import prints a `warning` when the history starts after Jan 2016.

## Part B: actual result-filing dates from NSE

**Range needed:** 1 Jan 2022 → today. The stored statements cover FY2022 → FY2026 (annual) and Mar-2025 → Sep-2026 (quarterly).

1. Open **https://www.nseindia.com**. Go to **Corporate Filings → Financial Results**, or open https://www.nseindia.com/companies-listing/corporate-filings-financial-results directly.
2. Keep **Equity** selected (not SME) and leave the company box empty, so you get all companies.
3. Set the period filter to the broadest option available (all / "Quarterly + Annual"), if the page has one.
4. Set the From / To dates.
   - If the page limits the range, download one **quarter at a time**: 01-Jan-2022 → 31-Mar-2022, 01-Apr-2022 → 30-Jun-2022, … up to today.
   - Results are filed 0–60 days after each quarter ends, so contiguous date chunks cover everything.
5. Click **Download (.csv)** for each chunk and save it into `data/manual/filings/`.
   - This export (`CF-FR-equities-…csv`) only contains results **filed up to about March 2025**.

### B2. Results filed from April 2025 onward: Integrated Filing
From the March-2025 quarter, SEBI's *Integrated Filing* replaced the old financial-results filing, so newer results are on a different NSE page.
1. On nseindia.com, go to **Corporate Filings → Integrated Filing**. Choose the **Financials** (Integrated Filing – Financial) tab, keep **Equity**, and leave the company box empty.
2. Download **01-Apr-2025 → today**, in quarterly chunks if the range is limited.
3. Save the files into the same `data/manual/filings/` folder. Revision rows have no broadcast time, so their dissemination time is used instead. That is always later than the original filing, so it can only delay availability. The importer reads every file in the folder and keeps the earliest filing per period.

**What the importer needs:** a **symbol or company-name** column, the period end (*PERIOD ENDED* / *TO DATE*) and the public timestamp (*Exchange Dissemination Time* / *BROADCAST DATE/TIME*). A consolidated/standalone column is optional. Company names are matched after normalising them (case, punctuation, "Limited/Ltd", "&"). Ambiguous names are left unmatched rather than guessed.

**Coverage check:** the import prints filings per quarter and lists `thin_quarters`. A quarter with far fewer filings than usual means a missing chunk.

**Known gaps in the NSE equity results export:** insurers (LIC, SBI Life, HDFC Life, ICICI Lombard, GIC Re, New India Assurance, Star Health…) file in a separate format, REITs/InvITs aren't equities, and a company that filed under an old name may not match. Those statements keep estimated dates.

**Fallback:** if a full-market download isn't possible, search company by company. The Nifty 500 names matter most. Saving one CSV per company into the same folder works too.

---

## Part C: import and apply

Run these from the project folder (PowerShell or Git Bash). Each command accepts a **folder** or individual files (`-f` can be repeated).

```bash
# 1. TRI benchmarks (backtests switch to TRI automatically once NIFTY_50_TRI exists)
.venv/Scripts/qa import-benchmark NIFTY_50_TRI  -f data/manual/tri/nifty50
.venv/Scripts/qa import-benchmark NIFTY_500_TRI -f data/manual/tri/nifty500

# 2. Filing dates: preview first, nothing is written
.venv/Scripts/qa import-filing-dates -f data/manual/filings --dry-run

# 3. Apply
.venv/Scripts/qa import-filing-dates -f data/manual/filings
```

**Check the TRI import output.**
- `first` / `last` should span 2016 → today.
- `largest_gap_days` should be ≤ 5. A larger gap means a missing chunk.

**Check the filing-date dry run before applying.**
- `files[].columns_used`: confirm the importer picked the right columns.
- `unmatched_symbols`: SME, delisted or renamed companies are expected. Big Nifty names here indicate a problem.
- `matched_by_period_type`:
  - `rows`: how many statements will get a real date.
  - `estimate_too_early`: the real filing came **after** our 45/60-day estimate, so earlier backtests used those numbers too soon (look-ahead).
  - `estimate_too_late`: the estimate was conservative (no look-ahead, just a lag).
- `actual_lag_days_after_period_end`: the real median and 90th-percentile reporting lags.

### How a filing date is applied
- **Availability:** a result broadcast **before 15:30 IST** is usable that day. At or after the close, it's usable the **next day**. If no time is given, it's treated as the next day (conservative).
- **Several filings for one period** (standalone, consolidated, revised): the **earliest** availability wins, because that is when the numbers first became public.
- **Annual statements:** a March quarter-end filing also dates that fiscal year's annual statement, since Indian companies file Q4 and full-year results together.
- **Status:** matched statements become `pit_quality='reported'`. Unmatched ones stay `estimated` and are still reported as such.
- **Audit trail:** raw filings are stored in `financial_filings` (symbol, period, broadcast time, source file). Re-importing is safe.

## Part D: rebuild the research on the corrected data

Scores depend on *when* fundamentals became usable, so historical snapshots must be recomputed from the first fundamental period onward.

```bash
.venv/Scripts/qa score-history --start 2022-06-01 --overwrite --workers 4   # ~1–1.5 h
.venv/Scripts/python -m workers.jobs.phase4_report --grid                   # ~20 min
```

Then compare `data/logs/phase4_report.json` with the first results in [`docs/plans/phase-4-backtesting.md`](../plans/phase-4-backtesting.md).
- Each run's `data_quality.fundamental_estimated_share` shows how much is still estimated.
- `dataset_fingerprint.fundamentals_by_pit_quality` records exactly which data version a result used.

## What this still does not fix
- **Statement values.** They come from yfinance, which may hold *restated* figures rather than the numbers first filed. True as-first-reported values need the XBRL filings themselves.
- **Delisted companies** still have no fundamentals.
- **Index membership** is still the LIQUID_500 proxy; true historical Nifty 500 membership isn't freely available.
