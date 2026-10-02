"""Step 8 on real PostgreSQL: the collection job through the accepted runner."""
from __future__ import annotations

import contextlib
import io
import json
import multiprocessing
import threading
import time
from datetime import timedelta
from unittest import mock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from structlog.testing import capture_logs

from app.config import Settings
from app.database.identity import canonical_config_identity, logical_job_key
from app.database.models import JobType
from app.observability import configure_logging
from app.scheduler.jobs import CollectionJob, run_collection_job
from app.scheduler.locks import job_lock
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.reconciliation import AttemptLease, reconcile_attempt
from app.scheduler.runner import RunOutcome
from tests.collection_support import (
    FIRE,
    NOW,
    VENUE_SECRET,
    Gate,
    VenueFactory,
    crash_mid_collection,
    settings_for,
)
from tests.integration.conftest import database_url

pytestmark = pytest.mark.integration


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


def run(engine, settings=None, *, fire=FIRE, factory=None, **kw):
    return run_collection_job(engine=engine, session_factory=sessionmaker(engine),
                              scheduled_for=fire, settings=settings or settings_for(),
                              exchange_factory=factory or VenueFactory(),
                              now=kw.pop("now", lambda: NOW), **kw)


def rows(observer, table, order="id"):
    with observer.connect() as c:
        return [dict(r) for r in c.execute(text(
            f"SELECT xmin::text AS _xmin, * FROM {table} ORDER BY {order}")).mappings()]


def count(observer, table):
    with observer.connect() as c:
        return c.scalar(text(f"SELECT count(*) FROM {table}"))


def clean(engine, observer):
    """Nothing left behind: pool, open transactions, advisory locks."""
    with observer.connect() as c:
        open_tx = c.scalar(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND backend_type='client backend' AND pid<>pg_backend_pid() "
            "AND xact_start IS NOT NULL"))
        advisory = c.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype='advisory'"))
    assert (engine.pool.checkedout(), open_tx, advisory) == (0, 0, 0)


def key(settings=None, fire=FIRE):
    config = CollectionJob.from_settings(settings or settings_for()).config()
    return logical_job_key(job_type=JobType.COLLECT_MARKET_DATA.value, scheduled_for=fire,
                           config_identity=canonical_config_identity(config))


# --- outcomes -------------------------------------------------------------------

def test_happy_path_collects_through_the_runner(engine, observer):
    factory = VenueFactory()
    report = run(engine, factory=factory, correlation_id="step8-happy")
    assert report.outcome is RunOutcome.SUCCEEDED and report.attempt == 1
    [job] = rows(observer, "scheduled_jobs")
    assert job["job_type"] == "collect_market_data" and job["scheduled_for"] == FIRE
    assert job["config_identity"] == canonical_config_identity(
        CollectionJob.from_settings(settings_for()).config())
    assert job["logical_job_key"] == key() == report.logical_job_key
    [attempt] = rows(observer, "job_attempts")
    assert (attempt["status"], attempt["error_class"]) == ("SUCCEEDED", None)
    assert attempt["correlation_id"] == "step8-happy"
    detail = attempt["detail"]
    assert detail["partial"] is False and detail["attempted"] == 2 and detail["markets"] == 2
    assert detail["candles"] == count(observer, "ohlcv_candles") > 0
    runs = rows(observer, "collection_runs")
    assert [r["status"] for r in runs] == ["succeeded", "succeeded"]
    assert [v.fetches for v in factory.built] == [["BTC/USDT", "ETH/USDT"]]
    assert all(v.closed for v in factory.built)
    clean(engine, observer)


def test_a_gap_is_success_that_says_partial(engine, observer):
    report = run(engine, factory=VenueFactory(gap={"ETH/USDT"}))
    assert report.outcome is RunOutcome.SUCCEEDED
    detail = rows(observer, "job_attempts")[0]["detail"]
    assert detail["partial"] is True and detail["markets"] == 2
    assert sorted(r["status"] for r in rows(observer, "collection_runs")) == [
        "partial", "succeeded"]
    clean(engine, observer)


def test_one_unavailable_series_is_partial_and_its_run_records_why(engine, observer):
    with capture_logs() as logs:
        report = run(engine, factory=VenueFactory(fail={"ETH/USDT"}))
    assert report.outcome is RunOutcome.SUCCEEDED
    attempt = rows(observer, "job_attempts")[0]
    assert attempt["detail"]["partial"] is True and attempt["detail"]["markets"] == 1
    runs = {r["symbol"]: r for r in rows(observer, "collection_runs")}
    assert runs["ETH/USDT"]["status"] == "failed"
    assert runs["ETH/USDT"]["error_code"] == "market_data_unavailable"
    window = (attempt["detail"]["window_start"], attempt["detail"]["window_end"])
    assert window == (NOW.isoformat(), NOW.isoformat())
    everything = json.dumps([rows(observer, t) for t in (
        "job_attempts", "scheduled_jobs", "collection_runs")], default=str) + json.dumps(
        logs, default=str)
    assert VENUE_SECRET not in everything
    clean(engine, observer)


def test_every_series_unavailable_fails_upstream_once_without_retry(engine, observer):
    factory = VenueFactory(fail={"BTC/USDT", "ETH/USDT"})
    report = run(engine, factory=factory)
    assert report.outcome is RunOutcome.FAILED
    assert report.error_class == "upstream_unavailable"
    [attempt] = rows(observer, "job_attempts")
    assert (attempt["status"], attempt["error_class"]) == ("FAILED", "upstream_unavailable")
    assert attempt["detail"] == {"error_type": "JobFailure"}
    assert [r["status"] for r in rows(observer, "collection_runs")] == ["failed", "failed"]
    # No retry: one attempt, one pass, each series fetched once (retries=0).
    assert count(observer, "job_attempts") == 1 and len(factory.built) == 1
    assert factory.built[0].fetches == ["BTC/USDT", "ETH/USDT"]
    clean(engine, observer)


def test_client_construction_failure_is_an_unhandled_failure(engine, observer):
    def refuse(settings):
        raise RuntimeError(f"cannot build client password={VENUE_SECRET}")
    report = run(engine, factory=refuse)
    assert report.outcome is RunOutcome.FAILED and report.error_class == "unhandled_error"
    assert rows(observer, "job_attempts")[0]["detail"] == {"error_type": "RuntimeError"}
    assert count(observer, "collection_runs") == 0
    clean(engine, observer)


# --- concurrency and idempotency --------------------------------------------------

def test_contention_writes_nothing_and_builds_no_client(engine, observer):
    factory = VenueFactory()
    with job_lock(observer, key()) as held:
        assert held is not None
        report = run(engine, factory=factory)
    assert report.outcome is RunOutcome.NOT_RUN
    assert factory.built == []
    for table in ("scheduled_jobs", "job_attempts", "collection_runs", "ohlcv_candles"):
        assert count(observer, table) == 0, table
    clean(engine, observer)


def test_overlapping_runs_of_one_fire_time_execute_once(engine, observer):
    gate = Gate()
    first = VenueFactory(on_fetch=gate)
    second = VenueFactory()
    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("first", run(engine, factory=first)))
    thread.start()
    try:
        assert gate.entered.wait(30)
        result["second"] = run(engine, factory=second)
    finally:
        gate.release.set()
        thread.join(60)
    assert result["second"].outcome is RunOutcome.NOT_RUN and second.built == []
    assert result["first"].outcome is RunOutcome.SUCCEEDED
    assert count(observer, "scheduled_jobs") == 1 and count(observer, "job_attempts") == 1
    clean(engine, observer)


def test_no_runner_transaction_spans_collection_and_parent_is_immutable(engine, observer):
    seen = {}

    def probe(symbol):
        if seen:
            return
        with observer.connect() as c:
            seen["lock"] = c.execute(text(
                "SELECT a.pid, a.state FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
                "WHERE l.locktype='advisory' AND l.granted")).mappings().all()
            seen["in_tx"] = c.scalar(text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                "AND backend_type='client backend' AND pid<>pg_backend_pid() "
                "AND xact_start IS NOT NULL"))
        seen["parent"] = rows(observer, "scheduled_jobs")
        seen["attempt"] = rows(observer, "job_attempts")
    assert run(engine, factory=VenueFactory(on_fetch=probe)).outcome is RunOutcome.SUCCEEDED
    # The lock is held on an idle (autocommit) connection during the work.
    assert len(seen["lock"]) == 1 and seen["lock"][0]["state"] == "idle"
    # RUNNING was committed before the work began.
    assert seen["attempt"][0]["status"] == "RUNNING"
    # At most the collector's own Phase 2 series transaction is open; the
    # runner's claim session is committed and closed.
    assert seen["in_tx"] <= 1
    assert rows(observer, "scheduled_jobs") == seen["parent"]  # incl. xmin
    clean(engine, observer)


def test_same_fire_time_again_is_attempt_two_never_a_reopened_row(engine, observer):
    assert run(engine).outcome is RunOutcome.SUCCEEDED
    candles = count(observer, "ohlcv_candles")
    first = rows(observer, "job_attempts")[0]
    parent = rows(observer, "scheduled_jobs")
    report = run(engine)
    assert report.outcome is RunOutcome.SUCCEEDED and report.attempt == 2
    attempts = rows(observer, "job_attempts")
    assert [a["attempt"] for a in attempts] == [1, 2] and attempts[0] == first
    assert rows(observer, "scheduled_jobs") == parent
    # Phase 2's unique candle constraint keeps the data idempotent.
    assert count(observer, "ohlcv_candles") == candles
    clean(engine, observer)


def test_a_changed_cadence_is_a_different_logical_job_for_the_same_instant(engine, observer):
    run(engine)
    run(engine, settings_for(collection_interval_seconds=900))
    jobs = rows(observer, "scheduled_jobs")
    assert len(jobs) == 2 and len({j["logical_job_key"] for j in jobs}) == 2
    clean(engine, observer)


# --- crash safety with Step 7 -------------------------------------------------------

def test_process_death_mid_collection_is_reconciled_then_reenters_normally(engine, observer):
    started = NOW - timedelta(hours=3)
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=crash_mid_collection,
                          args=(database_url(), child, FIRE.isoformat(), started.isoformat()))
    process.start()
    try:
        assert parent.poll(60), "child never reached the fetch"
        info = parent.recv()
        [attempt] = rows(observer, "job_attempts")
        assert attempt["status"] == "RUNNING"
        lease = AttemptLease(3600, 1800)
        live = reconcile_attempt(engine=engine, attempt_id=attempt["id"], lease=lease, as_of=NOW)
        assert live.outcome.value == "lock_not_acquired"
        process.kill()
        process.join(20)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with observer.connect() as c:
                if not c.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:p"),
                                {"p": info["lock_pid"]}):
                    break
            time.sleep(0.05)
        assert rows(observer, "job_attempts")[0]["status"] == "RUNNING"
        parent_row = rows(observer, "scheduled_jobs")
        closed = reconcile_attempt(engine=engine, attempt_id=attempt["id"], lease=lease,
                                   as_of=NOW)
        assert closed.outcome.value == "reconciled"
        assert rows(observer, "job_attempts")[0]["error_class"] == "interrupted"
        # Re-entry is the normal path: the same fire time allocates attempt 2.
        report = run(engine)
        assert report.outcome is RunOutcome.SUCCEEDED and report.attempt == 2
        assert rows(observer, "scheduled_jobs") == parent_row
        assert [a["status"] for a in rows(observer, "job_attempts")] == ["FAILED", "SUCCEEDED"]
        clean(engine, observer)
    finally:
        if process.is_alive():
            process.kill()
        process.join(20)
        parent.close()
        child.close()


# --- TEST policy and security ---------------------------------------------------------

@pytest.mark.parametrize("allow", [False, True])
def test_collection_never_touches_research_or_the_test_budget(engine, observer, allow):
    # Every Phase 4/5 surface that could consult or spend held-out evidence.
    targets = ["app.evaluation.selection.authorise_test_consultation",
               "app.evaluation.trusted.enforce_held_out_budget",
               "app.research.service.evaluate_specification",
               "app.evaluation.report.persist_report"]
    settings = settings_for(atlas_allow_new_test_consultation=allow)
    evidence = {t: count(observer, t) for t in (
        "hypothesis_evaluations", "analysis_reports", "selection_decisions")}
    calls: list = []
    real_check = HeldOutPolicy.check

    def recording_check(self, **kw):
        calls.append(kw)
        return real_check(self, **kw)

    with contextlib.ExitStack() as stack:
        for target in targets:
            stack.enter_context(mock.patch(target, side_effect=AssertionError(target)))
        stack.enter_context(mock.patch.object(HeldOutPolicy, "check", recording_check))
        report = run(engine, settings)
    assert report.outcome is RunOutcome.SUCCEEDED
    assert calls == [{"requires_new_test_consultation": False}]
    assert evidence == {t: count(observer, t) for t in evidence}
    clean(engine, observer)


def test_logs_carry_identity_not_config_or_venue_messages(engine, observer):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        run(engine, factory=VenueFactory(fail={"BTC/USDT"}))
        run(engine, fire=FIRE + timedelta(hours=1), factory=lambda s: (_ for _ in ()).throw(
            RuntimeError(f"postgresql://u:{VENUE_SECRET}@h/d")))
    finally:
        configure_logging(Settings(_env_file=None), force=True)
    out = stream.getvalue()
    assert VENUE_SECRET not in out
    events = [json.loads(line) for line in out.splitlines()]
    assert any(e.get("event") == "runner.attempt_closed" for e in events)
    for event in events:
        assert not {"config", "cadence_seconds", "exchange_id", "payload"} & set(event)
    clean(engine, observer)
