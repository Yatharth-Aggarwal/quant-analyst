"""The "scored late" label: a run is on time only until the next weekday's market open."""

from datetime import UTC, date, datetime

from data_engine.calendar import IST, scored_late

FRI = date(2026, 12, 18)


def test_same_evening_and_next_morning_retry_are_on_time():
    assert not scored_late(FRI, datetime(2026, 12, 18, 19, 0, tzinfo=IST))
    assert not scored_late(FRI, datetime(2026, 12, 21, 8, 30, tzinfo=IST))  # Monday, before the open


def test_after_next_open_is_late():
    assert scored_late(FRI, datetime(2026, 12, 21, 9, 15, tzinfo=IST))
    assert scored_late(date(2026, 11, 27), datetime(2026, 12, 23, 3, 0, tzinfo=UTC))


def test_uses_indian_time():
    # 03:44 UTC is 09:14 IST, one minute before the open.
    assert not scored_late(date(2026, 12, 17), datetime(2026, 12, 18, 3, 44, tzinfo=UTC))
    assert scored_late(date(2026, 12, 17), datetime(2026, 12, 18, 3, 45, tzinfo=UTC))
