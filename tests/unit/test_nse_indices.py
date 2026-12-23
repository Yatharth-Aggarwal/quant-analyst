"""The NSE index-close backup: exact row, right date, never a guessed value."""

from datetime import date

import pytest

from data_engine.providers.base import ProviderError
from data_engine.providers.nse_indices import parse_index_close

HEAD = "Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Volume\n"
RAW = (HEAD + "Nifty 50,22-12-2026,10,12,9,11.5,5\nNifty 500,22-12-2026,20,22,19,21.5,5\n"
       "Nifty 500 Value 50,22-12-2026,1,1,1,1,1\n").encode()
D = date(2026, 12, 22)


def test_exact_index_row():
    assert parse_index_close(RAW, "NIFTY_50", D)["close"].tolist() == [11.5]
    assert parse_index_close(RAW, "NIFTY_500", D)["close"].tolist() == [21.5]


def test_wrong_date_is_refused():
    with pytest.raises(ProviderError):
        parse_index_close(RAW, "NIFTY_50", date(2026, 12, 21))


def test_missing_close_is_refused():
    with pytest.raises(ProviderError):
        parse_index_close((HEAD + "Nifty 50,22-12-2026,10,12,9,-,5\n").encode(), "NIFTY_50", D)
