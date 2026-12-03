"""Data coverage and health metrics, computed from stored records (never hardcoded)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlalchemy.orm import Session

from alphalens.data.calendar import trading_sessions
from alphalens.database.repositories.prices import coverage_by_equity


@dataclass(frozen=True)
class DataHealth:
    as_of: date
    instruments: int
    instruments_with_data: int
    observations: int
    expected_observations: int
    coverage: float  # observations / expected over each ticker's own span
    tickers_requiring_review: list[str]
    by_ticker: pd.DataFrame
    by_sector: pd.DataFrame


def data_health(
    session: Session,
    as_of: date,
    *,
    calendar: str = "XNYS",
    min_coverage: float = 0.99,
) -> DataHealth:
    """Coverage of stored prices against the exchange calendar.

    For each ticker, "expected" counts exchange sessions from its first stored date to
    ``as_of`` (the last completed session). A ticker needs review if it has no data,
    coverage below ``min_coverage``, rows missing an adjusted close, or a last stored
    date before ``as_of`` (stale).
    """
    df = coverage_by_equity(session)
    expected, review = [], []
    for row in df.itertuples():
        if row.first_date is None:
            expected.append(0)
            review.append(True)
            continue
        n = len(trading_sessions(row.first_date, as_of, calendar))
        expected.append(n)
        review.append(
            row.observations / n < min_coverage or row.missing_adjusted > 0 or row.last_date < as_of
        )
    df["expected"] = expected
    df["coverage"] = (df["observations"] / df["expected"].where(df["expected"] > 0)).fillna(0.0)
    df["needs_review"] = review

    stocks = df.loc[df["asset_type"] == "equity"]
    by_sector = (
        stocks.groupby("sector", as_index=False)[["observations", "expected"]]
        .sum()
        .assign(coverage=lambda d: d["observations"] / d["expected"].where(d["expected"] > 0))
        .sort_values("sector")
        .reset_index(drop=True)
    )
    total_obs = int(df["observations"].sum())
    total_exp = int(df["expected"].sum())
    return DataHealth(
        as_of=as_of,
        instruments=len(df),
        instruments_with_data=int((df["observations"] > 0).sum()),
        observations=total_obs,
        expected_observations=total_exp,
        coverage=total_obs / total_exp if total_exp else 0.0,
        tickers_requiring_review=df.loc[df["needs_review"], "ticker"].tolist(),
        by_ticker=df,
        by_sector=by_sector,
    )
