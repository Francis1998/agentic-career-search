"""add the board lists behind the posting lifecycle

Revision ID: c9e1b7d4a628
Revises: a7e3d9b5c041
Create Date: 2026-12-31 09:50:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision = "c9e1b7d4a628"
down_revision = "a7e3d9b5c041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create ``source_reads``, ``listed_postings`` and ``posting_sightings``, all empty.

    Idempotent: the app's ``create_all`` may have created them at startup.
    """

    op.create_table(
        "source_reads",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("source_config_id", sa.Integer(), nullable=False),
        sa.Column("base_url", sa.String(length=512), nullable=False),
        sa.Column("board", sa.String(length=512), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"]),
        sa.ForeignKeyConstraint(["source_config_id"], ["source_configs.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "source_config_id", name="uq_source_reads_run_source"),
        if_not_exists=True,
    )
    op.create_index("ix_source_reads_board_id", "source_reads", ["board", "id"], if_not_exists=True)
    op.create_index(
        "ix_source_reads_source_config_id_board",
        "source_reads",
        ["source_config_id", "board"],
        if_not_exists=True,
    )
    op.create_table(
        "listed_postings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("board", sa.String(length=512), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("company", sa.String(length=256), nullable=True),
        sa.Column("location", sa.String(length=256), nullable=True),
        sa.Column("url", sa.String(length=1024), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("board", "external_id", name="uq_listed_postings_board_external_id"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_listed_postings_board_title", "listed_postings", ["board", "title"], if_not_exists=True
    )
    op.create_table(
        "posting_sightings",
        sa.Column("posting_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("source_read_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.ForeignKeyConstraint(["posting_id"], ["listed_postings.id"]),
        sa.ForeignKeyConstraint(["source_read_id"], ["source_reads.id"]),
        sa.PrimaryKeyConstraint("posting_id", "source_read_id"),
        sqlite_with_rowid=False,
        if_not_exists=True,
    )


def downgrade() -> None:
    """Drop the three tables: what was listed when is lost, jobs and applications stay."""

    op.drop_table("posting_sightings", if_exists=True)
    op.drop_table("listed_postings", if_exists=True)
    op.drop_table("source_reads", if_exists=True)
