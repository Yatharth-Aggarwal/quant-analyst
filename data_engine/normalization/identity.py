"""Instrument identity over time: ISIN changes, symbol changes, delisted stocks.

Indian ISINs change on face-value splits (e.g. HDFCBANK INE040A01026 -> INE040A01034 in
2019), and companies rename symbols. Loading 10 years of bhavcopies keyed only by
today's ISINs would split one company into several fragments and silently drop
delisted stocks (survivorship bias). Resolution order for each (isin, symbol, date):

  1. known ISIN alias                                   -> that instrument
  2. symbol matches a current instrument                -> link the ISIN to it ('symbol')
  3. symbol was later renamed (NSE symbolchange.csv)    -> follow to the current symbol ('symbol_change')
  4. otherwise                                          -> new instrument (not in today's list => delisted)

A link is refused when the candidate already traded under a different ISIN on the
same day, which prevents symbol-reuse collisions.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

import pandas as pd


@dataclass
class NewAlias:
    isin: str
    instrument_id: int
    symbol: str
    first_seen: date
    link_method: str


@dataclass
class InstrumentResolver:
    alias: dict[str, int]                         # isin -> instrument_id
    by_symbol: dict[str, int]                     # current NSE symbol -> instrument_id
    symbol_changes: dict[str, str] = field(default_factory=dict)  # old symbol -> new symbol
    create: Callable[[str, str, str | None], int] | None = None    # (isin, symbol, name) -> new id
    new_aliases: list[NewAlias] = field(default_factory=list)
    _today: dict[int, str] = field(default_factory=dict)
    _day: date | None = None

    def start_day(self, d: date) -> None:
        self._day, self._today = d, {}

    def _follow(self, symbol: str, max_hops: int = 6) -> int | None:
        seen = set()
        s = symbol
        for _ in range(max_hops):
            if s in self.by_symbol:
                return self.by_symbol[s]
            if s in seen or s not in self.symbol_changes:
                return None
            seen.add(s)
            s = self.symbol_changes[s]
        return None

    def resolve(self, isin: str, symbol: str, name: str | None = None) -> int:
        d = self._day
        iid = self.alias.get(isin)
        if iid is None:
            method = None
            cand = self.by_symbol.get(symbol)
            if cand is not None:
                method = "symbol"
            else:
                cand = self._follow(symbol)
                method = "symbol_change" if cand is not None else None
            if cand is not None and self._today.get(cand, isin) == isin:
                iid = cand
            else:
                if self.create is None:
                    raise KeyError(f"unresolved ISIN {isin} ({symbol}) and no create callback")
                iid = self.create(isin, symbol, name)
                method = "new"
            self.alias[isin] = iid
            self.new_aliases.append(NewAlias(isin, iid, symbol, d, method))
        self._today[iid] = isin
        return iid

    def resolve_frame(self, df: pd.DataFrame) -> pd.Series:
        names = df["name"] if "name" in df else pd.Series(None, index=df.index)
        # Known ISINs first so collision checks see today's established links.
        known = df["isin"].isin(self.alias.keys())
        ids = pd.Series(index=df.index, dtype="Int64")
        for idx in list(df.index[known]) + list(df.index[~known]):
            ids[idx] = self.resolve(df.at[idx, "isin"], df.at[idx, "symbol"], names.get(idx))
        return ids.astype(int)


def parse_symbol_changes(df: pd.DataFrame) -> dict[str, str]:
    """NSE symbolchange.csv -> {old: new}, applying changes in effective-date order."""
    df = df.rename(columns=lambda c: c.strip().upper())
    df = df.assign(_d=pd.to_datetime(df["EFFECTIVE DATE"].str.strip(), format="%d-%b-%Y", errors="coerce"))
    df = df.sort_values("_d")
    out: dict[str, str] = {}
    for old, new in zip(df["OLD SYMBOL"].astype(str).str.strip(), df["NEW SYMBOL"].astype(str).str.strip(),
                        strict=True):
        if old and new and old != new:
            out[old] = new
    return out
