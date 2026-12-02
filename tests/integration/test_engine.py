import pytest
from sqlalchemy import delete, func, select

from alphalens.database.engine import session_scope
from alphalens.database.models import Watchlist

pytestmark = pytest.mark.integration


def _count(engine, name):
    with engine.connect() as conn:
        return conn.scalar(
            select(func.count()).select_from(Watchlist).where(Watchlist.name == name)
        )


def test_session_scope_commits_on_success(migrated_engine):
    try:
        with session_scope(migrated_engine) as session:
            session.add(Watchlist(name="scope-commit"))
        assert _count(migrated_engine, "scope-commit") == 1
    finally:
        with migrated_engine.begin() as conn:
            conn.execute(delete(Watchlist).where(Watchlist.name == "scope-commit"))


def test_session_scope_rolls_back_on_error(migrated_engine):
    with pytest.raises(RuntimeError), session_scope(migrated_engine) as session:
        session.add(Watchlist(name="scope-rollback"))
        session.flush()
        raise RuntimeError("simulated failure mid-transaction")
    assert _count(migrated_engine, "scope-rollback") == 0
