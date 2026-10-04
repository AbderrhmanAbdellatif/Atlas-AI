"""Read models for manual simulation research (Phase 7 step 5B1a).

Two reads, each a fixed number of queries whatever the page size:

* specifications - accepted ``strategy_specifications``, only the fields a
  person needs to choose one;
* run requests   - ``research_run_requests`` with a status derived from the
  job tables.

Like the other dashboard reads, this module sits in the persistence layer and
imports neither ``app.scheduler`` nor ``app.reporting``. It reads; nothing here
creates a request, claims a job or writes a row.

**What is never read out.** From a specification: its ``document``, its
``name`` (which a model may have written), ``declared_version``, validation
issues, provenance, hash and serial id - none of them is even selected. From a
request: its serial id, ``idempotency_key``, ``request_fingerprint`` and
``logical_job_key``; from the job tables, only an attempt's status and its
public ``job_attempt_id`` - never ``detail``, ``error_class``,
``correlation_id`` or ``config_identity``.

**Status is derived, never stored.** A request row is append-only and carries
no status. :func:`run_request_status` reads it off the manual job the request
became, joined by ``logical_job_key``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.database.models import (
    JobAttempt,
    JobAttemptStatus,
    ResearchRunRequest,
    ScheduledJob,
    SpecificationRecord,
)
from app.database.operations_read import (
    ENDPOINT_RUN_REQUESTS,
    ENDPOINT_SPECIFICATIONS,
    LIST_DEFAULT_LIMIT,
    LIST_MAX_LIMIT,
    Page,
    as_utc,
    begin_read_only,
    check_limit,
    decode_cursor,
    encode_cursor,
    keyset_before,
    page_rows,
)

#: The only specifications a run may name.
ACCEPTED = "accepted"

#: The derived lifecycle of a request, in the vocabulary the API serves.
STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
RUN_REQUEST_STATUSES: tuple[str, ...] = ("queued", "running", "succeeded", "skipped", "failed")
_TERMINAL_STATUS = {
    JobAttemptStatus.SUCCEEDED.value: "succeeded",
    JobAttemptStatus.SKIPPED.value: "skipped",
    JobAttemptStatus.FAILED.value: "failed",
}


@dataclass(frozen=True)
class SpecificationSummary:
    specification_id: str
    specification_version: int
    timeframe: str
    symbols: list[str]
    created_at: datetime


@dataclass(frozen=True)
class RunRequestRow:
    run_request_id: str
    requested_at: datetime
    specification_id: str
    specification_version: int
    split_role: str
    status: str
    job_attempt_id: str | None


def run_request_status(*, job_exists: bool, latest_attempt_status: str | None) -> str:
    """A request's status from the job it became. The only place it is decided.

    * no ``scheduled_jobs`` row for its key - ``queued``: nothing has claimed it;
    * a job but no attempt - ``running``. Unreachable: the runner commits the
      claim and the RUNNING attempt in one transaction. Reported as active on
      purpose, so a duplicate check never treats an impossible state as done;
    * otherwise the latest attempt (highest ``attempt``): RUNNING is
      ``running``, a terminal status is its lower-case name.

    An attempt status outside the vocabulary cannot be stored (CHECK
    constraint); it is refused here rather than guessed at.
    """
    if not job_exists:
        return STATUS_QUEUED
    if latest_attempt_status is None or latest_attempt_status == JobAttemptStatus.RUNNING.value:
        return STATUS_RUNNING
    try:
        return _TERMINAL_STATUS[latest_attempt_status]
    except KeyError:
        raise ValueError(f"unknown attempt status {latest_attempt_status!r}") from None


# --------------------------------------------------------------------------
# 1. Specifications
# --------------------------------------------------------------------------


def read_specifications(
    session: Session, *, limit: int | None = None, cursor: str | None = None
) -> Page:
    """Accepted specifications, newest first by ``created_at`` then id. One query."""
    size = check_limit(limit, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_SPECIFICATIONS, cursor)
    begin_read_only(session)

    statement = (
        select(
            SpecificationRecord.id,
            SpecificationRecord.specification_id,
            SpecificationRecord.version,
            SpecificationRecord.timeframe,
            SpecificationRecord.symbol_list,
            SpecificationRecord.created_at,
        )
        .where(SpecificationRecord.status == ACCEPTED)
        .order_by(SpecificationRecord.created_at.desc(), SpecificationRecord.id.desc())
        .limit(size + 1)
    )
    if after is not None:
        statement = statement.where(
            keyset_before((SpecificationRecord.created_at, SpecificationRecord.id), after)
        )

    rows, more = page_rows(list(session.execute(statement)), size)
    items = [
        SpecificationSummary(
            specification_id=row.specification_id,
            specification_version=row.version,
            timeframe=row.timeframe,
            # Written by repository._symbol_list as a comma join of validated symbols.
            symbols=[symbol for symbol in row.symbol_list.split(",") if symbol],
            created_at=as_utc(row.created_at),
        )
        for row in rows
    ]
    next_cursor = (
        encode_cursor(ENDPOINT_SPECIFICATIONS, [rows[-1].created_at, rows[-1].id])
        if more else None
    )
    return Page(items=items, next_cursor=next_cursor, limit=size)


# --------------------------------------------------------------------------
# 2. Run requests
# --------------------------------------------------------------------------


def read_run_requests(
    session: Session, *, limit: int | None = None, cursor: str | None = None
) -> Page:
    """Manual research requests, newest first by ``requested_at`` then id. Two queries.

    1. the page of requests;
    2. the manual jobs those requests became, each with its latest attempt -
       one statement for the whole page, joined by ``logical_job_key``.
    """
    size = check_limit(limit, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_RUN_REQUESTS, cursor)
    begin_read_only(session)

    statement = (
        select(
            ResearchRunRequest.id,
            ResearchRunRequest.run_request_id,
            ResearchRunRequest.requested_at,
            ResearchRunRequest.specification_id,
            ResearchRunRequest.specification_version,
            ResearchRunRequest.split_role,
            ResearchRunRequest.logical_job_key,
        )
        .order_by(ResearchRunRequest.requested_at.desc(), ResearchRunRequest.id.desc())
        .limit(size + 1)
    )
    if after is not None:
        statement = statement.where(
            keyset_before((ResearchRunRequest.requested_at, ResearchRunRequest.id), after)
        )
    rows, more = page_rows(list(session.execute(statement)), size)
    if not rows:
        return Page(items=[], next_cursor=None, limit=size)

    jobs = _jobs_by_key(session, [row.logical_job_key for row in rows])
    items = []
    for row in rows:
        job = jobs.get(row.logical_job_key)
        items.append(RunRequestRow(
            run_request_id=row.run_request_id,
            requested_at=as_utc(row.requested_at),
            specification_id=row.specification_id,
            specification_version=row.specification_version,
            split_role=row.split_role,
            status=run_request_status(
                job_exists=job is not None,
                latest_attempt_status=job[0] if job else None,
            ),
            job_attempt_id=job[1] if job else None,
        ))
    next_cursor = (
        encode_cursor(ENDPOINT_RUN_REQUESTS, [rows[-1].requested_at, rows[-1].id])
        if more else None
    )
    return Page(items=items, next_cursor=next_cursor, limit=size)


def _jobs_by_key(
    session: Session, keys: list[str]
) -> dict[str, tuple[str | None, str | None]]:
    """``logical_job_key -> (latest attempt status, its job_attempt_id)``. One query.

    A key with no ``scheduled_jobs`` row is absent; a job with no attempt maps
    to ``(None, None)``. "Latest" is the highest ``attempt`` number.
    """
    page_jobs = select(ScheduledJob.id).where(ScheduledJob.logical_job_key.in_(keys))
    latest = (
        select(
            JobAttempt.scheduled_job_fk.label("job_fk"),
            func.max(JobAttempt.attempt).label("latest"),
        )
        .where(JobAttempt.scheduled_job_fk.in_(page_jobs.scalar_subquery()))
        .group_by(JobAttempt.scheduled_job_fk)
        .subquery()
    )
    statement = (
        select(ScheduledJob.logical_job_key, JobAttempt.status, JobAttempt.job_attempt_id)
        .outerjoin(latest, latest.c.job_fk == ScheduledJob.id)
        .outerjoin(
            JobAttempt,
            and_(JobAttempt.scheduled_job_fk == ScheduledJob.id,
                 JobAttempt.attempt == latest.c.latest),
        )
        .where(ScheduledJob.logical_job_key.in_(keys))
    )
    return {
        row.logical_job_key: (row.status, row.job_attempt_id)
        for row in session.execute(statement)
    }


#: Public for the submission path (manual_research_write), so a replayed
#: request's status comes from exactly the same lookup the read model uses.
jobs_by_key = _jobs_by_key
