"""Filing-date correction and TRI import against the test database."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

pytestmark = pytest.mark.integration


class _NoNetwork:
    def fetch_symbol_changes(self):
        return {}


@pytest.fixture()
def no_network(monkeypatch):
    import workers.jobs.data_jobs as dj

    monkeypatch.setattr(dj, "_nse", lambda: _NoNetwork())


def _csv(tmp_path):
    f = tmp_path / "nse_results.csv"
    f.write_text(
        "SYMBOL,CONSOLIDATED / NON-CONSOLIDATED,FROM DATE,TO DATE,BROADCAST DATE/TIME\n"
        # synthetic FY2025 (period end 2025-03-31): filed 10 May after the close -> usable 11 May
        "SYM010,Consolidated,01-Jan-2025,31-Mar-2025,10-May-2025 16:30:00\n"
        "SYM010,Non-Consolidated,01-Jan-2025,31-Mar-2025,09-May-2025 11:00:00\n"   # earlier -> wins
        # filed LATER than the 60-day estimate (estimate 2025-05-30)
        "SYM011,Consolidated,01-Jan-2025,31-Mar-2025,12-Jun-2025 17:00:00\n"
        "UNKNOWNCO,Consolidated,01-Jan-2025,31-Mar-2025,10-May-2025 10:00:00\n",
        encoding="utf-8")
    return str(f)


def _published(sym: str, period_end: date):
    from database.models import FinancialStatement, Instrument
    from database.session import session_scope

    with session_scope() as s:
        return s.execute(select(FinancialStatement.published_date, FinancialStatement.pit_quality)
                         .join(Instrument, Instrument.id == FinancialStatement.instrument_id)
                         .where(Instrument.nse_symbol == sym, FinancialStatement.period_end == period_end)
                         .limit(1)).one()


def test_dry_run_writes_nothing(test_db, tmp_path, no_network):
    from workers.jobs.data_jobs import import_filing_dates

    out = import_filing_dates([_csv(tmp_path)], dry_run=True)
    assert out["apply"]["rows_updated"] == 0 and out["unmatched_symbols"] == {"UNKNOWNCO": 1}
    assert _published("SYM010", date(2025, 3, 31)) == (date(2025, 5, 30), "estimated")


def test_import_corrects_dates_and_reports_lookahead(test_db, tmp_path, no_network):
    from workers.jobs.data_jobs import import_filing_dates

    out = import_filing_dates([_csv(tmp_path)])
    assert out["filings_stored"] == 3 and out["apply"]["rows_updated"] > 0
    assert _published("SYM010", date(2025, 3, 31)) == (date(2025, 5, 9), "reported")   # earliest filing
    assert _published("SYM011", date(2025, 3, 31)) == (date(2025, 6, 13), "reported")  # after-close -> next day
    annual = out["apply"]["matched_by_period_type"][0]
    assert annual["estimate_too_early"] >= 1        # SYM011 was really filed after the estimate
    again = import_filing_dates([_csv(tmp_path)])   # idempotent
    assert again["filings_stored"] == 3
    assert _published("SYM010", date(2025, 3, 31)) == (date(2025, 5, 9), "reported")


def test_import_tri_benchmark(test_db, tmp_path):
    from database.repositories import prices as price_repo
    from database.session import session_scope
    from workers.jobs.data_jobs import import_benchmark_files

    f = tmp_path / "tri.csv"
    f.write_text('"Index Name","Date","Total Returns Index"\n"NIFTY 50","20 Nov 2025","38000.5"\n'
                 '"NIFTY 50","21 Nov 2025","38100.0"\n', encoding="utf-8")
    out = import_benchmark_files("NIFTY_50_TRI", [str(f)])
    assert out["rows_upserted"] == 2
    with session_scope() as s:
        tri = price_repo.load_benchmark(s, "NIFTY_50_TRI")
    assert float(tri.iloc[-1]) == pytest.approx(38100.0)


def test_company_name_export(test_db, tmp_path, no_network):
    """Current NSE 'CF-FR-equities' export: no SYMBOL column, matched by normalised company name."""
    from workers.jobs.data_jobs import import_filing_dates

    f = tmp_path / "CF-FR-equities.csv"
    f.write_text(
        '﻿"COMPANY NAME","AUDITED / UNAUDITED","CONSOLIDATED / NON-CONSOLIDATED","PERIOD","PERIOD ENDED",'
        '"RELATING TO","Exchange Received Time","Exchange Dissemination Time"\n'
        '"Synthetic Co. 12 Limited","Audited","Consolidated","Quarterly","31-Mar-2025","Fourth Quarter",'
        '"14-May-2025 11:00:01","14-May-2025 11:00:30"\n'
        '"Nobody Listed Ltd","Audited","Consolidated","Quarterly","31-Mar-2025","Fourth Quarter",'
        '"14-May-2025 11:00:01","14-May-2025 11:00:30"\n', encoding="utf-8")
    out = import_filing_dates([str(f)])
    assert out["files"][0]["matched_by"] == {"symbol": 0, "company_name": 1}
    assert out["unmatched_symbols"] == {"Nobody Listed Ltd": 1}
    assert _published("SYM012", date(2025, 3, 31)) == (date(2025, 5, 14), "reported")   # before close -> same day
