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


# --------------------------------------------------------------------------- market data fakes

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from alphalens.data.calendar import trading_sessions  # noqa: E402
from alphalens.data.providers.base import (  # noqa: E402
    PRICE_COLUMNS,
    EmptyResponseError,
    MarketDataProvider,
    ProviderError,
)


def make_prices(
    ticker: str,
    start: str = "2024-01-02",
    end: str = "2024-03-28",
    *,
    seed: int = 0,
    adj_factor: float = 1.0,
    start_price: float = 100.0,
) -> pd.DataFrame:
    """Deterministic, internally consistent synthetic daily bars on real XNYS sessions.

    ``adjusted_close = close * adj_factor`` models a constant dividend adjustment.
    """
    sessions = trading_sessions(pd.Timestamp(start).date(), pd.Timestamp(end).date())
    rng = np.random.default_rng(seed)
    close = start_price * np.cumprod(1 + rng.normal(0.0005, 0.01, len(sessions)))
    open_ = close * (1 + rng.normal(0, 0.003, len(sessions)))
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.01, len(sessions)))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.01, len(sessions)))
    return pd.DataFrame(
        {
            "ticker": ticker,
            "trade_date": sessions,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "adjusted_close": close * adj_factor,
            "volume": rng.integers(1_000_000, 5_000_000, len(sessions)).astype("float64"),
            "dividend": 0.0,
            "split_ratio": np.nan,
            "source": "fake",
        }
    ).loc[:, list(PRICE_COLUMNS)]


class FakeProvider(MarketDataProvider):
    """In-memory provider with failure injection. Records every request."""

    name = "fake"

    def __init__(self, data: dict[str, pd.DataFrame]):
        self.data = dict(data)
        self.calls: list[tuple[str, object, object]] = []
        self.fail_times: dict[str, int] = {}
        self.always_fail: set[str] = set()

    def fetch_prices(self, ticker, start, end):
        self.calls.append((ticker, start, end))
        if ticker in self.always_fail:
            raise ProviderError(f"{ticker}: simulated outage")
        if self.fail_times.get(ticker, 0) > 0:
            self.fail_times[ticker] -= 1
            raise ProviderError(f"{ticker}: simulated transient error")
        df = self.data.get(ticker)
        if df is None:
            raise EmptyResponseError(f"{ticker}: no data")
        window = df[
            (df["trade_date"] >= pd.Timestamp(start)) & (df["trade_date"] <= pd.Timestamp(end))
        ]
        if window.empty:
            raise EmptyResponseError(f"{ticker}: no rows in window")
        return window.copy()

    def fetch_corporate_actions(self, ticker):
        return pd.DataFrame(columns=["ticker", "action_date", "dividend", "split_ratio"])


@pytest.fixture
def price_factory():
    return make_prices


@pytest.fixture
def fake_provider_cls():
    return FakeProvider
