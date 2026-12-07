"""add interviews, contacts and their links to applications

Revision ID: b8d4f6a2c913
Revises: f5c8a2d71b39
Create Date: 2026-12-06 17:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "b8d4f6a2c913"
down_revision = "f5c8a2d71b39"
branch_labels = None
depends_on = None


def _timestamps() -> list[sa.Column[object]]:
    """``created_at`` / ``updated_at`` columns."""

    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    """Create ``contacts``, ``application_contacts``, ``interviews`` and ``interview_interviewers``.

    Idempotent: databases created by the app's ``create_all`` (then stamped at the
    initial revision) may already have these tables. ``contacts`` and ``interviews`` use
    SQLite ``AUTOINCREMENT`` so a deleted row's id (a calendar UID, a timeline reference)
    is never handed to a new row, also after a downgrade (see
    :func:`_restore_id_watermarks`).
    """

    op.create_table(
        "contacts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("company", sa.String(length=256), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("phone", sa.String(length=40), nullable=True),
        sa.Column("profile_url", sa.String(length=1024), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
        sqlite_autoincrement=True,
    )
    op.create_index("ix_contacts_name", "contacts", ["name"], unique=False, if_not_exists=True)
    op.create_table(
        "application_contacts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("contact_id", sa.Integer(), nullable=False),
        sa.Column("relationship", sa.String(length=24), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["application_id"], ["applications.id"]),
        sa.ForeignKeyConstraint(["contact_id"], ["contacts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "application_id", "contact_id", name="uq_application_contacts_application_contact"
        ),
        if_not_exists=True,
    )
    op.create_index(
        "ix_application_contacts_contact_id",
        "application_contacts",
        ["contact_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "interviews",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("location", sa.String(length=300), nullable=True),
        sa.Column("meeting_url", sa.String(length=1024), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["application_id"], ["applications.id"]),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
        sqlite_autoincrement=True,
    )
    op.create_index(
        "ix_interviews_starts_at", "interviews", ["starts_at"], unique=False, if_not_exists=True
    )
    op.create_index(
        "ix_interviews_application_id_starts_at",
        "interviews",
        ["application_id", "starts_at"],
        unique=False,
        if_not_exists=True,
    )
    op.create_table(
        "interview_interviewers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("interview_id", sa.Integer(), nullable=False),
        sa.Column("contact_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["contact_id"], ["contacts.id"]),
        sa.ForeignKeyConstraint(["interview_id"], ["interviews.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "interview_id", "contact_id", name="uq_interview_interviewers_interview_contact"
        ),
        if_not_exists=True,
    )
    op.create_index(
        "ix_interview_interviewers_contact_id",
        "interview_interviewers",
        ["contact_id"],
        unique=False,
        if_not_exists=True,
    )
    _restore_id_watermarks()


_EVENT_TYPES = (
    "interview_scheduled",
    "interview_updated",
    "interview_deleted",
    "contact_linked",
    "contact_updated",
    "contact_unlinked",
)
"""Timeline event types this revision introduced."""


def _ids(value: object) -> list[int]:
    """Integer ids in an event value: an id, a list of ids, or ``{from, to}`` of either."""

    if isinstance(value, bool):
        return []
    if isinstance(value, int):
        return [value]
    if isinstance(value, list):
        return [item for entry in value for item in _ids(entry)]
    if isinstance(value, dict):
        return _ids(value.get("from")) + _ids(value.get("to"))
    return []


def _restore_id_watermarks() -> None:
    """Keep the ids that existing timelines mention out of reach of new rows (SQLite).

    A downgrade drops these tables, and with them SQLite's ``AUTOINCREMENT`` counters, but
    keeps their timeline events. Seeding ``sqlite_sequence`` with the highest interview
    and contact ids those events mention (``interview_id``, ``contact_id`` and
    ``interviewer_contact_ids``) means a later upgrade never hands a new interview an old
    calendar UID or a new contact an id the timeline uses.
    """

    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    events = sa.table(
        "application_events",
        sa.column("event_type", sa.String(length=32)),
        sa.column("note", sa.Text()),
        sa.column("changes", sa.JSON()),
    )
    # Where each table's ids appear in this revision's events: interviews by
    # interview_id, contacts by contact_id and as interviewers (a list, or {from, to}).
    keys = {"interviews": ("interview_id",), "contacts": ("contact_id", "interviewer_contact_ids")}
    highest = dict.fromkeys(keys, 0)
    rows = bind.execute(
        sa.select(events.c.changes).where(
            sa.or_(events.c.event_type.in_(_EVENT_TYPES), events.c.note.in_(_EVENT_TYPES))
        )
    )
    for (changes,) in rows:
        if not isinstance(changes, dict):
            continue
        for table, names in keys.items():
            for name in names:
                highest[table] = max(highest[table], *_ids(changes.get(name)), 0)
    sequence = sa.table("sqlite_sequence", sa.column("name", sa.Text()), sa.column("seq"))
    for table, value in highest.items():
        if value <= 0:
            continue
        current = bind.execute(
            sa.select(sequence.c.seq).where(sequence.c.name == table)
        ).scalar_one_or_none()
        if current is None:
            bind.execute(sequence.insert().values(name=table, seq=value))
        elif int(current) < value:
            bind.execute(sequence.update().where(sequence.c.name == table).values(seq=value))


_AUTOINCREMENT_TABLES = ("contacts", "interviews")


def _id_high_water_marks() -> dict[str, int]:
    """The highest id each AUTOINCREMENT table has handed out (SQLite only)."""

    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return {}
    sequence = sa.table("sqlite_sequence", sa.column("name", sa.Text()), sa.column("seq"))
    marks: dict[str, int] = {}
    for name in _AUTOINCREMENT_TABLES:
        if not sa.inspect(bind).has_table(name):
            continue
        rows = sa.table(name, sa.column("id", sa.Integer()))
        counter = bind.execute(
            sa.select(sequence.c.seq).where(sequence.c.name == name)
        ).scalar_one_or_none()
        highest = bind.execute(sa.select(sa.func.max(rows.c.id))).scalar_one_or_none()
        marks[name] = max(int(counter or 0), int(highest or 0))
    return marks


def _keep_id_high_water_marks(marks: dict[str, int]) -> None:
    """Write the marks back to ``sqlite_sequence`` after the tables are dropped.

    ``DROP TABLE`` deletes a table's ``sqlite_sequence`` row; a row written back survives,
    and SQLite continues from it when the table is created again, by a later upgrade or by
    app startup's ``create_all``.
    """

    sequence = sa.table("sqlite_sequence", sa.column("name", sa.Text()), sa.column("seq"))
    for table, mark in marks.items():
        if mark > 0:
            op.execute(sequence.delete().where(sequence.c.name == table))
            op.execute(sequence.insert().values(name=table, seq=mark))


def downgrade() -> None:
    """Drop the interview and contact tables (their data is lost; applications stay).

    The timeline is kept: this revision's ``interview_*`` / ``contact_*`` events become
    ``note_added`` events whose ``note`` is the original type (their ``changes`` are
    unchanged), a form the previous code can read. On SQLite the id counters of
    ``contacts`` and ``interviews`` are kept, so ids are never reused if the tables come
    back.
    """

    marks = _id_high_water_marks()
    events = sa.table(
        "application_events",
        sa.column("event_type", sa.String(length=32)),
        sa.column("note", sa.Text()),
    )
    op.execute(
        events.update()
        .where(events.c.event_type.in_(_EVENT_TYPES))
        .values(note=events.c.event_type, event_type="note_added")
    )
    op.drop_index(
        "ix_interview_interviewers_contact_id",
        table_name="interview_interviewers",
        if_exists=True,
    )
    op.drop_table("interview_interviewers", if_exists=True)
    op.drop_index("ix_interviews_application_id_starts_at", table_name="interviews", if_exists=True)
    op.drop_index("ix_interviews_starts_at", table_name="interviews", if_exists=True)
    op.drop_table("interviews", if_exists=True)
    op.drop_index(
        "ix_application_contacts_contact_id", table_name="application_contacts", if_exists=True
    )
    op.drop_table("application_contacts", if_exists=True)
    op.drop_index("ix_contacts_name", table_name="contacts", if_exists=True)
    op.drop_table("contacts", if_exists=True)
    _keep_id_high_water_marks(marks)
