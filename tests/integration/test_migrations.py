"""The schema must be reproducible from migrations alone and match the ORM models."""

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from alphalens.database.models import Base

pytestmark = pytest.mark.integration


def test_upgrade_head_creates_every_model_table(migrated_engine):
    tables = set(inspect(migrated_engine).get_table_names())
    assert set(Base.metadata.tables) <= tables


def test_migrations_match_models_no_drift(migrated_engine):
    with migrated_engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"models and migrations have drifted: {diff}"


def test_downgrade_and_reupgrade_roundtrip(migrated_engine, alembic_cfg):
    command.downgrade(alembic_cfg, "base")
    assert set(inspect(migrated_engine).get_table_names()) <= {"alembic_version"}
    command.upgrade(alembic_cfg, "head")
    assert set(Base.metadata.tables) <= set(inspect(migrated_engine).get_table_names())
