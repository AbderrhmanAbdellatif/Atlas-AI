"""Step 13: the scheduler service, without a database.

Configuration validation, fire-time identity, the executor's misfire/coalescing
and error handling, the registered APScheduler options, and the API's
non-scheduling boundary. The service against PostgreSQL - pipeline, restart,
death and reconciliation - is tests/integration/test_scheduler_service_postgres.py.
"""
from __future__ import annotations

import ast
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MISSED
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import create_engine
from structlog.testing import capture_logs

from app.database.identity import canonical_config_identity, logical_job_key
from app.database.models import JobErrorClass, JobType
from app.reporting.delivery import DeliveryOutcome, RecipientAllowlist
from app.scheduler import pipeline, service
from app.scheduler.pipeline import (
    DeliveryJob,
    PipelineError,
    PipelinePlan,
    canonical_fire,
    delivery_result,
)
from app.scheduler.research_jobs import ReportJob, ResearchJob
from app.scheduler.runner import JobFailure
from app.scheduler.service import (
    PIPELINE_JOB_ID,
    RECONCILIATION_JOB_ID,
    SCHEDULE_ANCHOR,
    SchedulerConfig,
    SchedulerConfigurationError,
    SchedulerService,
    run_with_fire_times,
)
from tests.step13_support import scheduler_settings

ROOT = Path(__file__).resolve().parents[2]
SPEC = "a" * 64
PG = "postgresql+psycopg://qa:qa@127.0.0.1:1/qa"  # never connected to by these tests


def allowlist_config():
    return SimpleNamespace(allowlist=RecipientAllowlist.parse("ops=-1001,desk=@qa_desk"))


# --- configuration (rejected before anything starts) -------------------------------

def test_a_complete_configuration_builds_the_trusted_plan():
    settings = scheduler_settings(scheduler_research_jobs="spec-1:2:development,"
                                                          " spec-1:2:validation",
                                  scheduler_report_jobs=f"{SPEC}:development",
                                  scheduler_delivery_recipients="ops")
    config = SchedulerConfig.from_settings(settings, delivery_config=allowlist_config())
    plan = config.plan
    assert plan.cadence_seconds == 86_400 and plan.collection is True
    assert plan.research == (ResearchJob("spec-1", 2, "development", 86_400),
                             ResearchJob("spec-1", 2, "validation", 86_400))
    assert plan.reports == (ReportJob(SPEC, "development", 86_400),)
    assert plan.deliveries() == (DeliveryJob(plan.reports[0], "ops"),)


@pytest.mark.parametrize("overrides", [
    dict(scheduler_enabled=False),
    dict(scheduler_pipeline_interval_seconds=None),
    dict(scheduler_reconciliation_interval_seconds=None),
    dict(scheduler_attempt_lease_seconds=None),
    dict(scheduler_attempt_lease_seconds=600, scheduler_longest_expected_job_seconds=900),
    dict(scheduler_timezone="Mars/Olympus"),
    dict(scheduler_research_jobs="spec-1:1:test"),          # TEST cannot be smuggled in
    dict(scheduler_research_jobs="spec-1:one:development"),
    dict(scheduler_research_jobs="spec-1:development"),
    dict(scheduler_report_jobs=f"{SPEC}:full"),
    dict(scheduler_report_jobs="justahash"),
    dict(scheduler_delivery_recipients="stranger"),          # not on the allowlist
    dict(scheduler_delivery_recipients="ops,ops"),
], ids=repr)
def test_invalid_configuration_is_refused_before_start(overrides):
    with pytest.raises(SchedulerConfigurationError):
        SchedulerConfig.from_settings(scheduler_settings(**overrides),
                                      delivery_config=allowlist_config())


def test_recipients_without_delivery_are_refused():
    with pytest.raises(SchedulerConfigurationError):
        SchedulerConfig.from_settings(scheduler_settings(scheduler_delivery_recipients="ops"),
                                      delivery_config=None)


def test_a_refusal_names_no_destination():
    with pytest.raises(SchedulerConfigurationError) as caught:
        SchedulerConfig.from_settings(scheduler_settings(scheduler_delivery_recipients="ghost"),
                                      delivery_config=allowlist_config())
    assert "-1001" not in str(caught.value) and "@qa_desk" not in str(caught.value)


def test_the_service_refuses_sqlite():
    with pytest.raises(SchedulerConfigurationError):
        SchedulerService(scheduler_settings(), engine=create_engine("sqlite://"),
                         delivery_config=None)


# --- fire-time identity (S9.1) --------------------------------------------------------

def trigger(cadence=3600):
    return IntervalTrigger(seconds=cadence, start_date=SCHEDULE_ANCHOR, timezone=UTC)


def key(fire, cadence=3600):
    job = ReportJob(SPEC, "development", cadence)
    return logical_job_key(job_type=JobType.BUILD_REPORT.value, scheduled_for=canonical_fire(fire),
                           config_identity=canonical_config_identity(job.config()))


def test_the_grid_is_anchored_so_any_wake_up_nominates_the_same_fire():
    boundary = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    for wake in (boundary - timedelta(minutes=59), boundary - timedelta(seconds=1)):
        assert trigger().get_next_fire_time(None, wake) == boundary


def test_a_restart_across_a_boundary_moves_to_the_next_fire_not_a_new_grid():
    boundary = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    after = trigger().get_next_fire_time(None, boundary + timedelta(seconds=1))
    assert after == boundary + timedelta(hours=1)


def test_same_fire_same_identity_next_fire_different_identity():
    fire = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    assert key(fire) == key(fire)
    assert key(fire) != key(fire + timedelta(hours=1))
    assert key(fire, cadence=3600) != key(fire, cadence=7200)  # cadence is identity


def test_fire_times_are_normalised_to_utc_before_identity():
    fire = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    local = fire.astimezone(timezone(timedelta(hours=3)))
    assert canonical_fire(local) == fire and key(local) == key(fire)
    with pytest.raises(PipelineError):
        canonical_fire(datetime(2026, 10, 1, 12, 0))  # naive: could mean any zone


# --- the executor: fire time, misfire, errors -------------------------------------------

def fake_job(func, grace=60):
    return SimpleNamespace(id="j", func=func, args=(), kwargs={}, misfire_grace_time=grace)


def test_the_job_receives_the_schedulers_own_run_time():
    run_time = datetime.now(UTC) - timedelta(seconds=1)
    events = run_with_fire_times(fake_job(lambda fire: fire), "default", [run_time], "x")
    assert [e.code for e in events] == [EVENT_JOB_EXECUTED] and events[0].retval == run_time


def test_a_fire_older_than_the_grace_is_missed_not_run():
    called = []
    stale = datetime.now(UTC) - timedelta(hours=2)
    events = run_with_fire_times(fake_job(called.append, grace=60), "default", [stale], "x")
    assert [e.code for e in events] == [EVENT_JOB_MISSED] and called == []


def test_a_failing_fire_is_logged_by_type_only():
    def explode(fire):
        raise RuntimeError("QA13_SECRET postgresql://u:p@h/db")

    with capture_logs() as logs:
        events = run_with_fire_times(fake_job(explode), "default", [datetime.now(UTC)], "x")
    assert [e.code for e in events] == [EVENT_JOB_ERROR]
    assert "QA13_SECRET" not in repr(logs)
    assert any(entry.get("error_type") == "RuntimeError" for entry in logs)


def test_registered_jobs_have_the_overlap_and_misfire_rules():
    svc = SchedulerService(scheduler_settings(), engine=create_engine(PG), delivery_config=None)
    scheduler = svc.build_scheduler()
    scheduler.start(paused=True)  # job defaults apply when the job store is attached
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
    finally:
        scheduler.shutdown(wait=False)
    assert set(jobs) == {PIPELINE_JOB_ID, RECONCILIATION_JOB_ID}
    for job in jobs.values():
        assert (job.coalesce, job.max_instances, job.misfire_grace_time) == (True, 1, 60)
        assert job.trigger.start_date == SCHEDULE_ANCHOR
    assert jobs[PIPELINE_JOB_ID].trigger.interval == timedelta(seconds=86_400)
    assert jobs[RECONCILIATION_JOB_ID].trigger.interval == timedelta(seconds=600)
    assert isinstance(scheduler._executors["default"], service.FireTimeExecutor)
    svc.engine.dispose()


def test_a_running_scheduler_hands_each_fire_its_grid_time(monkeypatch):
    svc = SchedulerService(scheduler_settings(scheduler_pipeline_interval_seconds=1,
                                              scheduler_reconciliation_interval_seconds=3600),
                           engine=create_engine(PG), delivery_config=None)
    fires = []
    monkeypatch.setattr(svc, "fire_pipeline", fires.append)
    monkeypatch.setattr(svc, "reconcile", lambda **kw: (0, 0))
    svc.start()
    try:
        deadline = time.monotonic() + 5
        while len(fires) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        svc.stop()
    assert len(fires) >= 2
    for fire in fires:
        assert fire.utcoffset() == timedelta(0) and fire.microsecond == 0
        assert (fire - SCHEDULE_ANCHOR).total_seconds() % 1 == 0
    assert fires[1] - fires[0] == timedelta(seconds=1)


# --- delivery outcome mapping ------------------------------------------------------------

@pytest.mark.parametrize("outcome,status,error", [
    (DeliveryOutcome.CONFIRMED_SUCCESS, "SUCCEEDED", None),
    (DeliveryOutcome.ALREADY_DELIVERED, "SUCCEEDED", None),
    (DeliveryOutcome.UNKNOWN, "SKIPPED", JobErrorClass.DELIVERY_UNCONFIRMED),
    (DeliveryOutcome.UNKNOWN_NOT_RESENT, "SKIPPED", JobErrorClass.DELIVERY_UNCONFIRMED),
    (DeliveryOutcome.ATTEMPTS_EXHAUSTED, "SKIPPED", JobErrorClass.DELIVERY_FAILED),
    (DeliveryOutcome.NOT_RUN, "SKIPPED", JobErrorClass.LOCK_NOT_ACQUIRED),
])
def test_delivery_outcomes_never_invent_a_success(outcome, status, error):
    result = delivery_result(outcome, "r1")
    assert (result.status.value, result.error_class) == (status, error)


@pytest.mark.parametrize("outcome,error", [(DeliveryOutcome.FAILED, JobErrorClass.DELIVERY_FAILED),
                                           (DeliveryOutcome.REPORT_NOT_FOUND,
                                            JobErrorClass.REPORT_REFUSED)])
def test_delivery_failures_are_failures(outcome, error):
    with pytest.raises(JobFailure) as caught:
        delivery_result(outcome, "r1")
    assert caught.value.error_class is error


def test_plans_and_delivery_jobs_are_validated():
    with pytest.raises(PipelineError):
        PipelinePlan(cadence_seconds=0)
    with pytest.raises(PipelineError):
        PipelinePlan(cadence_seconds=1, recipients=("ops", "ops"))
    with pytest.raises(PipelineError):
        DeliveryJob(ReportJob(SPEC, "development", 1), "")
    job = DeliveryJob(ReportJob(SPEC, "development", 1), "ops")
    assert job.config() == {"cadence_seconds": 1, "recipient": "ops",
                            "report": ReportJob(SPEC, "development", 1).config()}


# --- boundaries: the API never schedules; Telegram only through Step 11 --------------------

def test_starting_the_api_loads_no_scheduler_or_apscheduler():
    code = ("import sys\nfrom fastapi.testclient import TestClient\n"
            "from app.main import create_app\n"
            "with TestClient(create_app()) as client:\n    client.get('/health')\n"
            "bad = sorted(m for m in sys.modules if m.startswith(('apscheduler', 'app.scheduler',"
            " 'app.reporting')))\nprint('LOADED', bad)\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "LOADED []" in result.stdout


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    return names


@pytest.mark.parametrize("module", ["service.py", "pipeline.py"])
def test_the_service_reaches_telegram_only_through_step11(module):
    names = _imports(ROOT / "app" / "scheduler" / module)
    assert not {n for n in names if n.split(".")[0] in {"httpx", "requests", "telegram",
                                                         "aiohttp", "urllib"}}
    assert not {n for n in names if n.startswith(("app.evaluation.aggregate",
                                                  "app.evaluation.selection",
                                                  "app.evaluation.trusted",
                                                  "app.evaluation.suitability"))}


def test_no_api_module_names_the_scheduler_service():
    for path in (ROOT / "app" / "api").rglob("*.py"):
        assert "scheduler.service" not in path.read_text(encoding="utf-8"), path
    assert "scheduler" not in (ROOT / "app" / "main.py").read_text(encoding="utf-8").replace(
        "scheduler_status", "")


def test_the_pipeline_module_runs_stages_only_through_accepted_jobs():
    source = Path(pipeline.__file__).read_text(encoding="utf-8")
    for name in ("collect_all", "evaluate_specification", "build_evaluation_report",
                 "format_report", "sendMessage", "TelegramAdapter"):
        assert name not in source, name
