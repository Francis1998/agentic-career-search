"""Alembic migration c9e1b7d4a628: the board list tables upgrade and downgrade."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine as create_sync_engine

from alembic import command
from autoapply_agent.db.base import Base
from tests.integration.test_applications_migration import _schema
from tests.integration.test_jobs_schema_indexes import _alembic_config

REVISION = "c9e1b7d4a628"
PREVIOUS_HEAD = "a7e3d9b5c041"
TABLES = {"source_reads", "listed_postings", "posting_sightings"}


def test_upgrade_matches_the_models_and_downgrade_restores_the_schema(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'reads.db'}"
    config = _alembic_config(database_url)
    command.upgrade(config, PREVIOUS_HEAD)
    before = _schema(database_url)

    command.upgrade(config, REVISION)

    assert len(ScriptDirectory.from_config(config).get_heads()) == 1
    assert set(_schema(database_url)) - set(before) == TABLES
    engine = create_sync_engine(database_url)
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    engine.dispose()
    assert [entry for entry in map(str, diff) if any(table in entry for table in TABLES)] == []

    command.downgrade(config, PREVIOUS_HEAD)
    assert _schema(database_url) == before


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
