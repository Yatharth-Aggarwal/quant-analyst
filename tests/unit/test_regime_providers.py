import io
import zipfile
from datetime import date

import numpy as np
import pandas as pd

from data_engine.calendar import latest_expected_session
from data_engine.providers.nse_archives import parse_equity_list, parse_index_list
from data_engine.providers.nse_bhavcopy import _read_zip_csv, parse_legacy, parse_udiff
from data_engine.providers.yfinance_provider import statements_to_long
from quant_engine.regime import classify_regime, market_breadth

IDX = pd.bdate_range("2022-01-03", periods=800)


def test_regime_bullish_bearish_unknown():
    up = pd.Series(100 * 1.001 ** np.arange(800), index=IDX)
    down = pd.Series(100 * 0.999 ** np.arange(800), index=IDX)
    assert classify_regime(up)["regime"] == "bullish"
    assert classify_regime(down)["regime"] == "bearish"
    assert classify_regime(up.iloc[:100])["regime"] == "unknown"
    assert classify_regime(up, as_of=IDX[400])["as_of"] == IDX[400].date().isoformat()


def test_breadth_counts():
    d = pd.bdate_range("2024-01-01", periods=3)
    px = pd.DataFrame({"instrument_id": [1, 1, 1, 2, 2, 2], "date": list(d) * 2,
                       "close": [10, 11, 12, 10, 9, 8]})
    b = market_breadth(px, pd.Series({1: "IT", 2: "Banks"}))
    assert (b["advancers"], b["decliners"]) == (1, 1)
    assert {r["sector"] for r in b["sector_performance"]} == {"IT", "Banks"}


EQUITY_L = b"""SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE
20MICRONS,20 Microns Limited,EQ,06-OCT-2008,5,1,INE144J01027,5
RELIANCE,Reliance Industries Limited,EQ,29-NOV-1995,10,1,INE002A01018,10
"""

NIFTY = b"""Company Name,Industry,Symbol,Series,ISIN Code
HDFC Bank Ltd.,Financial Services,HDFCBANK,EQ,INE040A01034
"""

UDIFF = """TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4
2026-11-20,2026-11-20,CM,NSE,STK,2885,INE002A01018,RELIANCE,EQ,,,,,RELIANCE INDUSTRIES LTD,1500.00,1520.00,1490.00,1510.50,1511.00,1495.00,,1510.50,,,1000000,1510500000.00,50000,F1,1,,,,,
2026-11-20,2026-11-20,CM,NSE,STK,19078,IN0020200104,SGBJUN28,GB,,,,,2.5%GOLDBONDS2028SR-III,13040.00,13040.00,12240.01,12487.49,12499.98,13039.87,,12487.62,,,1639,20218400.40,191,F1,1,,,,,
2026-11-20,2026-11-20,CM,NSE,STK,9999,INE002A01018,RELIANCE,BE,,,,,RELIANCE INDUSTRIES LTD,1.00,1.00,1.00,1.00,1.00,1.00,,1.00,,,1,1.00,1,F1,1,,,,,
"""


def test_parse_equity_list():
    df = parse_equity_list(EQUITY_L)
    assert df.loc[1, "isin"] == "INE002A01018" and df.loc[1, "listing_date"] == date(1995, 11, 29)


def test_parse_index_list():
    df = parse_index_list(NIFTY)
    assert df.iloc[0].to_dict() == {"symbol": "HDFCBANK", "name": "HDFC Bank Ltd.", "sector": "Financial Services",
                                    "series": "EQ", "isin": "INE040A01034"}


def test_parse_udiff_filters_series_and_prefers_eq():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("bhav.csv", UDIFF)
    df = parse_udiff(_read_zip_csv(buf.getvalue()))
    assert len(df) == 1  # gold bond (GB) dropped; BE duplicate dropped in favour of EQ
    r = df.iloc[0]
    assert (r["symbol"], r["close"], r["volume"], r["date"]) == ("RELIANCE", 1510.5, 1_000_000, date(2026, 11, 20))


def test_parse_legacy():
    csv = ("SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,TOTALTRADES,ISIN,\n"
           "TCS,EQ,3700,3750,3690,3740,3741,3705,100,374000,01-JAN-2024,10,INE467B01029,\n")
    df = parse_legacy(pd.read_csv(io.StringIO(csv), dtype=str))
    assert df.iloc[0]["close"] == 3740 and df.iloc[0]["date"] == date(2024, 1, 1)


def test_yahoo_statements_to_long_estimates_publication():
    frame = pd.DataFrame({pd.Timestamp("2025-03-31"): [1000.0, 100.0], pd.Timestamp("2024-03-31"): [900.0, None]},
                         index=["Total Revenue", "Net Income Common Stockholders"])
    rows = statements_to_long(frame, "A", "income")
    by = {(r["line_item"], r["period_end"].isoformat()): r for r in rows}
    assert by[("revenue", "2025-03-31")]["published_date"] == date(2025, 5, 30)
    assert by[("net_income", "2025-03-31")]["pit_quality"] == "estimated"
    assert ("net_income", "2024-03-31") not in by  # NaN values are skipped
    q = statements_to_long(frame, "Q", "income")
    assert q[0]["published_date"] == date(2025, 5, 15)


def test_latest_expected_session_respects_cutoff_and_weekends():
    from datetime import datetime

    from data_engine.calendar import IST

    assert latest_expected_session(datetime(2026, 11, 24, 12, 0, tzinfo=IST)) == date(2026, 11, 23)
    assert latest_expected_session(datetime(2026, 11, 24, 20, 0, tzinfo=IST)) == date(2026, 11, 24)
    assert latest_expected_session(datetime(2026, 11, 22, 20, 0, tzinfo=IST)) == date(2026, 11, 20)  # Sunday
    assert latest_expected_session(datetime(2026, 11, 23, 9, 0, tzinfo=IST)) == date(2026, 11, 20)   # Mon AM


def test_parse_legacy_two_digit_year():
    csv = ("SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,TOTALTRADES,ISIN,\n"
           "TCS,EQ,2200,2210,2190,2205,2205,2195,100,220500,13-Jul-20,10,INE467B01029,\n")
    df = parse_legacy(pd.read_csv(io.StringIO(csv), dtype=str))
    assert df.iloc[0]["date"] == date(2020, 7, 13)
