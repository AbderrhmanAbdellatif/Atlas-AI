"""Phase 6 persistence: identity, constraints and the one-close lifecycle.

What these tests are *about* is the distinction the schema exists to make.
A **logical job** is one scheduled unit of work and has exactly one row; an
**attempt** is one execution of it and there may be many. Conflate the two -
put the job key on the attempt table - and the second attempt's insert
collides with the first, which is to say the system cannot retry. Keep them
apart and a retry is ordinary. The same shape, for the same reason, holds
for a delivery and its transport attempts.

These run on SQLite, which enforces UNIQUE and CHECK faithfully. It does
**not** enforce foreign keys unless ``PRAGMA foreign_keys`` is on, and this
suite's engine does not turn it on, so nothing here claims anything about
referential integrity: that is asserted against a real server in
``tests/integration/test_phase6_postgres.py``, along with the PostgreSQL
trigger. A constraint tested on the wrong engine is not tested.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

import app.database.session as session_module
from app.backtest.config import canonical_utc_text
from app.config import Settings
from app.database.identity import (
    IdentityError,
    canonical_config_identity,
    canonical_utc,
    logical_job_key,
    recipient_key,
)
from app.database.models import (
    AnalysisReport,
    Delivery,
    DeliveryAttempt,
    DeliveryAttemptStatus,
    DeliveryChannel,
    DeliveryErrorClass,
    JobAttempt,
    JobAttemptStatus,
    JobErrorClass,
    JobType,
    ScheduledJob,
    SettledAttemptError,
)

FIRE_TIME = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
CONFIG = {"cadence": "0 12 * * *", "symbols": ["BTC/USDT"], "timeframe": "1h"}


# --- helpers ---------------------------------------------------------------


def make_job(
    session: Session,
    *,
    scheduled_job_id: str = "job-1",
    job_type: JobType = JobType.COLLECT_MARKET_DATA,
    scheduled_for: datetime = FIRE_TIME,
    config: dict[str, Any] | None = None,
) -> ScheduledJob:
    identity = canonical_config_identity(CONFIG if config is None else config)
    job = ScheduledJob(
        scheduled_job_id=scheduled_job_id,
        logical_job_key=logical_job_key(
            job_type=job_type.value,
            scheduled_for=scheduled_for,
            config_identity=identity,
        ),
        job_type=job_type,
        scheduled_for=scheduled_for,
        config_identity=identity,
    )
    session.add(job)
    session.flush()
    return job


def make_attempt(
    session: Session,
    job: ScheduledJob,
    *,
    attempt: int = 1,
    job_attempt_id: str | None = None,
) -> JobAttempt:
    """Start an attempt. There is no other way to create one.

    Terminal information is not a constructor argument, because a terminal
    attempt is not a thing that can be created - it is a thing that is
    reached. Use :func:`close_attempt`.
    """
    row = JobAttempt(
        job_attempt_id=job_attempt_id or f"{job.scheduled_job_id}-attempt-{attempt}",
        scheduled_job_fk=job.id,
        attempt=attempt,
        status=JobAttemptStatus.RUNNING,
        correlation_id=f"corr-{attempt}",
        started_at=FIRE_TIME,
    )
    session.add(row)
    session.flush()
    return row


def close_attempt(
    session: Session,
    row: JobAttempt,
    *,
    status: JobAttemptStatus,
    finished_at: datetime | None = FIRE_TIME,
    error_class: JobErrorClass | None = None,
    detail: dict[str, Any] | None = None,
    report_id: str | None = None,
) -> JobAttempt:
    """The one permitted UPDATE, setting every terminal field at once."""
    row.status = status
    row.finished_at = finished_at
    row.error_class = error_class
    if detail is not None:
        row.detail = detail
    if report_id is not None:
        row.report_id = report_id
    session.flush()
    return row


def settled_attempt(
    session: Session,
    job: ScheduledJob,
    *,
    attempt: int = 1,
    status: JobAttemptStatus,
    error_class: JobErrorClass | None = None,
) -> JobAttempt:
    """Start and close in one call, for tests that need a closed attempt."""
    return close_attempt(
        session,
        make_attempt(session, job, attempt=attempt),
        status=status,
        error_class=error_class,
    )


def make_report(session: Session, report_id: str = "report-1") -> AnalysisReport:
    report = AnalysisReport(
        report_id=report_id,
        report_kind="provenance",
        schema_version="1",
        as_of=FIRE_TIME,
        filters={},
        payload={"ok": True},
        report_hash="a" * 64,
        aggregator_version="1",
    )
    session.add(report)
    session.flush()
    return report


def make_delivery(
    session: Session,
    report: AnalysisReport,
    *,
    delivery_id: str = "delivery-1",
    reference: str = "ops-channel",
) -> Delivery:
    row = Delivery(
        delivery_id=delivery_id,
        report_id=report.report_id,
        channel=DeliveryChannel.TELEGRAM,
        recipient_key=recipient_key(
            channel=DeliveryChannel.TELEGRAM.value, recipient_reference=reference
        ),
    )
    session.add(row)
    session.flush()
    return row


def make_delivery_attempt(
    session: Session,
    delivery: Delivery,
    *,
    attempt: int = 1,
) -> DeliveryAttempt:
    """Start a transport attempt. Terminal states are reached, not created."""
    row = DeliveryAttempt(
        delivery_attempt_id=f"{delivery.delivery_id}-attempt-{attempt}",
        delivery_fk=delivery.id,
        attempt=attempt,
        status=DeliveryAttemptStatus.RUNNING,
        correlation_id=f"corr-{attempt}",
        started_at=FIRE_TIME,
    )
    session.add(row)
    session.flush()
    return row


def close_delivery_attempt(
    session: Session,
    row: DeliveryAttempt,
    *,
    status: DeliveryAttemptStatus,
    finished_at: datetime | None = FIRE_TIME,
    error_class: DeliveryErrorClass | None = None,
    detail: dict[str, Any] | None = None,
) -> DeliveryAttempt:
    row.status = status
    row.finished_at = finished_at
    row.error_class = error_class
    if detail is not None:
        row.detail = detail
    session.flush()
    return row


def settled_delivery_attempt(
    session: Session,
    delivery: Delivery,
    *,
    attempt: int = 1,
    status: DeliveryAttemptStatus,
    error_class: DeliveryErrorClass | None = None,
) -> DeliveryAttempt:
    return close_delivery_attempt(
        session,
        make_delivery_attempt(session, delivery, attempt=attempt),
        status=status,
        error_class=error_class,
    )


# --- canonical identity ----------------------------------------------------


def timezone_of(hours: int) -> tzinfo:
    return timezone(timedelta(hours=hours))


def test_the_canonical_instant_agrees_with_the_repositorys_other_spelling() -> None:
    """One instant, one spelling - proven, not assumed.

    ``app.database.identity`` cannot import ``canonical_utc_text``: that lives
    in ``app.backtest.config`` (Phase 3) and pointing the bottom of the schema
    at a phase above it would be a worse problem than a duplicated three-line
    function. The price of the duplicate is that it must be *checked*, or the
    two spellings drift and two parts of the system disagree about what
    instant a hash was taken over.
    """
    instants = [
        FIRE_TIME,
        datetime(2026, 3, 1, 15, 0, tzinfo=timezone_of(3)),
        datetime(2026, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        datetime(2026, 3, 1, 12, 0),  # naive: read as UTC, never as local time
        datetime(1970, 1, 1, tzinfo=UTC),
    ]
    for instant in instants:
        assert canonical_utc(instant) == canonical_utc_text(instant), instant


def test_the_same_instant_written_two_ways_is_one_logical_job() -> None:
    """An offset is presentation. It must not reach an identity."""
    utc = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    plus_three = datetime(2026, 3, 1, 15, 0, tzinfo=timezone_of(3))
    identity = canonical_config_identity(CONFIG)
    assert logical_job_key(
        job_type="run_research", scheduled_for=utc, config_identity=identity
    ) == logical_job_key(
        job_type="run_research", scheduled_for=plus_three, config_identity=identity
    )


def test_key_ordering_cannot_change_the_configuration_identity() -> None:
    """Dictionary insertion order is not part of what a job was configured to do."""
    one = canonical_config_identity({"a": 1, "b": [1, 2], "c": {"x": True, "y": None}})
    two = canonical_config_identity({"c": {"y": None, "x": True}, "b": [1, 2], "a": 1})
    assert one == two
    assert one == '{"a":1,"b":[1,2],"c":{"x":true,"y":null}}'


def test_list_order_is_part_of_the_identity() -> None:
    """Unlike key order: ``["BTC", "ETH"]`` is a different instruction from its reverse."""
    assert canonical_config_identity({"s": ["a", "b"]}) != canonical_config_identity(
        {"s": ["b", "a"]}
    )


def test_true_and_one_stay_distinguishable() -> None:
    """``True == 1`` in Python. In this identity they must not be the same job."""
    assert canonical_config_identity({"flag": True}) != canonical_config_identity(
        {"flag": 1}
    )


@pytest.mark.parametrize(
    "value",
    [0.5, Decimal("0.5"), FIRE_TIME, {"nested": [1, 2.0]}, object()],
    ids=["float", "decimal", "datetime", "nested-float", "object"],
)
def test_a_value_with_no_fixed_text_form_is_refused(value: Any) -> None:
    """Rejected, never guessed at.

    ``repr(0.1)`` is a property of the binary representation, not of the
    number the caller meant, and a ``Decimal`` or an instant already has a
    canonical spelling in this project. Guessing one here would be the second
    identity algorithm this module exists to avoid.
    """
    with pytest.raises(IdentityError):
        canonical_config_identity({"value": value})


def test_the_key_fields_cannot_run_into_each_other() -> None:
    """A separator that can occur inside a field is not a separator.

    ``|`` is legal inside a JSON string, so with it these two would hash
    alike. Unit Separator cannot occur: canonical JSON escapes every control
    character.
    """
    left = logical_job_key(
        job_type="run_research",
        scheduled_for=FIRE_TIME,
        config_identity=canonical_config_identity({"a": "x|y"}),
    )
    right = logical_job_key(
        job_type="run_research",
        scheduled_for=FIRE_TIME,
        config_identity=canonical_config_identity({"a": "x"}),
    )
    assert left != right


def test_the_attempt_number_is_not_in_the_logical_key() -> None:
    """Stated as a property of the signature: there is nowhere to put one."""
    import inspect

    assert set(inspect.signature(logical_job_key).parameters) == {
        "job_type",
        "scheduled_for",
        "config_identity",
    }


def test_a_recipient_key_is_bound_to_its_channel() -> None:
    """The same reference on two channels is two audiences, not one."""
    assert recipient_key(channel="telegram", recipient_reference="ops") != recipient_key(
        channel="email", recipient_reference="ops"
    )
    assert len(recipient_key(channel="telegram", recipient_reference="ops")) == 64


def test_a_recipient_key_does_not_contain_the_recipient() -> None:
    """The column says *which* audience, never *who* - docs/phase-6.md §11."""
    key = recipient_key(channel="telegram", recipient_reference="-1001234567890")
    assert "1001234567890" not in key
    assert set(key) <= set("0123456789abcdef")


# --- scheduled_jobs --------------------------------------------------------


def test_one_logical_job_key_means_one_row(db_session: Session) -> None:
    make_job(db_session, scheduled_job_id="job-1")
    with pytest.raises(IntegrityError):
        make_job(db_session, scheduled_job_id="job-2")
    db_session.rollback()


def test_jobs_differing_in_any_identity_input_coexist(db_session: Session) -> None:
    """Type, fire time and configuration each make a different logical job."""
    make_job(db_session, scheduled_job_id="a")
    make_job(db_session, scheduled_job_id="b", job_type=JobType.RUN_RESEARCH)
    make_job(
        db_session,
        scheduled_job_id="c",
        scheduled_for=FIRE_TIME + timedelta(hours=1),
    )
    make_job(db_session, scheduled_job_id="d", config={**CONFIG, "timeframe": "4h"})
    assert db_session.query(ScheduledJob).count() == 4


def test_a_dst_repeated_local_hour_is_two_distinct_jobs() -> None:
    """Identity is UTC, so the two instants a repeated local hour names differ."""
    first = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    second = datetime(2026, 10, 25, 1, 30, tzinfo=UTC)
    identity = canonical_config_identity(CONFIG)
    assert logical_job_key(
        job_type="build_report", scheduled_for=first, config_identity=identity
    ) != logical_job_key(
        job_type="build_report", scheduled_for=second, config_identity=identity
    )


def test_a_naive_fire_time_is_refused_at_the_column(db_session: Session) -> None:
    """A naive instant would make the stored time depend on the host's zone."""
    with pytest.raises(StatementError):
        make_job(db_session, scheduled_for=datetime(2026, 3, 1, 12, 0))
    db_session.rollback()


def test_an_unknown_job_type_is_refused(db_session: Session) -> None:
    with pytest.raises(ValueError, match="invalid job_type"):
        ScheduledJob(job_type="withdraw_funds")


def test_a_scheduled_job_carries_no_execution_status() -> None:
    """The audit truth is in the attempts. A copy here could disagree with it."""
    columns = set(ScheduledJob.__table__.columns.keys())
    assert columns == {
        "id",
        "scheduled_job_id",
        "logical_job_key",
        "job_type",
        "scheduled_for",
        "config_identity",
        "created_at",
    }


def test_the_stored_config_identity_is_the_hashed_text(db_session: Session) -> None:
    """A reader who distrusts the key can recompute it from the column beside it."""
    job = make_job(db_session)
    assert job.logical_job_key == logical_job_key(
        job_type=job.job_type,
        scheduled_for=job.scheduled_for,
        config_identity=job.config_identity,
    )


# --- job_attempts ----------------------------------------------------------


def test_attempts_one_and_two_coexist_for_one_job(db_session: Session) -> None:
    """The whole point of separating logical identity from attempts."""
    job = make_job(db_session)
    settled_attempt(
        db_session,
        job,
        attempt=1,
        status=JobAttemptStatus.FAILED,
        error_class=JobErrorClass.UPSTREAM_UNAVAILABLE,
    )
    make_attempt(db_session, job, attempt=2)
    assert db_session.query(JobAttempt).count() == 2


def test_the_same_attempt_number_twice_for_one_job_is_refused(
    db_session: Session,
) -> None:
    job = make_job(db_session)
    make_attempt(db_session, job, attempt=1)
    with pytest.raises(IntegrityError):
        make_attempt(db_session, job, attempt=1, job_attempt_id="duplicate")
    db_session.rollback()


def test_two_jobs_may_each_have_an_attempt_one(db_session: Session) -> None:
    """Attempt numbering is per logical job, not global."""
    first = make_job(db_session, scheduled_job_id="a")
    second = make_job(db_session, scheduled_job_id="b", job_type=JobType.RUN_RESEARCH)
    make_attempt(db_session, first, attempt=1)
    make_attempt(db_session, second, attempt=1)
    assert db_session.query(JobAttempt).count() == 2


@pytest.mark.parametrize("attempt", [0, -1])
def test_an_attempt_number_below_one_is_refused(
    db_session: Session, attempt: int
) -> None:
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        make_attempt(db_session, job, attempt=attempt)
    db_session.rollback()


def test_an_unknown_attempt_status_is_refused() -> None:
    with pytest.raises(ValueError, match="invalid status"):
        JobAttempt(status="PENDING")


def test_pending_is_not_a_persisted_state() -> None:
    """An unclaimed job has no row, so there is no state to get stuck in."""
    assert "PENDING" not in JobAttemptStatus.values()


def test_a_free_text_error_class_is_refused() -> None:
    """A code, never an exception string - which is also how a secret leaks."""
    with pytest.raises(ValueError, match="invalid error_class"):
        JobAttempt(error_class="ConnectionError: password=hunter2")


def test_skipped_is_a_first_class_recorded_outcome(db_session: Session) -> None:
    """A skip is the system working correctly, and it is persisted as such."""
    job = make_job(db_session)
    settled_attempt(
        db_session,
        job,
        status=JobAttemptStatus.SKIPPED,
        error_class=JobErrorClass.TEST_CONSULTATION_NOT_AUTHORISED,
    )
    stored = db_session.query(JobAttempt).one()
    assert stored.status == "SKIPPED"
    assert stored.error_class == "test_consultation_not_authorised"


# --- the CHECK constraints, reached past the ORM ---------------------------
#
# These go through Core inserts rather than the models, because the ORM now
# refuses a terminal insert outright (P6S2-02) and would answer before the
# database ever saw the row. The point of these tests is the *database*
# constraint, so the ORM has to be stepped around to reach it. On PostgreSQL
# the same rows are refused earlier still, by the BEFORE INSERT trigger, so
# the equivalent server-side checks live in the integration suite and are
# reached through the close instead.


def core_insert_attempt(session: Session, job: ScheduledJob, **overrides: Any) -> None:
    values = {
        "job_attempt_id": "core-1",
        "scheduled_job_fk": job.id,
        "attempt": 1,
        "status": "RUNNING",
        "correlation_id": "corr",
        "started_at": FIRE_TIME,
        "finished_at": None,
        "error_class": None,
    }
    values.update(overrides)
    session.execute(JobAttempt.__table__.insert().values(**values))


def test_a_running_attempt_has_not_finished(db_session: Session) -> None:
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        core_insert_attempt(db_session, job, status="RUNNING", finished_at=FIRE_TIME)
    db_session.rollback()


def test_a_closed_attempt_must_say_when_it_finished(db_session: Session) -> None:
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        core_insert_attempt(db_session, job, status="SUCCEEDED", finished_at=None)
    db_session.rollback()


def test_an_attempt_cannot_finish_before_it_started(db_session: Session) -> None:
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        core_insert_attempt(
            db_session,
            job,
            status="SUCCEEDED",
            finished_at=FIRE_TIME - timedelta(seconds=1),
        )
    db_session.rollback()


def test_a_failure_carries_a_reason_and_a_success_does_not(
    db_session: Session,
) -> None:
    """Shape, enforced by the database; the vocabulary is enforced by the ORM."""
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        core_insert_attempt(
            db_session, job, status="FAILED", finished_at=FIRE_TIME, error_class=None
        )
    db_session.rollback()

    job = make_job(db_session, scheduled_job_id="job-2", job_type=JobType.RUN_RESEARCH)
    with pytest.raises(IntegrityError):
        core_insert_attempt(
            db_session,
            job,
            status="SUCCEEDED",
            finished_at=FIRE_TIME,
            error_class="interrupted",
        )
    db_session.rollback()


def test_the_close_is_checked_by_the_database_too(db_session: Session) -> None:
    """A CHECK is evaluated on UPDATE as well, so a bad close is refused."""
    job = make_job(db_session)
    attempt = make_attempt(db_session, job)
    with pytest.raises(IntegrityError):
        close_attempt(
            db_session,
            attempt,
            status=JobAttemptStatus.SUCCEEDED,
            error_class=JobErrorClass.INTERRUPTED,
        )
    db_session.rollback()


# --- the attempt lifecycle contract (P6S2-01, P6S2-02) ---------------------
#
# The contract, in full:
#
#     INSERT : RUNNING only.
#     UPDATE : exactly one RUNNING -> terminal close, which may set every
#              terminal field at once, and may change nothing else.
#     DELETE : never.
#
# Everything else is refused - RUNNING -> RUNNING, a field-only edit while
# RUNNING, any write after terminal, a reopen, and a second close even to the
# identical values.
#
# The first version of this guard asked SQLAlchemy's attribute history what
# ``status`` had been changed *from*. That is a different question, and it has
# an empty answer whenever the caller never touched ``status``, whenever the
# attribute was expired after a commit, and whenever a fresh Session loaded
# the row and changed one other field. Each of those was a way to edit a
# settled attempt (P6S2-01). The guard now reads the persisted row through the
# flush connection, so what it enforces is a property of the database rather
# than of the caller's in-memory bookkeeping.
#
# None of these tests depend on the PostgreSQL trigger. They run on SQLite,
# where the ORM guard is the only thing standing between a caller and a
# rewritten audit trail. The same cases run against the server in
# tests/integration/test_phase6_postgres.py.


def test_a_case_close_running_to_terminal_succeeds(db_session: Session) -> None:
    """A: the one write the lifecycle permits, setting every field at once."""
    job = make_job(db_session)
    attempt = make_attempt(db_session, job)
    close_attempt(
        db_session,
        attempt,
        status=JobAttemptStatus.FAILED,
        error_class=JobErrorClass.UPSTREAM_UNAVAILABLE,
        detail={"partial": False},
        report_id=None,
    )
    stored = db_session.query(JobAttempt).one()
    assert (stored.status, stored.error_class) == ("FAILED", "upstream_unavailable")
    assert stored.finished_at == FIRE_TIME


def test_b_case_a_terminal_detail_only_edit_is_rejected(db_session: Session) -> None:
    """B: the case attribute history could not see - ``status`` never moved."""
    job = make_job(db_session)
    attempt = settled_attempt(db_session, job, status=JobAttemptStatus.SUCCEEDED)
    attempt.detail = {"tampered": True}
    with pytest.raises(SettledAttemptError, match="already closed"):
        db_session.flush()
    db_session.rollback()


def test_c_case_a_terminal_finished_at_edit_is_rejected(db_session: Session) -> None:
    """C: moving when something happened is rewriting what happened."""
    job = make_job(db_session)
    attempt = settled_attempt(db_session, job, status=JobAttemptStatus.SUCCEEDED)
    attempt.finished_at = FIRE_TIME + timedelta(hours=3)
    with pytest.raises(SettledAttemptError, match="already closed"):
        db_session.flush()
    db_session.rollback()


def test_d_case_a_terminal_report_id_edit_is_rejected(db_session: Session) -> None:
    """D: an attempt cannot be re-pointed at a different report afterwards."""
    job = make_job(db_session)
    report = make_report(db_session, "report-late")
    attempt = settled_attempt(db_session, job, status=JobAttemptStatus.SUCCEEDED)
    attempt.report_id = report.report_id
    with pytest.raises(SettledAttemptError, match="already closed"):
        db_session.flush()
    db_session.rollback()


def test_e_case_an_expired_status_then_reopen_is_rejected(db_session: Session) -> None:
    """E: expiry empties the history the old guard trusted. The row does not."""
    job = make_job(db_session)
    attempt = settled_attempt(db_session, job, status=JobAttemptStatus.FAILED,
                              error_class=JobErrorClass.INTERRUPTED)
    db_session.expire(attempt)
    attempt.status = JobAttemptStatus.RUNNING
    attempt.finished_at = None
    attempt.error_class = None
    with pytest.raises(SettledAttemptError, match="already closed"):
        db_session.flush()
    db_session.rollback()


def test_f_case_a_fresh_session_cannot_mutate_a_terminal_attempt(
    db_session: Session, test_settings: Settings
) -> None:
    """F: a second Session has no history at all, and must still be refused."""
    job = make_job(db_session)
    settled_attempt(db_session, job, status=JobAttemptStatus.SUCCEEDED)
    db_session.commit()

    with session_module.session_scope(test_settings) as other:
        loaded = other.query(JobAttempt).one()
        loaded.detail = {"from": "another session"}
        with pytest.raises(SettledAttemptError, match="already closed"):
            other.flush()
        other.rollback()


def test_g_case_running_to_running_is_rejected(db_session: Session) -> None:
    """G: a RUNNING attempt has no updates either. Progress is not recorded."""
    job = make_job(db_session)
    attempt = make_attempt(db_session, job)
    attempt.detail = {"progress": "halfway"}
    with pytest.raises(SettledAttemptError, match="only be updated by the one close"):
        db_session.flush()
    db_session.rollback()


def test_h_case_a_second_identical_close_is_rejected(db_session: Session) -> None:
    """H: idempotence is not the property here - the audit records one close."""
    job = make_job(db_session)
    attempt = make_attempt(db_session, job)
    close_attempt(db_session, attempt, status=JobAttemptStatus.SUCCEEDED)
    attempt.status = JobAttemptStatus.SUCCEEDED
    attempt.finished_at = FIRE_TIME
    with pytest.raises(SettledAttemptError, match="already closed"):
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize(
    "status",
    [
        JobAttemptStatus.SUCCEEDED,
        JobAttemptStatus.FAILED,
        JobAttemptStatus.SKIPPED,
    ],
)
def test_an_attempt_cannot_be_inserted_already_finished(
    db_session: Session, status: JobAttemptStatus
) -> None:
    """P6S2-02: a terminal row with no execution behind it is not a record."""
    job = make_job(db_session)
    row = JobAttempt(
        job_attempt_id="straight-to-done",
        scheduled_job_fk=job.id,
        attempt=1,
        status=status,
        correlation_id="corr",
        started_at=FIRE_TIME,
        finished_at=FIRE_TIME,
    )
    db_session.add(row)
    with pytest.raises(SettledAttemptError, match="must be inserted as RUNNING"):
        db_session.flush()
    db_session.rollback()


def test_a_new_attempt_cannot_arrive_already_finished_or_failed(
    db_session: Session,
) -> None:
    job = make_job(db_session)
    running_but_finished = JobAttempt(
        job_attempt_id="odd",
        scheduled_job_fk=job.id,
        attempt=1,
        status=JobAttemptStatus.RUNNING,
        correlation_id="corr",
        started_at=FIRE_TIME,
        finished_at=FIRE_TIME,
    )
    db_session.add(running_but_finished)
    with pytest.raises(SettledAttemptError, match="finished_at"):
        db_session.flush()
    db_session.rollback()

    running_but_failed = JobAttempt(
        job_attempt_id="odder",
        scheduled_job_fk=job.id,
        attempt=1,
        status=JobAttemptStatus.RUNNING,
        correlation_id="corr",
        started_at=FIRE_TIME,
        error_class=JobErrorClass.INTERRUPTED,
    )
    db_session.add(running_but_failed)
    with pytest.raises(SettledAttemptError, match="error_class"):
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("job_attempt_id", "renamed"),
        ("attempt", 9),
        ("correlation_id", "someone-elses"),
        ("started_at", FIRE_TIME + timedelta(hours=1)),
    ],
)
def test_a_close_cannot_quietly_change_the_attempts_identity(
    db_session: Session, field: str, value: Any
) -> None:
    """The close writes an outcome. It does not move the attempt."""
    job = make_job(db_session)
    attempt = make_attempt(db_session, job)
    attempt.status = JobAttemptStatus.SUCCEEDED
    attempt.finished_at = FIRE_TIME
    setattr(attempt, field, value)
    with pytest.raises(SettledAttemptError, match="cannot change"):
        db_session.flush()
    db_session.rollback()


def test_a_close_cannot_reparent_the_attempt(db_session: Session) -> None:
    job = make_job(db_session, scheduled_job_id="a")
    other = make_job(db_session, scheduled_job_id="b", job_type=JobType.RUN_RESEARCH)
    attempt = make_attempt(db_session, job)
    attempt.status = JobAttemptStatus.SUCCEEDED
    attempt.finished_at = FIRE_TIME
    attempt.scheduled_job_fk = other.id
    with pytest.raises(SettledAttemptError, match="cannot change"):
        db_session.flush()
    db_session.rollback()


def test_an_attempt_is_never_deleted(db_session: Session) -> None:
    """The execution audit is what a delete would erase."""
    job = make_job(db_session)
    attempt = make_attempt(db_session, job)
    db_session.delete(attempt)
    with pytest.raises(SettledAttemptError, match="never"):
        db_session.flush()
    db_session.rollback()


def test_a_settled_attempt_is_never_deleted_either(db_session: Session) -> None:
    job = make_job(db_session)
    attempt = settled_attempt(db_session, job, status=JobAttemptStatus.SUCCEEDED)
    db_session.delete(attempt)
    with pytest.raises(SettledAttemptError, match="never"):
        db_session.flush()
    db_session.rollback()


def test_a_logical_job_row_is_fully_immutable(db_session: Session) -> None:
    """Its columns *are* the identity every attempt cites."""
    job = make_job(db_session)
    job.scheduled_job_id = "renamed"
    with pytest.raises(Exception, match="immutable"):
        db_session.flush()
    db_session.rollback()


# --- deliveries ------------------------------------------------------------


def test_one_report_channel_and_recipient_is_one_logical_delivery(
    db_session: Session,
) -> None:
    report = make_report(db_session)
    make_delivery(db_session, report, delivery_id="d1")
    with pytest.raises(IntegrityError):
        make_delivery(db_session, report, delivery_id="d2")
    db_session.rollback()


def test_a_different_recipient_is_a_different_delivery(db_session: Session) -> None:
    report = make_report(db_session)
    make_delivery(db_session, report, delivery_id="d1", reference="ops")
    make_delivery(db_session, report, delivery_id="d2", reference="research")
    assert db_session.query(Delivery).count() == 2


def test_the_channel_is_part_of_the_delivery_identity() -> None:
    """Asserted structurally, because only one channel exists yet.

    docs/phase-6.md §13 allows Telegram and nothing else, so a second channel
    cannot be inserted to demonstrate the separation behaviourally - and
    adding a speculative channel to the vocabulary to make a test possible
    would be inventing scope. What *is* checkable now is that ``channel`` is
    in the unique key, so the day a second channel is allowed the two cannot
    collapse into one delivery. The recipient fingerprint is channel-bound as
    well (``test_a_recipient_key_is_bound_to_its_channel``), so the two
    defences are independent.
    """
    unique = {
        constraint.name: [column.name for column in constraint.columns]
        for constraint in Delivery.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert unique["delivery_identity"] == ["report_id", "channel", "recipient_key"]


def test_an_unknown_channel_is_refused() -> None:
    with pytest.raises(ValueError, match="invalid channel"):
        Delivery(channel="sms")


def test_a_delivery_row_is_fully_immutable(db_session: Session) -> None:
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    delivery.recipient_key = "b" * 64
    with pytest.raises(Exception, match="immutable"):
        db_session.flush()
    db_session.rollback()


# --- delivery_attempts -----------------------------------------------------


def test_delivery_attempts_accumulate(db_session: Session) -> None:
    """A retry appends. It never edits the attempt that failed."""
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    settled_delivery_attempt(
        db_session,
        delivery,
        attempt=1,
        status=DeliveryAttemptStatus.FAILED,
        error_class=DeliveryErrorClass.TRANSPORT_UNAVAILABLE,
    )
    make_delivery_attempt(db_session, delivery, attempt=2)
    assert db_session.query(DeliveryAttempt).count() == 2


def test_a_duplicate_delivery_attempt_number_is_refused(db_session: Session) -> None:
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    make_delivery_attempt(db_session, delivery, attempt=1)
    row = DeliveryAttempt(
        delivery_attempt_id="other",
        delivery_fk=delivery.id,
        attempt=1,
        status=DeliveryAttemptStatus.RUNNING,
        correlation_id="c",
        started_at=FIRE_TIME,
    )
    db_session.add(row)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_an_unknown_outcome_is_representable_and_carries_its_cause(
    db_session: Session,
) -> None:
    """A timeout after the remote side may have accepted is not a failure.

    Recording it as ``FAILED`` would licence an automatic resend of something
    that already arrived. ``UNKNOWN`` exists so the ambiguity can be reported
    rather than resolved by guesswork - and it carries an ``error_class``,
    because "we do not know" is a different statement from "nothing happened".
    """
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    settled_delivery_attempt(
        db_session,
        delivery,
        status=DeliveryAttemptStatus.UNKNOWN,
        error_class=DeliveryErrorClass.TRANSPORT_TIMEOUT,
    )
    stored = db_session.query(DeliveryAttempt).one()
    assert stored.status == "UNKNOWN"
    assert stored.error_class == "transport_timeout"


def test_a_confirmed_success_is_representable_and_carries_no_error(
    db_session: Session,
) -> None:
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    settled_delivery_attempt(
        db_session, delivery, status=DeliveryAttemptStatus.CONFIRMED_SUCCESS
    )
    assert db_session.query(DeliveryAttempt).one().status == "CONFIRMED_SUCCESS"


def test_a_confirmed_success_with_an_error_class_is_refused(
    db_session: Session,
) -> None:
    """The database checks the close, not only the insert."""
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    attempt = make_delivery_attempt(db_session, delivery)
    with pytest.raises(IntegrityError):
        close_delivery_attempt(
            db_session,
            attempt,
            status=DeliveryAttemptStatus.CONFIRMED_SUCCESS,
            error_class=DeliveryErrorClass.TRANSPORT_TIMEOUT,
        )
    db_session.rollback()


def test_a_delivery_attempt_follows_the_same_lifecycle(db_session: Session) -> None:
    """One close, no reopen, no second close, no terminal insert."""
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)

    attempt = make_delivery_attempt(db_session, delivery)
    close_delivery_attempt(
        db_session,
        attempt,
        status=DeliveryAttemptStatus.UNKNOWN,
        error_class=DeliveryErrorClass.TRANSPORT_TIMEOUT,
    )

    attempt.status = DeliveryAttemptStatus.CONFIRMED_SUCCESS
    attempt.error_class = None
    with pytest.raises(SettledAttemptError, match="already closed"):
        db_session.flush()
    db_session.rollback()


def test_a_delivery_attempt_cannot_be_inserted_confirmed(db_session: Session) -> None:
    """P6S2-02, on the delivery side: a confirmation implies a send."""
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    row = DeliveryAttempt(
        delivery_attempt_id="straight-to-sent",
        delivery_fk=delivery.id,
        attempt=1,
        status=DeliveryAttemptStatus.CONFIRMED_SUCCESS,
        correlation_id="corr",
        started_at=FIRE_TIME,
        finished_at=FIRE_TIME,
    )
    db_session.add(row)
    with pytest.raises(SettledAttemptError, match="must be inserted as RUNNING"):
        db_session.flush()
    db_session.rollback()


def test_a_running_delivery_attempt_cannot_be_edited(db_session: Session) -> None:
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    attempt = make_delivery_attempt(db_session, delivery)
    attempt.detail = {"progress": "sending"}
    with pytest.raises(SettledAttemptError, match="only be updated by the one close"):
        db_session.flush()
    db_session.rollback()


def test_a_delivery_attempt_is_never_deleted(db_session: Session) -> None:
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    attempt = make_delivery_attempt(db_session, delivery)
    db_session.delete(attempt)
    with pytest.raises(SettledAttemptError, match="never"):
        db_session.flush()
    db_session.rollback()


# --- security --------------------------------------------------------------


def test_no_phase_6_table_has_a_column_for_a_secret() -> None:
    """No column here is *named* to hold a token, credential or recipient.

    The limit of this claim is worth stating, because the stronger version
    would be false. A ``detail`` JSON column is a container, and a container
    does not inspect its contents: the schema cannot prove that what a future
    writer puts in it is redacted or secret-free. What the schema *can* do is
    refuse to offer a place for one, and validate the fields that have a
    closed vocabulary - which is why ``error_class`` is a code rather than an
    exception string. Populating ``detail`` from an allow-listed set of
    structured fields, through the existing redaction rules, is an obligation
    on the runner and the delivery adapter (docs/phase-6.md §16).
    """
    forbidden = ("token", "secret", "credential", "password", "api_key", "chat_id")
    for model in (ScheduledJob, JobAttempt, Delivery, DeliveryAttempt):
        for column in model.__table__.columns:
            assert not any(word in column.name for word in forbidden), (model, column)
