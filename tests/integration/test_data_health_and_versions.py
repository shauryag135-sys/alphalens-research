from datetime import UTC, date, datetime

import pytest
from sqlalchemy import text, update

from alphalens.config import AppConfig, UniverseConfig
from alphalens.data.ingestion import IngestionPipeline
from alphalens.data.quality import data_health
from alphalens.database.engine import session_scope
from alphalens.database.models import DailyPrice
from alphalens.database.repositories.datasets import create_dataset_version, price_checksum
from alphalens.database.repositories.equities import sync_universe_config

pytestmark = pytest.mark.integration

CONFIG = AppConfig.model_validate({"ingestion": {"start_date": "2024-01-02"}})
NOW = datetime(2024, 3, 28, 21, 0, tzinfo=UTC)


@pytest.fixture
def loaded_db(migrated_engine, fake_provider_cls, price_factory):
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE daily_prices, ingestion_errors, ingestion_runs, dataset_versions, "
                "universe_members, universes, equities RESTART IDENTITY CASCADE"
            )
        )
    universe = UniverseConfig(
        name="t",
        equities=[
            {"ticker": "AAA", "company_name": "A", "sector": "Tech"},
            {"ticker": "BBB", "company_name": "B", "sector": "Energy"},
            {"ticker": "CCC", "company_name": "C", "sector": "Energy"},
        ],
    )
    with session_scope(migrated_engine) as s:
        sync_universe_config(s, universe, date(2024, 1, 2))
    bbb = price_factory("BBB", seed=1).drop(index=[20, 21])  # two missing sessions
    provider = fake_provider_cls({"AAA": price_factory("AAA"), "BBB": bbb})  # CCC: no data
    IngestionPipeline(
        provider, migrated_engine, CONFIG, clock=lambda: NOW, sleep=lambda _: None
    ).run("full")
    return migrated_engine


def test_data_health_is_computed_from_records(loaded_db):
    with session_scope(loaded_db) as s:
        h = data_health(s, date(2024, 3, 28))
    assert h.instruments == 3
    assert h.instruments_with_data == 2
    assert h.observations == 61 + 59
    assert h.expected_observations == 61 + 61
    assert h.coverage == pytest.approx(120 / 122)
    # BBB is below 99% coverage; CCC has no data at all.
    assert h.tickers_requiring_review == ["BBB", "CCC"]
    sectors = h.by_sector.set_index("sector")["coverage"]
    assert sectors["Tech"] == pytest.approx(1.0)
    assert sectors["Energy"] == pytest.approx(59 / 61)


def test_stale_ticker_needs_review(loaded_db):
    with session_scope(loaded_db) as s:
        h = data_health(s, date(2024, 4, 5))  # a week after the last stored session
    assert "AAA" in h.tickers_requiring_review


def test_dataset_version_checksum_is_stable_and_detects_changes(loaded_db):
    with session_scope(loaded_db) as s:
        v1 = create_dataset_version(s, "first")
        v1_id, v1_sum = v1.dataset_version_id, v1.checksum
        assert (v1.row_count, v1.ticker_count) == (120, 2)
        assert (v1.start_date, v1.end_date) == (date(2024, 1, 2), date(2024, 3, 28))
    with session_scope(loaded_db) as s:
        # Unchanged data: the existing version is returned, not a duplicate.
        assert create_dataset_version(s, "again").dataset_version_id == v1_id
        s.execute(
            update(DailyPrice)
            .where(DailyPrice.trade_date == date(2024, 2, 1))
            .values(volume=DailyPrice.volume + 1)
        )
    with session_scope(loaded_db) as s:
        assert price_checksum(s)[0] != v1_sum
        assert create_dataset_version(s, "changed").dataset_version_id != v1_id
