"""Equity and universe reference data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphalens.config import UniverseConfig
from alphalens.database.models import Equity, Universe, UniverseMember


@dataclass(frozen=True)
class SyncResult:
    equities_upserted: int
    members_added: int
    members_closed: int


def upsert_equities(session: Session, rows: list[dict]) -> dict[str, int]:
    """Insert or update equities by ticker. Returns ``{ticker: equity_id}``."""
    if not rows:
        return {}
    stmt = insert(Equity).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Equity.ticker],
        set_={
            "company_name": stmt.excluded.company_name,
            "sector": stmt.excluded.sector,
            "asset_type": stmt.excluded.asset_type,
            "is_active": stmt.excluded.is_active,
            "updated_at": stmt.excluded.updated_at,
        },
    ).returning(Equity.ticker, Equity.equity_id)
    return {ticker: equity_id for ticker, equity_id in session.execute(stmt)}


def get_or_create_universe(session: Session, name: str, description: str = "") -> int:
    stmt = (
        insert(Universe)
        .values(name=name, description=description)
        .on_conflict_do_update(index_elements=[Universe.name], set_={"description": description})
        .returning(Universe.universe_id)
    )
    return session.execute(stmt).scalar_one()


def sync_universe_members(
    session: Session, universe_id: int, equity_ids: set[int], as_of: date
) -> tuple[int, int]:
    """Make the open memberships of a universe equal ``equity_ids`` as of ``as_of``.

    Equities no longer configured get their open membership closed (``effective_end
    = as_of``) rather than deleted, preserving history. Returns ``(added, closed)``.
    """
    open_rows = session.execute(
        select(UniverseMember).where(
            UniverseMember.universe_id == universe_id, UniverseMember.effective_end.is_(None)
        )
    ).scalars()
    current = {m.equity_id: m for m in open_rows}

    closed = 0
    for equity_id, member in current.items():
        if equity_id not in equity_ids and as_of > member.effective_start:
            member.effective_end = as_of
            closed += 1

    to_add = equity_ids - current.keys()
    for equity_id in sorted(to_add):
        session.add(
            UniverseMember(universe_id=universe_id, equity_id=equity_id, effective_start=as_of)
        )
    session.flush()
    return len(to_add), closed


def sync_universe_config(
    session: Session, universe: UniverseConfig, effective_start: date
) -> SyncResult:
    """Load a universe config (equities + benchmarks) into the reference tables.

    Idempotent: running it twice with the same config changes nothing.
    """
    now = func.now()
    rows = [
        {
            "ticker": e.ticker,
            "company_name": e.company_name,
            "sector": e.sector,
            "asset_type": "equity",
            "is_active": True,
            "updated_at": now,
        }
        for e in universe.equities
    ] + [
        {
            "ticker": b.ticker,
            "company_name": b.company_name,
            "sector": None,
            "asset_type": "etf",
            "is_active": True,
            "updated_at": now,
        }
        for b in universe.benchmarks
    ]
    ids = upsert_equities(session, rows)

    equity_universe = get_or_create_universe(session, universe.name, universe.description)
    added, closed = sync_universe_members(
        session, equity_universe, {ids[t] for t in universe.tickers}, effective_start
    )
    bench_universe = get_or_create_universe(session, "benchmarks", "Benchmark ETFs")
    b_added, b_closed = sync_universe_members(
        session, bench_universe, {ids[t] for t in universe.benchmark_tickers}, effective_start
    )
    return SyncResult(len(ids), added + b_added, closed + b_closed)
