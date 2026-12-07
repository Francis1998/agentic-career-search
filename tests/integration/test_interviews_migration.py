"""Alembic migration b8d4f6a2c913: interview and contact tables upgrade and downgrade."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from alembic import command
from autoapply_agent.db.base import Base
from autoapply_agent.db.models import (
    Application,
    ApplicationEvent,
    Contact,
    Interview,
    Job,
    Run,
)
from autoapply_agent.db.session import create_engine
from tests.integration.test_applications_migration import _schema
from tests.integration.test_jobs_schema_indexes import _alembic_config

TABLES = {"contacts", "application_contacts", "interviews", "interview_interviewers"}
REVISION = "b8d4f6a2c913"
PREVIOUS_HEAD = "f5c8a2d71b39"
PRE_INTERVIEW_EVENT_TYPES = {
    "tracked",
    "stage_changed",
    "updated",
    "note_added",
    "archived",
    "unarchived",
}
"""Timeline event types the code before this migration can parse."""


def _diff(database_url: str) -> list[object]:
    """Autogenerate differences between the database and the models for the new tables."""

    engine = create_sync_engine(database_url)
    try:
        with engine.connect() as connection:
            diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    finally:
        engine.dispose()
    return [entry for entry in diff if any(table in str(entry) for table in TABLES)]


def _constraints(database_url: str, table: str) -> set[str]:
    """Index and unique-constraint names of ``table``."""

    engine = create_sync_engine(database_url)
    try:
        inspector = inspect(engine)
        return {str(item["name"]) for item in inspector.get_indexes(table)} | {
            str(item["name"]) for item in inspector.get_unique_constraints(table)
        }
    finally:
        engine.dispose()


def _autoincrement_tables(database_url: str) -> set[str]:
    """New tables whose SQLite definition uses ``AUTOINCREMENT`` (ids never reused)."""

    engine = create_sync_engine(database_url)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text("SELECT name, sql FROM sqlite_master WHERE type = 'table'")
            ).all()
    finally:
        engine.dispose()
    return {str(name) for name, sql in rows if name in TABLES and "AUTOINCREMENT" in str(sql)}


def test_the_migration_follows_run_schedules_with_a_single_head(tmp_path: Path) -> None:
    script = ScriptDirectory.from_config(_alembic_config(f"sqlite:///{tmp_path / 'heads.db'}"))

    assert len(script.get_heads()) == 1
    revision = script.get_revision(REVISION)
    assert revision is not None
    assert revision.down_revision == PREVIOUS_HEAD


def test_upgrade_creates_the_tables_matching_the_models(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'interviews.db'}"

    command.upgrade(_alembic_config(database_url), "head")

    schema = _schema(database_url)
    assert TABLES <= set(schema)
    assert {"name", "title", "company", "email", "phone", "profile_url", "notes", "tags"} <= (
        schema["contacts"]
    )
    assert {"application_id", "contact_id", "relationship", "note"} <= schema[
        "application_contacts"
    ]
    assert {
        "application_id",
        "round",
        "kind",
        "starts_at",
        "timezone",
        "duration_minutes",
        "location",
        "meeting_url",
        "status",
        "outcome",
        "notes",
        "sequence",
    } <= schema["interviews"]
    assert {"interview_id", "contact_id"} <= schema["interview_interviewers"]
    assert "uq_application_contacts_application_contact" in _constraints(
        database_url, "application_contacts"
    )
    assert {"ix_interviews_starts_at", "ix_interviews_application_id_starts_at"} <= (
        _constraints(database_url, "interviews")
    )
    assert _diff(database_url) == []
    assert _autoincrement_tables(database_url) == {"contacts", "interviews"}


def test_downgrade_drops_only_the_new_tables_and_upgrade_is_repeatable(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'interviews.db'}"
    config = _alembic_config(database_url)
    command.upgrade(config, "head")

    command.downgrade(config, PREVIOUS_HEAD)
    downgraded = _schema(database_url)
    command.upgrade(config, "head")

    assert not TABLES & set(downgraded)
    assert {"applications", "application_events", "run_schedules", "jobs"} <= set(downgraded)
    assert TABLES <= set(_schema(database_url))
    assert _diff(database_url) == []


async def test_app_created_database_upgrades_after_stamping_the_baseline(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    engine = create_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()
    config = _alembic_config(f"sqlite:///{db_path}")

    command.stamp(config, "87de9ef55524")
    command.upgrade(config, "head")

    assert _diff(f"sqlite:///{db_path}") == []
    assert _autoincrement_tables(f"sqlite:///{db_path}") == {"contacts", "interviews"}


def test_downgrade_keeps_interview_and_contact_events_readable_by_older_code(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'interviews.db'}"
    config = _alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_sync_engine(database_url)
    with Session(engine) as session, session.begin():
        session.add(Run(id="run-a", status="completed"))
        session.add(
            Job(
                run_id="run-a",
                title="Engineer",
                url="https://example.com/1",
                score=0.5,
                plan_steps=[],
            )
        )
        session.flush()
        session.add(Application(job_id=1, stage="interview"))
        session.flush()
        for sequence, event_type, changes in (
            (1, "tracked", {"job_id": 1}),
            (
                2,
                "contact_linked",
                {"contact_id": 1, "name": "Sam Lee", "relationship": "recruiter"},
            ),
            (3, "interview_scheduled", {"interview_id": 1, "round": 1, "kind": "phone"}),
            (4, "stage_changed", None),
        ):
            session.add(
                ApplicationEvent(
                    application_id=1, sequence=sequence, event_type=event_type, changes=changes
                )
            )
    engine.dispose()

    command.downgrade(config, PREVIOUS_HEAD)

    engine = create_sync_engine(database_url)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT sequence, event_type, note, changes FROM application_events "
                    "ORDER BY sequence"
                )
            ).all()
    finally:
        engine.dispose()
    assert [(row[0], row[1], row[2]) for row in rows] == [
        (1, "tracked", None),
        (2, "note_added", "contact_linked"),
        (3, "note_added", "interview_scheduled"),
        (4, "stage_changed", None),
    ]
    assert json.loads(rows[2][3]) == {"interview_id": 1, "round": 1, "kind": "phone"}
    assert {row[1] for row in rows} <= PRE_INTERVIEW_EVENT_TYPES


def test_ids_stay_unique_across_a_downgrade_and_a_new_upgrade(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'interviews.db'}"
    config = _alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_sync_engine(database_url)
    with Session(engine) as session, session.begin():
        session.add(Run(id="run-a", status="completed"))
        session.add(
            Job(
                run_id="run-a",
                title="Engineer",
                url="https://example.com/1",
                score=0.5,
                plan_steps=[],
            )
        )
        session.flush()
        session.add(Application(job_id=1, stage="interview"))
        session.flush()
        session.add_all(Contact(name=name) for name in ("Sam Lee", "Ana Ruiz"))
        session.add_all(
            Interview(
                application_id=1,
                round=1,
                kind="phone",
                starts_at=datetime(2026, 12, day, 17, 0, tzinfo=UTC),
                timezone="UTC",
                duration_minutes=30,
            )
            for day in (1, 2, 3)
        )
        session.flush()
        events = [("contact_linked", {"contact_id": 2})] + [
            ("interview_scheduled", {"interview_id": interview_id}) for interview_id in (1, 2, 3)
        ]
        session.add_all(
            ApplicationEvent(application_id=1, sequence=n, event_type=kind, changes=changes)
            for n, (kind, changes) in enumerate(events, start=1)
        )
    engine.dispose()

    command.downgrade(config, PREVIOUS_HEAD)
    command.upgrade(config, "head")

    engine = create_sync_engine(database_url)
    try:
        with Session(engine) as session, session.begin():
            contact = Contact(name="Zoe Park")
            interview = Interview(
                application_id=1,
                round=2,
                kind="onsite",
                starts_at=datetime(2026, 12, 9, 17, 0, tzinfo=UTC),
                timezone="UTC",
                duration_minutes=60,
            )
            session.add_all([contact, interview])
            session.flush()
            assert (contact.id, interview.id) == (3, 4)
    finally:
        engine.dispose()


def test_interviewer_only_contact_ids_stay_unique_after_a_new_upgrade(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'interviews.db'}"
    config = _alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_sync_engine(database_url)
    with Session(engine) as session, session.begin():
        session.add(Run(id="run-a", status="completed"))
        session.add(
            Job(
                run_id="run-a",
                title="Engineer",
                url="https://example.com/1",
                score=0.5,
                plan_steps=[],
            )
        )
        session.flush()
        session.add(Application(job_id=1, stage="interview"))
        session.flush()
        interviewers = {"from": [3], "to": [3, 4]}
        for sequence, kind, changes in (
            (1, "interview_scheduled", {"interview_id": 1, "interviewer_contact_ids": [3]}),
            (2, "interview_updated", {"interview_id": 1, "interviewer_contact_ids": interviewers}),
        ):
            session.add(
                ApplicationEvent(
                    application_id=1, sequence=sequence, event_type=kind, changes=changes
                )
            )
    engine.dispose()

    command.downgrade(config, PREVIOUS_HEAD)
    command.upgrade(config, "head")

    engine = create_sync_engine(database_url)
    try:
        with Session(engine) as session, session.begin():
            contact = Contact(name="Zoe Park")
            session.add(contact)
            session.flush()
            assert contact.id == 5
    finally:
        engine.dispose()


def _seed_unreferenced_rows(database_url: str) -> None:
    """Three contacts and two interviews that no timeline event mentions."""

    engine = create_sync_engine(database_url)
    with Session(engine) as session, session.begin():
        session.add(Run(id="run-a", status="completed"))
        session.add(
            Job(
                run_id="run-a",
                title="Engineer",
                url="https://example.com/1",
                score=0.5,
                plan_steps=[],
            )
        )
        session.flush()
        session.add(Application(job_id=1, stage="interview"))
        session.flush()
        session.add_all(Contact(name=name) for name in ("Sam Lee", "Ana Ruiz", "Zoe Park"))
        session.add_all(
            Interview(
                application_id=1,
                round=1,
                kind="phone",
                starts_at=datetime(2026, 12, day, 17, 0, tzinfo=UTC),
                timezone="UTC",
                duration_minutes=30,
            )
            for day in (1, 2)
        )
    engine.dispose()


def _next_ids(database_url: str) -> tuple[int, int]:
    """Ids the next contact and interview receive."""

    engine = create_sync_engine(database_url)
    try:
        with Session(engine) as session, session.begin():
            contact = Contact(name="Kim Ito")
            interview = Interview(
                application_id=1,
                round=2,
                kind="onsite",
                starts_at=datetime(2026, 12, 9, 17, 0, tzinfo=UTC),
                timezone="UTC",
                duration_minutes=60,
            )
            session.add_all([contact, interview])
            session.flush()
            return contact.id, interview.id
    finally:
        engine.dispose()


def test_ids_without_timeline_events_stay_unique_after_a_new_upgrade(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'interviews.db'}"
    config = _alembic_config(database_url)
    command.upgrade(config, "head")
    _seed_unreferenced_rows(database_url)

    command.downgrade(config, PREVIOUS_HEAD)
    command.upgrade(config, "head")

    assert _next_ids(database_url) == (4, 3)


def test_ids_stay_unique_when_app_startup_recreates_the_tables_after_a_downgrade(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'interviews.db'}"
    config = _alembic_config(database_url)
    command.upgrade(config, "head")
    _seed_unreferenced_rows(database_url)
    command.downgrade(config, PREVIOUS_HEAD)

    engine = create_sync_engine(database_url)
    Base.metadata.create_all(engine)
    engine.dispose()

    assert _next_ids(database_url) == (4, 3)
