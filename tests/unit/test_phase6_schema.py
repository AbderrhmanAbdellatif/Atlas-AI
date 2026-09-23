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

from app.backtest.config import canonical_utc_text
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
    status: JobAttemptStatus = JobAttemptStatus.RUNNING,
    finished_at: datetime | None = None,
    error_class: JobErrorClass | None = None,
) -> JobAttempt:
    row = JobAttempt(
        job_attempt_id=job_attempt_id or f"{job.scheduled_job_id}-attempt-{attempt}",
        scheduled_job_fk=job.id,
        attempt=attempt,
        status=status,
        correlation_id=f"corr-{attempt}",
        started_at=FIRE_TIME,
        finished_at=finished_at,
        error_class=error_class,
    )
    session.add(row)
    session.flush()
    return row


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
    status: DeliveryAttemptStatus = DeliveryAttemptStatus.RUNNING,
    finished_at: datetime | None = None,
    error_class: DeliveryErrorClass | None = None,
) -> DeliveryAttempt:
    row = DeliveryAttempt(
        delivery_attempt_id=f"{delivery.delivery_id}-attempt-{attempt}",
        delivery_fk=delivery.id,
        attempt=attempt,
        status=status,
        correlation_id=f"corr-{attempt}",
        started_at=FIRE_TIME,
        finished_at=finished_at,
        error_class=error_class,
    )
    session.add(row)
    session.flush()
    return row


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
    make_attempt(
        db_session,
        job,
        attempt=1,
        status=JobAttemptStatus.FAILED,
        finished_at=FIRE_TIME,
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


def test_a_running_attempt_has_not_finished(db_session: Session) -> None:
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        make_attempt(db_session, job, status=JobAttemptStatus.RUNNING, finished_at=FIRE_TIME)
    db_session.rollback()


def test_a_closed_attempt_must_say_when_it_finished(db_session: Session) -> None:
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        make_attempt(db_session, job, status=JobAttemptStatus.SUCCEEDED, finished_at=None)
    db_session.rollback()


def test_an_attempt_cannot_finish_before_it_started(db_session: Session) -> None:
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        make_attempt(
            db_session,
            job,
            status=JobAttemptStatus.SUCCEEDED,
            finished_at=FIRE_TIME - timedelta(seconds=1),
        )
    db_session.rollback()


def test_a_failure_carries_a_reason_and_a_success_does_not(
    db_session: Session,
) -> None:
    """Shape, enforced by the database; the vocabulary is enforced by the ORM."""
    job = make_job(db_session)
    with pytest.raises(IntegrityError):
        make_attempt(
            db_session,
            job,
            status=JobAttemptStatus.FAILED,
            finished_at=FIRE_TIME,
            error_class=None,
        )
    db_session.rollback()

    job = make_job(db_session, scheduled_job_id="job-2", job_type=JobType.RUN_RESEARCH)
    with pytest.raises(IntegrityError):
        make_attempt(
            db_session,
            job,
            status=JobAttemptStatus.SUCCEEDED,
            finished_at=FIRE_TIME,
            error_class=JobErrorClass.INTERRUPTED,
        )
    db_session.rollback()


def test_a_free_text_error_class_is_refused() -> None:
    """A code, never an exception string - which is also how a secret leaks."""
    with pytest.raises(ValueError, match="invalid error_class"):
        JobAttempt(error_class="ConnectionError: password=hunter2")


def test_skipped_is_a_first_class_recorded_outcome(db_session: Session) -> None:
    """A skip is the system working correctly, and it is persisted as such."""
    job = make_job(db_session)
    make_attempt(
        db_session,
        job,
        status=JobAttemptStatus.SKIPPED,
        finished_at=FIRE_TIME,
        error_class=JobErrorClass.TEST_CONSULTATION_NOT_AUTHORISED,
    )
    stored = db_session.query(JobAttempt).one()
    assert stored.status == "SKIPPED"
    assert stored.error_class == "test_consultation_not_authorised"


# --- the one-close lifecycle ----------------------------------------------


def test_an_attempt_may_be_closed_exactly_once(db_session: Session) -> None:
    """The one transition a log entry gets, and no more.

    This is deliberately *weaker* than Phase 5's ``analysis_reports``, which
    refuse every UPDATE. A report is evidence; an attempt is a log entry about
    work, and it has to be able to record how it ended. What must not happen
    is a second close rewriting that record - the retry that was meant is a
    new row.
    """
    job = make_job(db_session)
    attempt = make_attempt(db_session, job)

    attempt.status = JobAttemptStatus.FAILED
    attempt.finished_at = FIRE_TIME
    attempt.error_class = JobErrorClass.UPSTREAM_UNAVAILABLE
    db_session.flush()
    assert attempt.status == "FAILED"

    attempt.status = JobAttemptStatus.SUCCEEDED
    attempt.error_class = None
    with pytest.raises(SettledAttemptError, match="already closed"):
        db_session.flush()
    db_session.rollback()


def test_a_close_cannot_quietly_change_the_attempts_identity(
    db_session: Session,
) -> None:
    job = make_job(db_session)
    attempt = make_attempt(db_session, job)
    attempt.attempt = 7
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
    make_delivery_attempt(
        db_session,
        delivery,
        attempt=1,
        status=DeliveryAttemptStatus.FAILED,
        finished_at=FIRE_TIME,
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
    make_delivery_attempt(
        db_session,
        delivery,
        status=DeliveryAttemptStatus.UNKNOWN,
        finished_at=FIRE_TIME,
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
    make_delivery_attempt(
        db_session,
        delivery,
        status=DeliveryAttemptStatus.CONFIRMED_SUCCESS,
        finished_at=FIRE_TIME,
    )
    assert db_session.query(DeliveryAttempt).one().status == "CONFIRMED_SUCCESS"


def test_a_confirmed_success_with_an_error_class_is_refused(
    db_session: Session,
) -> None:
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    with pytest.raises(IntegrityError):
        make_delivery_attempt(
            db_session,
            delivery,
            status=DeliveryAttemptStatus.CONFIRMED_SUCCESS,
            finished_at=FIRE_TIME,
            error_class=DeliveryErrorClass.TRANSPORT_TIMEOUT,
        )
    db_session.rollback()


def test_a_delivery_attempt_is_closed_exactly_once(db_session: Session) -> None:
    report = make_report(db_session)
    delivery = make_delivery(db_session, report)
    attempt = make_delivery_attempt(db_session, delivery)

    attempt.status = DeliveryAttemptStatus.UNKNOWN
    attempt.finished_at = FIRE_TIME
    attempt.error_class = DeliveryErrorClass.TRANSPORT_TIMEOUT
    db_session.flush()

    attempt.status = DeliveryAttemptStatus.CONFIRMED_SUCCESS
    attempt.error_class = None
    with pytest.raises(SettledAttemptError, match="already closed"):
        db_session.flush()
    db_session.rollback()


# --- security --------------------------------------------------------------


def test_no_phase_6_table_has_a_column_for_a_secret() -> None:
    """Nothing here can hold a token, a credential or a recipient in the clear."""
    forbidden = ("token", "secret", "credential", "password", "api_key", "chat_id")
    for model in (ScheduledJob, JobAttempt, Delivery, DeliveryAttempt):
        for column in model.__table__.columns:
            assert not any(word in column.name for word in forbidden), (model, column)
