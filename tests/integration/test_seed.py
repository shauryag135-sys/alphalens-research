from datetime import date

import pytest
from sqlalchemy import func, select

from alphalens.config import UniverseConfig, load_universe
from alphalens.database.models import Equity, Universe, UniverseMember
from alphalens.database.repositories.equities import sync_universe_config

pytestmark = pytest.mark.integration

START = date(2016, 1, 1)


def _count(session, model, *where):
    return session.scalar(select(func.count()).select_from(model).where(*where))


def test_seed_loads_universe_and_is_idempotent(db_session):
    universe = load_universe()
    first = sync_universe_config(db_session, universe, START)
    assert first.equities_upserted == 54
    assert first.members_added == 54

    second = sync_universe_config(db_session, universe, START)
    assert second.members_added == 0
    assert second.members_closed == 0
    assert _count(db_session, Equity) == 54
    assert _count(db_session, Equity, Equity.asset_type == "etf") == 4
    assert _count(db_session, UniverseMember) == 54


def test_removed_equity_membership_is_closed_not_deleted(db_session):
    def cfg(tickers):
        return UniverseConfig(
            name="small",
            equities=[{"ticker": t, "company_name": t, "sector": "X"} for t in tickers],
        )

    sync_universe_config(db_session, cfg(["AAA", "BBB"]), START)
    result = sync_universe_config(db_session, cfg(["AAA"]), date(2024, 1, 1))
    assert result.members_closed == 1

    uid = db_session.scalar(select(Universe.universe_id).where(Universe.name == "small"))
    rows = db_session.execute(
        select(Equity.ticker, UniverseMember.effective_end)
        .join(Equity, Equity.equity_id == UniverseMember.equity_id)
        .where(UniverseMember.universe_id == uid)
        .order_by(Equity.ticker)
    ).all()
    assert rows == [("AAA", None), ("BBB", date(2024, 1, 1))]
