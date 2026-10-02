"""The shared scheduler read model for ``/health`` (docs/phase-6.md S17, S22 step 9).

``/health`` is a Phase 1 module and may not import Phase 6 behaviour (S1.4).
So scheduler status is read here, in the shared persistence layer, from the
``job_attempts`` table definition alone. This is a query, not a dependency on
the scheduler: nothing here imports ``app.scheduler`` or ``app.reporting``.

It only reads. It takes no advisory lock, starts no job, claims nothing and
writes nothing. On PostgreSQL the read runs in a transaction declared
``READ ONLY`` with a short statement timeout, so even a mistaken write would be
refused by the server, and a probe cannot hang behind DDL. The transaction is
rolled back, so no state leaks into the pooled connection.

What it reports is S17's contract and nothing more: a status in the existing
component vocabulary, plus the most recent attempt's status and age. It never
reads ``detail``, ``config_identity``, correlation ids or any other column, so
there is nothing in its result that could carry a credential or a payload.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import Engine, select, text

from app.database.models import JobAttempt, JobAttemptStatus

SchedulerState = Literal["ok", "degraded", "disabled"]

#: A health probe must answer, not wait. PostgreSQL only.
STATUS_STATEMENT_TIMEOUT_MS = 2000


@dataclass(frozen=True)
class SchedulerStatus:
    """The scheduler as ``/health`` reports it.

    * ``disabled`` - no attempt has ever been recorded: nothing has run
      against this database, which is the normal state until the scheduler
      service (step 13) is deployed;
    * ``degraded`` - the most recent attempt ``FAILED``;
    * ``ok`` - the most recent attempt succeeded, was skipped, or is running.
      A skip is the system working correctly (S12), and a running attempt is
      work in progress.

    Age is whole seconds since the most recent attempt started, never negative.
    """

    status: SchedulerState
    last_attempt_status: str | None
    last_attempt_age_seconds: int | None


def _aware(value: datetime) -> datetime:
    # SQLite hands back naive values; the schema stores UTC throughout.
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def read_scheduler_status(engine: Engine, *, now: datetime) -> SchedulerStatus:
    """Read the most recently recorded attempt. Raises if the database does.

    "Most recent" is by insertion order (the primary key), not by
    ``started_at``: the id is the database's own record of which attempt was
    written last, while ``started_at`` comes from a runner's clock.
    """
    statement = (
        select(JobAttempt.status, JobAttempt.started_at)
        .order_by(JobAttempt.id.desc())
        .limit(1)
    )
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            if connection.dialect.name == "postgresql":
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text(
                    f"SET LOCAL statement_timeout = {STATUS_STATEMENT_TIMEOUT_MS}"))
            row = connection.execute(statement).first()
        finally:
            transaction.rollback()

    if row is None:
        return SchedulerStatus("disabled", None, None)
    status = JobAttemptStatus(row.status)
    age = int((_aware(now) - _aware(row.started_at)).total_seconds())
    state: SchedulerState = "degraded" if status is JobAttemptStatus.FAILED else "ok"
    return SchedulerStatus(state, status.value, max(0, age))
