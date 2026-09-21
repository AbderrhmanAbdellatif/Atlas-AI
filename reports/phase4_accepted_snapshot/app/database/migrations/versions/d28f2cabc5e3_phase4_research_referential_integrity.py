"""phase4 research referential integrity

Composite foreign keys, so a research record cannot cite a hypothesis or a
specification version that was never written (defect P4-05).

`(hypothesis_id, version)` and `(specification_id, version)` are already the
unique identities of those tables, so the keys add enforcement without adding
a concept. ondelete=RESTRICT states the append-only rule rather than leaving
it inferred: nothing deletes a research version, and an immutability trigger
refuses the attempt anyway.

SQLite does not enforce foreign keys unless `PRAGMA foreign_keys=ON` is set,
which is why `app/research/repository.py` checks the reference *before*
inserting and raises the same IntegrityError class on both engines. The
asymmetry - a database constraint on PostgreSQL, an application check
everywhere - is the same shape as the immutability guards and is recorded in
docs/phase-4.md.

Revision ID: d28f2cabc5e3
Revises: b17a83531441
Create Date: 2026-09-20 20:25:06.561072+00:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "d28f2cabc5e3"
down_revision: str | None = "b17a83531441"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


KEYS = (
    (
        "evaluation_hypothesis_version",
        "hypothesis_evaluations",
        "research_hypotheses",
        ["hypothesis_id", "hypothesis_version"],
        ["hypothesis_id", "version"],
    ),
    (
        "evaluation_specification_version",
        "hypothesis_evaluations",
        "strategy_specifications",
        ["specification_id", "specification_version"],
        ["specification_id", "version"],
    ),
    (
        "specification_hypothesis_version",
        "strategy_specifications",
        "research_hypotheses",
        ["hypothesis_id", "hypothesis_version"],
        ["hypothesis_id", "version"],
    ),
)


def upgrade() -> None:
    # Batch mode, so one code path serves both engines: on PostgreSQL it is a
    # plain ALTER, and on SQLite - which cannot ALTER in a constraint - it is
    # the copy-and-move rebuild Alembic provides (the same tool the Phase 3
    # signal-close migration used). Declaring the keys on both engines keeps
    # `alembic check` clean everywhere; SQLite still only *enforces* them
    # with PRAGMA foreign_keys=ON, which is why the repository checks the
    # reference before inserting. docs/phase-4.md records that asymmetry.
    for name, table, referent, local, remote in KEYS:
        with op.batch_alter_table(table) as batch:
            batch.create_foreign_key(name, referent, local, remote, ondelete="RESTRICT")


def downgrade() -> None:
    for name, table, _referent, _local, _remote in reversed(KEYS):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(name, type_="foreignkey")
