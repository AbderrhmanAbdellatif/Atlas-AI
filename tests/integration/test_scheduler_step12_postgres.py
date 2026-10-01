"""Step 12 on real PostgreSQL: research and report jobs through the accepted runner.

Every Phase 4/5 row here is written by the accepted services (``research_history``);
the jobs are exercised only through ``run_research_job`` / ``run_report_job``,
and delivery only through the Step 11 API with the fake transport.
"""
from __future__ import annotations

import io
import json
import multiprocessing
import time
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.config import Settings
from app.database.models import AnalysisReport, JobType
from app.evaluation import report as phase5_report
from app.evaluation.aggregate import aggregate_runs
from app.observability import configure_logging
from app.reporting.delivery import DeliveryOutcome, deliver_report
from app.scheduler import research_jobs as jobs
from app.scheduler.locks import job_lock
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.reconciliation import AttemptLease, reconcile_attempt
from app.scheduler.research_jobs import ReportJob, ResearchJob, run_report_job, run_research_job
from app.scheduler.runner import RunOutcome
from tests.delivery_support import FakeTelegram, config
from tests.integration.conftest import database_url
from tests.phase3_helpers import NOW
from tests.phase5_helpers import pairs_for
from tests.step12_support import (
    REPORT_FIRE,
    RESEARCH_FIRE,
    crash_mid_report,
    job_key,
    seed_report_evidence,
    seed_rule,
    step12_settings,
)

pytestmark = pytest.mark.integration

TRUTH = ("analysis_reports", "hypothesis_evaluations", "experiments", "deliveries",
         "delivery_attempts")
ALLOW = HeldOutPolicy(allow_new_test_consultation=True)


@pytest.fixture
def engine(pg_schema):
    engine = create_engine(database_url(), pool_size=3, max_overflow=0, pool_timeout=5)
    yield engine
    assert engine.pool.checkedout() == 0
    engine.dispose()


@pytest.fixture
def observer(pg_schema):
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def seeded(engine, seed, **kw):
    with sessionmaker(engine)() as session:
        return seed(session, **kw)


def rows(observer, table, order="id"):
    with observer.connect() as c:
        return [dict(r) for r in c.execute(text(
            f"SELECT xmin::text AS _xmin, * FROM {table} ORDER BY {order}")).mappings()]


def count(observer, table):
    with observer.connect() as c:
        return c.scalar(text(f"SELECT count(*) FROM {table}"))


def truth(observer):
    return {table: rows(observer, table) for table in TRUTH}


def clean(engine, observer):
    with observer.connect() as c:
        open_tx = c.scalar(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND backend_type='client backend' AND pid<>pg_backend_pid() "
            "AND xact_start IS NOT NULL"))
        advisory = c.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype='advisory'"))
    assert (engine.pool.checkedout(), open_tx, advisory) == (0, 0, 0)


def research(engine, job, *, fire=RESEARCH_FIRE, settings=None, **kw):
    return run_research_job(engine=engine, session_factory=sessionmaker(engine),
                            scheduled_for=fire, job=job, settings=settings or step12_settings(),
                            now=lambda: NOW, **kw)


def report(engine, job, *, fire=REPORT_FIRE, settings=None, **kw):
    return run_report_job(engine=engine, session_factory=sessionmaker(engine),
                          scheduled_for=fire, job=job, settings=settings or step12_settings(),
                          now=lambda: NOW, **kw)


def research_job(history, role="development"):
    stored = history["proposal"].stored
    return ResearchJob(stored.specification_id, stored.version, role, 3600)


def attempts(observer):
    return rows(observer, "job_attempts")


def budget_used(observer, spec):
    with observer.connect() as c:
        return c.scalar(text(
            "SELECT count(*) FROM hypothesis_evaluations WHERE specification_hash=:h "
            "AND split_role='test'"), {"h": spec})


# --- the research job ---------------------------------------------------------------

def test_research_job_evaluates_through_phase4_and_records_pointers(engine, observer):
    history = seeded(engine, seed_rule)
    before_reports = rows(observer, "analysis_reports")
    result = research(engine, research_job(history), correlation_id="step12-research")
    assert result.outcome is RunOutcome.SUCCEEDED and result.attempt == 1
    [job] = rows(observer, "scheduled_jobs")
    assert job["job_type"] == "run_research"
    [attempt] = attempts(observer)
    [evaluation] = rows(observer, "hypothesis_evaluations")
    assert attempt["status"] == "SUCCEEDED" and attempt["report_id"] is None
    assert attempt["detail"] == {"evaluation_id": evaluation["evaluation_id"],
                                 "experiment_id": evaluation["experiment_id"]}
    assert evaluation["split_role"] == "development"
    assert evaluation["specification_hash"] == history["specification_hash"]
    # Research writes research rows only: no report, no delivery.
    assert rows(observer, "analysis_reports") == before_reports
    assert count(observer, "deliveries") == 0
    clean(engine, observer)


def test_repeating_a_research_job_reuses_its_evaluation(engine, observer):
    history = seeded(engine, seed_rule)
    research(engine, research_job(history))
    research_rows = {t: rows(observer, t) for t in ("hypothesis_evaluations", "experiments")}
    again = research(engine, research_job(history))
    assert again.outcome is RunOutcome.SUCCEEDED and again.attempt == 2
    assert {t: rows(observer, t) for t in research_rows} == research_rows  # no new research
    first, second = attempts(observer)
    assert first["detail"] == second["detail"]
    clean(engine, observer)


@pytest.mark.parametrize("allow", [False, True])
def test_research_never_consults_the_held_out_window(engine, observer, allow):
    history = seeded(engine, seed_rule)
    spec = history["specification_hash"]
    policy = ALLOW if allow else HeldOutPolicy()
    for role in ("development", "validation"):
        assert research(engine, research_job(history, role), policy=policy).outcome \
            is RunOutcome.SUCCEEDED
    assert budget_used(observer, spec) == 0
    assert {r["split_role"] for r in rows(observer, "hypothesis_evaluations")} == {
        "development", "validation"}
    clean(engine, observer)


def test_a_research_refusal_is_classified_and_writes_no_research(engine, observer):
    history = seeded(engine, seed_rule)
    missing = ResearchJob(history["proposal"].stored.specification_id, 99, "development", 3600)
    result = research(engine, missing)
    assert (result.outcome, result.error_class) == (RunOutcome.FAILED, "research_refused")
    assert count(observer, "hypothesis_evaluations") == 0
    [attempt] = attempts(observer)
    assert attempt["detail"] == {"error_type": "JobFailure"}
    clean(engine, observer)


def test_an_unexpected_research_error_keeps_only_its_type(engine, observer, monkeypatch):
    history = seeded(engine, seed_rule)

    def explode(*args, **kwargs):
        raise RuntimeError("QA12_RESEARCH_SECRET postgresql://u:p@h/db")

    monkeypatch.setattr(jobs, "evaluate_specification", explode)
    result = research(engine, research_job(history))
    assert (result.outcome, result.error_class) == (RunOutcome.FAILED, "unhandled_error")
    [attempt] = attempts(observer)
    assert attempt["detail"] == {"error_type": "RuntimeError"}
    assert "QA12_RESEARCH_SECRET" not in json.dumps(attempt, default=str)
    assert count(observer, "hypothesis_evaluations") == 0
    clean(engine, observer)


def test_research_contention_writes_nothing(engine, observer):
    history = seeded(engine, seed_rule)
    job = research_job(history)
    with job_lock(observer, job_key(JobType.RUN_RESEARCH, RESEARCH_FIRE, job.config())) as held:
        assert held is not None
        result = research(engine, job)
    assert result.outcome is RunOutcome.NOT_RUN
    for table in ("scheduled_jobs", "job_attempts", "hypothesis_evaluations"):
        assert count(observer, table) == 0, table
    clean(engine, observer)


# --- the report job ---------------------------------------------------------------------

def test_the_first_report_is_created_by_phase5_from_persisted_rows(engine, observer):
    history = seeded(engine, seed_report_evidence)
    spec = history["specification_hash"]
    research_before = {t: rows(observer, t) for t in ("hypothesis_evaluations", "experiments")}
    result = report(engine, ReportJob(spec, "development", 86400), correlation_id="step12-report")
    assert result.outcome is RunOutcome.SUCCEEDED and result.attempt == 1
    [attempt] = attempts(observer)
    [stored] = rows(observer, "analysis_reports")
    assert attempt["report_id"] == stored["report_id"]
    assert attempt["detail"] == {"report_id": stored["report_id"],
                                 "report_hash": stored["report_hash"],
                                 "report_kind": "walk_forward_summary"}
    assert stored["filters"] == {"specification_hash": spec, "split_role": "development"}
    # The numbers are Phase 5's: the stored aggregate is the one aggregate_runs
    # computes from the same persisted rows, and the row still verifies.
    with sessionmaker(engine)() as s:
        expected = aggregate_runs(pairs_for(s, spec, "development")).as_dict()
        row = s.query(AnalysisReport).one()
        assert phase5_report.verify_report(row)
    assert stored["payload"]["aggregates"] == [json.loads(json.dumps(expected, default=str))]
    assert {t: rows(observer, t) for t in research_before} == research_before
    assert count(observer, "deliveries") == 0
    clean(engine, observer)


def test_repeating_a_report_job_reuses_its_report(engine, observer):
    history = seeded(engine, seed_report_evidence)
    job = ReportJob(history["specification_hash"], "development", 86400)
    report(engine, job)
    reports = rows(observer, "analysis_reports")
    again = report(engine, job)
    assert again.outcome is RunOutcome.SUCCEEDED and again.attempt == 2
    assert rows(observer, "analysis_reports") == reports
    assert [a["report_id"] for a in attempts(observer)] == [reports[0]["report_id"]] * 2
    clean(engine, observer)


def test_an_identical_report_from_another_logical_job_is_the_same_row(engine, observer):
    history = seeded(engine, seed_report_evidence)
    spec = history["specification_hash"]
    report(engine, ReportJob(spec, "development", 86400))
    # A different cadence is a different logical job; same fire time, same as_of,
    # same evidence: Phase 5's identity rule makes it the same report.
    other = report(engine, ReportJob(spec, "development", 3600))
    assert other.outcome is RunOutcome.SUCCEEDED
    assert count(observer, "analysis_reports") == 1 and count(observer, "scheduled_jobs") == 2
    assert len({a["report_id"] for a in attempts(observer)}) == 1
    clean(engine, observer)


def test_a_report_for_a_rule_without_evaluations_is_a_skip(engine, observer):
    seeded(engine, seed_report_evidence)
    result = report(engine, ReportJob("f" * 64, "development", 86400))
    assert (result.outcome, result.error_class) == (RunOutcome.SKIPPED, "no_qualifying_evidence")
    assert count(observer, "analysis_reports") == 0
    clean(engine, observer)


def test_an_as_of_before_the_evidence_is_refused_as_evidence(engine, observer):
    history = seeded(engine, seed_report_evidence)
    early = NOW - timedelta(days=30)
    result = report(engine, ReportJob(history["specification_hash"], "development", 86400),
                    fire=early)
    assert (result.outcome, result.error_class) == (RunOutcome.SKIPPED, "report_evidence_refused")
    assert count(observer, "analysis_reports") == 0
    clean(engine, observer)


# --- TEST policy and budget ---------------------------------------------------------------

def test_a_test_dependent_report_is_denied_by_default(engine, observer):
    history = seeded(engine, seed_report_evidence, roles=("development", "validation", "test"))
    spec = history["specification_hash"]
    used = budget_used(observer, spec)
    result = report(engine, ReportJob(spec, "test", 86400))
    assert (result.outcome, result.error_class) == (
        RunOutcome.SKIPPED, "test_consultation_not_authorised")
    assert count(observer, "analysis_reports") == 0 and budget_used(observer, spec) == used
    clean(engine, observer)


def test_an_explicit_allow_cannot_bypass_the_phase5_budget(engine, observer):
    history = seeded(engine, seed_report_evidence, roles=("development", "validation", "test"))
    spec = history["specification_hash"]
    settings = step12_settings(max_test_consultations_per_specification=1)
    result = report(engine, ReportJob(spec, "test", 86400), settings=settings, policy=ALLOW)
    assert (result.outcome, result.error_class) == (RunOutcome.SKIPPED, "test_budget_exhausted")
    assert count(observer, "analysis_reports") == 0 and budget_used(observer, spec) == 1
    clean(engine, observer)


def test_allowed_with_budget_available_builds_then_reuses_without_consulting(engine, observer):
    history = seeded(engine, seed_report_evidence, roles=("development", "validation", "test"))
    spec = history["specification_hash"]
    settings = step12_settings(max_test_consultations_per_specification=2)
    job = ReportJob(spec, "test", 86400)
    built = report(engine, job, settings=settings, policy=ALLOW)
    assert built.outcome is RunOutcome.SUCCEEDED
    [stored] = rows(observer, "analysis_reports")
    assert stored["filters"]["split_role"] == "test"
    # Retrieval is not a consultation: the same logical job, now with the gate
    # closed *and* the budget exhausted, returns the persisted report.
    closed = step12_settings(max_test_consultations_per_specification=1)
    again = report(engine, job, settings=closed, policy=HeldOutPolicy())
    assert again.outcome is RunOutcome.SUCCEEDED
    assert rows(observer, "analysis_reports") == [stored] and budget_used(observer, spec) == 1
    clean(engine, observer)


# --- failures -----------------------------------------------------------------------------

def test_a_formatter_failure_rolls_the_report_back(engine, observer, monkeypatch):
    history = seeded(engine, seed_report_evidence)

    def broken(row):
        raise RuntimeError("QA12_FORMATTER_SECRET")

    monkeypatch.setattr(jobs, "format_report", broken)
    result = report(engine, ReportJob(history["specification_hash"], "development", 86400))
    assert (result.outcome, result.error_class) == (RunOutcome.FAILED, "unhandled_error")
    assert count(observer, "analysis_reports") == 0
    assert "QA12_FORMATTER_SECRET" not in json.dumps(attempts(observer), default=str)
    clean(engine, observer)


def test_an_unverifiable_rendering_is_a_report_refusal(engine, observer, monkeypatch):
    history = seeded(engine, seed_report_evidence)
    monkeypatch.setattr(jobs, "format_report",
                        lambda row: type("M", (), {"integrity_verified": False})())
    result = report(engine, ReportJob(history["specification_hash"], "development", 86400))
    assert (result.outcome, result.error_class) == (RunOutcome.FAILED, "report_refused")
    assert count(observer, "analysis_reports") == 0
    clean(engine, observer)


def test_a_persistence_failure_writes_no_report(engine, observer, monkeypatch):
    history = seeded(engine, seed_report_evidence)

    def refuse(*args, **kwargs):
        raise RuntimeError("QA12_PERSIST_SECRET")

    monkeypatch.setattr(phase5_report, "persist_report", refuse)
    result = report(engine, ReportJob(history["specification_hash"], "development", 86400))
    assert (result.outcome, result.error_class) == (RunOutcome.FAILED, "unhandled_error")
    assert count(observer, "analysis_reports") == 0
    clean(engine, observer)


def test_a_failed_attempt_is_followed_by_a_normal_second_attempt(engine, observer, monkeypatch):
    history = seeded(engine, seed_report_evidence)
    job = ReportJob(history["specification_hash"], "development", 86400)
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "format_report",
                      lambda row: (_ for _ in ()).throw(RuntimeError("once")))
        assert report(engine, job).outcome is RunOutcome.FAILED
    second = report(engine, job)
    assert second.outcome is RunOutcome.SUCCEEDED and second.attempt == 2
    assert [a["status"] for a in attempts(observer)] == ["FAILED", "SUCCEEDED"]
    assert count(observer, "analysis_reports") == 1
    clean(engine, observer)


def test_report_contention_writes_nothing(engine, observer):
    history = seeded(engine, seed_report_evidence)
    job = ReportJob(history["specification_hash"], "development", 86400)
    with job_lock(observer, job_key(JobType.BUILD_REPORT, REPORT_FIRE, job.config())) as held:
        assert held is not None
        result = report(engine, job)
    assert result.outcome is RunOutcome.NOT_RUN
    for table in ("scheduled_jobs", "job_attempts", "analysis_reports"):
        assert count(observer, table) == 0, table
    clean(engine, observer)


# --- delivery is a separate truth --------------------------------------------------------

@pytest.mark.parametrize("transport,expected", [
    ([], DeliveryOutcome.CONFIRMED_SUCCESS),
    (["read_timeout"], DeliveryOutcome.UNKNOWN),
])
def test_delivery_state_never_changes_the_report_job(engine, observer, transport, expected):
    history = seeded(engine, seed_report_evidence)
    job = ReportJob(history["specification_hash"], "development", 86400)
    report(engine, job)
    [stored] = rows(observer, "analysis_reports")
    fake = FakeTelegram(list(transport))
    delivered = deliver_report(engine=engine, session_factory=sessionmaker(engine),
                               report_id=stored["report_id"], recipient="ops",
                               config=config(fake))
    assert delivered.outcome is expected
    delivery_truth = {t: rows(observer, t) for t in ("deliveries", "delivery_attempts")}
    again = report(engine, job)
    assert again.outcome is RunOutcome.SUCCEEDED and again.attempt == 2
    assert {t: rows(observer, t) for t in delivery_truth} == delivery_truth
    assert rows(observer, "analysis_reports") == [stored] and len(fake.requests) == 1
    clean(engine, observer)


# --- process death and Step 7 reconciliation ---------------------------------------------

def test_process_death_mid_report_is_reconciled_then_reenters(engine, observer):
    history = seeded(engine, seed_report_evidence)
    spec = history["specification_hash"]
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=crash_mid_report,
                          args=(database_url(), child, spec, REPORT_FIRE.isoformat()))
    process.start()
    try:
        assert parent.poll(90), "child never reached the report façade"
        info = parent.recv()
        [attempt] = attempts(observer)
        assert attempt["status"] == "RUNNING"
        lease = AttemptLease(3600, 1800)
        later = NOW + timedelta(hours=3)
        assert reconcile_attempt(engine=engine, attempt_id=attempt["id"], lease=lease,
                                 as_of=later).outcome.value == "lock_not_acquired"
        process.kill()
        process.join(20)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with observer.connect() as c:
                if not c.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:p"),
                                {"p": info["lock_pid"]}):
                    break
            time.sleep(0.05)
        closed = reconcile_attempt(engine=engine, attempt_id=attempt["id"], lease=lease,
                                   as_of=later)
        assert closed.outcome.value == "reconciled"
        assert attempts(observer)[0]["error_class"] == "interrupted"
        assert count(observer, "analysis_reports") == 0
        again = report(engine, ReportJob(spec, "development", 86400))
        assert again.outcome is RunOutcome.SUCCEEDED and again.attempt == 2
        assert [a["status"] for a in attempts(observer)] == ["FAILED", "SUCCEEDED"]
        clean(engine, observer)
    finally:
        if process.is_alive():
            process.kill()
        process.join(20)
        parent.close()
        child.close()


# --- isolation and the façade ---------------------------------------------------------------

def test_jobs_leave_unrelated_research_report_and_delivery_truth_alone(engine, observer):
    history = seeded(engine, seed_report_evidence)
    spec = history["specification_hash"]
    with sessionmaker(engine)() as s:  # an unrelated, earlier report
        other = phase5_report.build_evaluation_report(
            s, specification_hash=spec, split_role="validation", as_of=REPORT_FIRE)
        s.commit()
    assert other.status == phase5_report.REPORT_CREATED
    before = truth(observer)
    report(engine, ReportJob(spec, "development", 86400))
    after = truth(observer)
    assert after["analysis_reports"][:1] == before["analysis_reports"]  # unchanged, xmin too
    assert len(after["analysis_reports"]) == 2
    for table in ("hypothesis_evaluations", "experiments", "deliveries", "delivery_attempts"):
        assert after[table] == before[table], table
    clean(engine, observer)


def test_persist_report_still_refuses_a_payload_the_rows_do_not_produce(engine, observer,
                                                                        monkeypatch):
    history = seeded(engine, seed_report_evidence)
    real = phase5_report.build_payload

    def tampered(**kwargs):
        payload = real(**kwargs)
        payload.body["aggregates"][0]["runs_included"] = 999  # a claim no row supports
        return payload

    monkeypatch.setattr(phase5_report, "build_payload", tampered)
    with sessionmaker(engine)() as s:
        built = phase5_report.build_evaluation_report(
            s, specification_hash=history["specification_hash"], split_role="development",
            as_of=REPORT_FIRE)
        s.commit()
    assert (built.status, built.category) == (phase5_report.REPORT_REFUSED,
                                              phase5_report.REFUSAL_EVIDENCE)
    assert count(observer, "analysis_reports") == 0


def test_the_facade_default_keeps_phase5_regeneration_semantics(engine, observer):
    history = seeded(engine, seed_report_evidence)
    for _ in range(2):
        with sessionmaker(engine)() as s:
            built = phase5_report.build_evaluation_report(
                s, specification_hash=history["specification_hash"], split_role="development",
                as_of=REPORT_FIRE)
            s.commit()
        assert built.status == phase5_report.REPORT_CREATED
    first, second = rows(observer, "analysis_reports")
    assert first["report_hash"] == second["report_hash"]
    assert first["report_id"] != second["report_id"]


def test_logs_carry_no_report_payload_or_exception_text(engine, observer):
    history = seeded(engine, seed_report_evidence)
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        report(engine, ReportJob(history["specification_hash"], "development", 86400))
    finally:
        configure_logging(Settings(_env_file=None), force=True)
    logs = stream.getvalue()
    assert "runner.attempt_closed" in logs or "attempt" in logs
    assert '"aggregates"' not in logs and "disclaimer" not in logs
    clean(engine, observer)
