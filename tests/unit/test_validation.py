from datetime import date

import numpy as np
import pandas as pd
import pytest

from alphalens.data import validation as v
from alphalens.data.calendar import trading_sessions
from alphalens.data.normalize import normalize_prices

SESSIONS = trading_sessions(date(2024, 1, 2), date(2024, 3, 28))
TODAY = date(2024, 3, 28)


def _run(df):
    return v.validate_prices(
        normalize_prices(df), sessions=SESSIONS, today=TODAY, extreme_return_threshold=0.4
    )


def _types(result):
    return {i.issue_type for i in result.issues}


def test_clean_data_passes_untouched(price_factory):
    df = price_factory("AAA")
    result = _run(df)
    assert len(result.valid) == len(df)
    assert result.rejected.empty
    assert result.flagged_count == 0
    assert result.issues == []


@pytest.mark.parametrize(
    ("column", "value", "reason"),
    [
        ("close", 0.0, v.NONPOSITIVE_PRICE),
        ("close", -1.0, v.NONPOSITIVE_PRICE),
        ("open", 0.0, v.NONPOSITIVE_PRICE),
        ("adjusted_close", -3.0, v.NONPOSITIVE_PRICE),
        ("close", np.nan, v.MISSING_CLOSE),
        ("volume", -10.0, v.NEGATIVE_VOLUME),
    ],
)
def test_bad_rows_are_rejected_with_reason(price_factory, column, value, reason):
    df = price_factory("AAA")
    df.loc[5, column] = value
    result = _run(df)
    assert len(result.valid) == len(df) - 1
    assert result.rejected["reason"].tolist() == [reason]
    assert reason in _types(result)


def test_high_below_low_is_rejected(price_factory):
    df = price_factory("AAA")
    df.loc[5, ["high", "low"]] = [90.0, 95.0]
    assert _run(df).rejected["reason"].tolist() == [v.HIGH_BELOW_LOW]


def test_future_dated_row_is_rejected(price_factory):
    df = price_factory("AAA")
    df.loc[len(df) - 1, "trade_date"] = pd.Timestamp("2024-04-01")
    assert v.FUTURE_DATE in _run(df).rejected["reason"].tolist()


def test_identical_duplicates_are_dropped_conflicting_ones_rejected(price_factory):
    df = price_factory("AAA")
    exact = pd.concat([df, df.iloc[[3]]], ignore_index=True)
    r1 = _run(exact)
    assert len(r1.valid) == len(df) and r1.rejected.empty
    assert v.DUPLICATE_DROPPED in _types(r1)

    conflict = df.iloc[[3]].copy()
    conflict["close"] *= 1.05
    r2 = _run(pd.concat([df, conflict], ignore_index=True))
    assert len(r2.valid) == len(df) - 1  # neither version is trusted
    assert r2.rejected["reason"].tolist() == [v.CONFLICTING_DUPLICATE] * 2


def test_open_and_close_outside_range_are_flagged_not_rejected(price_factory):
    df = price_factory("AAA")
    df.loc[4, "open"] = df.loc[4, "high"] * 1.05
    df.loc[6, "close"] = df.loc[6, "low"] * 0.95
    df.loc[6, "adjusted_close"] = df.loc[6, "close"]
    result = _run(df)
    assert result.rejected.empty
    assert v.OPEN_OUTSIDE_RANGE in result.valid.loc[4, "quality_flags"]
    assert v.CLOSE_OUTSIDE_RANGE in result.valid.loc[6, "quality_flags"]


def test_extreme_adjusted_return_is_flagged(price_factory):
    df = price_factory("AAA")
    for col in ("open", "high", "low", "close", "adjusted_close"):
        df.loc[10:, col] *= 1.6
    result = _run(df)
    assert result.valid.loc[10, "quality_flags"] == [v.EXTREME_RETURN]
    assert result.flagged_count == 1


def test_split_does_not_trigger_extreme_return_when_adjusted_close_is_smooth(price_factory):
    df = price_factory("AAA")
    for col in ("open", "high", "low", "close"):
        df.loc[10:, col] /= 4  # 4-for-1 split in traded prices; adjusted series continuous
    df.loc[10, "split_ratio"] = 4.0
    assert _run(df).flagged_count == 0


def test_missing_adjusted_close_is_flagged(price_factory):
    df = price_factory("AAA")
    df.loc[7, "adjusted_close"] = np.nan
    result = _run(df)
    assert v.MISSING_ADJUSTED_CLOSE in result.valid.loc[7, "quality_flags"]


def test_missing_sessions_reported_but_never_filled(price_factory):
    df = price_factory("AAA").drop(index=[10, 11, 12])
    result = _run(df)
    assert len(result.valid) == len(df)  # nothing synthesized
    [issue] = [i for i in result.issues if i.issue_type == v.MISSING_SESSIONS]
    assert issue.description.startswith("3 exchange session(s) missing")


def test_row_on_non_session_date_is_flagged(price_factory):
    df = price_factory("AAA")
    df.loc[len(df) - 1, "trade_date"] = pd.Timestamp("2024-01-15")  # MLK Day, closed
    result = _run(df)
    flagged = result.valid.loc[result.valid["trade_date"] == pd.Timestamp("2024-01-15")]
    assert v.NON_SESSION_DATE in flagged["quality_flags"].iloc[0]


def test_empty_batch():
    from alphalens.data.providers.base import PRICE_COLUMNS

    result = _run(pd.DataFrame(columns=list(PRICE_COLUMNS)))
    assert result.valid.empty and result.rejected.empty and result.issues == []
