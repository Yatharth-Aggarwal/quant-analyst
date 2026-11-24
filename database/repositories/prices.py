"""Daily prices, benchmarks, corporate actions and adjustment factors."""

from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from data_engine.corporate_actions import apply_adjustments
from database.models import AdjustmentFactor, BenchmarkPrice, CorporateAction, DailyPrice
from database.repositories.common import frame_to_rows, upsert

AUTHORITATIVE_SOURCE = "nse_bhavcopy"
PRICE_COLS = ["instrument_id", "trade_date", "open", "high", "low", "close", "prev_close", "volume",
              "traded_value", "num_trades", "source", "quality_status"]


def upsert_prices(session: Session, df: pd.DataFrame, source: str) -> int:
    """df: [instrument_id, date, open, high, low, close, prev_close, volume, traded_value, num_trades].

    Bhavcopy rows always win. Other sources never overwrite a bhavcopy row.
    """
    if df.empty:
        return 0
    d = df.rename(columns={"date": "trade_date"}).copy()
    d["source"] = source
    d["quality_status"] = d.get("quality_status", "ok")
    d["volume"] = d["volume"].fillna(0).round().astype("int64")
    for c in ("prev_close", "traded_value", "num_trades"):
        if c not in d:
            d[c] = None
    where = None if source == AUTHORITATIVE_SOURCE else (DailyPrice.source != AUTHORITATIVE_SOURCE)
    rows = frame_to_rows(d, PRICE_COLS)
    for r in rows:
        if r["num_trades"] is not None:
            r["num_trades"] = int(r["num_trades"])
    return upsert(session, DailyPrice, rows, ["instrument_id", "trade_date"], where=where)


def load_raw_prices(session: Session, ids: list[int] | None, start: date | None, end: date | None) -> pd.DataFrame:
    stmt = select(DailyPrice.instrument_id, DailyPrice.trade_date.label("date"), DailyPrice.open, DailyPrice.high,
                  DailyPrice.low, DailyPrice.close, DailyPrice.volume, DailyPrice.traded_value,
                  DailyPrice.source, DailyPrice.quality_status)
    if ids is not None:
        stmt = stmt.where(DailyPrice.instrument_id.in_(ids))
    if start:
        stmt = stmt.where(DailyPrice.trade_date >= start)
    if end:
        stmt = stmt.where(DailyPrice.trade_date <= end)
    cols = ["instrument_id", "date", "open", "high", "low", "close", "volume", "traded_value", "source",
            "quality_status"]
    df = pd.DataFrame(session.execute(stmt.order_by(DailyPrice.instrument_id, DailyPrice.trade_date)).all(),
                      columns=cols)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
        df[["open", "high", "low", "close", "volume", "traded_value"]] = df[
            ["open", "high", "low", "close", "volume", "traded_value"]].astype(float)
    return df


def load_adjusted_prices(session: Session, ids: list[int] | None, start: date | None,
                         end: date | None) -> pd.DataFrame:
    """Corporate-action adjusted OHLCV (+ raw_close, tr_close). Never reads past ``end``."""
    raw = load_raw_prices(session, ids, start, end)
    if raw.empty:
        return raw.assign(raw_close=pd.Series(dtype=float), tr_close=pd.Series(dtype=float))
    factors = load_factors(session, ids)
    return apply_adjustments(raw, factors)


def latest_price_dates(session: Session, ids: list[int] | None = None) -> pd.Series:
    stmt = select(DailyPrice.instrument_id, func.max(DailyPrice.trade_date)).group_by(DailyPrice.instrument_id)
    if ids is not None:
        stmt = stmt.where(DailyPrice.instrument_id.in_(ids))
    return pd.Series(dict(session.execute(stmt).all()), dtype="object")


# ------------------------------------------------------------------ benchmarks


def upsert_benchmark(session: Session, index_code: str, df: pd.DataFrame, source: str) -> int:
    if df.empty:
        return 0
    d = df.rename(columns={"date": "trade_date"}).assign(index_code=index_code, source=source)
    rows = frame_to_rows(d, ["index_code", "trade_date", "open", "high", "low", "close", "volume", "source"])
    return upsert(session, BenchmarkPrice, rows, ["index_code", "trade_date"])


def load_benchmark(session: Session, index_code: str, start: date | None = None,
                   end: date | None = None) -> pd.Series:
    stmt = select(BenchmarkPrice.trade_date, BenchmarkPrice.close).where(BenchmarkPrice.index_code == index_code)
    if start:
        stmt = stmt.where(BenchmarkPrice.trade_date >= start)
    if end:
        stmt = stmt.where(BenchmarkPrice.trade_date <= end)
    rows = session.execute(stmt.order_by(BenchmarkPrice.trade_date)).all()
    if not rows:
        return pd.Series(dtype=float, name="close")
    return pd.Series([float(r[1]) for r in rows], index=pd.DatetimeIndex([r[0] for r in rows]), name="close")


def sessions(session: Session, start: date | None = None, end: date | None = None,
             index_code: str = "NIFTY_50") -> pd.DatetimeIndex:
    """Exchange trading sessions = dates on which the benchmark printed."""
    return pd.DatetimeIndex(load_benchmark(session, index_code, start, end).index)


# ------------------------------------------------------------------ corporate actions


def upsert_actions(session: Session, df: pd.DataFrame, source: str) -> int:
    if df.empty:
        return 0
    d = df.assign(source=source)
    rows = frame_to_rows(d, ["instrument_id", "ex_date", "action_type", "ratio", "amount", "source"])
    return upsert(session, CorporateAction, rows, ["instrument_id", "ex_date", "action_type"])


def load_actions(session: Session, ids: list[int] | None = None) -> pd.DataFrame:
    stmt = select(CorporateAction.instrument_id, CorporateAction.ex_date, CorporateAction.action_type,
                  CorporateAction.ratio, CorporateAction.amount)
    if ids is not None:
        stmt = stmt.where(CorporateAction.instrument_id.in_(ids))
    return pd.DataFrame(session.execute(stmt).all(),
                        columns=["instrument_id", "ex_date", "action_type", "ratio", "amount"])


def replace_factors(session: Session, ids: list[int], factors: pd.DataFrame) -> int:
    session.execute(delete(AdjustmentFactor).where(AdjustmentFactor.instrument_id.in_(ids)))
    if factors.empty:
        return 0
    rows = frame_to_rows(factors, ["instrument_id", "ex_date", "kind", "factor"])
    return upsert(session, AdjustmentFactor, rows, ["instrument_id", "ex_date", "kind"])


def load_factors(session: Session, ids: list[int] | None = None) -> pd.DataFrame:
    stmt = select(AdjustmentFactor.instrument_id, AdjustmentFactor.ex_date, AdjustmentFactor.kind,
                  AdjustmentFactor.factor)
    if ids is not None:
        stmt = stmt.where(AdjustmentFactor.instrument_id.in_(ids))
    return pd.DataFrame(session.execute(stmt).all(), columns=["instrument_id", "ex_date", "kind", "factor"])


def load_return_panel(session: Session, start: date | None, end: date | None) -> pd.DataFrame:
    """Lean long frame for backtests: [instrument_id, date, px, tr, traded_value] for ALL instruments.

    px = split/bonus/demerger-adjusted close; tr = px also adjusted for dividends (total return).
    """
    stmt = select(DailyPrice.instrument_id, DailyPrice.trade_date, DailyPrice.close, DailyPrice.traded_value)
    if start:
        stmt = stmt.where(DailyPrice.trade_date >= start)
    if end:
        stmt = stmt.where(DailyPrice.trade_date <= end)
    raw = pd.DataFrame(session.execute(stmt).all(), columns=["instrument_id", "date", "close", "traded_value"])
    if raw.empty:
        return raw
    raw["date"] = pd.to_datetime(raw["date"])
    raw["close"] = raw["close"].astype(float)
    raw["traded_value"] = raw["traded_value"].astype(float)
    px = raw[["instrument_id", "date", "close"]].assign(open=raw["close"], high=raw["close"], low=raw["close"],
                                                        volume=0.0)
    adj = apply_adjustments(px, load_factors(session, None))
    return pd.DataFrame({"instrument_id": raw["instrument_id"].values, "date": raw["date"].values,
                         "px": adj["close"].values, "tr": adj["tr_close"].values,
                         "traded_value": raw["traded_value"].values})
