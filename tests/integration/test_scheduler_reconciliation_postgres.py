"""Real ownership, process death and failure atomicity for Step 7."""
from __future__ import annotations

import io
import json
import multiprocessing
import time
from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from structlog.testing import capture_logs

import app.scheduler.reconciliation as reconciliation
from app.config import Settings
from app.database.models import JobAttempt, JobAttemptStatus, JobErrorClass, JobType
from app.observability import configure_logging
from app.scheduler.locks import job_lock, release_job_lock
from app.scheduler.reconciliation import (
    ReconciliationFailed,
    ReconciliationOwnershipLost,
    discover_candidates,
    reconcile_attempt,
    reconcile_stale_attempts,
)
from app.scheduler.reconciliation import (
    ReconciliationOutcome as Outcome,
)
from app.scheduler.runner import close_attempt, run_scheduled_job
from tests.integration.conftest import database_url
from tests.reconciliation_support import CONFIG, LEASE, NOW, OLD, key_for, seed

pytestmark = pytest.mark.integration


@pytest.fixture
def engine(pg_schema):
    engine = create_engine(database_url(), pool_size=1, max_overflow=0, pool_timeout=2)
    yield engine
    assert engine.pool.checkedout() == 0
    engine.dispose()


@pytest.fixture
def observer():
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def reconcile(engine, attempt_id, **kw):
    return reconcile_attempt(engine=engine, attempt_id=attempt_id, lease=LEASE, as_of=NOW, **kw)


def snapshot(engine):
    with engine.connect() as c:
        return {table: [dict(row) for row in c.execute(text(f"SELECT * FROM {table} ORDER BY id"))
                        .mappings()] for table in ("scheduled_jobs", "job_attempts")}


def proof(engine, observer, pid, record_property, *, ended=False):
    with observer.connect() as c:
        activity = c.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:p"), {"p": pid})
        locks = c.scalar(text("SELECT count(*) FROM pg_locks WHERE pid=:p AND locktype='advisory'"),
                         {"p": pid})
        transactions = c.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE "
                                     "datname=current_database() AND pid<>pg_backend_pid() "
                                     "AND state LIKE 'idle in transaction%'"))
    with engine.connect() as c:
        next_pid = c.scalar(text("SELECT pg_backend_pid()"))
        assert c.scalar(text("SELECT 1")) == 1
    data = dict(old_pid=pid, next_pid=next_pid, old_activity=activity, advisory_locks=locks,
                checkedout=engine.pool.checkedout())
    record_property("pool_evidence", json.dumps(data))
    assert locks == 0 and data["checkedout"] == 0 and transactions == 0
    if ended:
        assert activity == 0 and next_pid != pid
    with job_lock(observer, key_for()) as contender:
        assert contender is not None


def test_abandoned_closes_once_preserves_identity_parent_and_no_retry(engine, record_property):
    attempt_id = seed(engine)
    before = snapshot(engine)
    assert reconcile(engine, attempt_id).outcome is Outcome.RECONCILED
    assert reconcile(engine, attempt_id).outcome is Outcome.ALREADY_TERMINAL
    after = snapshot(engine)
    assert before["scheduled_jobs"] == after["scheduled_jobs"]
    assert len(after["job_attempts"]) == 1
    old, row = before["job_attempts"][0], after["job_attempts"][0]
    changed = {k for k in row if row[k] != old[k]}
    assert changed == {"status", "error_class", "finished_at"}
    assert row["status"] == "FAILED" and row["error_class"] == "interrupted"
    assert row["finished_at"] == NOW and row["detail"] is None
    assert not discover_candidates(engine=engine, lease=LEASE, as_of=NOW)
    with engine.begin() as c, pytest.raises(DBAPIError):
        c.execute(text("UPDATE job_attempts SET status='RUNNING' WHERE id=:id"), {"id": attempt_id})
    record_property("durable_result", json.dumps(row, default=str))


@pytest.mark.parametrize("age", [0, 3599, 3600])
def test_not_old_enough_never_takes_lock_or_writes(engine, monkeypatch, age):
    attempt_id = seed(engine, started_at=NOW - timedelta(seconds=age))
    before = snapshot(engine)
    monkeypatch.setattr(reconciliation, "job_lock", lambda *a: pytest.fail("not eligible"))
    assert reconcile(engine, attempt_id).outcome is Outcome.NOT_ELIGIBLE
    assert snapshot(engine) == before


def test_missing_and_empty_batch(engine):
    assert reconcile(engine, 9999).outcome is Outcome.NOT_FOUND
    assert reconcile_stale_attempts(engine=engine, lease=LEASE, as_of=NOW) == ()


def test_age_alone_never_overrides_live_advisory_owner(engine, observer):
    attempt_id = seed(engine)
    before = snapshot(engine)
    with job_lock(observer, key_for()) as owner:
        assert owner is not None
        assert reconcile(engine, attempt_id).outcome is Outcome.LOCK_NOT_ACQUIRED
        assert snapshot(engine) == before
    assert reconcile(engine, attempt_id).outcome is Outcome.RECONCILED


def test_transaction_is_short_and_same_backend_as_fresh_lock(engine, observer, monkeypatch,
                                                            record_property):
    attempt_id = seed(engine)
    observations = {}
    original = reconciliation.job_lock

    @contextmanager
    def observed_lock(*args):
        assert engine.pool.checkedout() == 0
        with observer.connect() as c:
            assert c.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname="
                                 "current_database() AND pid<>pg_backend_pid() "
                                 "AND xact_start IS NOT NULL")) == 0
        with original(*args) as handle:
            observations["lock_pid"] = handle.connection.scalar(text("SELECT pg_backend_pid()"))
            yield handle

    class ClosingSession(Session):
        def commit(self):
            observations["close_pid"] = self.scalar(text("SELECT pg_backend_pid()"))
            with job_lock(observer, key_for()) as contender:
                assert contender is None
            super().commit()

    monkeypatch.setattr(reconciliation, "job_lock", observed_lock)
    result = reconcile(engine, attempt_id, session_factory=ClosingSession)
    assert result.outcome is Outcome.RECONCILED
    assert observations["lock_pid"] == observations["close_pid"]
    record_property("transaction_boundary", json.dumps(observations))
    proof(engine, observer, observations["lock_pid"], record_property)


def _live_runner(url, ready):
    engine = create_engine(url)

    def work(context):
        with engine.connect() as c:
            pid = c.scalar(text("SELECT pid FROM pg_locks WHERE locktype='advisory' "
                                "AND database=(SELECT oid FROM pg_database "
                                "WHERE datname=current_database())"))
            attempt_id = c.scalar(text("SELECT id FROM job_attempts"))
        ready.send((pid, attempt_id))
        time.sleep(90)
        raise AssertionError("parent must kill this process")

    run_scheduled_job(engine=engine, session_factory=sessionmaker(engine),
                      job_type=JobType.COLLECT_MARKET_DATA, scheduled_for=OLD, config=CONFIG,
                      correlation_id="step7-real-process", work=work, now=lambda: OLD)


def test_real_runner_protected_then_process_death_reconciles(engine, observer, record_property):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_live_runner, args=(database_url(), child))
    process.start()
    try:
        assert parent.poll(30), "child did not commit RUNNING"
        pid, attempt_id = parent.recv()
        before = snapshot(engine)
        assert before["job_attempts"][0]["status"] == "RUNNING"
        with observer.connect() as c:
            assert c.scalar(text("SELECT count(*) FROM pg_locks WHERE pid=:p "
                                 "AND locktype='advisory'"), {"p": pid}) == 1
        assert reconcile(engine, attempt_id).outcome is Outcome.LOCK_NOT_ACQUIRED
        assert snapshot(engine) == before
        process.kill()
        process.join(10)
        assert not process.is_alive() and process.exitcode != 0
        deadline = time.monotonic() + 10
        while True:
            with observer.connect() as c:
                alive = c.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:p"),
                                 {"p": pid})
            if not alive or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        assert alive == 0
        assert snapshot(engine) == before
        assert reconcile(engine, attempt_id).outcome is Outcome.RECONCILED
        after = snapshot(engine)
        assert before["scheduled_jobs"] == after["scheduled_jobs"]
        assert len(after["job_attempts"]) == 1
        assert after["job_attempts"][0]["correlation_id"] == "step7-real-process"
        assert reconcile(engine, attempt_id).outcome is Outcome.ALREADY_TERMINAL
        proof(engine, observer, pid, record_property, ended=True)
        record_property("process_death", json.dumps(dict(pid=process.pid,
                        exitcode=process.exitcode, backend_pid=pid, outcome="reconciled")))
    finally:
        if process.is_alive():
            process.kill()
        process.join(10)
        parent.close()
        child.close()


def _reconciler(url, attempt_id, barrier, result):
    engine = create_engine(url, pool_size=1, max_overflow=0)
    original = reconciliation.job_lock

    @contextmanager
    def both_have_inspected(*args):
        # Both processes read RUNNING before either can try closing it.
        barrier.wait(20)
        with original(*args) as handle:
            yield handle

    reconciliation.job_lock = both_have_inspected
    try:
        outcome = reconcile(engine, attempt_id).outcome.value
        result.send((outcome, engine.pool.checkedout()))
    finally:
        engine.dispose()


def test_two_processes_only_one_terminal_transition(engine, record_property):
    attempt_id = seed(engine)
    before = snapshot(engine)
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    pipes = [ctx.Pipe(), ctx.Pipe()]
    processes = [ctx.Process(target=_reconciler,
                             args=(database_url(), attempt_id, barrier, pipe[1])) for pipe in pipes]
    try:
        for process in processes:
            process.start()
        results = []
        for parent, _ in pipes:
            assert parent.poll(30)
            results.append(parent.recv())
        for process in processes:
            process.join(10)
            assert process.exitcode == 0
        outcomes = [r[0] for r in results]
        assert outcomes.count("reconciled") == 1
        assert set(outcomes) <= {"reconciled", "already_terminal", "lock_not_acquired"}
        assert all(r[1] == 0 for r in results)
        after = snapshot(engine)
        assert after["scheduled_jobs"] == before["scheduled_jobs"]
        assert len(after["job_attempts"]) == 1
        record_property("concurrent_results", json.dumps(results))
    finally:
        for process in processes:
            if process.is_alive():
                process.kill()
            process.join(10)
        for parent, child in pipes:
            parent.close()
            child.close()


def test_state_is_rechecked_after_acquisition(engine, observer, monkeypatch):
    attempt_id = seed(engine)
    original = reconciliation.job_lock

    @contextmanager
    def finish_before_acquire(*args):
        with Session(observer) as s:
            row = s.get(JobAttempt, attempt_id)
            close_attempt(s, row, status=JobAttemptStatus.SUCCEEDED, finished_at=NOW)
            s.commit()
        with original(*args) as handle:
            yield handle

    monkeypatch.setattr(reconciliation, "job_lock", finish_before_acquire)
    assert reconcile(engine, attempt_id).outcome is Outcome.ALREADY_TERMINAL
    assert snapshot(engine)["job_attempts"][0]["status"] == "SUCCEEDED"


def test_busy_row_is_not_waited_on_or_changed(engine, observer):
    attempt_id = seed(engine)
    before = snapshot(engine)
    with observer.begin() as c:
        c.execute(text("SELECT id FROM job_attempts WHERE id=:id FOR UPDATE"), {"id": attempt_id})
        assert reconcile(engine, attempt_id).outcome is Outcome.ROW_BUSY
        assert snapshot(engine) == before
    assert reconcile(engine, attempt_id).outcome is Outcome.RECONCILED


def test_released_handle_is_not_liveness_evidence(engine, observer, monkeypatch, record_property):
    attempt_id = seed(engine)
    seen = {}
    original = reconciliation._require_ownership

    def released(handle, connection):
        seen["pid"] = connection.scalar(text("SELECT pg_backend_pid()"))
        release_job_lock(handle)
        original(handle, connection)

    monkeypatch.setattr(reconciliation, "_require_ownership", released)
    with pytest.raises(ReconciliationOwnershipLost):
        reconcile(engine, attempt_id)
    assert snapshot(engine)["job_attempts"][0]["status"] == "RUNNING"
    proof(engine, observer, seen["pid"], record_property, ended=True)


def test_backend_death_after_ownership_check_cannot_commit_on_other_session(
    engine, observer, monkeypatch, record_property,
):
    attempt_id = seed(engine)
    before = snapshot(engine)
    seen = {}

    def terminate_before_close(session, *args, **kwargs):
        seen["pid"] = session.scalar(text("SELECT pg_backend_pid()"))
        with observer.connect() as c:
            assert c.scalar(text("SELECT pg_terminate_backend(:p)"), {"p": seen["pid"]})
        close_attempt(session, *args, **kwargs)

    monkeypatch.setattr(reconciliation, "close_attempt", terminate_before_close)
    with pytest.raises(ReconciliationFailed):
        reconcile(engine, attempt_id)
    assert snapshot(engine) == before
    proof(engine, observer, seen["pid"], record_property, ended=True)


@pytest.mark.parametrize("failure_type", [RuntimeError, KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("stage", ["flush", "commit"])
@pytest.mark.parametrize("cleanup", ["normal", "before", "after", "invalidate",
                                     "rollback_before", "close_before"])
def test_failed_close_atomic_pool_and_cleanup_safety(engine, observer, record_property,
                                                   failure_type, stage, cleanup):
    attempt_id = seed(engine)
    before = snapshot(engine)
    fault = failure_type("password=SYNTHETIC-STEP7-PRIVATE")
    seen = {}

    class Broken(Session):
        def flush(self, *args, **kwargs):
            if stage == "flush" and self.dirty:
                try:
                    self.connection().execute(text("SELECT 1/0"))
                except DBAPIError:
                    raise fault from None
            return super().flush(*args, **kwargs)

        def commit(self):
            if stage == "commit":
                try:
                    self.execute(text("SELECT 1/0"))
                except DBAPIError:
                    raise fault from None
            return super().commit()

        def rollback(self):
            if cleanup in {"before", "invalidate", "rollback_before"}:
                raise fault
            super().rollback()
            if cleanup == "after":
                raise fault

        def close(self):
            if cleanup in {"before", "invalidate", "close_before"}:
                raise fault
            super().close()
            if cleanup == "after":
                raise fault

        def invalidate(self):
            if cleanup == "invalidate":
                raise fault
            super().invalidate()

    def factory(connection):
        # Do not start a connection transaction outside the Session.
        seen["pid"] = connection.connection.driver_connection.info.backend_pid
        return Broken(connection)

    expected = failure_type if failure_type is not RuntimeError else ReconciliationFailed
    with capture_logs() as logs, pytest.raises(expected) as caught:
        reconcile(engine, attempt_id, session_factory=factory)
    if expected is not ReconciliationFailed:
        assert caught.value is fault
    assert "PRIVATE" not in json.dumps(logs)
    assert snapshot(engine) == before
    proof(engine, observer, seen["pid"], record_property,
          ended=cleanup in {"before", "invalidate"})


def test_commit_acknowledgement_failure_is_not_reported_as_rolled_back(engine, observer,
                                                                     record_property):
    attempt_id = seed(engine)
    seen = {}

    class LostAck(Session):
        def commit(self):
            seen["pid"] = self.connection().connection.driver_connection.info.backend_pid
            super().commit()
            raise RuntimeError("synthetic lost acknowledgement")

    with pytest.raises(ReconciliationFailed):
        reconcile(engine, attempt_id, session_factory=LostAck)
    assert snapshot(engine)["job_attempts"][0]["status"] == "FAILED"
    assert reconcile(engine, attempt_id).outcome is Outcome.ALREADY_TERMINAL
    assert len(snapshot(engine)["job_attempts"]) == 1
    proof(engine, observer, seen["pid"], record_property)


def test_success_has_no_payload_in_logs_or_durable_detail(engine):
    attempt_id = seed(engine)
    with capture_logs() as logs:
        assert reconcile(engine, attempt_id).outcome is Outcome.RECONCILED
    assert "PRIVATE" not in json.dumps(logs)
    assert all("config" not in row and "payload" not in row for row in logs)
    row = snapshot(engine)["job_attempts"][0]
    assert row["detail"] is None and row["error_class"] == JobErrorClass.INTERRUPTED


def test_batch_advances_past_locked_candidate(engine, observer):
    first = seed(engine)
    second = seed(engine, fire=OLD + timedelta(minutes=1))
    with job_lock(observer, key_for()):
        result = reconcile_stale_attempts(engine=engine, lease=LEASE, as_of=NOW, limit=1)
        assert result[0].attempt_id == first
        assert result[0].outcome is Outcome.LOCK_NOT_ACQUIRED
        next_page = reconcile_stale_attempts(engine=engine, lease=LEASE, as_of=NOW,
                                             after_id=first, limit=1)
        assert next_page[0].attempt_id == second
        assert next_page[0].outcome is Outcome.RECONCILED


@pytest.mark.parametrize("kind", [RuntimeError, KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("timing", ["before", "after"])
def test_committed_close_survives_session_cleanup_faults(engine, observer, record_property,
                                                        kind, timing):
    attempt_id = seed(engine)
    seen = {}

    class Fault(Session):
        def commit(self):
            seen["pid"] = self.connection().connection.driver_connection.info.backend_pid
            super().commit()

        def close(self):
            if timing == "after":
                super().close()
            raise kind("Bearer SYNTHETIC-STEP7-PRIVATE")

    assert reconcile(engine, attempt_id, session_factory=Fault).outcome is Outcome.RECONCILED
    assert snapshot(engine)["job_attempts"][0]["status"] == "FAILED"
    proof(engine, observer, seen["pid"], record_property)


def test_wrong_session_binding_refused_without_mutation(engine, observer):
    attempt_id = seed(engine)
    before = snapshot(engine)
    with pytest.raises(ReconciliationFailed, match="must use the lock connection"):
        reconcile(engine, attempt_id, session_factory=lambda c: Session(observer))
    assert snapshot(engine) == before


def test_final_emitted_json_logs_suppress_cleanup_messages(engine):
    attempt_id = seed(engine)
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)

    class Fault(Session):
        def commit(self):
            raise RuntimeError("password=SYNTHETIC-STEP7-PRIVATE")

        def close(self):
            super().close()
            raise SystemExit("Bearer SYNTHETIC-STEP7-PRIVATE")

    try:
        with pytest.raises(ReconciliationFailed):
            reconcile(engine, attempt_id, session_factory=Fault)
        assert "SYNTHETIC-STEP7-PRIVATE" not in stream.getvalue()
        events = [json.loads(line) for line in stream.getvalue().splitlines()]
        assert any(e.get("event") == "runner.session_close_failed" for e in events)
        assert all("config" not in e and "payload" not in e for e in events)
        assert snapshot(engine)["job_attempts"][0]["status"] == "RUNNING"
    finally:
        configure_logging(Settings(_env_file=None), force=True)
