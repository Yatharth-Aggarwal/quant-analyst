"""A split changes the ISIN; the weekly universe sync must keep the company in one piece."""

from datetime import date

import pandas as pd
from sqlalchemy import select, text

from data_engine.ingestion.instruments import sync_constituents, sync_instruments
from data_engine.providers.base import CONSTITUENT_COLUMNS, INSTRUMENT_COLUMNS
from database.models import IndexConstituent, Instrument, InstrumentAlias
from database.session import session_scope

OLD, NEW, OTHER = "INE990A01018", "INE990A01026", "INE991B01015"


def _free_ids(s):
    """The synthetic seed sets its own ids; move the sequence past them."""
    s.execute(text("select setval('instruments_id_seq', (select max(id) from instruments))"))


class Fake:
    name = "fake"

    def __init__(self, listed, members):
        self.listed, self.members = listed, members

    def fetch_equity_list(self):
        return pd.DataFrame([{"symbol": s, "name": s, "series": "EQ", "listing_date": None, "isin": i,
                              "face_value": 10.0} for i, s in self.listed])[INSTRUMENT_COLUMNS]

    def fetch_constituents(self, _):
        return pd.DataFrame([{"symbol": s, "name": s, "sector": "Test", "series": "EQ", "isin": i}
                             for i, s in self.members])[CONSTITUENT_COLUMNS]


def test_isin_change_keeps_one_instrument_and_its_membership(test_db):
    with session_scope() as s:
        _free_ids(s)
        for provider, day in ((Fake([(OLD, "SPLITCO")], [(OLD, "SPLITCO")]), date(2026, 12, 16)),
                              # the exchange list has the new ISIN, the index file still the old one
                              (Fake([(NEW, "SPLITCO")], [(OLD, "SPLITCO")]), date(2026, 12, 23)),
                              (Fake([(NEW, "SPLITCO")], [(NEW, "SPLITCO")]), date(2026, 12, 30))):
            sync_instruments(s, provider, on=day)
            sync_constituents(s, provider, "TEST_INDEX", on=day)
        insts = s.scalars(select(Instrument).where(Instrument.nse_symbol == "SPLITCO")).all()
        assert [(i.isin, i.status) for i in insts] == [(NEW, "active")]
        rows = s.scalars(select(IndexConstituent).where(IndexConstituent.index_code == "TEST_INDEX")).all()
        assert [(r.instrument_id, r.valid_to) for r in rows] == [(insts[0].id, None)]
        alias = dict(s.execute(select(InstrumentAlias.isin, InstrumentAlias.instrument_id)
                               .where(InstrumentAlias.isin.in_([OLD, NEW]))).all())
        assert alias == {OLD: insts[0].id, NEW: insts[0].id}
        s.rollback()


def test_reused_symbol_of_another_company_stays_separate(test_db):
    with session_scope() as s:
        _free_ids(s)
        sync_instruments(s, Fake([(OLD, "SPLITCO")], []), on=date(2026, 12, 16))
        sync_instruments(s, Fake([(OTHER, "SPLITCO")], []), on=date(2026, 12, 23))
        found = s.execute(select(Instrument.isin, Instrument.status).where(Instrument.nse_symbol == "SPLITCO")).all()
        assert sorted(tuple(x) for x in found) == [(OLD, "inactive"), (OTHER, "active")]
        s.rollback()
