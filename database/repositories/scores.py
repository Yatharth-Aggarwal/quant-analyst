"""Scoring runs, factor values, quant scores (append-only versioned snapshots), regimes."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pandas as pd
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from database.models import FactorValue, Instrument, MarketRegime, QuantScore, ScoringRun
from database.repositories.common import clean_value, copy_rows, to_jsonable, upsert

SCORE_COLS = ["quality", "growth", "momentum", "technical", "valuation", "risk", "overall"]


def create_run(session: Session, as_of: date, model_version: str, config_hash: str, universe: str) -> str:
    run_id = str(uuid.uuid4())
    session.add(ScoringRun(id=run_id, as_of_date=as_of, model_version=model_version, config_hash=config_hash,
                           universe=universe, status="running"))
    session.flush()
    return run_id


def finish_run(session: Session, run_id: str, status: str, n_instruments: int | None = None,
               n_eligible: int | None = None, diagnostics: dict | None = None) -> None:
    run = session.get(ScoringRun, run_id)
    run.status = status
    run.n_instruments = n_instruments
    run.n_eligible = n_eligible
    run.diagnostics = to_jsonable(diagnostics) if diagnostics is not None else None
    run.finished_at = datetime.now(UTC)


def save_results(session: Session, run_id: str, as_of: date, model_version: str,
                 scores: pd.DataFrame, factor_values: pd.DataFrame) -> None:
    session.flush()  # the scoring_runs row must exist before COPY references it
    copy_rows(session, FactorValue.__tablename__,
              ["run_id", "instrument_id", "factor", "raw", "winsorized", "normalized", "flag"],
              ((run_id, int(r.instrument_id), r.factor, clean_value(r.raw), clean_value(r.winsorized),
                clean_value(r.normalized), r.flag) for r in factor_values.itertuples(index=False)))

    score_rows = []
    for iid, r in scores.iterrows():
        row = {"run_id": run_id, "instrument_id": int(iid), "as_of_date": as_of, "model_version": model_version,
               "eligible": bool(r["eligible"]),
               "rank": None if pd.isna(r["rank"]) else int(r["rank"]),
               "eligibility_reasons": list(r["eligibility_reasons"] or []),
               "missing_factors": to_jsonable(r["missing_factors"])}
        for c in SCORE_COLS:
            row[c] = clean_value(r[c])
        score_rows.append(row)
    if score_rows:
        session.execute(insert(QuantScore), score_rows)


def latest_run(session: Session, model_version: str, as_of: date | None = None,
               universe: str | None = None) -> ScoringRun | None:
    stmt = select(ScoringRun).where(ScoringRun.model_version == model_version, ScoringRun.status == "success")
    if as_of:
        stmt = stmt.where(ScoringRun.as_of_date <= as_of)
    if universe:
        stmt = stmt.where(ScoringRun.universe == universe)
    return session.scalar(stmt.order_by(ScoringRun.as_of_date.desc(), ScoringRun.finished_at.desc()).limit(1))


def run_table(session: Session, run_id: str, factors: list[str] | None = None) -> pd.DataFrame:
    """Per-instrument table for a run: identity + scores + raw factor values (wide) + not_applicable set."""
    stmt = (
        select(QuantScore, Instrument.nse_symbol, Instrument.name, Instrument.sector, Instrument.industry)
        .join(Instrument, Instrument.id == QuantScore.instrument_id)
        .where(QuantScore.run_id == run_id)
    )
    rows = []
    for qs, sym, name, sector, industry in session.execute(stmt).all():
        rows.append({
            "instrument_id": qs.instrument_id, "symbol": sym, "name": name, "sector": sector,
            "industry": industry, **{c: getattr(qs, c) for c in SCORE_COLS}, "rank": qs.rank,
            "eligible": qs.eligible, "eligibility_reasons": qs.eligibility_reasons,
            "missing_factors": qs.missing_factors,
            "not_applicable": set((qs.missing_factors or {}).get("not_applicable", [])),
        })
    table = pd.DataFrame(rows)
    if table.empty:
        return table
    table["rank"] = table["rank"].astype("Int64")
    fv = factor_values(session, run_id, factors=factors)
    if not fv.empty:
        wide = fv.pivot_table(index="instrument_id", columns="factor", values="raw", aggfunc="first")
        wide = wide.drop(columns=[c for c in wide.columns if c in table.columns])
        table = table.merge(wide, left_on="instrument_id", right_index=True, how="left")
    return table.set_index("instrument_id")


def factor_values(session: Session, run_id: str, instrument_id: int | None = None,
                  factors: list[str] | None = None) -> pd.DataFrame:
    stmt = select(FactorValue.instrument_id, FactorValue.factor, FactorValue.raw, FactorValue.winsorized,
                  FactorValue.normalized, FactorValue.flag).where(FactorValue.run_id == run_id)
    if instrument_id is not None:
        stmt = stmt.where(FactorValue.instrument_id == instrument_id)
    if factors:
        stmt = stmt.where(FactorValue.factor.in_(factors))
    return pd.DataFrame(session.execute(stmt).all(),
                        columns=["instrument_id", "factor", "raw", "winsorized", "normalized", "flag"])


def score_for(session: Session, run_id: str, instrument_id: int) -> QuantScore | None:
    return session.get(QuantScore, (run_id, instrument_id))


def score_history(session: Session, instrument_id: int, model_version: str, limit: int = 250,
                  universe: str | None = None) -> list[dict]:
    stmt = (
        select(QuantScore, ScoringRun.config_hash, ScoringRun.universe)
        .join(ScoringRun, ScoringRun.id == QuantScore.run_id)
        .where(QuantScore.instrument_id == instrument_id, QuantScore.model_version == model_version,
               ScoringRun.status == "success")
        .order_by(QuantScore.as_of_date.desc(), ScoringRun.finished_at.desc())
        .limit(limit)
    )
    if universe:
        stmt = stmt.where(ScoringRun.universe == universe)
    out = []
    for qs, h, uni in session.execute(stmt).all():
        out.append({"as_of_date": qs.as_of_date.isoformat(), "run_id": qs.run_id, "config_hash": h, "universe": uni,
                    **{c: getattr(qs, c) for c in SCORE_COLS}, "rank": qs.rank, "eligible": qs.eligible})
    return out


def save_regime(session: Session, as_of: date, model_version: str, index_code: str, result: dict) -> None:
    upsert(session, MarketRegime, [{
        "as_of_date": as_of, "model_version": model_version, "index_code": index_code,
        "regime": result["regime"], "vol_state": result["vol_state"],
        "inputs": to_jsonable(result.get("inputs") or {}),
    }], ["as_of_date", "model_version"])


def latest_regime(session: Session, as_of: date | None = None) -> MarketRegime | None:
    stmt = select(MarketRegime)
    if as_of:
        stmt = stmt.where(MarketRegime.as_of_date <= as_of)
    return session.scalar(stmt.order_by(MarketRegime.as_of_date.desc()).limit(1))
