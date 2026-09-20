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

# The *bare* name. Base.metadata carries the naming convention
# `ck_%(table_name)s_%(constraint_name)s`, so Alembic renders this as
# `ck_system_events_severity_allowed_values` - matching what the model
# declares. Passing the already-prefixed name made the convention apply a
# second time and PostgreSQL ended up with
# `ck_system_events_ck_system_events_severity_allowed_values`. SQLite's
# schema dump never showed it, so only running the migration against a real
# PostgreSQL server exposed it.
_CONSTRAINT_NAME = "severity_allowed_values"
_CONDITION = "severity IN ('info', 'warning', 'error')"


def upgrade() -> None:
    # Normalise any pre-existing row before the constraint is enforced, so
    # applying this revision to a populated database cannot fail.
    op.execute(f"UPDATE system_events SET severity = 'info' WHERE NOT ({_CONDITION})")
    with op.batch_alter_table("system_events") as batch_op:
        batch_op.create_check_constraint(_CONSTRAINT_NAME, _CONDITION)


def downgrade() -> None:
    # The bare name here too: the convention is applied on drop as well as
    # on create, so passing the rendered name would look for a doubled one.
    with op.batch_alter_table("system_events") as batch_op:
        batch_op.drop_constraint(_CONSTRAINT_NAME, type_="check")
