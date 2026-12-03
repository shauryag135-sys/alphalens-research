from datetime import UTC, date, datetime

import pandas as pd
import pytest

from alphalens.data.calendar import last_completed_session, sessions_before, trading_sessions


def test_sessions_exclude_weekends_and_holidays():
    s = trading_sessions(date(2024, 1, 12), date(2024, 1, 17))
    # Sat 13, Sun 14 and Martin Luther King Jr. Day (Mon 15) are closed.
    assert [d.date() for d in s] == [date(2024, 1, 12), date(2024, 1, 16), date(2024, 1, 17)]


def test_unscheduled_closure_is_excluded():
    # NYSE closed on 2025-01-09 (national day of mourning).
    assert pd.Timestamp("2025-01-09") not in trading_sessions(date(2025, 1, 6), date(2025, 1, 10))


def test_empty_when_end_before_start():
    assert len(trading_sessions(date(2024, 2, 1), date(2024, 1, 1))) == 0


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # 2024-03-28 is a Thursday; close is 16:00 ET = 20:00 UTC (daylight time).
        (datetime(2024, 3, 28, 19, 59, tzinfo=UTC), date(2024, 3, 27)),  # before close
        (datetime(2024, 3, 28, 20, 0, tzinfo=UTC), date(2024, 3, 28)),  # at close
        (datetime(2024, 3, 29, 15, 0, tzinfo=UTC), date(2024, 3, 28)),  # Good Friday
        (datetime(2024, 3, 31, 12, 0, tzinfo=UTC), date(2024, 3, 28)),  # Sunday
        # Early close: 2024-11-29 (day after Thanksgiving) closes at 13:00 ET = 18:00 UTC.
        (datetime(2024, 11, 29, 18, 30, tzinfo=UTC), date(2024, 11, 29)),
    ],
)
def test_last_completed_session(now, expected):
    assert last_completed_session(now).date() == expected


def test_last_completed_session_requires_timezone():
    with pytest.raises(ValueError, match="timezone-aware"):
        last_completed_session(datetime(2024, 3, 28, 12, 0))


def test_sessions_before_skips_non_sessions():
    assert sessions_before(pd.Timestamp("2024-01-16"), 1).date() == date(2024, 1, 12)
    assert sessions_before(pd.Timestamp("2024-01-16"), 0).date() == date(2024, 1, 16)
    with pytest.raises(ValueError):
        sessions_before(pd.Timestamp("2024-01-16"), -1)
