"""Dataset versions: checksummed snapshots of the stored price data."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphalens.database.models import DailyPrice, DatasetVersion, Equity
from alphalens.ids import new_run_id

_HASHED = (
    Equity.ticker,
    DailyPrice.trade_date,
    DailyPrice.open_price,
    DailyPrice.high_price,
    DailyPrice.low_price,
    DailyPrice.close_price,
    DailyPrice.adjusted_close,
    DailyPrice.volume,
    DailyPrice.dividend,
    DailyPrice.split_ratio,
)


def price_checksum(session: Session) -> tuple[str, int, int, object, object]:
    """SHA-256 over every stored price row in a fixed order and textual format.

    Returns ``(checksum, rows, tickers, first_date, last_date)``. Floats are hashed via
    ``repr``, which round-trips exactly, so any change to any stored value changes the
    checksum.
    """
    digest = hashlib.sha256()
    rows = 0
    tickers: set[str] = set()
    first = last = None
    stmt = (
        select(*_HASHED)
        .join(Equity, Equity.equity_id == DailyPrice.equity_id)
        .order_by(Equity.ticker, DailyPrice.trade_date)
        .execution_options(yield_per=10_000)
    )
    for row in session.execute(stmt):
        digest.update(("|".join(repr(v) for v in row) + "\n").encode())
        rows += 1
        tickers.add(row[0])
        d = row[1]
        first = d if first is None or d < first else first
        last = d if last is None or d > last else last
    return digest.hexdigest(), rows, len(tickers), first, last


def create_dataset_version(
    session: Session, description: str | None = None, source: str = "yfinance"
) -> DatasetVersion:
    """Snapshot the current price table. Returns the existing version if the data is
    byte-identical to an earlier snapshot."""
    checksum, rows, tickers, first, last = price_checksum(session)
    if rows == 0:
        raise ValueError("cannot version an empty price table")
    existing = session.scalar(select(DatasetVersion).where(DatasetVersion.checksum == checksum))
    if existing is not None:
        return existing
    version = DatasetVersion(
        dataset_version_id=new_run_id("ds", datetime.now(UTC)),
        description=description,
        source=source,
        start_date=first,
        end_date=last,
        row_count=rows,
        ticker_count=tickers,
        checksum=checksum,
    )
    session.add(version)
    session.flush()
    return version


def latest_dataset_version(session: Session) -> DatasetVersion | None:
    return session.scalar(
        select(DatasetVersion).order_by(DatasetVersion.created_at.desc()).limit(1)
    )


def count_versions(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(DatasetVersion)) or 0
