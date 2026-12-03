"""Daily price storage and coverage queries."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlalchemy import func, literal_column, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphalens.database.models import DailyPrice, Equity

# 14 bound parameters per row; PostgreSQL allows 65,535 per statement.
_CHUNK_ROWS = 2_000

_COLUMN_MAP = {
    "open": "open_price",
    "high": "high_price",
    "low": "low_price",
    "close": "close_price",
    "adjusted_close": "adjusted_close",
    "volume": "volume",
    "dividend": "dividend",
    "split_ratio": "split_ratio",
    "quality_flags": "quality_flags",
    "source": "data_source",
}
_UPDATABLE = [
    "open_price",
    "high_price",
    "low_price",
    "close_price",
    "adjusted_close",
    "volume",
    "dividend",
    "split_ratio",
    "quality_flags",
    "data_source",
]


@dataclass(frozen=True)
class UpsertCounts:
    inserted: int
    updated: int
    unchanged: int


@dataclass(frozen=True)
class Coverage:
    first_date: date
    last_date: date
    observations: int


def _none_if_nan(value):
    if value is None or value is pd.NA:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _to_rows(df: pd.DataFrame, equity_id: int, run_id: str | None) -> list[dict]:
    rows = []
    for rec in df.to_dict("records"):
        row = {
            "equity_id": equity_id,
            "trade_date": rec["trade_date"].date(),
            "ingestion_run_id": run_id,
        }
        for src, dst in _COLUMN_MAP.items():
            value = _none_if_nan(rec[src])
            if dst == "volume" and value is not None:
                value = int(value)
            if dst == "quality_flags":
                value = list(value or [])
            row[dst] = value
        rows.append(row)
    return rows


def upsert_prices(
    session: Session, equity_id: int, df: pd.DataFrame, run_id: str | None = None
) -> UpsertCounts:
    """Insert new sessions and overwrite sessions whose values changed.

    Rows whose stored values are identical are left untouched (not rewritten), so a
    re-run of the same download reports everything as unchanged.
    """
    rows = _to_rows(df, equity_id, run_id)
    inserted = updated = 0
    for i in range(0, len(rows), _CHUNK_ROWS):
        chunk = rows[i : i + _CHUNK_ROWS]
        stmt = insert(DailyPrice).values(chunk)
        excluded = stmt.excluded
        changed = or_(
            *[getattr(DailyPrice, c).is_distinct_from(getattr(excluded, c)) for c in _UPDATABLE]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[DailyPrice.equity_id, DailyPrice.trade_date],
            set_={
                **{c: getattr(excluded, c) for c in _UPDATABLE},
                "ingestion_run_id": excluded.ingestion_run_id,
                "ingested_at": func.now(),
            },
            where=changed,
        ).returning(literal_column("(xmax = 0)").label("was_inserted"))
        # Only inserted or actually-updated rows are returned.
        for (was_inserted,) in session.execute(stmt):
            if was_inserted:
                inserted += 1
            else:
                updated += 1
    return UpsertCounts(inserted, updated, len(rows) - inserted - updated)


def get_equity_ids(session: Session, tickers: list[str] | None = None) -> dict[str, int]:
    """``{ticker: equity_id}`` for active instruments (optionally restricted)."""
    stmt = select(Equity.ticker, Equity.equity_id).where(Equity.is_active.is_(True))
    if tickers is not None:
        stmt = stmt.where(Equity.ticker.in_(tickers))
    return {t: eid for t, eid in session.execute(stmt.order_by(Equity.ticker))}


def get_coverage(session: Session) -> dict[int, Coverage]:
    """First/last stored session and row count per equity."""
    stmt = select(
        DailyPrice.equity_id,
        func.min(DailyPrice.trade_date),
        func.max(DailyPrice.trade_date),
        func.count(),
    ).group_by(DailyPrice.equity_id)
    return {eid: Coverage(lo, hi, n) for eid, lo, hi, n in session.execute(stmt)}


def get_stored_closes(session: Session, equity_id: int, start: date, end: date) -> pd.DataFrame:
    """Stored ``close`` and ``adjusted_close`` in ``[start, end]``, indexed by date."""
    stmt = select(DailyPrice.trade_date, DailyPrice.close_price, DailyPrice.adjusted_close).where(
        DailyPrice.equity_id == equity_id, DailyPrice.trade_date.between(start, end)
    )
    rows = session.execute(stmt).all()
    return pd.DataFrame(
        {"close": [r[1] for r in rows], "adjusted_close": [r[2] for r in rows]},
        index=pd.DatetimeIndex([pd.Timestamp(r[0]) for r in rows]),
        dtype="float64",
    )


def get_prices(
    session: Session,
    tickers: list[str] | None = None,
    start: date | None = None,
    end: date | None = None,
) -> pd.DataFrame:
    """Stored daily prices in canonical column names, sorted by ticker and date."""
    stmt = (
        select(
            Equity.ticker,
            DailyPrice.trade_date,
            DailyPrice.open_price.label("open"),
            DailyPrice.high_price.label("high"),
            DailyPrice.low_price.label("low"),
            DailyPrice.close_price.label("close"),
            DailyPrice.adjusted_close,
            DailyPrice.volume,
            DailyPrice.dividend,
            DailyPrice.split_ratio,
            DailyPrice.data_source.label("source"),
            DailyPrice.quality_flags,
        )
        .join(Equity, Equity.equity_id == DailyPrice.equity_id)
        .order_by(Equity.ticker, DailyPrice.trade_date)
    )
    if tickers is not None:
        stmt = stmt.where(Equity.ticker.in_(tickers))
    if start is not None:
        stmt = stmt.where(DailyPrice.trade_date >= start)
    if end is not None:
        stmt = stmt.where(DailyPrice.trade_date <= end)
    df = pd.DataFrame(session.execute(stmt).mappings().all())
    if not df.empty:
        df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df


def coverage_by_equity(session: Session) -> pd.DataFrame:
    """Per-equity stored coverage and flagged-row counts (all instruments, even empty)."""
    stmt = (
        select(
            Equity.ticker,
            Equity.sector,
            Equity.asset_type,
            func.min(DailyPrice.trade_date).label("first_date"),
            func.max(DailyPrice.trade_date).label("last_date"),
            func.count(DailyPrice.trade_date).label("observations"),
            func.count(DailyPrice.trade_date)
            .filter(func.cardinality(DailyPrice.quality_flags) > 0)
            .label("flagged_rows"),
            func.count(DailyPrice.trade_date)
            .filter(DailyPrice.adjusted_close.is_(None))
            .label("missing_adjusted"),
        )
        .select_from(Equity)
        .outerjoin(DailyPrice, DailyPrice.equity_id == Equity.equity_id)
        .where(Equity.is_active.is_(True))
        .group_by(Equity.ticker, Equity.sector, Equity.asset_type)
        .order_by(Equity.ticker)
    )
    return pd.DataFrame(session.execute(stmt).mappings().all())
