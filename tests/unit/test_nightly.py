"""The nightly run must notice when it finished without doing its work."""

from datetime import date, datetime

from data_engine.calendar import IST
from workers.jobs.nightly import assess, is_needed, read_status, refresh_worked, write_status

TUE, WED = date(2026, 12, 22), date(2026, 12, 23)
OK = dict(today=WED, expected=TUE, latest_price=TUE, n_stocks=3000, gaps={"multi_factor_v1": []}, failed=[],
          late=[], errors=[])


def test_good_run_has_no_problems():
    assert assess(**OK) == ([], [])


def test_missing_score_is_a_problem():
    problems, _ = assess(**OK | {"gaps": {"multi_factor_v1": [TUE]}})
    assert len(problems) == 1 and "22 Dec" in problems[0]


def test_failed_score_is_reported_once():
    failed = [{"model": "multi_factor_v1", "as_of": "2026-12-22", "error": "boom"}]
    problems, _ = assess(**OK | {"gaps": {"multi_factor_v1": [TUE]}, "failed": failed})
    assert len(problems) == 1 and "boom" in problems[0]


def test_one_missing_day_may_be_a_holiday_but_three_are_a_problem():
    problems, notes = assess(**OK | {"latest_price": date(2026, 12, 21)})
    assert not problems and len(notes) == 1
    problems, _ = assess(**OK | {"latest_price": date(2026, 12, 17)})
    assert len(problems) == 1


def test_incomplete_or_missing_prices():
    assert assess(**OK | {"n_stocks": 400})[0]
    assert assess(**OK | {"latest_price": None, "n_stocks": 0})[0]


def test_late_scoring_is_only_a_note():
    assert assess(**OK | {"late": [TUE]}) == ([], ["Scored late: 22 Dec."])


def test_is_needed():
    good = {"ok": True, "scored_through": "2026-12-22", "refresh_due": "2026-12-30"}
    morning = datetime(2026, 12, 23, 8, 30, tzinfo=IST)
    assert not is_needed(good, morning)
    assert is_needed(good, datetime(2026, 12, 23, 19, 0, tzinfo=IST))       # Wednesday's prices are out
    assert is_needed(good | {"ok": False}, morning)
    assert is_needed(good | {"refresh_due": "2026-12-23"}, morning)
    assert is_needed({}, morning)


def test_status_round_trip_and_damaged_file(tmp_path):
    p = tmp_path / "x" / "status.json"
    write_status({"ok": True}, p)
    assert read_status(p) == {"ok": True}
    p.write_text("{broken", encoding="utf-8")
    assert read_status(p) == {}


def test_a_refresh_that_failed_for_most_stocks_does_not_count():
    assert refresh_worked("success", {})
    assert refresh_worked("partial", {"instruments": 504, "error_count": 4})
    assert not refresh_worked("partial", {"instruments": 504, "error_count": 504})
    assert not refresh_worked("partial", None)
    assert not refresh_worked("failed", {"instruments": 504, "error_count": 0})
    assert not refresh_worked("running", None)
