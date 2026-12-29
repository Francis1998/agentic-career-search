"""Alembic migration a7e3d9b5c041: saved search tables upgrade and downgrade."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy import text

from alembic import command
from autoapply_agent.db.base import Base
from tests.integration.test_applications_migration import _schema
from tests.integration.test_jobs_schema_indexes import _alembic_config

TABLES = {"saved_searches", "saved_search_seen"}
REVISION = "a7e3d9b5c041"
PREVIOUS_HEAD = "b8d4f6a2c913"


def test_upgrade_matches_the_models_and_downgrade_drops_only_the_new_tables(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'saved.db'}"
    config = _alembic_config(database_url)
    command.upgrade(config, PREVIOUS_HEAD)
    before = _schema(database_url)

    command.upgrade(config, "head")

    assert ScriptDirectory.from_config(config).get_heads() == [REVISION]
    assert set(_schema(database_url)) - set(before) == TABLES
    engine = create_sync_engine(database_url)
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        ddl = connection.scalar(
            text("SELECT sql FROM sqlite_master WHERE name = 'saved_searches'"),
        )
    engine.dispose()
    assert [entry for entry in diff if any(table in str(entry) for table in TABLES)] == []
    assert "AUTOINCREMENT" in str(ddl)

    command.downgrade(config, PREVIOUS_HEAD)
    assert _schema(database_url) == before
    command.upgrade(config, "head")
    assert set(_schema(database_url)) - set(before) == TABLES


@pytest.mark.parametrize("stamp", ["87de9ef55524", PREVIOUS_HEAD])
def test_a_database_created_by_the_app_can_be_upgraded(tmp_path: Path, stamp: str) -> None:
    database_url = f"sqlite:///{tmp_path / 'app.db'}"
    engine = create_sync_engine(database_url)
    Base.metadata.create_all(engine)
    engine.dispose()
    config = _alembic_config(database_url)

    command.stamp(config, stamp)
    command.upgrade(config, "head")

    assert set(_schema(database_url)) >= TABLES
