"""Step 13 on real PostgreSQL: the scheduler service, its pipeline, restart and death.

Real child processes run a real ``SchedulerService``; the venue is the Step 8
fake and Telegram is the Step 11 fake transport. No network.
"""
from __future__ import annotations

import io
import multiprocessing
import time

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.observability import configure_logging
from app.scheduler.runner import RunOutcome
from tests.collection_support import VenueFactory
from tests.delivery_support import FakeTelegram
from tests.integration.conftest import database_url
from tests.step12_support import seed_report_evidence
from tests.step13_support import (
    FIRE,
    later,
    make_service,
    pipeline_settings,
    scheduler_settings,
    seed_pipeline_rule,
    service_child,
    settings_kwargs,
)

pytestmark = pytest.mark.integration

JOB_TYPES = {"collect_market_data", "run_research", "build_report", "deliver_report"}
#: In-memory stage outcomes are the runner's RunOutcome (lowercase, Step 5),
#: distinct from the persisted JobAttemptStatus (uppercase) compared on rows.
SUCCEEDED = RunOutcome.SUCCEEDED.value
SKIPPED = RunOutcome.SKIPPED.value


@pytest.fixture
def observer(pg_schema):
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def seeded(seed, **kw):
    engine = create_engine(database_url(), poolclass=NullPool)
    try:
        with sessionmaker(engine)() as session:
            return seed(session, **kw)
    finally:
        engine.dispose()


def rows(observer, table, order="id"):
    with observer.connect() as c:
        return [dict(r) for r in c.execute(text(
            f"SELECT xmin::text AS _xmin, * FROM {table} ORDER BY {order}")).mappings()]


def count(observer, table, where="TRUE"):
    with observer.connect() as c:
        return c.scalar(text(f"SELECT count(*) FROM {table} WHERE {where}"))


def outcomes(run):
    return {name: (o if isinstance(o, str) else o.outcome.value) for name, o in run.stages}


def attempts_by_type(observer):
    with observer.connect() as c:
        return {(r.job_type, r.attempt): (r.status, r.error_class) for r in c.execute(text(
            "SELECT s.job_type, a.attempt, a.status, a.error_class FROM job_attempts a "
            "JOIN scheduled_jobs s ON s.id = a.scheduled_job_fk ORDER BY a.id"))}


def clean(observer):
    with observer.connect() as c:
        open_tx = c.scalar(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND backend_type='client backend' AND pid<>pg_backend_pid() "
            "AND xact_start IS NOT NULL"))
        advisory = c.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype='advisory'"))
        running = c.scalar(text("SELECT count(*) FROM job_attempts WHERE status='RUNNING'"))
    assert (open_tx, advisory, running) == (0, 0, 0)


def wait_for_no_locks(observer, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if count(observer, "pg_locks", "locktype='advisory'") == 0:
            return
        time.sleep(0.05)
    raise AssertionError("advisory locks outlived the killed process")


# --- the end-to-end local orchestration -------------------------------------------------

def test_one_fire_runs_collection_research_report_delivery_once(observer):
    history = seeded(seed_pipeline_rule)
    fake = FakeTelegram()
    service, engine = make_service(database_url(), pipeline_settings(history), fake=fake)
    try:
        run = service.fire_pipeline(FIRE)
        assert outcomes(run) == {"collection": SUCCEEDED, "research:development": SUCCEEDED,
                                 "report:development": SUCCEEDED, "delivery": SUCCEEDED}
        jobs = rows(observer, "scheduled_jobs")
        assert {j["job_type"] for j in jobs} == JOB_TYPES and len(jobs) == 4
        assert {j["scheduled_for"] for j in jobs} == {FIRE}
        [evaluation] = rows(observer, "hypothesis_evaluations")
        [report] = rows(observer, "analysis_reports")
        assert report["cited_evaluation_ids"] == [evaluation["evaluation_id"]]
        assert report["as_of"] == FIRE  # the trusted fire time is the report's as_of
        [delivery] = rows(observer, "deliveries")
        [attempt] = rows(observer, "delivery_attempts")
        assert delivery["report_id"] == report["report_id"]
        assert attempt["status"] == "CONFIRMED_SUCCESS" and len(fake.requests) == 1
        assert f"report_id: {report['report_id']}" in fake.texts()[0]
        assert count(observer, "hypothesis_evaluations", "split_role='test'") == 0

        # The same fire again: every stage re-enters through its runner and
        # its own idempotency; nothing is duplicated and nothing is resent.
        again = service.fire_pipeline(FIRE)
        assert set(outcomes(again).values()) == {SUCCEEDED}
        assert len(rows(observer, "scheduled_jobs")) == 4
        assert (count(observer, "hypothesis_evaluations"), count(observer, "analysis_reports"),
                count(observer, "deliveries"), count(observer, "delivery_attempts")) == (1, 1, 1, 1)
        assert len(fake.requests) == 1
        assert {k: v for k, v in attempts_by_type(observer).items() if k[1] == 2} == {
            (t, 2): ("SUCCEEDED", None) for t in JOB_TYPES}
    finally:
        service.stop()
        engine.dispose()

    # A restart: a new service boots (reconciling nothing), and the same fire
    # still does not resend the confirmed delivery.
    fresh = FakeTelegram()
    restarted, engine = make_service(database_url(), pipeline_settings(history), fake=fresh)
    try:
        assert restarted.reconcile(as_of=later()) == (0, 0)
        restarted.fire_pipeline(FIRE)
        assert fresh.requests == [] and count(observer, "delivery_attempts") == 1
    finally:
        restarted.stop()
        engine.dispose()
    clean(observer)


def test_the_scheduler_cannot_bypass_the_held_out_gate_or_budget(observer):
    history = seeded(seed_report_evidence, roles=("development", "validation", "test"))
    spec = history["specification_hash"]
    used = count(observer, "hypothesis_evaluations", "split_role='test'")
    for overrides, expected in (
            (dict(), "test_consultation_not_authorised"),
            (dict(atlas_allow_new_test_consultation=True,
                  max_test_consultations_per_specification=1), "test_budget_exhausted")):
        fake = FakeTelegram()
        settings = scheduler_settings(scheduler_collection_enabled=False,
                                      scheduler_report_jobs=f"{spec}:test",
                                      scheduler_delivery_recipients="ops", **overrides)
        service, engine = make_service(database_url(), settings, fake=fake)
        try:
            run = service.fire_pipeline(FIRE)
        finally:
            service.stop()
            engine.dispose()
        assert outcomes(run) == {"report:test": SKIPPED, "delivery": SKIPPED}
        report_attempts = [v for k, v in attempts_by_type(observer).items()
                           if k[0] == "build_report"]
        assert report_attempts[-1] == ("SKIPPED", expected)
        assert fake.requests == [] and count(observer, "analysis_reports") == 0
        assert count(observer, "hypothesis_evaluations", "split_role='test'") == used
    clean(observer)


def test_an_unknown_delivery_is_not_resent_by_the_scheduler(observer):
    history = seeded(seed_pipeline_rule)
    fake = FakeTelegram(["read_timeout"])
    service, engine = make_service(database_url(), pipeline_settings(history), fake=fake)
    try:
        first = service.fire_pipeline(FIRE)
        second = service.fire_pipeline(FIRE)
    finally:
        service.stop()
        engine.dispose()
    assert outcomes(first)["delivery"] == SKIPPED and outcomes(second)["delivery"] == SKIPPED
    delivery = {k: v for k, v in attempts_by_type(observer).items() if k[0] == "deliver_report"}
    assert set(delivery.values()) == {("SKIPPED", "delivery_unconfirmed")}
    assert len(fake.requests) == 1
    assert [a["status"] for a in rows(observer, "delivery_attempts")] == ["UNKNOWN"]
    clean(observer)


# --- real processes -------------------------------------------------------------------------

def spawn(target, *args):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=target, args=(*args[:1], child, *args[1:]))
    process.start()
    return process, parent, child


def finish(process, *pipes):
    if process.is_alive():
        process.kill()
    process.join(30)
    for pipe in pipes:
        pipe.close()


def test_a_service_process_boots_registers_its_jobs_and_stops_cleanly(observer):
    history = seeded(seed_pipeline_rule)
    settings = pipeline_settings(history)
    process, parent, child = spawn(service_child, database_url(), settings_kwargs(settings), "boot")
    try:
        assert parent.poll(120), "the service never started"
        # Phase 7 step 5B2 registers the manual research consumer (approved addition).
        assert parent.recv() == {"event": "started",
                                 "jobs": ["atlas.manual-research", "atlas.pipeline",
                                          "atlas.reconciliation"]}
        parent.send("stop")
        assert parent.poll(60) and parent.recv() == {"event": "stopped", "alive": False}
        process.join(60)
        assert process.exitcode == 0
    finally:
        finish(process, parent, child)
    clean(observer)


def test_two_service_processes_firing_together_execute_each_job_once(observer):
    history = seeded(seed_pipeline_rule)
    kwargs = settings_kwargs(pipeline_settings(history))
    first = spawn(service_child, database_url(), kwargs, "fire")
    second = spawn(service_child, database_url(), kwargs, "fire")
    try:
        for _, parent, _ in (first, second):
            assert parent.poll(120) and parent.recv() == {"event": "ready"}
        for _, parent, _ in (first, second):
            parent.send(FIRE.isoformat())
        results = []
        for _, parent, _ in (first, second):
            assert parent.poll(300), "a fire never completed"
            results.append(parent.recv())
        for process, _, _ in (first, second):
            process.join(60)
    finally:
        for process, parent, child in (first, second):
            finish(process, parent, child)
    assert len(rows(observer, "scheduled_jobs")) == 4  # one logical job per type per fire
    assert (count(observer, "hypothesis_evaluations"), count(observer, "analysis_reports"),
            count(observer, "deliveries"), count(observer, "delivery_attempts")) == (1, 1, 1, 1)
    assert sum(result["requests"] for result in results) == 1  # one message, not two
    for result in results:
        # Every stage ended in a RunOutcome (no exception type), and none failed.
        stages = {outcome for _, outcome in result["stages"]}
        assert stages <= set(RunOutcome) - {RunOutcome.FAILED}, stages
    clean(observer)


@pytest.mark.parametrize("stage,job_type", [
    ("collection", "collect_market_data"), ("research", "run_research"),
    ("report", "build_report"), ("delivery", "deliver_report"),
])
def test_process_death_mid_stage_is_reconciled_by_the_next_boot(observer, stage, job_type):
    history = seeded(seed_pipeline_rule)
    settings = pipeline_settings(history)
    process, parent, child = spawn(service_child, database_url(), settings_kwargs(settings),
                                   f"block:{stage}")
    try:
        assert parent.poll(240), f"the child never reached {stage}"
        assert parent.recv()["event"] == "blocked"
        [running] = [a for a in rows(observer, "job_attempts") if a["status"] == "RUNNING"]
        # While the owner lives, the boot/cadence reconciliation leaves it alone.
        live, live_engine = make_service(database_url(), settings)
        try:
            assert live.reconcile(as_of=later()) == (0, 1)
        finally:
            live.stop()
            live_engine.dispose()
        assert rows(observer, "job_attempts")[-1]["status"] == "RUNNING"
        process.kill()
        process.join(30)
        wait_for_no_locks(observer)
    finally:
        finish(process, parent, child)

    fake = FakeTelegram()
    service, engine = make_service(database_url(), settings, fake=fake)
    try:
        assert service.reconcile(as_of=later()) == (1, 0)  # the boot hook
        closed = [a for a in rows(observer, "job_attempts") if a["id"] == running["id"]][0]
        assert (closed["status"], closed["error_class"]) == ("FAILED", "interrupted")
        run = service.fire_pipeline(FIRE)  # re-entry is the normal path only
    finally:
        service.stop()
        engine.dispose()
    attempts = attempts_by_type(observer)
    assert attempts[(job_type, 1)] == ("FAILED", "interrupted")
    assert (count(observer, "hypothesis_evaluations"), count(observer, "analysis_reports"),
            count(observer, "deliveries")) == (1, 1, 1)
    if stage == "delivery":
        # The message may have left before the death: Step 11 closes it UNKNOWN
        # and, by the default policy, never resends it.
        assert outcomes(run)["delivery"] == SKIPPED and fake.requests == []
        assert attempts[(job_type, 2)] == ("SKIPPED", "delivery_unconfirmed")
        assert [a["status"] for a in rows(observer, "delivery_attempts")] == ["UNKNOWN"]
    else:
        assert attempts[(job_type, 2)] == ("SUCCEEDED", None)
        assert outcomes(run)["delivery"] == SUCCEEDED and len(fake.requests) == 1
    clean(observer)


def test_contention_with_a_live_owner_is_not_run(observer):
    history = seeded(seed_pipeline_rule)
    settings = pipeline_settings(history)
    process, parent, child = spawn(service_child, database_url(), settings_kwargs(settings),
                                   "block:report")
    try:
        assert parent.poll(240) and parent.recv()["event"] == "blocked"
        service, engine = make_service(database_url(), settings)
        try:
            run = service.fire_pipeline(FIRE)
        finally:
            service.stop()
            engine.dispose()
        assert outcomes(run)["report:development"] == RunOutcome.NOT_RUN.value
        assert count(observer, "analysis_reports") == 0
    finally:
        finish(process, parent, child)
    wait_for_no_locks(observer)


# --- an interrupting exception in scheduled work (P6S13-02) -----------------------------

INTERRUPT_SECRET = "QA13_PRIVATE_REPORT_BODY_9b41"


@pytest.mark.parametrize("failure", [KeyboardInterrupt, SystemExit])
def test_an_interrupt_in_scheduled_work_is_contained_and_logged_by_type(observer, failure):
    """Real BackgroundScheduler, real service, the accepted collection job and runner."""
    settings = scheduler_settings(scheduler_pipeline_interval_seconds=1, log_format="json")
    output = io.StringIO()
    configure_logging(settings, force=True, stream=output)
    fetched = []

    def interrupt(symbol):
        fetched.append(symbol)
        raise failure(INTERRUPT_SECRET)

    service, engine = make_service(database_url(), settings,
                                   venue=VenueFactory(on_fetch=interrupt))
    executor = None
    try:
        service.start()
        executor = service.scheduler._executors["default"]
        deadline = time.monotonic() + 20
        while len(fetched) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        running_after_failure = service.scheduler.running
    finally:
        service.stop()
        checked_out = engine.pool.checkedout()
        engine.dispose()
        configure_logging(settings, force=True)
    emitted = output.getvalue()
    attempts = rows(observer, "job_attempts")
    # The schedule survived the first interrupt: a later fire ran too.
    assert len(fetched) >= 2 and running_after_failure
    assert len({a["scheduled_job_fk"] for a in attempts}) >= 2
    assert attempts and {a["status"] for a in attempts} == {"FAILED"}
    assert dict(executor._instances) == {} and checked_out == 0
    assert INTERRUPT_SECRET not in emitted + repr(attempts)
    assert "Traceback" not in emitted and '"exception"' not in emitted
    assert f'"error_type": "{failure.__name__}"' in emitted
    clean(observer)
