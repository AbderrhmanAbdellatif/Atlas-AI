"""constrain system_event severity to the EventSeverity values

Revision ID: 2a4f1c9b7d10
Revises: 1087bf9d32ee
Create Date: 2026-09-19

QA-008: the severity column accepted any string that fitted in VARCHAR(16),
so a typo or a writer that bypasses the ORM could put an unclassifiable row
into the audit trail. batch_alter_table is used because SQLite cannot add a
CHECK constraint in place; on PostgreSQL it issues a plain ALTER TABLE.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "2a4f1c9b7d10"
down_revision: str | None = "1087bf9d32ee"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT_NAME = "ck_system_events_severity_allowed_values"
_CONDITION = "severity IN ('info', 'warning', 'error')"


def upgrade() -> None:
    # Normalise any pre-existing row before the constraint is enforced, so
    # applying this revision to a populated database cannot fail.
    op.execute(f"UPDATE system_events SET severity = 'info' WHERE NOT ({_CONDITION})")
    with op.batch_alter_table("system_events") as batch_op:
        batch_op.create_check_constraint(_CONSTRAINT_NAME, _CONDITION)


def downgrade() -> None:
    with op.batch_alter_table("system_events") as batch_op:
        batch_op.drop_constraint(_CONSTRAINT_NAME, type_="check")
