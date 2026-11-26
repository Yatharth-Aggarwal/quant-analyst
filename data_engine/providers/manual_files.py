"""Parsers for files the user downloads manually in a browser.

* NSE "Corporate Filings > Financial Results" CSV export -> actual filing timestamps
* niftyindices.com "Historical Data > Total Returns Index" CSV export -> TRI benchmark

Column names on these exports have changed over time, so columns are located by keywords
rather than exact names. Every parser reports which column it used for what.
"""

from __future__ import annotations

from datetime import time, timedelta
from pathlib import Path

import pandas as pd

MARKET_CLOSE = time(15, 30)  # results broadcast at/after the close are usable from the next day


def expand_paths(paths: list[str | Path]) -> list[Path]:
    """Files as given; folders expand to every .csv / .xlsx / .xls inside (sorted)."""
    out: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.suffix.lower() in (".csv", ".xlsx", ".xls"))
        elif p.exists():
            out.append(p)
        else:
            raise FileNotFoundError(p)
    if not out:
        raise FileNotFoundError(f"no .csv/.xlsx files found in {[str(p) for p in paths]}")
    return out


def _norm(c: str) -> str:
    return " ".join(str(c).replace("\n", " ").replace("_", " ").lower().split())


def _find(cols: dict[str, str], *keyword_sets: tuple[str, ...], exclude: tuple[str, ...] = ()) -> str | None:
    """First column whose normalised name contains ALL keywords of a set (tried in order)."""
    for kws in keyword_sets:
        for norm, orig in cols.items():
            if all(k in norm for k in kws) and not any(x in norm for x in exclude):
                return orig
    return None


def read_table(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xls"):
        df = pd.read_excel(path, dtype=str)
    else:
        df = pd.read_csv(path, dtype=str, encoding="utf-8-sig", skipinitialspace=True)
    df.columns = [str(c).strip().strip('"') for c in df.columns]
    return df.dropna(how="all")


def _dates(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip().str.replace(r"\s+", " ", regex=True)
    out = pd.to_datetime(s, format="%d-%b-%Y %H:%M:%S", errors="coerce")
    for fmt in ("%d-%b-%Y %H:%M", "%d-%b-%Y", "%d %b %Y", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%d-%b-%y"):
        miss = out.isna()
        if not miss.any():
            break
        out[miss] = pd.to_datetime(s[miss], format=fmt, errors="coerce")
    miss = out.isna()
    if miss.any():
        out[miss] = pd.to_datetime(s[miss], dayfirst=True, errors="coerce")
    return out


def available_date(broadcast: pd.Timestamp) -> pd.Timestamp | None:
    """First date a decision could use the result: same day if broadcast before 15:30 IST,
    otherwise the next day. A missing time-of-day is treated conservatively (next day)."""
    if pd.isna(broadcast):
        return None
    ts = pd.Timestamp(broadcast)
    has_time = not (ts.hour == 0 and ts.minute == 0 and ts.second == 0)
    if has_time and ts.time() < MARKET_CLOSE:
        return ts.normalize()
    return ts.normalize() + timedelta(days=1)


def parse_financial_results(path: str | Path) -> tuple[pd.DataFrame, dict]:
    """NSE financial-results export -> [symbol, company, period_end, broadcast_at, available_date,
    consolidated, audited, period_label, from_date]. Returns (frame, column mapping used).

    Older exports carry a SYMBOL column; the current "CF-FR-equities" export only has COMPANY NAME,
    which the importer maps to instruments by normalised name. At least one of the two is required.
    """
    df = read_table(path)
    cols = {_norm(c): c for c in df.columns}
    mapping = {
        "symbol": _find(cols, ("symbol",)),
        "company": _find(cols, ("company", "name"), ("company",)),
        "period_end": _find(cols, ("to", "date"), ("period", "end"), ("period", "ended"), ("quarter", "end"),
                            exclude=("from", "broadcast", "dissemination", "submission", "receipt")),
        "broadcast": _find(cols, ("broadcast",), ("dissemination",), ("exchange", "received"), ("submission",),
                           ("filing", "date"), ("date", "time")),
        "broadcast_fallback": _find(cols, ("dissemination",), ("revised",), ("exchange", "received")),
        "consolidated": _find(cols, ("consolidated",)),
        "audited": _find(cols, ("audited",)),
        "period_label": _find(cols, ("period",), exclude=("end", "ended", "from", "to")),
        "from_date": _find(cols, ("from", "date")),
    }
    missing = [k for k in ("period_end", "broadcast") if mapping[k] is None]
    if mapping["symbol"] is None and mapping["company"] is None:
        missing.insert(0, "symbol or company name")
    if missing:
        raise ValueError(f"{Path(path).name}: could not find column(s) {missing} in {list(df.columns)}")
    def _text(col, upper=False):
        if col is None:
            return pd.Series(None, index=df.index, dtype=object)
        v = df[col].fillna("").astype(str).str.strip()
        v = v.str.upper() if upper else v
        return v.where(~v.str.upper().isin(["", "NAN", "-"]), None)

    out = pd.DataFrame({
        "symbol": _text(mapping["symbol"], upper=True),
        "company": _text(mapping["company"]),
        "period_end": _dates(df[mapping["period_end"]]).dt.normalize(),
        "broadcast_at": _dates(df[mapping["broadcast"]]),
    })
    # Integrated Filing revisions leave BROADCAST DATE/TIME empty; their dissemination time is later
    # than the original's, so using it can only delay availability, never create look-ahead.
    fallback_used = 0
    if mapping["broadcast_fallback"] and mapping["broadcast_fallback"] != mapping["broadcast"]:
        fb = _dates(df[mapping["broadcast_fallback"]])
        fill = out["broadcast_at"].isna() & fb.notna()
        out.loc[fill, "broadcast_at"] = fb[fill]
        fallback_used = int(fill.sum())
    cons = (df[mapping["consolidated"]].fillna("").astype(str).str.strip().str.lower()
            if mapping["consolidated"] else None)
    out["consolidated"] = (None if cons is None else
                           cons.map(lambda v: None if v in ("nan", "", "-") else not v.startswith(("non", "stand"))))
    out["audited"] = df[mapping["audited"]].astype(str).str.strip() if mapping["audited"] else None
    out["period_label"] = df[mapping["period_label"]].astype(str).str.strip() if mapping["period_label"] else None
    out["from_date"] = _dates(df[mapping["from_date"]]).dt.normalize() if mapping["from_date"] else pd.NaT
    out["available_date"] = out["broadcast_at"].map(available_date)
    bad = (out["symbol"].isna() & out["company"].isna()) | out["period_end"].isna() | out["broadcast_at"].isna()
    stats = {"file": Path(path).name, "rows": int(len(out)), "unparseable_rows": int(bad.sum()),
             "timestamp_from_fallback_column": fallback_used,
             "columns_used": mapping}
    return out[~bad].reset_index(drop=True), stats


MAX_INDEX_DAY_MOVE = 0.20  # a broad Indian index has not moved this much in a day since 2008


def parse_index_history(paths: list[str | Path]) -> tuple[pd.DataFrame, dict]:
    """One or more niftyindices exports -> [date, close]. Prefers a 'Total Returns Index' column.

    Refuses to splice a Price Return export (Open/High/Low/Close) with Total Return exports:
    the two are on different levels, and mixing them fakes a large one-day return.
    """
    frames, used = [], []
    for p in expand_paths(paths):
        df = read_table(p)
        cols = {_norm(c): c for c in df.columns}
        dcol = _find(cols, ("date",))
        vcol = _find(cols, ("total", "return"), ("tri",), ("close",))
        if dcol is None or vcol is None:
            raise ValueError(f"{Path(p).name}: no date / value column in {list(df.columns)}")
        kind = "price" if vcol == _find(cols, ("close",)) and _find(cols, ("total", "return"), ("tri",)) is None             else "total_return"
        used.append({"file": Path(p).name, "date": dcol, "value": vcol, "kind": kind, "rows": int(len(df))})
        frames.append(pd.DataFrame({
            "date": _dates(df[dcol]).dt.date,
            "close": pd.to_numeric(df[vcol].astype(str).str.replace(",", "").str.strip(), errors="coerce"),
        }))
    kinds = {u["kind"] for u in used}
    if len(kinds) > 1:
        price_files = [u["file"] for u in used if u["kind"] == "price"]
        raise ValueError(f"mixing Price Return and Total Return files; these are price-index exports (Open/High/"
                         f"Low/Close): {price_files}. Re-download them with 'Total Returns Index' selected")
    out = pd.concat(frames).dropna().drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    moves = out["close"].pct_change().abs()
    if len(out) > 1 and moves.max() > MAX_INDEX_DAY_MOVE:
        i = int(moves.idxmax())
        raise ValueError(f"{moves.max():.0%} one-day move on {out['date'][i]} ({out['close'][i - 1]:,.2f} -> "
                         f"{out['close'][i]:,.2f}): files for different index variants or indices are mixed")
    return out, {"files": used, "rows": int(len(out)), "kind": kinds.pop() if kinds else None,
                 "first": str(out["date"].min()) if len(out) else None,
                 "last": str(out["date"].max()) if len(out) else None}
