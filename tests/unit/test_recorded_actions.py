"""A vendor refresh must not rewrite past dividends or splits (Bosch, 23 Dec 2026)."""

from datetime import date

import pandas as pd

from data_engine.ingestion.prices import keep_recorded_actions

D1, D2, EX = date(2025, 7, 29), date(2026, 8, 4), date(2026, 12, 23)


def _rows(rows):
    return pd.DataFrame(rows, columns=["symbol", "instrument_id", "ex_date", "action_type", "ratio", "amount"])


STORED = _rows([("BOSCHLTD", 1, D1, "dividend", None, 512.0), ("BOSCHLTD", 1, D2, "dividend", None, 270.0)])


def test_rescaled_dividends_are_refused_and_new_actions_get_in():
    new = _rows([("BOSCHLTD", 1, D1, "dividend", None, 2560.0), ("BOSCHLTD", 1, D2, "dividend", None, 270.0),
                 ("BOSCHLTD", 1, EX, "split", 5.0, None)])
    kept, conflicts = keep_recorded_actions(new, STORED)
    assert kept["ex_date"].tolist() == [D2, EX]
    assert [c["ex_date"] for c in conflicts] == [str(D1)]


def test_small_restatements_and_other_stocks_pass():
    new = _rows([("CCL", 2, D1, "dividend", None, 5.0), ("BOSCHLTD", 1, D1, "dividend", None, 510.0)])
    kept, conflicts = keep_recorded_actions(new, STORED)
    assert len(kept) == 2 and not conflicts


def test_changed_split_ratio_is_refused():
    stored = _rows([("BOSCHLTD", 1, EX, "split", 5.0, None)])
    kept, conflicts = keep_recorded_actions(_rows([("BOSCHLTD", 1, EX, "split", 20.0, None)]), stored)
    assert kept.empty and len(conflicts) == 1


def test_nothing_stored_yet():
    kept, conflicts = keep_recorded_actions(STORED, STORED.iloc[:0])
    assert len(kept) == 2 and not conflicts
