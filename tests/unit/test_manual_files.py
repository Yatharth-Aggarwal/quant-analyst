from datetime import date

import pandas as pd
import pytest

from data_engine.providers.manual_files import available_date, parse_financial_results, parse_index_history

NSE_EXPORT = (
    '"SYMBOL","COMPANY NAME","AUDITED / UNAUDITED","CUMULATIVE / NON-CUMULATIVE",'
    '"CONSOLIDATED / NON-CONSOLIDATED","IND AS/ NON IND AS","PERIOD","RELATING TO","FINANCIAL YEAR",'
    '"FROM DATE","TO DATE","BROADCAST DATE/TIME","XBRL"\n'
    '"TCS","Tata Consultancy Services Limited","Audited","Non-cumulative","Consolidated","Ind-AS",'
    '"Quarterly","Fourth Quarter","2024-2025","01-Jan-2025","31-Mar-2025","10-Apr-2025 16:05:21","link"\n'
    '"TCS","Tata Consultancy Services Limited","Audited","Non-cumulative","Non-Consolidated","Ind-AS",'
    '"Quarterly","Fourth Quarter","2024-2025","01-Jan-2025","31-Mar-2025","10-Apr-2025 16:05:21","link"\n'
    '"INFY","Infosys Limited","Unaudited","Non-cumulative","Consolidated","Ind-AS",'
    '"Quarterly","First Quarter","2025-2026","01-Apr-2025","30-Jun-2025","17-Jul-2025 15:10:00","link"\n'
    '"BAD","Broken row","","","","","","","","","","",""\n'
)


def test_available_date_market_close_rule():
    assert available_date(pd.Timestamp("2025-07-17 15:10")) == pd.Timestamp("2025-07-17")   # before close
    assert available_date(pd.Timestamp("2025-04-10 16:05")) == pd.Timestamp("2025-04-11")   # after close
    assert available_date(pd.Timestamp("2025-04-10 15:30")) == pd.Timestamp("2025-04-11")   # at close
    assert available_date(pd.Timestamp("2025-04-10")) == pd.Timestamp("2025-04-11")         # no time: conservative


def test_parse_nse_financial_results(tmp_path):
    f = tmp_path / "results.csv"
    f.write_text(NSE_EXPORT, encoding="utf-8")
    df, stats = parse_financial_results(f)
    assert stats["unparseable_rows"] == 1 and len(df) == 3
    assert stats["columns_used"]["period_end"] == "TO DATE"
    assert stats["columns_used"]["broadcast"] == "BROADCAST DATE/TIME"
    tcs = df[df.symbol == "TCS"]
    assert set(tcs["consolidated"]) == {True, False}
    assert (tcs["period_end"] == pd.Timestamp("2025-03-31")).all()
    assert (tcs["available_date"] == pd.Timestamp("2025-04-11")).all()
    infy = df[df.symbol == "INFY"].iloc[0]
    assert infy["available_date"] == pd.Timestamp("2025-07-17")


def test_parse_alternative_column_names(tmp_path):
    f = tmp_path / "alt.csv"
    f.write_text("Symbol,Period Ended,Exchange Dissemination Time,Consolidated / Standalone\n"
                 "HDFCBANK,30-Sep-2025,18-Oct-2025 14:00:00,Standalone\n", encoding="utf-8")
    df, stats = parse_financial_results(f)
    assert df.iloc[0]["period_end"] == pd.Timestamp("2025-09-30")
    assert df.iloc[0]["consolidated"] is False or df.iloc[0]["consolidated"] == False  # noqa: E712
    assert df.iloc[0]["available_date"] == pd.Timestamp("2025-10-18")


def test_parse_missing_columns_is_explicit(tmp_path):
    f = tmp_path / "wrong.csv"
    f.write_text("Name,Value\nx,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="could not find column"):
        parse_financial_results(f)


def test_parse_index_history_multiple_files(tmp_path):
    a = tmp_path / "tri_2024.csv"
    b = tmp_path / "tri_2025.csv"
    a.write_text('"Index Name","Date","Total Returns Index"\n"NIFTY 50","30 Dec 2024","35,000.10"\n'
                 '"NIFTY 50","31 Dec 2024","35,100.25"\n', encoding="utf-8")
    b.write_text('Index Name,Date,Total Returns Index\nNIFTY 50,31-Dec-2024,35100.25\nNIFTY 50,01-Jan-2025,35200\n',
                 encoding="utf-8")
    df, stats = parse_index_history([a, b])
    assert list(df["date"]) == [date(2024, 12, 30), date(2024, 12, 31), date(2025, 1, 1)]
    assert df["close"].iloc[0] == pytest.approx(35000.10)
    assert stats["files"][0]["value"] == "Total Returns Index"


def test_company_name_normalisation():
    from data_engine.ingestion.filings import normalise_company

    assert normalise_company("The New India Assurance Co. Ltd.") == normalise_company(
        "New India Assurance Company Limited")
    assert normalise_company("Larsen & Toubro Limited") == "larsen and toubro"
    assert normalise_company(None) == ""


def test_parse_company_name_export(tmp_path):
    from data_engine.providers.manual_files import parse_financial_results

    f = tmp_path / "cf.csv"
    f.write_text('﻿"COMPANY NAME","CONSOLIDATED / NON-CONSOLIDATED","PERIOD","PERIOD ENDED",'
                 '"Exchange Received Time","Exchange Dissemination Time"\n'
                 '"Abc Limited","Non-Consolidated","Quarterly","30-Jun-2024","09-Aug-2024 22:19:00",'
                 '"09-Aug-2024 22:19:33"\n', encoding="utf-8")
    df, stats = parse_financial_results(f)
    assert stats["columns_used"]["broadcast"] == "Exchange Dissemination Time"
    assert stats["columns_used"]["period_end"] == "PERIOD ENDED"
    r = df.iloc[0]
    assert r.company == "Abc Limited" and pd.isna(r.symbol) and not r.consolidated
    assert str(r.available_date.date()) == "2024-08-10"   # after the close -> next day


def test_index_history_refuses_price_and_tri_mix(tmp_path):
    (tmp_path / "pr.csv").write_text('"Index Name","Date","Open","High","Low","Close"\n'
                                     '"NIFTY 50","31 Dec 2021","1","1","1","17354.05"\n', encoding="utf-8")
    (tmp_path / "tr.csv").write_text('"IndexName","Date","Total Returns Index"\n'
                                     '"NIFTY 50","03 Jan 2022","25298.63"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Price Return"):
        parse_index_history([tmp_path])


def test_index_history_refuses_level_jump(tmp_path):
    (tmp_path / "a.csv").write_text('"IndexName","Date","Total Returns Index"\n"X","31 Dec 2021","17354"\n'
                                    '"X","03 Jan 2022","25298"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="one-day move"):
        parse_index_history([tmp_path])


def test_integrated_filing_revision_uses_dissemination_time(tmp_path):
    f = tmp_path / "if.csv"
    f.write_text('﻿"SYMBOL \n","QUARTER END DATE \n","TYPE OF SUBMISSION \n","CONSOLIDATED / STANDALONE \n",'
                 '"BROADCAST DATE/TIME \n","REVISED DATE/TIME \n","EXCHANGE DISSEMINATION TIME \n"\n'
                 '"ABC","30-SEP-2026","Original","Standalone","10-Nov-2026 12:00:00",,"10-Nov-2026 12:00:01"\n'
                 '"ABC","30-SEP-2026","Revision","Standalone",,"20-NOV-2026 16:46:27","20-Nov-2026 16:46:28"\n',
                 encoding="utf-8")
    df, stats = parse_financial_results(f)
    assert stats["columns_used"]["period_end"] == "QUARTER END DATE" and stats["unparseable_rows"] == 0
    assert stats["timestamp_from_fallback_column"] == 1
    assert [str(d.date()) for d in df["available_date"]] == ["2026-11-10", "2026-11-21"]
