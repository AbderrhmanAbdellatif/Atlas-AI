"""Step 9 on real PostgreSQL: /health/ready reads scheduler state, and only reads."""
from __future__ import annotations

import threading
import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from app.database.models import JobErrorClass, JobType
from app.scheduler.runner import JobFailure, JobResult, RunOutcome, run_scheduled_job
from tests.integration.conftest import database_url

pytestmark = pytest.mark.integration

SECRET = "SYNTHETIC-STEP9-PG-SECRET"
CONFIG = {"api_secret": SECRET, "symbols": ["BTC/USDT"]}


@pytest.fixture
def settings(pg_schema):
    session_module.dispose_engine()
    yield Settings(_env_file=None, environment="test", database_url=database_url())
    session_module.dispose_engine()


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def runner_engine(pg_schema):
    engine = create_engine(database_url(), pool_size=3, max_overflow=0)
    yield engine
    engine.dispose()


@pytest.fixture
def observer(pg_schema):
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def run(engine, work, *, minute=0, correlation="step9-pg-corr"):
    return run_scheduled_job(
        engine=engine, session_factory=sessionmaker(engine), job_type=JobType.COLLECT_MARKET_DATA,
        scheduled_for=datetime(2026, 9, 27, 0, minute, tzinfo=UTC), config=CONFIG, work=work,
        correlation_id=correlation)


def component(client):
    response = client.get("/health/ready")
    assert response.status_code == 200 and response.json()["status"] == "ok"
    return response, response.json()["components"]["scheduler"]


def snapshot(observer):
    with observer.connect() as c:
        return {t: [dict(r) for r in c.execute(text(
            f"SELECT xmin::text AS _xmin, * FROM {t} ORDER BY id")).mappings()]
            for t in ("scheduled_jobs", "job_attempts")}


def test_states_follow_the_latest_real_attempt(client, runner_engine):
    assert component(client)[1]["status"] == "disabled"
    run(runner_engine, lambda ctx: JobResult.succeeded())
    assert component(client)[1]["last_attempt_status"] == "SUCCEEDED"
    skip = JobErrorClass.TEST_CONSULTATION_NOT_AUTHORISED
    run(runner_engine, lambda ctx: JobResult.skipped(skip), minute=1)
    _, skipped = component(client)
    assert (skipped["status"], skipped["last_attempt_status"]) == ("ok", "SKIPPED")

    def fail(ctx):
        raise JobFailure(JobErrorClass.UPSTREAM_UNAVAILABLE)
    run(runner_engine, fail, minute=2)
    _, failed = component(client)
    assert (failed["status"], failed["last_attempt_status"]) == ("degraded", "FAILED")
    assert 0 <= failed["last_attempt_age_seconds"] < 120


def test_health_neither_waits_for_nor_touches_a_live_runners_lock(client, runner_engine,
                                                                  observer):
    entered, release = threading.Event(), threading.Event()
    seen = {}

    def work(ctx):
        entered.set()
        assert release.wait(30)
        return JobResult.succeeded()

    thread = threading.Thread(target=lambda: seen.setdefault("report", run(runner_engine, work)))
    thread.start()
    try:
        assert entered.wait(30)
        with observer.connect() as c:
            before = c.execute(text("SELECT pid FROM pg_locks WHERE locktype='advisory'")
                               ).scalars().all()
        started = time.monotonic()
        _, running = component(client)
        elapsed = time.monotonic() - started
        with observer.connect() as c:
            after = c.execute(text("SELECT pid FROM pg_locks WHERE locktype='advisory'")
                              ).scalars().all()
    finally:
        release.set()
        thread.join(60)
    assert (running["status"], running["last_attempt_status"]) == ("ok", "RUNNING")
    assert elapsed < 5
    # Exactly the runner's one lock, before and after: health took none.
    assert len(before) == 1 and after == before
    assert seen["report"].outcome is RunOutcome.SUCCEEDED


def test_the_read_is_a_read_only_transaction_that_writes_nothing(client, settings,
                                                                 runner_engine, observer):
    run(runner_engine, lambda ctx: JobResult.succeeded(), correlation="password=" + SECRET[:20])
    before = snapshot(observer)
    statements = []
    engine = session_module.get_engine(settings)
    event.listen(engine, "before_cursor_execute",
                 lambda c, cur, st, *a: statements.append(" ".join(st.split())))
    for _ in range(3):
        response, _ = component(client)
    assert snapshot(observer) == before  # byte-identical, incl. xmin
    joined = "\n".join(statements).lower()
    assert "set transaction read only" in joined
    for forbidden in ("insert", "update ", "delete", "advisory", "for update"):
        assert forbidden not in joined, forbidden
    for forbidden in (SECRET, "api_secret", "symbols", "password", "step9-pg-corr"):
        assert forbidden not in response.text, forbidden
    # Nothing leaked into the pooled connection, and nothing is left open.
    with engine.connect() as c:
        assert c.scalar(text("SHOW transaction_read_only")) == "off"
        assert c.scalar(text("SHOW statement_timeout")) == "0"
    with observer.connect() as c:
        assert c.scalar(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND backend_type='client backend' AND pid<>pg_backend_pid() "
            "AND xact_start IS NOT NULL")) == 0


def test_a_blocked_table_times_out_to_degraded_instead_of_hanging(client, runner_engine,
                                                                  observer):
    run(runner_engine, lambda ctx: JobResult.succeeded())
    with observer.connect() as holder:
        tx = holder.begin()
        holder.execute(text("LOCK TABLE job_attempts IN ACCESS EXCLUSIVE MODE"))
        started = time.monotonic()
        response = client.get("/health/ready")
        elapsed = time.monotonic() - started
        tx.rollback()
    body = response.json()
    # The API can still serve; only the scheduler component is degraded.
    assert response.status_code == 200 and body["status"] == "ok"
    assert body["components"]["scheduler"] == {
        "status": "degraded", "detail": "dependency unavailable",
        "last_attempt_status": None, "last_attempt_age_seconds": None}
    assert elapsed < 10
    assert component(client)[1]["status"] == "ok"  # recovers once the lock is gone
