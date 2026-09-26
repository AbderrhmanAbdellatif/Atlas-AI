"""Real QueuePool, aborted transactions, and BaseException cleanup precedence."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool, QueuePool

from app.config import Settings
from app.observability import configure_logging
from app.scheduler.locks import job_lock
from app.scheduler.runner import AttemptNotClosed, JobResult, run_scheduled_job

pytestmark = pytest.mark.integration
MARKER = "QA_CLEANUP_SECRET_SYNTHETIC_C2"


@pytest.mark.parametrize("work_kind", [None, RuntimeError, KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("cleanup_kind", [RuntimeError, KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("stage", ["rollback", "close", "both"])
@pytest.mark.parametrize("timing", ["before", "after"])
def test_terminal_cleanup_precedence_and_pool_safety(
    pg_schema, work_kind, cleanup_kind, stage, timing, record_property,
):
    _exercise(pg_schema, work_kind, cleanup_kind, stage, timing, record_property)


def test_direct_connection_fallback_when_session_invalidate_fails(pg_schema, record_property):
    _exercise(pg_schema, RuntimeError, SystemExit, "both", "before", record_property,
              fail_invalidate=True)


def test_normal_abort_does_not_invalidate_a_clean_connection(pg_schema, record_property):
    _exercise(pg_schema, RuntimeError, RuntimeError, "none", "before", record_property)


def _exercise(engine_schema, work_kind, cleanup_kind, stage, timing, record_property,
              *, fail_invalidate=False):
    engine = create_engine(engine_schema.url, poolclass=QueuePool, pool_size=2, max_overflow=0)
    observer = create_engine(engine_schema.url, poolclass=NullPool)
    sessions = []
    invalidated = []
    pids = []
    contexts = []
    body = None if work_kind is None else work_kind("password=" + MARKER)
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)

    @event.listens_for(engine, "invalidate")
    def on_invalidate(dbapi_connection, connection_record, exception):
        invalidated.append(dbapi_connection.info.backend_pid)

    class FaultSession(Session):
        def commit(self):
            if len(sessions) == 2:
                pids.append(self.scalar(text("select pg_backend_pid()")))
                self.execute(text("select 1/0"))
            return super().commit()

        def _cleanup(self, name, action):
            inject = len(sessions) == 2 and stage in (name, "both")
            if inject and timing == "before":
                raise cleanup_kind("Bearer " + MARKER)
            action()
            if inject and timing == "after":
                raise cleanup_kind("Bearer " + MARKER)

        def rollback(self):
            self._cleanup("rollback", super().rollback)

        def close(self):
            self._cleanup("close", super().close)

        def invalidate(self):
            if fail_invalidate:
                raise KeyboardInterrupt("password=" + MARKER)
            return super().invalidate()

    def factory():
        session = FaultSession(engine, expire_on_commit=False)
        sessions.append(session)
        return session

    def work(context):
        contexts.append(context)
        assert not sessions[0].in_transaction()
        if body is not None:
            raise body
        return JobResult.succeeded(detail={"rows": 1})

    try:
        with pytest.raises(AttemptNotClosed) as caught:
            run_scheduled_job(
                engine=engine, session_factory=factory, job_type="run_research",
                scheduled_for=datetime(2026, 9, 26, tzinfo=UTC), config={}, work=work,
            )
        assert caught.value.__cause__ is body if body is not None else isinstance(
            caught.value.__cause__, DBAPIError,
        )
        assert engine.pool.checkedout() == 0
        assert all(not session.in_transaction() for session in sessions)
        with observer.connect() as connection:
            activity = [dict(row) for row in connection.execute(text(
                "select pid,state from pg_stat_activity where datname=current_database() "
                "and pid<>pg_backend_pid() and backend_type='client backend'"
            )).mappings()]
            locks = [dict(row) for row in connection.execute(text(
                "select pid from pg_locks where locktype='advisory' "
                "and database=(select oid from pg_database where datname=current_database())"
            )).mappings()]
            assert connection.scalar(text("select status from job_attempts")) == "RUNNING"
        assert not locks
        assert not any(row["state"].startswith("idle in transaction") for row in activity)
        hard_fallback = stage == "both" and timing == "before"
        if hard_fallback:
            assert invalidated == pids
            assert not any(row["pid"] == pids[0] for row in activity)
        else:
            assert not invalidated  # successful rollback/close must not discard twice
        with job_lock(observer, contexts[0].logical_job_key) as contender:
            assert contender is not None
        with engine.connect() as connection:
            next_pid = connection.scalar(text("select pg_backend_pid()"))
            if hard_fallback:
                assert next_pid != pids[0]
        output = stream.getvalue()
        assert MARKER not in output and MARKER not in str(caught.value)
        observation = dict(
            work="success" if work_kind is None else work_kind.__name__,
            cleanup=cleanup_kind.__name__, stage=stage, timing=timing,
            primary=type(caught.value).__name__, work_identity_preserved=body is None or
            caught.value.__cause__ is body, backend_pid=pids[0], next_pid=next_pid,
            invalidated_pids=invalidated, pool_checkedout=engine.pool.checkedout(),
            session_in_transaction=sessions[-1].in_transaction(),
            activity=activity, advisory_locks=locks, emitted_logs=output,
        )
        record_property("cleanup_evidence", json.dumps(observation))
    finally:
        for session in sessions:
            Session.rollback(session)
            Session.close(session)
        engine.dispose()
        observer.dispose()
        configure_logging(Settings(_env_file=None), force=True)
