from datetime import date, timedelta

from workers.jobs.catch_up import plan_dates

D = [date(2026, 12, 14) + timedelta(days=i) for i in range(5)]  # Mon..Fri
WINDOW = date(2026, 12, 1)


def test_fills_gaps_oldest_first():
    assert plan_dates(D, D, done={D[0], D[3]}, first_run=D[0], window_start=WINDOW) == [D[1], D[2], D[4]]


def test_nothing_missing():
    assert plan_dates(D, D, done=set(D), first_run=D[0], window_start=WINDOW) == []


def test_never_before_first_run():
    # Tracking started on Wednesday: Monday and Tuesday were never tracked and stay that way.
    assert plan_dates(D, D, done={D[2]}, first_run=D[2], window_start=WINDOW) == [D[3], D[4]]


def test_skips_sessions_without_bhavcopy():
    # Friday's bhavcopy is not published yet: scoring it would use Thursday's prices.
    assert plan_dates(D, D[:4], done={D[0]}, first_run=D[0], window_start=WINDOW) == [D[1], D[2], D[3]]


def test_window_limits_lookback():
    assert plan_dates(D, D, done={D[0]}, first_run=D[0], window_start=D[3]) == [D[3], D[4]]


def test_fresh_database_scores_latest_priced_session_only():
    assert plan_dates(D, D[:4], done=set(), first_run=None, window_start=WINDOW) == [D[3]]


def test_no_priced_sessions():
    assert plan_dates(D, [], done=set(), first_run=None, window_start=WINDOW) == []
