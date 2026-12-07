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
    is never handed to a new row.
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


_EVENT_TYPES = (
    "interview_scheduled",
    "interview_updated",
    "interview_deleted",
    "contact_linked",
    "contact_updated",
    "contact_unlinked",
)
"""Timeline event types this revision introduced."""


def downgrade() -> None:
    """Drop the interview and contact tables (their data is lost; applications stay).

    The timeline is kept: this revision's ``interview_*`` / ``contact_*`` events become
    ``note_added`` events whose ``note`` is the original type (their ``changes`` are
    unchanged), a form the previous code can read.
    """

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
