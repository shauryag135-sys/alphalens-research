"""Exchange trading calendar helpers (wrapping ``exchange_calendars``).

All session dates are returned as tz-naive midnight ``pd.Timestamp`` values, the same
representation the rest of the data layer uses for ``trade_date``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache

import exchange_calendars as xcals
import pandas as pd


@lru_cache(maxsize=4)
def get_calendar(name: str = "XNYS") -> xcals.ExchangeCalendar:
    return xcals.get_calendar(name)


def trading_sessions(start: date, end: date, calendar: str = "XNYS") -> pd.DatetimeIndex:
    """Exchange sessions in ``[start, end]`` (inclusive)."""
    if end < start:
        return pd.DatetimeIndex([])
    cal = get_calendar(calendar)
    lo = max(pd.Timestamp(start), cal.first_session)
    hi = min(pd.Timestamp(end), cal.last_session)
    if hi < lo:
        return pd.DatetimeIndex([])
    return cal.sessions_in_range(lo, hi)


def last_completed_session(now: datetime, calendar: str = "XNYS") -> pd.Timestamp:
    """The most recent session whose closing bell is at or before ``now``.

    Today's session only counts once the market has closed, so an intraday run never
    stores a partial daily bar. ``now`` must be timezone-aware.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    cal = get_calendar(calendar)
    now_ts = pd.Timestamp(now).tz_convert("UTC")
    candidates = trading_sessions(now_ts.date() - timedelta(days=14), now_ts.date(), calendar)
    for session in reversed(candidates):
        if cal.session_close(session) <= now_ts:
            return session
    raise ValueError(f"no completed session found before {now.isoformat()}")


def sessions_before(session: pd.Timestamp, n: int, calendar: str = "XNYS") -> pd.Timestamp:
    """The session ``n`` sessions before ``session`` (``n = 0`` returns ``session``)."""
    if n < 0:
        raise ValueError("n must be non-negative")
    cal = get_calendar(calendar)
    if n == 0:
        return pd.Timestamp(session)
    return cal.session_offset(pd.Timestamp(session), -n)
