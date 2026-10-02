"""phase1 system events audit table

Revision ID: 1087bf9d32ee
Revises:
Create Date: 2026-09-19 19:15:52.353365+00:00

Hand-checked after autogenerate: the custom UtcDateTime type is emitted as
plain ``TIMESTAMP WITH TIME ZONE`` (identical DDL, no application import
inside the migration), and the JSON column is JSONB on PostgreSQL / JSON on
SQLite so the same revision applies to both.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "1087bf9d32ee"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "system_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("component", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details", _JSON_TYPE, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_system_events")),
    )
    op.create_index(
        "ix_system_events_component_occurred_at",
        "system_events",
        ["component", "occurred_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_system_events_occurred_at"), "system_events", ["occurred_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_system_events_occurred_at"), table_name="system_events")
    op.drop_index("ix_system_events_component_occurred_at", table_name="system_events")
    op.drop_table("system_events")
