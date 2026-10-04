"""Phase 6 persistence, on the engine that actually enforces it.

``tests/unit/test_phase6_schema.py`` runs on SQLite, which honours UNIQUE and
CHECK but - with this project's engine settings - does not enforce foreign
keys at all, and has no triggers here. So every claim about referential
integrity, and every claim about server-side enforcement, is made here or
nowhere. Asserting a foreign key on SQLite and calling it proven is how a
schema ships with a cascade nobody meant.

What is proven here:

* the unique constraints, on a real server;
* ``RESTRICT`` on every foreign key - and specifically that an execution
  record cannot be erased by deleting the report it cites;
* the CHECK constraints, evaluated server-side;
* the **attempt lifecycle** - INSERT is ``RUNNING`` only, UPDATE is exactly
  one close, DELETE never - through direct SQL that never touches the ORM
  guard, *and* through the ORM, because the two must agree;
* the **identity immutability** of ``scheduled_jobs`` and ``deliveries``,
  field by field, through direct SQL;
* the migration round-trip, with Phase 1-5 rows present across it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models import (
    DeliveryAttempt,
    DeliveryAttemptStatus,
    DeliveryErrorClass,
    JobAttempt,
    JobAttemptStatus,
    JobErrorClass,
    SettledAttemptError,
)
from tests.integration.conftest import _alembic_config, _reset

pytestmark = pytest.mark.integration

FIRE_TIME = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
PHASE_5_HEAD = "0afe4998f42d"
PHASE_6_HEAD = "dffa20836c26"

PHASE_6_TABLES = ("scheduled_jobs", "job_attempts", "deliveries", "delivery_attempts")


# --- helpers: raw SQL, so nothing here is proved by the ORM guard ----------


def insert_job(session: Session, *, key: str, external: str = "job-1") -> int:
    session.execute(
        text(
            "INSERT INTO scheduled_jobs "
            "(scheduled_job_id, logical_job_key, job_type, scheduled_for, "
            " config_identity, created_at) "
            "VALUES (:external, :key, 'collect_market_data', :fire, '{}', :fire)"
        ),
        {"external": external, "key": key, "fire": FIRE_TIME},
    )
    return int(
        session.execute(
            text("SELECT id FROM scheduled_jobs WHERE logical_job_key = :key"),
            {"key": key},
        ).scalar_one()
    )


def start_attempt(
    session: Session, job_id: int, *, attempt: int = 1, external: str | None = None
) -> int:
    """An attempt can only be created RUNNING, so the helper cannot do otherwise."""
    identifier = external or str(uuid.uuid4())
    session.execute(
        text(
            "INSERT INTO job_attempts "
            "(job_attempt_id, scheduled_job_fk, attempt, status, correlation_id, "
            " started_at) "
            "VALUES (:external, :job, :attempt, 'RUNNING', 'corr', :started)"
        ),
        {
            "external": identifier,
            "job": job_id,
            "attempt": attempt,
            "started": FIRE_TIME,
        },
    )
    return int(
        session.execute(
            text("SELECT id FROM job_attempts WHERE job_attempt_id = :external"),
            {"external": identifier},
        ).scalar_one()
    )


def close_attempt(
    session: Session, attempt_id: int, *, status: str, error_class: str | None = None
) -> None:
    """The one permitted UPDATE, setting every terminal field at once."""
    session.execute(
        text(
            "UPDATE job_attempts SET status = :status, finished_at = :finished, "
            "error_class = :error_class WHERE id = :id"
        ),
        {
            "id": attempt_id,
            "status": status,
            "finished": FIRE_TIME,
            "error_class": error_class,
        },
    )


def settled_attempt(
    session: Session,
    job_id: int,
    *,
    attempt: int = 1,
    status: str = "FAILED",
    error_class: str | None = "interrupted",
) -> int:
    identifier = start_attempt(session, job_id, attempt=attempt)
    close_attempt(session, identifier, status=status, error_class=error_class)
    return identifier


def insert_report(session: Session, report_id: str = "report-1") -> str:
    session.execute(
        text(
            "INSERT INTO analysis_reports "
            "(report_id, report_kind, schema_version, as_of, filters, payload, "
            " report_hash, aggregator_version, simulated, generated_at) "
            "VALUES (:rid, 'provenance', '1', :as_of, '{}', '{}', :hash, '1', "
            " true, :as_of)"
        ),
        {"rid": report_id, "as_of": FIRE_TIME, "hash": "a" * 64},
    )
    return report_id


def insert_delivery(
    session: Session,
    report_id: str,
    *,
    recipient: str = "b" * 64,
    external: str = "delivery-1",
) -> int:
    session.execute(
        text(
            "INSERT INTO deliveries "
            "(delivery_id, report_id, channel, recipient_key, created_at) "
            "VALUES (:external, :rid, 'telegram', :recipient, :created)"
        ),
        {
            "external": external,
            "rid": report_id,
            "recipient": recipient,
            "created": FIRE_TIME,
        },
    )
    return int(
        session.execute(
            text("SELECT id FROM deliveries WHERE delivery_id = :external"),
            {"external": external},
        ).scalar_one()
    )


def start_delivery_attempt(
    session: Session, delivery_id: int, *, attempt: int = 1, external: str = "da-1"
) -> int:
    session.execute(
        text(
            "INSERT INTO delivery_attempts "
            "(delivery_attempt_id, delivery_fk, attempt, status, correlation_id, "
            " started_at) "
            "VALUES (:external, :d, :attempt, 'RUNNING', 'corr', :started)"
        ),
        {
            "external": external,
            "d": delivery_id,
            "attempt": attempt,
            "started": FIRE_TIME,
        },
    )
    return int(
        session.execute(
            text(
                "SELECT id FROM delivery_attempts WHERE delivery_attempt_id = :external"
            ),
            {"external": external},
        ).scalar_one()
    )


# --- the schema arrived ----------------------------------------------------


def test_the_phase_6_tables_exist_on_the_server(pg_schema: Engine) -> None:
    tables = set(inspect(pg_schema).get_table_names())
    assert set(PHASE_6_TABLES) <= tables


def test_every_phase_6_foreign_key_restricts(pg_schema: Engine) -> None:
    """No cascade anywhere. A cascade is how an audit trail disappears quietly.

    Read back from the server rather than from the model metadata: what the
    ORM declares and what the database enforces are two different facts, and
    only the second one protects the rows.
    """
    inspector = inspect(pg_schema)
    expected = {
        "job_attempts": {"scheduled_jobs", "analysis_reports"},
        "deliveries": {"analysis_reports"},
        "delivery_attempts": {"deliveries"},
        "scheduled_jobs": set(),
    }
    for table, referred in expected.items():
        keys = inspector.get_foreign_keys(table)
        assert {key["referred_table"] for key in keys} == referred, table
        for key in keys:
            assert key["options"].get("ondelete") == "RESTRICT", (table, key["name"])


def test_the_lifecycle_triggers_are_installed(pg_schema: Engine) -> None:
    """Named explicitly, so a silently missing trigger fails here and not later."""
    with pg_schema.connect() as connection:
        installed = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
                    "AND tgrelid::regclass::text = ANY(:tables)"
                ),
                {"tables": list(PHASE_6_TABLES)},
            )
        }
    assert installed == {
        "job_attempts_start_running",
        "job_attempts_close_once",
        "delivery_attempts_start_running",
        "delivery_attempts_close_once",
        "scheduled_jobs_immutable",
        "deliveries_immutable",
    }


# --- uniqueness, on a real server -----------------------------------------


def test_one_logical_job_key_means_one_row(pg_session: Session) -> None:
    insert_job(pg_session, key="c" * 64, external="a")
    with pytest.raises(IntegrityError):
        insert_job(pg_session, key="c" * 64, external="b")
    pg_session.rollback()


def test_a_retry_is_a_second_attempt_row(pg_session: Session) -> None:
    """The constraint that makes retrying possible, checked where it lives."""
    job = insert_job(pg_session, key="d" * 64)
    settled_attempt(pg_session, job, attempt=1)
    start_attempt(pg_session, job, attempt=2)
    count = pg_session.execute(
        text("SELECT count(*) FROM job_attempts WHERE scheduled_job_fk = :job"),
        {"job": job},
    ).scalar_one()
    assert count == 2


def test_the_same_attempt_number_twice_is_refused(pg_session: Session) -> None:
    job = insert_job(pg_session, key="e" * 64)
    start_attempt(pg_session, job, attempt=1)
    with pytest.raises(IntegrityError):
        start_attempt(pg_session, job, attempt=1)
    pg_session.rollback()


def test_one_report_channel_and_recipient_is_one_delivery(pg_session: Session) -> None:
    report = insert_report(pg_session)
    insert_delivery(pg_session, report, external="d1")
    with pytest.raises(IntegrityError):
        insert_delivery(pg_session, report, external="d2")
    pg_session.rollback()


# --- referential integrity, which SQLite could not have shown -------------


def test_an_attempt_for_a_nonexistent_job_is_refused(pg_session: Session) -> None:
    with pytest.raises(IntegrityError):
        start_attempt(pg_session, 9999)
    pg_session.rollback()


def test_an_attempt_citing_an_unknown_report_is_refused(pg_session: Session) -> None:
    """``report_id`` is a real reference, not a free-text label."""
    job = insert_job(pg_session, key="f" * 64)
    attempt = start_attempt(pg_session, job)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text(
                "UPDATE job_attempts SET status = 'SUCCEEDED', finished_at = :t, "
                "report_id = 'no-such-report' WHERE id = :id"
            ),
            {"id": attempt, "t": FIRE_TIME},
        )
    pg_session.rollback()


def test_a_delivery_for_a_nonexistent_report_is_refused(pg_session: Session) -> None:
    with pytest.raises(IntegrityError):
        insert_delivery(pg_session, "no-such-report")
    pg_session.rollback()


def test_a_cited_report_cannot_be_deleted_out_from_under_the_audit(
    pg_session: Session,
) -> None:
    """RESTRICT, demonstrated rather than declared.

    If this were CASCADE, deleting one report would silently take the record
    of the job that produced it and the delivery that carried it. The history
    of what the system did would then depend on what had since been tidied up.
    """
    report = insert_report(pg_session)
    job = insert_job(pg_session, key="1" * 64)
    attempt = start_attempt(pg_session, job)
    pg_session.execute(
        text(
            "UPDATE job_attempts SET status = 'SUCCEEDED', finished_at = :t, "
            "report_id = :rid WHERE id = :id"
        ),
        {"id": attempt, "t": FIRE_TIME, "rid": report},
    )
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text("DELETE FROM analysis_reports WHERE report_id = :rid"), {"rid": report}
        )
    pg_session.rollback()


def test_a_job_with_attempts_cannot_be_deleted(pg_session: Session) -> None:
    job = insert_job(pg_session, key="2" * 64)
    start_attempt(pg_session, job)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text("DELETE FROM scheduled_jobs WHERE id = :job"), {"job": job}
        )
    pg_session.rollback()


# --- CHECK constraints, evaluated by the server ---------------------------


@pytest.mark.parametrize("number", [0, -3])
def test_an_attempt_number_below_one_is_refused(
    pg_session: Session, number: int
) -> None:
    job = insert_job(pg_session, key="3" * 64)
    with pytest.raises(IntegrityError):
        start_attempt(pg_session, job, attempt=number)
    pg_session.rollback()


def test_a_status_outside_the_vocabulary_is_refused(pg_session: Session) -> None:
    """Server-side, so a writer that never loads the ORM cannot invent a state."""
    job = insert_job(pg_session, key="4" * 64)
    attempt = start_attempt(pg_session, job)
    with pytest.raises(IntegrityError):
        close_attempt(pg_session, attempt, status="PENDING")
    pg_session.rollback()


def test_a_close_must_record_when_it_finished(pg_session: Session) -> None:
    job = insert_job(pg_session, key="5" * 64)
    attempt = start_attempt(pg_session, job)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text("UPDATE job_attempts SET status = 'SUCCEEDED' WHERE id = :id"),
            {"id": attempt},
        )
    pg_session.rollback()


def test_a_succeeded_close_cannot_carry_an_error_class(pg_session: Session) -> None:
    job = insert_job(pg_session, key="6" * 64)
    attempt = start_attempt(pg_session, job)
    with pytest.raises(IntegrityError):
        close_attempt(pg_session, attempt, status="SUCCEEDED", error_class="interrupted")
    pg_session.rollback()


def test_an_unknown_delivery_outcome_must_carry_its_cause(pg_session: Session) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    attempt = start_delivery_attempt(pg_session, delivery)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text(
                "UPDATE delivery_attempts SET status = 'UNKNOWN', finished_at = :t "
                "WHERE id = :id"
            ),
            {"id": attempt, "t": FIRE_TIME},
        )
    pg_session.rollback()


def test_a_recipient_key_must_be_a_fingerprint(pg_session: Session) -> None:
    """A 64-character hash, so a plaintext chat id cannot be stored by accident.

    This is a *shape* check and nothing more. The database cannot know whether
    the fingerprint was derived from the configured allowlist; that belongs to
    the delivery writer, in a later step.
    """
    report = insert_report(pg_session)
    with pytest.raises(IntegrityError):
        insert_delivery(pg_session, report, recipient="-1001234567890")
    pg_session.rollback()


# --- P6S2-02: an attempt may only be created RUNNING (direct SQL) ----------


@pytest.mark.parametrize("status", ["SUCCEEDED", "FAILED", "SKIPPED"])
def test_a_job_attempt_cannot_be_inserted_terminal(
    pg_session: Session, status: str
) -> None:
    """A terminal row with no execution behind it is not a record of anything.

    The CHECK constraints cannot express this - they see one row and it is
    internally consistent. Only a trigger can say "this state is reached, not
    created".
    """
    job = insert_job(pg_session, key="7" * 64)
    with pytest.raises(IntegrityError, match="may only be created as RUNNING"):
        pg_session.execute(
            text(
                "INSERT INTO job_attempts "
                "(job_attempt_id, scheduled_job_fk, attempt, status, "
                " correlation_id, started_at, finished_at, error_class) "
                "VALUES ('x', :job, 1, :status, 'corr', :t, :t, :error_class)"
            ),
            {
                "job": job,
                "status": status,
                "t": FIRE_TIME,
                "error_class": None if status == "SUCCEEDED" else "interrupted",
            },
        )
    pg_session.rollback()


@pytest.mark.parametrize("status", ["CONFIRMED_SUCCESS", "FAILED", "UNKNOWN"])
def test_a_delivery_attempt_cannot_be_inserted_terminal(
    pg_session: Session, status: str
) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    with pytest.raises(IntegrityError, match="may only be created as RUNNING"):
        pg_session.execute(
            text(
                "INSERT INTO delivery_attempts "
                "(delivery_attempt_id, delivery_fk, attempt, status, "
                " correlation_id, started_at, finished_at, error_class) "
                "VALUES ('x', :d, 1, :status, 'corr', :t, :t, :error_class)"
            ),
            {
                "d": delivery,
                "status": status,
                "t": FIRE_TIME,
                "error_class": None if status == "CONFIRMED_SUCCESS" else "transport_timeout",
            },
        )
    pg_session.rollback()


def test_a_new_attempt_cannot_arrive_already_finished(pg_session: Session) -> None:
    job = insert_job(pg_session, key="8" * 64)
    with pytest.raises(IntegrityError, match="cannot carry a finished_at"):
        pg_session.execute(
            text(
                "INSERT INTO job_attempts "
                "(job_attempt_id, scheduled_job_fk, attempt, status, "
                " correlation_id, started_at, finished_at) "
                "VALUES ('x', :job, 1, 'RUNNING', 'corr', :t, :t)"
            ),
            {"job": job, "t": FIRE_TIME},
        )
    pg_session.rollback()


def test_a_new_attempt_cannot_arrive_already_failed(pg_session: Session) -> None:
    job = insert_job(pg_session, key="9" * 64)
    with pytest.raises(IntegrityError, match="cannot carry an error_class"):
        pg_session.execute(
            text(
                "INSERT INTO job_attempts "
                "(job_attempt_id, scheduled_job_fk, attempt, status, "
                " correlation_id, started_at, error_class) "
                "VALUES ('x', :job, 1, 'RUNNING', 'corr', :t, 'interrupted')"
            ),
            {"job": job, "t": FIRE_TIME},
        )
    pg_session.rollback()


# --- P6S2-01: exactly one close, through direct SQL -----------------------


@pytest.mark.parametrize(
    ("status", "error_class"),
    [("SUCCEEDED", None), ("FAILED", "interrupted"), ("SKIPPED", "lock_not_acquired")],
)
def test_each_terminal_close_is_accepted_once(
    pg_session: Session, status: str, error_class: str | None
) -> None:
    job = insert_job(pg_session, key="a" * 64)
    attempt = start_attempt(pg_session, job)
    close_attempt(pg_session, attempt, status=status, error_class=error_class)
    stored = pg_session.execute(
        text("SELECT status FROM job_attempts WHERE id = :id"), {"id": attempt}
    ).scalar_one()
    assert stored == status


def test_running_to_running_is_rejected(pg_session: Session) -> None:
    """A RUNNING attempt records no progress. There is nothing to update."""
    job = insert_job(pg_session, key="b" * 64)
    attempt = start_attempt(pg_session, job)
    with pytest.raises(IntegrityError, match="RUNNING is not a terminal state"):
        pg_session.execute(
            text("UPDATE job_attempts SET detail = '{}'::jsonb WHERE id = :id"),
            {"id": attempt},
        )
    pg_session.rollback()


def test_terminal_to_terminal_is_rejected(pg_session: Session) -> None:
    job = insert_job(pg_session, key="c" * 64)
    attempt = settled_attempt(pg_session, job, status="FAILED")
    with pytest.raises(IntegrityError, match="already closed"):
        close_attempt(pg_session, attempt, status="SUCCEEDED")
    pg_session.rollback()


def test_terminal_to_running_is_rejected(pg_session: Session) -> None:
    """A closed attempt is not reopened. The retry that was meant is a new row."""
    job = insert_job(pg_session, key="d" * 64)
    attempt = settled_attempt(pg_session, job, status="FAILED")
    with pytest.raises(IntegrityError, match="already closed"):
        pg_session.execute(
            text(
                "UPDATE job_attempts SET status = 'RUNNING', finished_at = NULL, "
                "error_class = NULL WHERE id = :id"
            ),
            {"id": attempt},
        )
    pg_session.rollback()


def test_a_second_identical_close_is_rejected(pg_session: Session) -> None:
    job = insert_job(pg_session, key="e" * 64)
    attempt = settled_attempt(pg_session, job, status="FAILED")
    with pytest.raises(IntegrityError, match="already closed"):
        close_attempt(pg_session, attempt, status="FAILED", error_class="interrupted")
    pg_session.rollback()


def test_a_terminal_detail_only_edit_is_rejected(pg_session: Session) -> None:
    job = insert_job(pg_session, key="f" * 64)
    attempt = settled_attempt(pg_session, job, status="SUCCEEDED", error_class=None)
    with pytest.raises(IntegrityError, match="already closed"):
        pg_session.execute(
            text("UPDATE job_attempts SET detail = '{\"x\": 1}'::jsonb WHERE id = :id"),
            {"id": attempt},
        )
    pg_session.rollback()


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("job_attempt_id", "'renamed'"),
        ("attempt", "9"),
        ("correlation_id", "'someone-elses'"),
        ("started_at", "'2030-01-01T00:00:00+00:00'::timestamptz"),
        ("id", "12345"),
    ],
)
def test_the_close_cannot_touch_an_immutable_field(
    pg_session: Session, column: str, value: str
) -> None:
    """Only the terminal result may change. The identity was decided at insert."""
    job = insert_job(pg_session, key="0" * 64)
    attempt = start_attempt(pg_session, job)
    with pytest.raises(IntegrityError, match="may only be closed"):
        pg_session.execute(
            text(
                f"UPDATE job_attempts SET status = 'SUCCEEDED', finished_at = :t, "
                f"{column} = {value} WHERE id = :id"
            ),
            {"id": attempt, "t": FIRE_TIME},
        )
    pg_session.rollback()


def test_the_close_cannot_reparent_the_attempt(pg_session: Session) -> None:
    job = insert_job(pg_session, key="1" * 63 + "0", external="one")
    other = insert_job(pg_session, key="2" * 63 + "0", external="two")
    attempt = start_attempt(pg_session, job)
    with pytest.raises(IntegrityError, match="may only be closed"):
        pg_session.execute(
            text(
                "UPDATE job_attempts SET status = 'SUCCEEDED', finished_at = :t, "
                "scheduled_job_fk = :other WHERE id = :id"
            ),
            {"other": other, "id": attempt, "t": FIRE_TIME},
        )
    pg_session.rollback()


@pytest.mark.parametrize("closed", [False, True])
def test_an_attempt_is_never_deleted(pg_session: Session, closed: bool) -> None:
    job = insert_job(pg_session, key="3" * 63 + "0")
    attempt = (
        settled_attempt(pg_session, job) if closed else start_attempt(pg_session, job)
    )
    with pytest.raises(IntegrityError, match="never deleted"):
        pg_session.execute(
            text("DELETE FROM job_attempts WHERE id = :id"), {"id": attempt}
        )
    pg_session.rollback()


def test_a_delivery_attempt_follows_the_same_lifecycle(pg_session: Session) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    attempt = start_delivery_attempt(pg_session, delivery)
    pg_session.execute(
        text(
            "UPDATE delivery_attempts SET status = 'UNKNOWN', finished_at = :t, "
            "error_class = 'transport_timeout' WHERE id = :id"
        ),
        {"id": attempt, "t": FIRE_TIME},
    )
    with pytest.raises(IntegrityError, match="already closed"):
        pg_session.execute(
            text(
                "UPDATE delivery_attempts SET status = 'CONFIRMED_SUCCESS', "
                "error_class = NULL WHERE id = :id"
            ),
            {"id": attempt},
        )
    pg_session.rollback()


# --- P6S2-01 and P6S2-02 through the ORM, on PostgreSQL -------------------
#
# The ORM guard must hold on this engine too, and must not be quietly passing
# because the trigger answered first. Each of these asserts SettledAttemptError
# specifically - the ORM's own exception, raised before any SQL is emitted.


def orm_job(session: Session, key: str = "7" * 63 + "0") -> int:
    return insert_job(session, key=key)


def test_orm_a_close_running_to_terminal_succeeds(pg_session: Session) -> None:
    job = orm_job(pg_session)
    attempt = JobAttempt(
        job_attempt_id="orm-1",
        scheduled_job_fk=job,
        attempt=1,
        status=JobAttemptStatus.RUNNING,
        correlation_id="corr",
        started_at=FIRE_TIME,
    )
    pg_session.add(attempt)
    pg_session.flush()
    attempt.status = JobAttemptStatus.SUCCEEDED
    attempt.finished_at = FIRE_TIME
    pg_session.flush()
    assert attempt.status == "SUCCEEDED"


def test_orm_a_terminal_attempt_cannot_be_edited(pg_session: Session) -> None:
    job = orm_job(pg_session)
    attempt = JobAttempt(
        job_attempt_id="orm-2",
        scheduled_job_fk=job,
        attempt=1,
        status=JobAttemptStatus.RUNNING,
        correlation_id="corr",
        started_at=FIRE_TIME,
    )
    pg_session.add(attempt)
    pg_session.flush()
    attempt.status = JobAttemptStatus.FAILED
    attempt.finished_at = FIRE_TIME
    attempt.error_class = JobErrorClass.INTERRUPTED
    pg_session.flush()

    attempt.detail = {"tampered": True}
    with pytest.raises(SettledAttemptError, match="already closed"):
        pg_session.flush()
    pg_session.rollback()


def test_orm_an_expired_terminal_attempt_cannot_be_reopened(
    pg_session: Session,
) -> None:
    """The case history could not see: expiry empties it, the row still knows."""
    job = orm_job(pg_session)
    attempt = JobAttempt(
        job_attempt_id="orm-3",
        scheduled_job_fk=job,
        attempt=1,
        status=JobAttemptStatus.RUNNING,
        correlation_id="corr",
        started_at=FIRE_TIME,
    )
    pg_session.add(attempt)
    pg_session.flush()
    attempt.status = JobAttemptStatus.SUCCEEDED
    attempt.finished_at = FIRE_TIME
    pg_session.flush()

    pg_session.expire(attempt)
    attempt.status = JobAttemptStatus.RUNNING
    attempt.finished_at = None
    with pytest.raises(SettledAttemptError, match="already closed"):
        pg_session.flush()
    pg_session.rollback()


def test_orm_a_running_attempt_cannot_be_edited(pg_session: Session) -> None:
    job = orm_job(pg_session)
    attempt = JobAttempt(
        job_attempt_id="orm-4",
        scheduled_job_fk=job,
        attempt=1,
        status=JobAttemptStatus.RUNNING,
        correlation_id="corr",
        started_at=FIRE_TIME,
    )
    pg_session.add(attempt)
    pg_session.flush()
    attempt.detail = {"progress": "halfway"}
    with pytest.raises(SettledAttemptError, match="only be updated by the one close"):
        pg_session.flush()
    pg_session.rollback()


def test_orm_a_terminal_insert_is_refused(pg_session: Session) -> None:
    job = orm_job(pg_session)
    pg_session.add(
        JobAttempt(
            job_attempt_id="orm-5",
            scheduled_job_fk=job,
            attempt=1,
            status=JobAttemptStatus.SUCCEEDED,
            correlation_id="corr",
            started_at=FIRE_TIME,
            finished_at=FIRE_TIME,
        )
    )
    with pytest.raises(SettledAttemptError, match="must be inserted as RUNNING"):
        pg_session.flush()
    pg_session.rollback()


def test_orm_a_terminal_delivery_attempt_insert_is_refused(
    pg_session: Session,
) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    pg_session.add(
        DeliveryAttempt(
            delivery_attempt_id="orm-6",
            delivery_fk=delivery,
            attempt=1,
            status=DeliveryAttemptStatus.CONFIRMED_SUCCESS,
            correlation_id="corr",
            started_at=FIRE_TIME,
            finished_at=FIRE_TIME,
        )
    )
    with pytest.raises(SettledAttemptError, match="must be inserted as RUNNING"):
        pg_session.flush()
    pg_session.rollback()


def test_orm_a_terminal_delivery_attempt_cannot_be_edited(
    pg_session: Session,
) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    attempt = DeliveryAttempt(
        delivery_attempt_id="orm-7",
        delivery_fk=delivery,
        attempt=1,
        status=DeliveryAttemptStatus.RUNNING,
        correlation_id="corr",
        started_at=FIRE_TIME,
    )
    pg_session.add(attempt)
    pg_session.flush()
    attempt.status = DeliveryAttemptStatus.UNKNOWN
    attempt.finished_at = FIRE_TIME
    attempt.error_class = DeliveryErrorClass.TRANSPORT_TIMEOUT
    pg_session.flush()

    attempt.finished_at = FIRE_TIME + timedelta(hours=1)
    with pytest.raises(SettledAttemptError, match="already closed"):
        pg_session.flush()
    pg_session.rollback()


# --- P6S2-03: the logical parents are immutable on the server -------------


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("scheduled_job_id", "'renamed'"),
        ("logical_job_key", "'" + "9" * 64 + "'"),
        ("job_type", "'run_research'"),
        ("scheduled_for", "'2030-01-01T00:00:00+00:00'::timestamptz"),
        ("config_identity", "'{\"changed\": true}'"),
        ("created_at", "'2030-01-01T00:00:00+00:00'::timestamptz"),
        ("id", "4242"),
    ],
)
def test_no_field_of_a_scheduled_job_can_be_updated(
    pg_session: Session, column: str, value: str
) -> None:
    """Every column is identity. There is no such thing as an incidental edit here.

    A changed `scheduled_for` or `config_identity` would make
    ``logical_job_key`` describe a job that no longer exists, and every attempt
    row would still point at it. The claim would then be guarding nothing.
    """
    job = insert_job(pg_session, key="5" * 63 + "0")
    with pytest.raises(IntegrityError, match="never updated or deleted"):
        pg_session.execute(
            text(f"UPDATE scheduled_jobs SET {column} = {value} WHERE id = :id"),
            {"id": job},
        )
    pg_session.rollback()


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("delivery_id", "'renamed'"),
        ("channel", "'telegram'"),
        ("recipient_key", "'" + "c" * 64 + "'"),
        ("created_at", "'2030-01-01T00:00:00+00:00'::timestamptz"),
        ("id", "4242"),
    ],
)
def test_no_field_of_a_delivery_can_be_updated(
    pg_session: Session, column: str, value: str
) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    with pytest.raises(IntegrityError, match="never updated or deleted"):
        pg_session.execute(
            text(f"UPDATE deliveries SET {column} = {value} WHERE id = :id"),
            {"id": delivery},
        )
    pg_session.rollback()


def test_a_deliverys_report_pointer_cannot_be_moved(pg_session: Session) -> None:
    """Re-pointing a delivery would make its attempts describe another report."""
    first = insert_report(pg_session, "report-1")
    insert_report(pg_session, "report-2")
    delivery = insert_delivery(pg_session, first)
    with pytest.raises(IntegrityError, match="never updated or deleted"):
        pg_session.execute(
            text("UPDATE deliveries SET report_id = 'report-2' WHERE id = :id"),
            {"id": delivery},
        )
    pg_session.rollback()


def test_a_scheduled_job_is_never_deleted(pg_session: Session) -> None:
    """Even with no attempts, so this is the trigger and not the foreign key."""
    job = insert_job(pg_session, key="6" * 63 + "0")
    with pytest.raises(IntegrityError, match="never updated or deleted"):
        pg_session.execute(
            text("DELETE FROM scheduled_jobs WHERE id = :id"), {"id": job}
        )
    pg_session.rollback()


def test_a_delivery_is_never_deleted(pg_session: Session) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    with pytest.raises(IntegrityError, match="never updated or deleted"):
        pg_session.execute(
            text("DELETE FROM deliveries WHERE id = :id"), {"id": delivery}
        )
    pg_session.rollback()


def test_the_identity_trigger_does_nothing_but_refuse(pg_session: Session) -> None:
    """It protects identity. It does not claim, retry or touch a child row.

    Asserted by counting across the refusal. The failing statement is wrapped
    in a savepoint, so rolling it back undoes the refused UPDATE and nothing
    else - which is what makes the two counts comparable at all. Rolling back
    the whole transaction instead would have discarded the attempt as well and
    compared two different worlds.
    """
    job = insert_job(pg_session, key="8" * 63 + "0")
    start_attempt(pg_session, job)
    before = pg_session.execute(text("SELECT count(*) FROM job_attempts")).scalar_one()
    assert before == 1

    savepoint = pg_session.begin_nested()
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text("UPDATE scheduled_jobs SET job_type = 'run_research' WHERE id = :id"),
            {"id": job},
        )
    savepoint.rollback()

    after = pg_session.execute(text("SELECT count(*) FROM job_attempts")).scalar_one()
    assert after == before
    # The job itself is untouched: the trigger refused, it did not repair.
    assert pg_session.execute(
        text("SELECT job_type FROM scheduled_jobs WHERE id = :id"), {"id": job}
    ).scalar_one() == "collect_market_data"


def test_phase_5_evidence_keeps_its_stronger_guarantee(pg_session: Session) -> None:
    """The Phase 6 guards did not loosen the Phase 5 one.

    An analysis report admits *no* UPDATE. An attempt admits exactly one.
    Adding the newer triggers must not have relaxed the older rule.
    """
    report = insert_report(pg_session)
    with pytest.raises(IntegrityError, match="append-only"):
        pg_session.execute(
            text("UPDATE analysis_reports SET schema_version = '2' WHERE report_id = :r"),
            {"r": report},
        )
    pg_session.rollback()


# --- the migration ---------------------------------------------------------


def test_the_migration_round_trips_and_phase_5_data_survives(pg_engine: Engine) -> None:
    """upgrade, seed, upgrade, check, verify, downgrade, verify, upgrade, check.

    The Phase 1-5 rows are written *before* the Phase 6 revision is applied
    and read back *after* it has been applied, removed and reapplied. A
    migration that is reversible on an empty database proves very little; the
    question an operator has is whether their data is still there.
    """
    config = _alembic_config(pg_engine)
    _reset(pg_engine)

    def phase_5_rows_intact(connection: object) -> None:
        assert connection.execute(
            text("SELECT count(*) FROM analysis_reports WHERE report_id = 'kept'")
        ).scalar_one() == 1
        assert connection.execute(
            text("SELECT count(*) FROM system_events WHERE component = 'phase6-test'")
        ).scalar_one() == 1

    try:
        command.upgrade(config, PHASE_5_HEAD)

        with pg_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO system_events "
                    "(occurred_at, component, event_type, severity, message, "
                    " created_at, updated_at) "
                    "VALUES (:t, 'phase6-test', 'marker', 'info', 'survives', :t, :t)"
                ),
                {"t": FIRE_TIME},
            )
            connection.execute(
                text(
                    "INSERT INTO analysis_reports "
                    "(report_id, report_kind, schema_version, as_of, filters, "
                    " payload, report_hash, aggregator_version, simulated, "
                    " generated_at) "
                    "VALUES ('kept', 'provenance', '1', :t, '{}', '{}', :h, '1', "
                    " true, :t)"
                ),
                {"t": FIRE_TIME, "h": "a" * 64},
            )

        command.upgrade(config, "head")
        command.check(config)
        with pg_engine.connect() as connection:
            assert set(PHASE_6_TABLES) <= set(inspect(connection).get_table_names())
            phase_5_rows_intact(connection)

        command.downgrade(config, PHASE_5_HEAD)
        with pg_engine.connect() as connection:
            assert not (set(PHASE_6_TABLES) & set(inspect(connection).get_table_names()))
            phase_5_rows_intact(connection)

        command.upgrade(config, "head")
        command.check(config)
        with pg_engine.connect() as connection:
            # "head" was this revision until Phase 7 step 5B1a added a later
            # one; what matters here is that head is reached and still
            # descends from the Phase 6 revision, with the Phase 5 rows intact.
            current = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            script = ScriptDirectory.from_config(config)
            assert current == script.get_current_head()
            assert PHASE_6_HEAD in {
                revision.revision for revision in script.walk_revisions("base", current)
            }
            phase_5_rows_intact(connection)
    finally:
        command.downgrade(config, "base")
        _reset(pg_engine)


def test_the_downgrade_removes_every_function_it_created(pg_engine: Engine) -> None:
    """Leaving a function behind would make the downgrade a partial one."""
    created = (
        "atlas_require_running_attempt",
        "atlas_reject_settled_attempt",
        "atlas_reject_identity_mutation",
    )

    def count(connection: object, name: str) -> int:
        return int(
            connection.execute(
                text("SELECT count(*) FROM pg_proc WHERE proname = :name"),
                {"name": name},
            ).scalar_one()
        )

    config = _alembic_config(pg_engine)
    _reset(pg_engine)
    try:
        command.upgrade(config, "head")
        with pg_engine.connect() as connection:
            for name in created:
                assert count(connection, name) == 1, name

        command.downgrade(config, PHASE_5_HEAD)
        with pg_engine.connect() as connection:
            for name in created:
                assert count(connection, name) == 0, name
            # The Phase 3 function the Phase 5 tables still need is untouched.
            assert count(connection, "atlas_reject_experiment_mutation") == 1
    finally:
        command.downgrade(config, "base")
        _reset(pg_engine)
