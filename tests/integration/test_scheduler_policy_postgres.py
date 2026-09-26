"""The Step 6 gate composed with the unchanged runner and real PG16 locks."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.database.models import JobType
from app.evaluation.selection import authorise_test_consultation
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.runner import JobResult, RunOutcome, run_scheduled_job
from tests.integration.conftest import database_url

pytestmark = pytest.mark.integration
FIRE = datetime(2026, 9, 26, 12, tzinfo=UTC)


@pytest.fixture
def engine(pg_schema: Engine) -> Iterator[Engine]:
    candidate = create_engine(database_url(), pool_size=3, max_overflow=0,
                              connect_args={"application_name": "atlas_step6_policy"})
    try:
        yield candidate
        assert candidate.pool.checkedout() == 0
        with pg_schema.connect() as observer:
            assert observer.execute(text(
                "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid "
                "WHERE a.application_name='atlas_step6_policy' AND l.locktype='advisory'"
            )).scalar_one() == 0
    finally:
        candidate.dispose()


def run(engine, work, *, fire=FIRE):
    return run_scheduled_job(
        engine=engine, session_factory=sessionmaker(bind=engine, expire_on_commit=False),
        job_type=JobType.RUN_RESEARCH, scheduled_for=fire,
        config={"allow_new_test_consultation": True, "password": "QA_STEP6_SYNTHETIC"},
        work=work, correlation_id="step6-correlation",
    )


def rows(engine):
    with engine.connect() as c:
        return c.execute(text(
            "SELECT attempt, status, error_class, finished_at IS NOT NULL, detail, "
            "correlation_id FROM job_attempts ORDER BY attempt"
        )).all()


def test_refusal_is_one_durable_skip_with_no_research_writes(engine, capsys):
    def forbidden(ctx):
        pytest.fail("research must never be reached")

    report = run(engine, HeldOutPolicy().guard(forbidden, requires_new_test_consultation=True))
    assert report.outcome is RunOutcome.SKIPPED
    assert report.error_class == "test_consultation_not_authorised"
    assert rows(engine) == [(1, "SKIPPED", "test_consultation_not_authorised", True,
                             None, "step6-correlation")]
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM scheduled_jobs")).scalar_one() == 1
        for table in ("hypothesis_evaluations", "experiments", "analysis_reports"):
            assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0  # noqa: S608
    captured = capsys.readouterr()
    assert "QA_STEP6_SYNTHETIC" not in captured.out + captured.err


def test_non_consulting_work_runs_without_runner_persistence_transaction(engine, pg_schema):
    def work(ctx):
        assert ctx.correlation_id == "step6-correlation"
        assert engine.pool.checkedout() == 1  # dedicated lock only
        with pg_schema.connect() as observer:
            assert observer.execute(text(
                "SELECT count(*) FROM pg_stat_activity WHERE "
                "application_name='atlas_step6_policy' AND xact_start IS NOT NULL"
            )).scalar_one() == 0
            assert observer.execute(text(
                "SELECT status FROM job_attempts"
            )).scalar_one() == "RUNNING"  # committed before callback
        return JobResult.succeeded(detail={"rows": 3})

    report = run(engine, HeldOutPolicy().guard(work, requires_new_test_consultation=False))
    assert report.outcome is RunOutcome.SUCCEEDED
    assert rows(engine)[0][:5] == (1, "SUCCEEDED", None, True, {"rows": 3})


def test_enabled_permission_still_hits_real_phase5_budget(engine):
    settings = Settings(_env_file=None, atlas_allow_new_test_consultation=True,
                        max_test_consultations_per_specification=0)
    reached = []

    def work(ctx):
        reached.append(True)
        with sessionmaker(bind=engine)() as session:
            authorise_test_consultation(session, "a" * 64, settings=settings)
        pytest.fail("derived TEST budget must still reject the operation")

    report = run(engine, HeldOutPolicy.from_settings(settings).guard(
        work, requires_new_test_consultation=True
    ))
    assert reached == [True]
    assert report.outcome is RunOutcome.FAILED  # unchanged runner classification
    assert rows(engine)[0][4] == {"error_type": "TestBudgetExceeded"}
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM hypothesis_evaluations")).scalar_one() == 0


@pytest.mark.parametrize("failure_type", [RuntimeError, KeyboardInterrupt, SystemExit])
def test_guard_preserves_runner_failure_and_interruption_semantics(engine, failure_type):
    failure = failure_type("QA_STEP6_SYNTHETIC")

    def work(ctx):
        raise failure

    guarded = HeldOutPolicy().guard(work, requires_new_test_consultation=False)
    if failure_type is RuntimeError:
        assert run(engine, guarded).outcome is RunOutcome.FAILED
        error_class = "unhandled_error"
    else:
        with pytest.raises(failure_type) as caught:
            run(engine, guarded)
        assert caught.value is failure
        error_class = "interrupted"
    assert rows(engine)[0][:4] == (1, "FAILED", error_class, True)
    assert "QA_STEP6_SYNTHETIC" not in str(rows(engine))


def test_equivalent_fire_times_use_same_identity_without_changing_attempt_semantics(engine):
    guarded = HeldOutPolicy().guard(lambda ctx: pytest.fail("called"),
                                   requires_new_test_consultation=True)
    first = run(engine, guarded)
    second = run(engine, guarded, fire=FIRE.astimezone(timezone(timedelta(hours=3))))
    assert first.logical_job_key == second.logical_job_key
    assert first.scheduled_job_id == second.scheduled_job_id
    assert [(r[0], r[1]) for r in rows(engine)] == [(1, "SKIPPED"), (2, "SKIPPED")]
    # Explicit repeated runner calls still allocate attempts. Step 6 is not a
    # trigger dispatcher and must not reinterpret Step 5 as a deduplication API.


def test_concurrent_contender_never_reaches_gate_or_writes_an_attempt(engine):
    inside = threading.Event()
    release = threading.Event()
    outcomes = []
    errors = []

    def work(ctx):
        inside.set()
        assert release.wait(20)
        return JobResult.succeeded()

    def owner():
        try:
            outcomes.append(run(engine, HeldOutPolicy().guard(
                work, requires_new_test_consultation=False
            )))
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=owner)
    thread.start()
    try:
        assert inside.wait(20)

        def forbidden_gate(ctx):
            pytest.fail("even the gate must not execute on lock contention")

        loser = run(engine, forbidden_gate)
        assert loser.outcome is RunOutcome.NOT_RUN
        assert loser.error_class == "lock_not_acquired"
        assert [(r[0], r[1]) for r in rows(engine)] == [(1, "RUNNING")]
    finally:
        release.set()
        thread.join(20)
    assert not thread.is_alive()
    assert not errors
    assert [r.outcome for r in outcomes] == [RunOutcome.SUCCEEDED]
    assert [(r[0], r[1]) for r in rows(engine)] == [(1, "SUCCEEDED")]
