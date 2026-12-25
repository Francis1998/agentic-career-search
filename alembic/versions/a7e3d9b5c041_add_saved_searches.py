"""add saved searches and the jobs acknowledged for each

Revision ID: a7e3d9b5c041
Revises: b8d4f6a2c913
Create Date: 2026-12-24 23:15:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "a7e3d9b5c041"
down_revision = "b8d4f6a2c913"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create ``saved_searches`` and ``saved_search_seen``.

    Idempotent: databases created by the app's ``create_all`` (then stamped at the
    initial revision) may already have these tables.
    """

    op.create_table(
        "saved_searches",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("filters", sa.JSON(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_saved_searches_name"),
        sqlite_autoincrement=True,
        if_not_exists=True,
    )
    op.create_table(
        "saved_search_seen",
        sa.Column("saved_search_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["saved_search_id"], ["saved_searches.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("saved_search_id", "job_id"),
        if_not_exists=True,
    )


def downgrade() -> None:
    """Drop both tables: saved searches and what was acknowledged are lost, jobs stay."""

    op.drop_table("saved_search_seen", if_exists=True)
    op.drop_table("saved_searches", if_exists=True)
