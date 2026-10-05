"""Phase 7 step 5B2 on real PostgreSQL: the manual research consumer.

Real advisory locks, the accepted runner and a real Phase 4 evaluation (rows
written by the accepted services through ``seed_rule``). The invariant that
matters most: two consumers on one request produce one scheduled job and one
attempt - never an attempt 2.
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from app.database.identity import manual_research_identity
from app.database.models import ResearchRunRequest
from app.scheduler import manual_research
from app.scheduler import research_jobs as jobs
from app.scheduler.manual_research import ConsumerOutcome, consume_one_manual_request
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.reconciliation import AttemptLease, reconcile_stale_attempts
from tests.integration.conftest import database_url
from tests.phase3_helpers import NOW
from tests.step12_support import RESEARCH_FIRE, seed_rule, step12_settings

pytestmark = pytest.mark.integration

SIDE = ("analysis_reports", "deliveries", "delivery_attempts")


@pytest.fixture
def engine(pg_schema):
    """Sized like the scheduler service's own engine: five connections, no overflow."""
    engine = create_engine(database_url(), pool_size=5, max_overflow=0, pool_timeout=5)
    yield engine
    assert engine.pool.checkedout() == 0
    engine.dispose()


@pytest.fixture
def observer(pg_schema):
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


@pytest.fixture
def history(engine):
    with sessionmaker(engine)() as session:
        return seed_rule(session)


@pytest.fixture
def no_reports_or_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.evaluation.report as phase5_report
    import app.reporting.delivery as delivery
    import app.scheduler.pipeline as pipeline

    def forbidden(*_a: Any, **_k: Any) -> None:
        raise AssertionError("a manual research run reached reporting or delivery")

    monkeypatch.setattr(phase5_report, "build_evaluation_report", forbidden)
    monkeypatch.setattr(delivery, "deliver_report", forbidden)
    monkeypatch.setattr(jobs, "run_report_job", forbidden)
    monkeypatch.setattr(pipeline, "run_pipeline", forbidden)


def scalar(observer, sql: str, **params: Any) -> Any:
    with observer.connect() as c:
        return c.scalar(text(sql), params)


def advisory_locks(observer) -> int:
    return scalar(observer, "SELECT count(*) FROM pg_locks WHERE locktype='advisory'")


def request(engine, history, role: str = "development", *, at=RESEARCH_FIRE,
            key: str | None = None, stored_key: str | None = None) -> ResearchRunRequest:
    """A request row exactly as the submission route records it."""
    stored = history["proposal"].stored
    run_request_id = str(uuid.uuid4())
    identity = manual_research_identity(
        run_request_id=run_request_id, specification_id=stored.specification_id,
        specification_version=stored.version, split_role=role, requested_at=at)
    row = ResearchRunRequest(
        run_request_id=run_request_id, idempotency_key=key or f"consumer-{uuid.uuid4().hex[:16]}",
        request_fingerprint="f" * 64, specification_id=stored.specification_id,
        specification_version=stored.version, split_role=role, requested_at=at,
        logical_job_key=stored_key or identity.logical_job_key)
    with sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(row)
        session.commit()
    return row


def consume(engine, *, settings: Settings | None = None, **kwargs: Any):
    return consume_one_manual_request(engine=engine, session_factory=sessionmaker(engine),
                                      settings=settings or step12_settings(),
                                      now=lambda: NOW, **kwargs)


def api_view(path: str) -> list[dict[str, Any]]:
    session_module.dispose_engine()
    settings = Settings(_env_file=None, environment="test", database_url=database_url())
    with TestClient(create_app(settings)) as client:
        body = client.get(path).json()
    session_module.dispose_engine()
    return body["items"]


# --------------------------------------------------------------------------
# 1. One request, end to end
# --------------------------------------------------------------------------


def test_a_queued_request_runs_once_through_the_runner(engine, observer, history,
                                                       no_reports_or_delivery) -> None:
    row = request(engine, history, "validation")
    evaluations = scalar(observer, "SELECT count(*) FROM hypothesis_evaluations")
    side = {t: scalar(observer, f"SELECT count(*) FROM {t}") for t in SIDE}
    result = consume(engine)
    assert result.outcome is ConsumerOutcome.RAN and result.run_request_id == row.run_request_id
    assert result.report.outcome.value == "succeeded"
    with observer.connect() as c:
        job = c.execute(text("SELECT id, job_type, scheduled_for, logical_job_key, "
                             "config_identity FROM scheduled_jobs")).one()
        attempts = c.execute(text("SELECT job_attempt_id, attempt, status FROM job_attempts")
                             ).all()
    assert job.job_type == "run_research" and job.logical_job_key == row.logical_job_key
    assert job.scheduled_for == RESEARCH_FIRE
    assert '"trigger":"manual"' in job.config_identity
    assert [(a.attempt, a.status) for a in attempts] == [(1, "SUCCEEDED")]
    assert scalar(observer, "SELECT count(*) FROM hypothesis_evaluations") == evaluations + 1
    assert scalar(observer, "SELECT split_role FROM hypothesis_evaluations ORDER BY id DESC "
                            "LIMIT 1") == "validation"
    assert {t: scalar(observer, f"SELECT count(*) FROM {t}") for t in SIDE} == side
    assert advisory_locks(observer) == 0

    (listed,) = api_view("/operations/research-requests")
    assert (listed["run_request_id"], listed["status"], listed["job_attempt_id"]) == (
        row.run_request_id, "succeeded", attempts[0].job_attempt_id)
    (attempt,) = api_view("/operations/attempts")
    assert (attempt["trigger"], attempt["run_request_id"]) == ("manual", row.run_request_id)
    assert api_view("/operations/scheduled-groups") == []


def test_running_is_visible_while_the_run_is_in_progress(engine, observer, history,
                                                         monkeypatch) -> None:
    row = request(engine, history)
    seen: dict[str, Any] = {}
    real = jobs.evaluate_specification

    def observing(*args: Any, **kwargs: Any):
        (listed,) = api_view("/operations/research-requests")
        seen["status"] = listed["status"]
        return real(*args, **kwargs)

    monkeypatch.setattr(jobs, "evaluate_specification", observing)
    consume(engine)
    assert seen == {"status": "running"}
    (listed,) = api_view("/operations/research-requests")
    assert listed["status"] == "succeeded" and listed["run_request_id"] == row.run_request_id


# --------------------------------------------------------------------------
# 2. Two consumers, one request: one job, one attempt, never attempt 2
# --------------------------------------------------------------------------


def _race(engine, *, hold: float, monkeypatch) -> list[ConsumerOutcome]:
    real = jobs.evaluate_specification

    def slow(*args: Any, **kwargs: Any):
        time.sleep(hold)
        return real(*args, **kwargs)

    monkeypatch.setattr(jobs, "evaluate_specification", slow)
    barrier = threading.Barrier(2)

    def one(_: int) -> ConsumerOutcome:
        barrier.wait(timeout=30)
        return consume(engine).outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted(pool.map(one, range(2)))


def test_two_simultaneous_consumers_make_one_attempt(engine, observer, history,
                                                     monkeypatch) -> None:
    row = request(engine, history)
    evaluations = scalar(observer, "SELECT count(*) FROM hypothesis_evaluations")
    outcomes = _race(engine, hold=1.5, monkeypatch=monkeypatch)
    assert outcomes == sorted([ConsumerOutcome.RAN, ConsumerOutcome.LOCK_BUSY])
    assert scalar(observer, "SELECT count(*) FROM scheduled_jobs") == 1
    assert scalar(observer, "SELECT count(*) FROM job_attempts") == 1
    assert scalar(observer, "SELECT max(attempt) FROM job_attempts") == 1
    assert scalar(observer, "SELECT count(*) FROM hypothesis_evaluations") == evaluations + 1
    assert scalar(observer, "SELECT logical_job_key FROM scheduled_jobs") == row.logical_job_key
    assert advisory_locks(observer) == 0


def test_the_attempt_2_interleaving_cannot_happen(engine, observer, history) -> None:
    """The exact path to an attempt 2, forced, and shut by the consumer lock.

    Consumer A has selected the request and is about to run it. Consumer B
    starts now. Without the consumer lock B would select the same unclaimed
    request, wait, and call the runner after A finished: the per-job lock is
    free by then, the claim already exists, and the runner records attempt 2.
    With the lock, B never selects.
    """
    request(engine, history)
    a_ready, b_selected, a_done = threading.Event(), threading.Event(), threading.Event()

    def a_run(**kwargs: Any):
        a_ready.set()
        b_selected.wait(timeout=3)  # B gets every chance to select first
        try:
            return jobs.run_research_job(**kwargs)
        finally:
            a_done.set()

    def b_run(**kwargs: Any):
        b_selected.set()
        a_done.wait(timeout=60)  # run only after A has finished and released its job lock
        return jobs.run_research_job(**kwargs)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(consume, engine, run=a_run)
        assert a_ready.wait(timeout=30)
        second = pool.submit(consume, engine, run=b_run)
        outcomes = (first.result(timeout=120).outcome, second.result(timeout=120).outcome)
    assert outcomes == (ConsumerOutcome.RAN, ConsumerOutcome.LOCK_BUSY)
    assert not b_selected.is_set()
    assert scalar(observer, "SELECT count(*) FROM job_attempts") == 1
    assert scalar(observer, "SELECT max(attempt) FROM job_attempts") == 1
    assert advisory_locks(observer) == 0


def test_a_late_second_consumer_finds_nothing_and_makes_no_attempt_2(engine, observer,
                                                                     history) -> None:
    request(engine, history)
    assert consume(engine).outcome is ConsumerOutcome.RAN
    assert consume(engine).outcome is ConsumerOutcome.NO_REQUEST
    assert scalar(observer, "SELECT count(*) FROM job_attempts") == 1
    assert scalar(observer, "SELECT max(attempt) FROM job_attempts") == 1


# --------------------------------------------------------------------------
# 3. FIFO, no re-pick, one per tick
# --------------------------------------------------------------------------


def test_requests_run_oldest_first_one_per_tick(engine, observer, history) -> None:
    late = request(engine, history, "validation", at=RESEARCH_FIRE + timedelta(minutes=2))
    early = request(engine, history, "development", at=RESEARCH_FIRE)
    tie = request(engine, history, "validation", at=RESEARCH_FIRE)
    order = []
    for _ in range(3):
        result = consume(engine)
        assert result.outcome is ConsumerOutcome.RAN
        order.append(result.run_request_id)
        assert scalar(observer, "SELECT count(*) FROM job_attempts") == len(order)
    assert order == [early.run_request_id, tie.run_request_id, late.run_request_id]
    assert consume(engine).outcome is ConsumerOutcome.NO_REQUEST


def test_a_failed_run_is_never_picked_again(engine, observer, history, monkeypatch) -> None:
    row = request(engine, history)

    def explode(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("research blew up")

    monkeypatch.setattr(jobs, "evaluate_specification", explode)
    result = consume(engine)
    assert result.outcome is ConsumerOutcome.RAN and result.report.outcome.value == "failed"
    assert advisory_locks(observer) == 0
    monkeypatch.undo()
    assert consume(engine).outcome is ConsumerOutcome.NO_REQUEST
    assert scalar(observer, "SELECT count(*) FROM job_attempts") == 1
    (listed,) = api_view("/operations/research-requests")
    assert (listed["run_request_id"], listed["status"]) == (row.run_request_id, "failed")


def test_a_crash_before_the_claim_leaves_the_request_queued(engine, observer, history) -> None:
    row = request(engine, history)

    def dies_before_claim(**_kwargs: Any) -> None:
        raise RuntimeError("process died before the runner claimed")

    with pytest.raises(RuntimeError):
        consume(engine, run=dies_before_claim)
    assert advisory_locks(observer) == 0
    assert scalar(observer, "SELECT count(*) FROM scheduled_jobs") == 0
    (listed,) = api_view("/operations/research-requests")
    assert listed["status"] == "queued"
    result = consume(engine)
    assert (result.outcome, result.run_request_id) == (ConsumerOutcome.RAN, row.run_request_id)


def test_a_stale_running_attempt_is_closed_by_reconciliation_not_retried(
    engine, observer, history
) -> None:
    """The process died after the claim: RUNNING stays until reconciliation."""
    row = request(engine, history)
    job = jobs.ManualResearchJob.from_request(row)
    with observer.begin() as c:
        job_id = c.execute(text(
            "INSERT INTO scheduled_jobs (scheduled_job_id, logical_job_key, job_type, "
            "scheduled_for, config_identity, created_at) VALUES (:sid, :key, 'run_research', "
            ":at, :cfg, :at) RETURNING id"), {
                "sid": str(uuid.uuid4()), "key": row.logical_job_key, "at": job.scheduled_for,
                "cfg": __import__("app.database.identity", fromlist=["x"])
                .canonical_config_identity(job.config())}).scalar_one()
        c.execute(text(
            "INSERT INTO job_attempts (job_attempt_id, scheduled_job_fk, attempt, status, "
            "correlation_id, started_at) VALUES (:aid, :fk, 1, 'RUNNING', :cid, :at)"),
            {"aid": str(uuid.uuid4()), "fk": job_id, "cid": str(uuid.uuid4()),
             "at": NOW - timedelta(hours=3)})
    assert consume(engine).outcome is ConsumerOutcome.NO_REQUEST
    (listed,) = api_view("/operations/research-requests")
    assert listed["status"] == "running"
    results = reconcile_stale_attempts(engine=engine, lease=AttemptLease(3600, 600), as_of=NOW)
    assert [r.outcome.value for r in results] == ["reconciled"]
    assert scalar(observer, "SELECT status FROM job_attempts") == "FAILED"
    assert scalar(observer, "SELECT error_class FROM job_attempts") == "interrupted"
    assert consume(engine).outcome is ConsumerOutcome.NO_REQUEST
    (listed,) = api_view("/operations/research-requests")
    assert listed["status"] == "failed"
    assert scalar(observer, "SELECT count(*) FROM job_attempts") == 1


# --------------------------------------------------------------------------
# 4. Lock released on every path; identity mismatch runs nothing
# --------------------------------------------------------------------------


def test_the_consumer_lock_is_released_on_every_path(engine, observer, history,
                                                     monkeypatch) -> None:
    assert consume(engine).outcome is ConsumerOutcome.NO_REQUEST
    assert advisory_locks(observer) == 0
    stored = history["proposal"].stored
    mismatch = request(engine, history, stored_key="0" * 64)
    result = consume(engine)
    assert (result.outcome, result.run_request_id) == (ConsumerOutcome.IDENTITY_MISMATCH,
                                                       mismatch.run_request_id)
    assert advisory_locks(observer) == 0
    assert scalar(observer, "SELECT count(*) FROM scheduled_jobs") == 0
    assert scalar(observer, "SELECT count(*) FROM job_attempts") == 0
    assert scalar(observer, "SELECT logical_job_key FROM research_run_requests") == "0" * 64
    assert stored.specification_id  # the request named a real specification


def test_a_busy_consumer_lock_is_a_no_op(engine, observer, history) -> None:
    from app.scheduler.locks import job_lock

    request(engine, history)
    with job_lock(engine, manual_research.MANUAL_CONSUMER_LOCK) as held:
        assert held is not None
        assert consume(engine).outcome is ConsumerOutcome.LOCK_BUSY
    assert scalar(observer, "SELECT count(*) FROM scheduled_jobs") == 0
    assert advisory_locks(observer) == 0


# --------------------------------------------------------------------------
# 5. Policy, flag, capacity
# --------------------------------------------------------------------------


def test_a_disabled_submission_flag_still_drains(engine, observer, history) -> None:
    request(engine, history)
    off = step12_settings().model_copy(update={"research_run_requests_enabled": False})
    assert consume(engine, settings=off).outcome is ConsumerOutcome.RAN
    assert scalar(observer, "SELECT status FROM job_attempts") == "SUCCEEDED"


@pytest.mark.parametrize("allow", [False, True])
def test_manual_research_never_consults_the_held_out_window(engine, observer, history, allow):
    request(engine, history, "validation")
    consume(engine, policy=HeldOutPolicy(allow_new_test_consultation=allow))
    assert scalar(observer, "SELECT status FROM job_attempts") == "SUCCEEDED"
    assert scalar(observer, "SELECT count(*) FROM hypothesis_evaluations "
                            "WHERE split_role='test'") == 0


def test_peak_connections_fit_the_service_pool(engine, observer, history) -> None:
    request(engine, history)
    state = {"out": 0, "peak": 0}

    def checkout(*_a: Any) -> None:
        state["out"] += 1
        state["peak"] = max(state["peak"], state["out"])

    def checkin(*_a: Any) -> None:
        state["out"] -= 1

    event.listen(engine, "checkout", checkout)
    event.listen(engine, "checkin", checkin)
    try:
        assert consume(engine).outcome is ConsumerOutcome.RAN
    finally:
        event.remove(engine, "checkout", checkout)
        event.remove(engine, "checkin", checkin)
    # consumer lock + runner per-job lock + one session; the service pool is 5.
    assert state["peak"] == 3, state
