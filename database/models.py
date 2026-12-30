"""SQLAlchemy 2.0 ORM models (doc §9 domains needed for Phases 1-2).

Design rules from the doc:
  * a permanent internal instrument id (symbols change, companies delist)
  * raw prices are never overwritten by adjustments; adjustment factors live alongside
  * quarterly / annual figures stay separate; TTM is derived
  * scores are append-only versioned snapshots (never overwritten)
  * every record carries its source and ingestion timestamp
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JSONType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


def _now():
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ------------------------------------------------------------------ instrument master


class Instrument(Base):
    __tablename__ = "instruments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    isin: Mapped[str] = mapped_column(String(12), unique=True, nullable=False)
    nse_symbol: Mapped[str | None] = mapped_column(String(32), index=True)
    bse_code: Mapped[str | None] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    series: Mapped[str | None] = mapped_column(String(8))
    sector: Mapped[str | None] = mapped_column(String(128), index=True)
    industry: Mapped[str | None] = mapped_column(String(128), index=True)
    listing_date: Mapped[date | None] = mapped_column(Date)
    delisting_date: Mapped[date | None] = mapped_column(Date)
    face_value: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class InstrumentSymbolHistory(Base):
    __tablename__ = "instrument_symbol_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True, nullable=False)
    exchange: Mapped[str] = mapped_column(String(8), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)


class IndexConstituent(Base):
    __tablename__ = "index_constituents"
    __table_args__ = (UniqueConstraint("index_code", "instrument_id", "valid_from"),
                      Index("ix_constituents_lookup", "index_code", "valid_from", "valid_to"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    index_code: Mapped[str] = mapped_column(String(32), nullable=False)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)  # inclusive; NULL = current member
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    ingested_at: Mapped[datetime] = _now()


# ------------------------------------------------------------------ market data


class DailyPrice(Base):
    """Raw (unadjusted) end-of-day prices. TimescaleDB hypertable on trade_date."""

    __tablename__ = "daily_prices"

    instrument_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    prev_close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False)
    traded_value: Mapped[float | None] = mapped_column(Float)
    num_trades: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    quality_status: Mapped[str] = mapped_column(String(16), default="ok", nullable=False)
    ingested_at: Mapped[datetime] = _now()


class BenchmarkPrice(Base):
    __tablename__ = "benchmark_prices"

    index_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    ingested_at: Mapped[datetime] = _now()


class CorporateAction(Base):
    __tablename__ = "corporate_actions"
    __table_args__ = (UniqueConstraint("instrument_id", "ex_date", "action_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True, nullable=False)
    ex_date: Mapped[date] = mapped_column(Date, nullable=False)
    action_type: Mapped[str] = mapped_column(String(16), nullable=False)  # split | bonus | dividend
    ratio: Mapped[float | None] = mapped_column(Float)    # new shares per old share (2.0 = 1:2 split)
    amount: Mapped[float | None] = mapped_column(Float)   # dividend per share, INR
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    ingested_at: Mapped[datetime] = _now()


class AdjustmentFactor(Base):
    """Multiplier applied to raw prices dated strictly BEFORE ex_date."""

    __tablename__ = "adjustment_factors"

    instrument_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ex_date: Mapped[date] = mapped_column(Date, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)  # price (split/bonus) | dividend
    factor: Mapped[float] = mapped_column(Float, nullable=False)
    computed_at: Mapped[datetime] = _now()


# ------------------------------------------------------------------ fundamentals


class FinancialStatement(Base):
    __tablename__ = "financial_statements"
    __table_args__ = (
        UniqueConstraint("instrument_id", "period_end", "period_type", "line_item", "source"),
        Index("ix_fin_pit", "instrument_id", "published_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    period_type: Mapped[str] = mapped_column(String(2), nullable=False)  # Q | A | S (snapshot)
    statement: Mapped[str] = mapped_column(String(16), nullable=False)   # income | balance | cashflow | profile
    line_item: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    published_date: Mapped[date] = mapped_column(Date, nullable=False)
    pit_quality: Mapped[str] = mapped_column(String(16), nullable=False)  # reported | estimated | snapshot
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    ingested_at: Mapped[datetime] = _now()


class FinancialFiling(Base):
    """Actual exchange filing / broadcast timestamps of financial results (point-in-time truth).

    ``available_date`` is the first date a decision may use the result: the broadcast date when
    released before the 15:30 IST close, otherwise the next day.
    """

    __tablename__ = "financial_filings"
    __table_args__ = (UniqueConstraint("instrument_id", "period_end", "broadcast_at", "consolidated"),
                      Index("ix_filings_lookup", "instrument_id", "period_end"))

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    broadcast_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)  # exchange time (IST, naive)
    available_date: Mapped[date] = mapped_column(Date, nullable=False)
    consolidated: Mapped[bool | None] = mapped_column(Boolean)
    audited: Mapped[str | None] = mapped_column(String(32))
    period_label: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_file: Mapped[str | None] = mapped_column(String(256))
    ingested_at: Mapped[datetime] = _now()


class CompanyAnnouncement(Base):
    """What companies told the exchange, from NSE's daily feed. For stock research, not used in scores.

    ``instrument_id`` is empty when the company could not be matched; ``ingested_at`` is when we first had it.
    """

    __tablename__ = "company_announcements"
    __table_args__ = (Index("ix_announcements_lookup", "instrument_id", "announced_at"),
                      Index("ix_announcements_time", "announced_at"))

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id"))
    company_name: Mapped[str] = mapped_column(String(256), nullable=False)
    announced_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)  # exchange time (IST, naive)
    subject: Mapped[str | None] = mapped_column(String(256))
    detail: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(256), nullable=False)        # our plain-word type of ``subject``
    routine: Mapped[bool] = mapped_column(Boolean, nullable=False)        # paperwork, by our reading
    url: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    ingested_at: Mapped[datetime] = _now()


# ------------------------------------------------------------------ quant


class ScoringRun(Base):
    __tablename__ = "scoring_runs"
    __table_args__ = (Index("ix_runs_model_asof", "model_version", "as_of_date"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(32), nullable=False)
    universe: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    n_instruments: Mapped[int | None] = mapped_column(Integer)
    n_eligible: Mapped[int | None] = mapped_column(Integer)
    diagnostics: Mapped[dict | None] = mapped_column(JSONType)
    started_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FactorValue(Base):
    __tablename__ = "factor_values"

    run_id: Mapped[str] = mapped_column(ForeignKey("scoring_runs.id", ondelete="CASCADE"), primary_key=True)
    instrument_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    factor: Mapped[str] = mapped_column(String(48), primary_key=True)
    raw: Mapped[float | None] = mapped_column(Float)
    winsorized: Mapped[float | None] = mapped_column(Float)
    normalized: Mapped[float | None] = mapped_column(Float)
    flag: Mapped[str] = mapped_column(String(16), nullable=False)


class QuantScore(Base):
    __tablename__ = "quant_scores"
    __table_args__ = (Index("ix_scores_history", "instrument_id", "model_version", "as_of_date"),)

    run_id: Mapped[str] = mapped_column(ForeignKey("scoring_runs.id", ondelete="CASCADE"), primary_key=True)
    instrument_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    quality: Mapped[float | None] = mapped_column(Float)
    growth: Mapped[float | None] = mapped_column(Float)
    momentum: Mapped[float | None] = mapped_column(Float)
    technical: Mapped[float | None] = mapped_column(Float)
    valuation: Mapped[float | None] = mapped_column(Float)
    risk: Mapped[float | None] = mapped_column(Float)
    overall: Mapped[float | None] = mapped_column(Float)
    rank: Mapped[int | None] = mapped_column(Integer)
    eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    eligibility_reasons: Mapped[list | None] = mapped_column(JSONType)
    missing_factors: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _now()


class MarketRegime(Base):
    __tablename__ = "market_regimes"

    as_of_date: Mapped[date] = mapped_column(Date, primary_key=True)
    model_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    index_code: Mapped[str] = mapped_column(String(32), nullable=False)
    regime: Mapped[str] = mapped_column(String(16), nullable=False)
    vol_state: Mapped[str] = mapped_column(String(16), nullable=False)
    inputs: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _now()


class InstrumentAlias(Base):
    """Every ISIN ever seen for an instrument (Indian ISINs change on face-value splits)."""

    __tablename__ = "instrument_aliases"

    isin: Mapped[str] = mapped_column(String(12), primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True, nullable=False)
    symbol: Mapped[str | None] = mapped_column(String(32))
    first_seen: Mapped[date | None] = mapped_column(Date)
    last_seen: Mapped[date | None] = mapped_column(Date)
    link_method: Mapped[str] = mapped_column(String(24), nullable=False)  # master | symbol | symbol_change | new


# ------------------------------------------------------------------ backtesting & research


class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    __table_args__ = (Index("ix_bt_name_created", "strategy_name", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    strategy_name: Mapped[str] = mapped_column(String(64), nullable=False)
    experiment: Mapped[str | None] = mapped_column(String(64), index=True)
    spec: Mapped[dict] = mapped_column(JSONType, nullable=False)
    spec_hash: Mapped[str] = mapped_column(String(16), nullable=False)
    cost_model: Mapped[dict] = mapped_column(JSONType, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    universe: Mapped[str] = mapped_column(String(32), nullable=False)
    benchmark: Mapped[str | None] = mapped_column(String(32))
    dataset_fingerprint: Mapped[dict | None] = mapped_column(JSONType)
    code_version: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    metrics: Mapped[dict | None] = mapped_column(JSONType)
    benchmark_metrics: Mapped[dict | None] = mapped_column(JSONType)
    data_quality: Mapped[dict | None] = mapped_column(JSONType)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BacktestNav(Base):
    __tablename__ = "backtest_nav"

    run_id: Mapped[str] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    nav: Mapped[float] = mapped_column(Float, nullable=False)
    benchmark_nav: Mapped[float | None] = mapped_column(Float)
    cash_weight: Mapped[float | None] = mapped_column(Float)
    n_holdings: Mapped[int | None] = mapped_column(Integer)
    turnover: Mapped[float | None] = mapped_column(Float)
    cost: Mapped[float | None] = mapped_column(Float)


class BacktestHolding(Base):
    __tablename__ = "backtest_holdings"

    run_id: Mapped[str] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), primary_key=True)
    rebalance_date: Mapped[date] = mapped_column(Date, primary_key=True)
    instrument_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_weight: Mapped[float] = mapped_column(Float, nullable=False)
    score: Mapped[float | None] = mapped_column(Float)
    rank: Mapped[int | None] = mapped_column(Integer)
    sector: Mapped[str | None] = mapped_column(String(128))


class BacktestTrade(Base):
    __tablename__ = "backtest_trades"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), index=True,
                                        nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    instrument_id: Mapped[int] = mapped_column(Integer, nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)  # buy | sell
    weight_before: Mapped[float] = mapped_column(Float, nullable=False)
    weight_after: Mapped[float] = mapped_column(Float, nullable=False)
    trade_value: Mapped[float] = mapped_column(Float, nullable=False)
    cost: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str] = mapped_column(String(24), nullable=False)  # rebalance | delisted


class ResearchRun(Base):
    __tablename__ = "research_runs"
    __table_args__ = (Index("ix_research_kind_created", "kind", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)  # factor_ic | walk_forward | ...
    params: Mapped[dict] = mapped_column(JSONType, nullable=False)
    results: Mapped[dict | None] = mapped_column(JSONType)
    data_quality: Mapped[dict | None] = mapped_column(JSONType)
    code_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


# ------------------------------------------------------------------ system


class DataSource(Base):
    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    license_notes: Mapped[str | None] = mapped_column(Text)


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    params: Mapped[dict | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # running | success | partial | failed
    rows_written: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary: Mapped[dict | None] = mapped_column(JSONType)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DataQualityIssue(Base):
    __tablename__ = "data_quality_issues"
    __table_args__ = (Index("ix_dq_open", "status", "severity", "instrument_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    instrument_id: Mapped[int | None] = mapped_column(Integer, index=True)
    trade_date: Mapped[date | None] = mapped_column(Date)
    check_name: Mapped[str] = mapped_column(String(48), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # info | warning | critical
    detail: Mapped[dict | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    ingestion_run_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _now()
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    entity: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _now()
