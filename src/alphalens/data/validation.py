"""Validation of normalized daily price batches before they reach the database.

Three outcomes per finding:

* **reject**: the row is not stored (e.g. non-positive price, high below low, future
  date, conflicting duplicates). Rejected rows are returned with a reason.
* **flag**: the row is stored with a ``quality_flags`` entry for review (e.g. open
  outside the high-low range, extreme return, missing adjusted close).
* **issue**: a batch-level finding with no row to attach to (e.g. a session missing
  from the exchange calendar).

Nothing is ever filled in or fabricated: a missing price stays missing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

# Reject reasons
NONPOSITIVE_PRICE = "nonpositive_price"
MISSING_CLOSE = "missing_close"
NEGATIVE_VOLUME = "negative_volume"
HIGH_BELOW_LOW = "high_below_low"
FUTURE_DATE = "future_date"
CONFLICTING_DUPLICATE = "conflicting_duplicate"

# Flags (row stored, marked for review)
OPEN_OUTSIDE_RANGE = "open_outside_range"
CLOSE_OUTSIDE_RANGE = "close_outside_range"
EXTREME_RETURN = "extreme_return"
MISSING_ADJUSTED_CLOSE = "missing_adjusted_close"
NON_SESSION_DATE = "non_session_date"
MISSING_OHLV = "missing_open_high_low_volume"

# Batch-level issue types
MISSING_SESSIONS = "missing_sessions"
DUPLICATE_DROPPED = "duplicate_dropped"

_PRICE_COLS = ("open", "high", "low", "close", "adjusted_close")
_VALUE_COLS = ("open", "high", "low", "close", "adjusted_close", "volume", "dividend")
# Tolerance for range checks: providers round OHLC independently.
_RANGE_TOL = 1e-6


@dataclass(frozen=True)
class ValidationIssue:
    ticker: str
    severity: str  # "warning" | "error"
    issue_type: str
    description: str
    trade_date: date | None = None


@dataclass
class ValidationResult:
    valid: pd.DataFrame
    rejected: pd.DataFrame
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def flagged_count(self) -> int:
        return int(self.valid["quality_flags"].map(bool).sum()) if len(self.valid) else 0


def _dedupe(df: pd.DataFrame, issues: list[ValidationIssue]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Drop exact duplicates; reject every copy of a ticker/date with conflicting values."""
    key = ["ticker", "trade_date"]
    exact = df.duplicated(subset=key + list(_VALUE_COLS), keep="first")
    for row in df.loc[exact].itertuples():
        issues.append(
            ValidationIssue(
                row.ticker,
                "warning",
                DUPLICATE_DROPPED,
                "identical duplicate row dropped",
                row.trade_date.date(),
            )
        )
    df = df.loc[~exact]
    conflict = df.duplicated(subset=key, keep=False)
    rejected = df.loc[conflict].assign(reason=CONFLICTING_DUPLICATE)
    return df.loc[~conflict], rejected


def _reject_reasons(df: pd.DataFrame, today: date) -> pd.Series:
    """First applicable rejection reason per row (empty string if none)."""
    reason = pd.Series("", index=df.index, dtype=object)

    def mark(mask: pd.Series, label: str) -> None:
        reason.loc[mask & (reason == "")] = label

    mark(df["trade_date"] > pd.Timestamp(today), FUTURE_DATE)
    mark(df["close"].isna(), MISSING_CLOSE)
    nonpositive = np.zeros(len(df), dtype=bool)
    for col in _PRICE_COLS:
        nonpositive |= (df[col] <= 0).fillna(False).to_numpy()
    mark(pd.Series(nonpositive, index=df.index), NONPOSITIVE_PRICE)
    mark((df["volume"] < 0).fillna(False).astype(bool), NEGATIVE_VOLUME)
    mark((df["high"] < df["low"]).fillna(False), HIGH_BELOW_LOW)
    return reason


def _flags(df: pd.DataFrame, sessions: pd.DatetimeIndex, extreme: float) -> pd.Series:
    flags: list[list[str]] = [[] for _ in range(len(df))]

    def add(mask: pd.Series, label: str) -> None:
        for i in np.flatnonzero(mask.to_numpy()):
            flags[i].append(label)

    lo = df["low"] * (1 - _RANGE_TOL)
    hi = df["high"] * (1 + _RANGE_TOL)
    add(((df["open"] < lo) | (df["open"] > hi)).fillna(False), OPEN_OUTSIDE_RANGE)
    add(((df["close"] < lo) | (df["close"] > hi)).fillna(False), CLOSE_OUTSIDE_RANGE)
    add(df["adjusted_close"].isna(), MISSING_ADJUSTED_CLOSE)
    add(
        df[["open", "high", "low"]].isna().any(axis=1) | df["volume"].isna(),
        MISSING_OHLV,
    )
    add(~df["trade_date"].isin(sessions), NON_SESSION_DATE)
    # Extreme return on adjusted prices (adjusted, so splits alone do not trigger it).
    ret = df.groupby("ticker", sort=False)["adjusted_close"].pct_change(fill_method=None)
    add((ret.abs() > extreme).fillna(False), EXTREME_RETURN)
    return pd.Series(flags, index=df.index, dtype=object)


def _missing_sessions(
    df: pd.DataFrame, sessions: pd.DatetimeIndex, max_listed: int = 10
) -> list[ValidationIssue]:
    """Sessions inside each ticker's observed date range that have no row.

    Only the span between a ticker's first and last row is checked: dates before a
    listing or after the batch end are not "missing".
    """
    issues = []
    for ticker, dates in df.groupby("ticker", sort=False)["trade_date"]:
        span = sessions[(sessions >= dates.min()) & (sessions <= dates.max())]
        missing = span.difference(pd.DatetimeIndex(dates))
        if len(missing):
            listed = ", ".join(d.date().isoformat() for d in missing[:max_listed])
            more = f" (+{len(missing) - max_listed} more)" if len(missing) > max_listed else ""
            issues.append(
                ValidationIssue(
                    str(ticker),
                    "warning",
                    MISSING_SESSIONS,
                    f"{len(missing)} exchange session(s) missing: {listed}{more}",
                    missing[0].date(),
                )
            )
    return issues


def validate_prices(
    df: pd.DataFrame,
    *,
    sessions: pd.DatetimeIndex,
    today: date,
    extreme_return_threshold: float,
) -> ValidationResult:
    """Validate a normalized price frame (see :func:`normalize_prices`).

    ``sessions`` are the exchange sessions covering the batch; ``today`` is the
    current date, after which no observation may exist.
    """
    issues: list[ValidationIssue] = []
    if df.empty:
        empty = df.assign(quality_flags=pd.Series(dtype=object))
        return ValidationResult(empty, df.assign(reason=pd.Series(dtype=object)), issues)

    df, rejected_dupes = _dedupe(df, issues)
    reasons = _reject_reasons(df, today)
    rejected = pd.concat(
        [rejected_dupes, df.loc[reasons != ""].assign(reason=reasons[reasons != ""])],
        ignore_index=True,
    )
    valid = df.loc[reasons == ""].copy()
    valid["quality_flags"] = _flags(valid, sessions, extreme_return_threshold)
    issues.extend(_missing_sessions(valid, sessions))

    for row in rejected.itertuples():
        issues.append(
            ValidationIssue(
                row.ticker,
                "error",
                row.reason,
                "row rejected by validation",
                row.trade_date.date(),
            )
        )
    for row in valid.loc[valid["quality_flags"].map(bool)].itertuples():
        issues.append(
            ValidationIssue(
                row.ticker,
                "warning",
                "flagged",
                ", ".join(row.quality_flags),
                row.trade_date.date(),
            )
        )
    return ValidationResult(valid.reset_index(drop=True), rejected, issues)
