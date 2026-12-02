"""Shared fixtures.

Integration tests run against the database named by ``TEST_DATABASE_URL``. The schema
there is dropped and rebuilt from Alembic migrations, so never point it at real data.
If the variable is unset or the server is unreachable, integration tests are skipped.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from alphalens.config import PROJECT_ROOT

TEST_DB_ENV = "TEST_DATABASE_URL"


def _alembic_config(url: str) -> Config:
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture(scope="session")
def test_db_url() -> str:
    url = os.environ.get(TEST_DB_ENV)
    if not url:
        pytest.skip(f"{TEST_DB_ENV} not set; skipping database integration tests")
    if "test" not in url.rsplit("/", 1)[-1]:
        pytest.fail(f"{TEST_DB_ENV} database name must contain 'test' (safety guard)")
    return url


@pytest.fixture(scope="session")
def alembic_cfg(test_db_url: str) -> Config:
    return _alembic_config(test_db_url)


@pytest.fixture(scope="session")
def migrated_engine(test_db_url: str, alembic_cfg: Config) -> Iterator[Engine]:
    """Engine for a database rebuilt from scratch with ``alembic upgrade head``."""
    engine = create_engine(test_db_url, future=True)
    try:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"test database unreachable: {exc}")
    command.upgrade(alembic_cfg, "head")
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(migrated_engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back after each test."""
    connection = migrated_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
