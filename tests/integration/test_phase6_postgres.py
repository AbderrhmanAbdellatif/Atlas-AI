"""Phase 6 persistence, on the engine that actually enforces it.

``tests/unit/test_phase6_schema.py`` runs on SQLite, which honours UNIQUE and
CHECK but - with this project's engine settings - does not enforce foreign
keys at all. So every claim about referential integrity, and every claim
about the server-side trigger, is made here or nowhere. Asserting a foreign
key on SQLite and calling it proven is how a schema ships with a cascade
nobody meant.

What is proven here:

* the unique constraints, on a real server;
* ``RESTRICT`` on every foreign key - and specifically that an execution
  record cannot be erased by deleting the report it cites;
* the CHECK constraints, evaluated server-side rather than by the ORM;
* the one-close trigger, exercised through raw SQL that never touches the
  ORM guard;
* the migration round-trip, with Phase 1-5 rows present across it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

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


def insert_attempt(
    session: Session,
    job_id: int,
    *,
    attempt: int = 1,
    status: str = "RUNNING",
    external: str | None = None,
) -> int:
    finished = None if status == "RUNNING" else FIRE_TIME
    error_class = "interrupted" if status in ("FAILED", "SKIPPED") else None
    session.execute(
        text(
            "INSERT INTO job_attempts "
            "(job_attempt_id, scheduled_job_fk, attempt, status, correlation_id, "
            " started_at, finished_at, error_class) "
            "VALUES (:external, :job, :attempt, :status, 'corr', :started, "
            " :finished, :error_class)"
        ),
        {
            "external": external or str(uuid.uuid4()),
            "job": job_id,
            "attempt": attempt,
            "status": status,
            "started": FIRE_TIME,
            "finished": finished,
            "error_class": error_class,
        },
    )
    return int(
        session.execute(
            text(
                "SELECT id FROM job_attempts WHERE scheduled_job_fk = :job "
                "AND attempt = :attempt"
            ),
            {"job": job_id, "attempt": attempt},
        ).scalar_one()
    )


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


# --- uniqueness, on a real server -----------------------------------------


def test_one_logical_job_key_means_one_row(pg_session: Session) -> None:
    insert_job(pg_session, key="c" * 64, external="a")
    with pytest.raises(IntegrityError):
        insert_job(pg_session, key="c" * 64, external="b")
    pg_session.rollback()


def test_a_retry_is_a_second_attempt_row(pg_session: Session) -> None:
    """The constraint that makes retrying possible, checked where it lives."""
    job = insert_job(pg_session, key="d" * 64)
    insert_attempt(pg_session, job, attempt=1, status="FAILED")
    insert_attempt(pg_session, job, attempt=2)
    count = pg_session.execute(
        text("SELECT count(*) FROM job_attempts WHERE scheduled_job_fk = :job"),
        {"job": job},
    ).scalar_one()
    assert count == 2


def test_the_same_attempt_number_twice_is_refused(pg_session: Session) -> None:
    job = insert_job(pg_session, key="e" * 64)
    insert_attempt(pg_session, job, attempt=1)
    with pytest.raises(IntegrityError):
        insert_attempt(pg_session, job, attempt=1)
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
        insert_attempt(pg_session, 9999)
    pg_session.rollback()


def test_an_attempt_citing_an_unknown_report_is_refused(pg_session: Session) -> None:
    """``report_id`` is a real reference, not a free-text label."""
    job = insert_job(pg_session, key="f" * 64)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text(
                "INSERT INTO job_attempts "
                "(job_attempt_id, scheduled_job_fk, attempt, status, "
                " correlation_id, started_at, report_id) "
                "VALUES ('x', :job, 1, 'RUNNING', 'corr', :started, 'no-such-report')"
            ),
            {"job": job, "started": FIRE_TIME},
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
    pg_session.execute(
        text(
            "INSERT INTO job_attempts "
            "(job_attempt_id, scheduled_job_fk, attempt, status, correlation_id, "
            " started_at, finished_at, report_id) "
            "VALUES ('y', :job, 1, 'SUCCEEDED', 'corr', :t, :t, :rid)"
        ),
        {"job": job, "t": FIRE_TIME, "rid": report},
    )
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text("DELETE FROM analysis_reports WHERE report_id = :rid"), {"rid": report}
        )
    pg_session.rollback()


def test_a_job_with_attempts_cannot_be_deleted(pg_session: Session) -> None:
    job = insert_job(pg_session, key="2" * 64)
    insert_attempt(pg_session, job)
    with pytest.raises(IntegrityError):
        pg_session.execute(text("DELETE FROM scheduled_jobs WHERE id = :job"), {"job": job})
    pg_session.rollback()


# --- CHECK constraints, evaluated by the server ---------------------------


@pytest.mark.parametrize(
    ("sql_fragment", "reason"),
    [
        ("attempt = 0", "attempt below one"),
        ("attempt = -3", "negative attempt"),
    ],
)
def test_an_attempt_number_below_one_is_refused(
    pg_session: Session, sql_fragment: str, reason: str
) -> None:
    job = insert_job(pg_session, key="3" * 64)
    number = int(sql_fragment.split("=")[1])
    with pytest.raises(IntegrityError):
        insert_attempt(pg_session, job, attempt=number)
    pg_session.rollback()


def test_a_status_outside_the_vocabulary_is_refused(pg_session: Session) -> None:
    """Server-side, so a writer that never loads the ORM cannot invent a state."""
    job = insert_job(pg_session, key="4" * 64)
    with pytest.raises(IntegrityError):
        insert_attempt(pg_session, job, status="PENDING")
    pg_session.rollback()


def test_a_running_attempt_with_a_finish_time_is_refused(pg_session: Session) -> None:
    job = insert_job(pg_session, key="5" * 64)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text(
                "INSERT INTO job_attempts "
                "(job_attempt_id, scheduled_job_fk, attempt, status, "
                " correlation_id, started_at, finished_at) "
                "VALUES ('z', :job, 1, 'RUNNING', 'corr', :t, :t)"
            ),
            {"job": job, "t": FIRE_TIME},
        )
    pg_session.rollback()


def test_an_unknown_delivery_outcome_must_carry_its_cause(pg_session: Session) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text(
                "INSERT INTO delivery_attempts "
                "(delivery_attempt_id, delivery_fk, attempt, status, "
                " correlation_id, started_at, finished_at) "
                "VALUES ('a', :d, 1, 'UNKNOWN', 'corr', :t, :t)"
            ),
            {"d": delivery, "t": FIRE_TIME},
        )
    pg_session.rollback()


def test_a_recipient_key_must_be_a_fingerprint(pg_session: Session) -> None:
    """A 64-character hash, so a plaintext chat id cannot be stored by accident."""
    report = insert_report(pg_session)
    with pytest.raises(IntegrityError):
        insert_delivery(pg_session, report, recipient="-1001234567890")
    pg_session.rollback()


# --- the one-close trigger -------------------------------------------------


def test_the_server_permits_exactly_one_close(pg_session: Session) -> None:
    """Through raw SQL: the ORM guard is bypassed entirely here.

    docs/phase-6.md §8.3 claims an attempt is closed once. On SQLite only the
    ORM can enforce that. On PostgreSQL the trigger does, which is what makes
    the claim true for a writer that uses psql.
    """
    job = insert_job(pg_session, key="6" * 64)
    attempt = insert_attempt(pg_session, job)

    pg_session.execute(
        text(
            "UPDATE job_attempts SET status = 'FAILED', finished_at = :t, "
            "error_class = 'interrupted' WHERE id = :id"
        ),
        {"id": attempt, "t": FIRE_TIME},
    )
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text(
                "UPDATE job_attempts SET status = 'SUCCEEDED', error_class = NULL "
                "WHERE id = :id"
            ),
            {"id": attempt},
        )
    pg_session.rollback()


def test_the_server_refuses_to_reparent_an_attempt(pg_session: Session) -> None:
    job = insert_job(pg_session, key="7" * 64, external="one")
    other = insert_job(pg_session, key="8" * 64, external="two")
    attempt = insert_attempt(pg_session, job)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text("UPDATE job_attempts SET scheduled_job_fk = :other WHERE id = :id"),
            {"other": other, "id": attempt},
        )
    pg_session.rollback()


def test_the_server_refuses_to_delete_an_attempt(pg_session: Session) -> None:
    job = insert_job(pg_session, key="9" * 64)
    attempt = insert_attempt(pg_session, job)
    with pytest.raises(IntegrityError):
        pg_session.execute(text("DELETE FROM job_attempts WHERE id = :id"), {"id": attempt})
    pg_session.rollback()


def test_a_delivery_attempt_is_closed_once_on_the_server(pg_session: Session) -> None:
    report = insert_report(pg_session)
    delivery = insert_delivery(pg_session, report)
    pg_session.execute(
        text(
            "INSERT INTO delivery_attempts "
            "(delivery_attempt_id, delivery_fk, attempt, status, correlation_id, "
            " started_at) VALUES ('a', :d, 1, 'RUNNING', 'corr', :t)"
        ),
        {"d": delivery, "t": FIRE_TIME},
    )
    pg_session.execute(
        text(
            "UPDATE delivery_attempts SET status = 'UNKNOWN', finished_at = :t, "
            "error_class = 'transport_timeout' WHERE delivery_attempt_id = 'a'"
        ),
        {"t": FIRE_TIME},
    )
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text(
                "UPDATE delivery_attempts SET status = 'CONFIRMED_SUCCESS', "
                "error_class = NULL WHERE delivery_attempt_id = 'a'"
            )
        )
    pg_session.rollback()


def test_phase_5_evidence_keeps_its_stronger_guarantee(pg_session: Session) -> None:
    """The two rules are separate and the Phase 6 one did not loosen the Phase 5 one.

    An analysis report admits *no* UPDATE. An attempt admits exactly one.
    Adding the weaker trigger must not have relaxed the stronger one.
    """
    report = insert_report(pg_session)
    with pytest.raises(IntegrityError):
        pg_session.execute(
            text("UPDATE analysis_reports SET schema_version = '2' WHERE report_id = :r"),
            {"r": report},
        )
    pg_session.rollback()


# --- the migration ---------------------------------------------------------


def test_the_migration_round_trips_and_phase_5_data_survives(pg_engine: Engine) -> None:
    """upgrade, check, downgrade to the Phase 5 head, upgrade, current.

    The Phase 1-5 rows are written *before* the Phase 6 revision is applied
    and read back *after* it has been applied, removed and reapplied. A
    migration that is reversible on an empty database proves very little; the
    question an operator has is whether their data is still there.
    """
    config = _alembic_config(pg_engine)
    _reset(pg_engine)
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
        with pg_engine.connect() as connection:
            assert set(PHASE_6_TABLES) <= set(inspect(connection).get_table_names())

        command.downgrade(config, PHASE_5_HEAD)
        with pg_engine.connect() as connection:
            present = set(inspect(connection).get_table_names())
            assert not (set(PHASE_6_TABLES) & present)
            assert connection.execute(
                text("SELECT count(*) FROM analysis_reports WHERE report_id = 'kept'")
            ).scalar_one() == 1
            assert connection.execute(
                text("SELECT count(*) FROM system_events WHERE component = 'phase6-test'")
            ).scalar_one() == 1

        command.upgrade(config, "head")
        with pg_engine.connect() as connection:
            assert connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one() == PHASE_6_HEAD
            assert connection.execute(
                text("SELECT count(*) FROM analysis_reports WHERE report_id = 'kept'")
            ).scalar_one() == 1
            assert connection.execute(
                text("SELECT count(*) FROM system_events WHERE component = 'phase6-test'")
            ).scalar_one() == 1
    finally:
        command.downgrade(config, "base")
        _reset(pg_engine)


def test_the_downgrade_removes_the_trigger_function_it_created(
    pg_engine: Engine,
) -> None:
    """Leaving a function behind would make the downgrade a partial one."""
    config = _alembic_config(pg_engine)
    _reset(pg_engine)
    try:
        command.upgrade(config, "head")
        with pg_engine.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM pg_proc "
                    "WHERE proname = 'atlas_reject_settled_attempt'"
                )
            ).scalar_one() == 1

        command.downgrade(config, PHASE_5_HEAD)
        with pg_engine.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM pg_proc "
                    "WHERE proname = 'atlas_reject_settled_attempt'"
                )
            ).scalar_one() == 0
            # The Phase 3 function the Phase 5 tables still need is untouched.
            assert connection.execute(
                text(
                    "SELECT count(*) FROM pg_proc "
                    "WHERE proname = 'atlas_reject_experiment_mutation'"
                )
            ).scalar_one() == 1
    finally:
        command.downgrade(config, "base")
        _reset(pg_engine)
