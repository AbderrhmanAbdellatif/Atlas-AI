"""Phase 7 step 5B2 on real PostgreSQL: the scheduler's connection pool is enough.

The executor runs at most two jobs at once. The two heaviest are a manual
research run (consumer lock + runner lock + session) and a pipeline delivery
stage (runner lock + delivery lock + session): three connections each. These
tests run exactly that overlap through the real service - a manual run held
inside its research step for the whole of a real pipeline fire - and measure.

* with the production pool (``scheduler_engine``: six, no overflow) everything
  completes and the pool peaks at six;
* with five - the size this step first shipped with, built here on a
  test-only engine - delivery cannot get its third connection and fails;
* each job type's own peak, measured stage by stage.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.database.identity import canonical_config_identity, manual_research_identity
from app.database.models import ResearchRunRequest
from app.scheduler import pipeline
from app.scheduler import research_jobs as jobs
from app.scheduler.service import (
    SCHEDULER_POOL_MAX_OVERFLOW,
    SCHEDULER_POOL_SIZE,
    SchedulerService,
    scheduler_engine,
)
from tests.collection_support import VenueFactory
from tests.delivery_support import FakeTelegram, config
from tests.integration.conftest import database_url
from tests.step13_support import CLOCK, FIRE, pipeline_settings, seed_pipeline_rule

pytestmark = pytest.mark.integration

#: Short, so a missing connection fails in seconds instead of SQLAlchemy's 30.
CHECKOUT_TIMEOUT = 3


class Peak:
    """Checked-out connections on one engine: now, and the most at once."""

    def __init__(self, engine: Engine) -> None:
        self.engine, self.now, self.most, self._lock = engine, 0, 0, threading.Lock()
        self.by_label: dict[str, int] = {}
        self.label: str | None = None
        event.listen(engine, "checkout", self._out)
        event.listen(engine, "checkin", self._in)

    def _out(self, *_a: Any) -> None:
        with self._lock:
            self.now += 1
            self.most = max(self.most, self.now)
            if self.label is not None:
                self.by_label[self.label] = max(self.by_label.get(self.label, 0), self.now)

    def _in(self, *_a: Any) -> None:
        with self._lock:
            self.now -= 1

    def close(self) -> None:
        event.remove(self.engine, "checkout", self._out)
        event.remove(self.engine, "checkin", self._in)


@pytest.fixture
def observer(pg_schema) -> Iterator[Engine]:
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


@pytest.fixture
def history(observer):
    with sessionmaker(observer)() as session:
        return seed_pipeline_rule(session)


def queue_manual_request(observer: Engine, history: dict) -> str:
    stored = history["proposal"].stored
    run_request_id = str(uuid.uuid4())
    identity = manual_research_identity(
        run_request_id=run_request_id, specification_id=stored.specification_id,
        specification_version=stored.version, split_role="validation", requested_at=FIRE)
    with sessionmaker(observer)() as session:
        session.add(ResearchRunRequest(
            run_request_id=run_request_id, idempotency_key="capacity-key-000001",
            request_fingerprint="f" * 64, specification_id=stored.specification_id,
            specification_version=stored.version, split_role="validation",
            requested_at=FIRE, logical_job_key=identity.logical_job_key))
        session.commit()
    return run_request_id


def overlap(engine: Engine, history: dict, monkeypatch) -> dict[str, Any]:
    """A manual run held in research for the whole of one real pipeline fire."""
    fake = FakeTelegram()
    service = SchedulerService(pipeline_settings(history), engine=engine,
                               session_factory=sessionmaker(engine),
                               exchange_factory=VenueFactory(now=CLOCK),
                               delivery_config=config(fake), clock=lambda: CLOCK)
    holding, pipeline_done = threading.Event(), threading.Event()
    real = jobs.evaluate_specification

    def held(*args: Any, **kwargs: Any):
        # The manual run is the validation one; the pipeline's research is development.
        if kwargs.get("split_role") == "validation":
            holding.set()
            pipeline_done.wait(timeout=180)
        return real(*args, **kwargs)

    monkeypatch.setattr(jobs, "evaluate_specification", held)
    peak = Peak(engine)
    out: dict[str, Any] = {}

    def manual() -> None:
        out["manual"] = service.fire_manual_research(FIRE)

    thread = threading.Thread(target=manual)
    try:
        thread.start()
        assert holding.wait(timeout=60), "the manual run never reached research"
        try:
            out["pipeline"] = service.fire_pipeline(FIRE)
        finally:
            pipeline_done.set()
            thread.join(timeout=180)
    finally:
        peak.close()
        service.stop()
    out["peak"], out["telegram"] = peak.most, len(fake.requests)
    return out


def stage_outcomes(run) -> dict[str, str]:
    return {stage: (report.outcome.value if hasattr(report, "outcome") else f"stopped:{report}")
            for stage, report in run.stages}


def test_a_manual_run_beside_a_delivering_pipeline_fits_the_service_pool(
    observer, history, monkeypatch
) -> None:
    run_request_id = queue_manual_request(observer, history)
    engine = scheduler_engine(database_url(), pool_timeout=CHECKOUT_TIMEOUT)
    assert (engine.pool.size(), engine.pool._max_overflow) == (6, 0)
    try:
        out = overlap(engine, history, monkeypatch)
    finally:
        engine.dispose()
    assert stage_outcomes(out["pipeline"]) == {
        "collection": "succeeded", "research:development": "succeeded",
        "report:development": "succeeded", "delivery": "succeeded"}
    assert (out["manual"].outcome.value, out["manual"].run_request_id) == ("ran", run_request_id)
    assert out["manual"].report.outcome.value == "succeeded"
    assert out["telegram"] == 1
    with observer.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM delivery_attempts")) == 1
        assert c.scalar(text("SELECT count(*) FROM job_attempts WHERE status <> 'SUCCEEDED'")) == 0
    # Both three-connection jobs really overlapped, and nothing beyond the pool was needed.
    assert out["peak"] == SCHEDULER_POOL_SIZE + SCHEDULER_POOL_MAX_OVERFLOW == 6


def test_the_same_overlap_needs_the_sixth_connection(observer, history, monkeypatch) -> None:
    """The size this step first shipped with (5), on a test-only engine: delivery fails."""
    queue_manual_request(observer, history)
    engine = create_engine(database_url(), pool_size=5, max_overflow=0,
                           pool_timeout=CHECKOUT_TIMEOUT, pool_pre_ping=True)
    try:
        out = overlap(engine, history, monkeypatch)
    finally:
        engine.dispose()
    outcomes = stage_outcomes(out["pipeline"])
    assert outcomes["delivery"] == "failed", outcomes
    assert out["peak"] == 5 and out["telegram"] == 0
    with observer.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM delivery_attempts")) == 0


def test_each_job_types_own_peak(observer, history, monkeypatch) -> None:
    """Pipeline stages alone (labelled), reconciliation alone, and a manual run alone."""
    engine = scheduler_engine(database_url(), pool_timeout=CHECKOUT_TIMEOUT)
    fake = FakeTelegram()
    service = SchedulerService(pipeline_settings(history), engine=engine,
                               session_factory=sessionmaker(engine),
                               exchange_factory=VenueFactory(now=CLOCK),
                               delivery_config=config(fake), clock=lambda: CLOCK)
    peak = Peak(engine)

    def labelled(name: str, real):
        def wrapped(*args: Any, **kwargs: Any):
            peak.label = name
            try:
                return real(*args, **kwargs)
            finally:
                peak.label = None
        return wrapped

    for name, attr in [("collection", "run_collection_job"), ("research", "run_research_job"),
                       ("report", "run_report_job"), ("delivery", "run_delivery_job")]:
        monkeypatch.setattr(pipeline, attr, labelled(name, getattr(pipeline, attr)))
    try:
        run = service.fire_pipeline(FIRE)
        assert set(stage_outcomes(run).values()) == {"succeeded"}

        # A stale RUNNING attempt for reconciliation to close.
        with observer.begin() as c:
            job_id = c.execute(text(
                "INSERT INTO scheduled_jobs (scheduled_job_id, logical_job_key, job_type, "
                "scheduled_for, config_identity, created_at) VALUES (:s, :k, 'run_research', "
                ":at, :cfg, :at) RETURNING id"), {
                    "s": str(uuid.uuid4()), "k": uuid.uuid4().hex * 2,
                    "at": FIRE - timedelta(days=2),
                    "cfg": canonical_config_identity({"stale": True})}).scalar_one()
            c.execute(text(
                "INSERT INTO job_attempts (job_attempt_id, scheduled_job_fk, attempt, status, "
                "correlation_id, started_at) VALUES (:a, :f, 1, 'RUNNING', :c, :t)"),
                {"a": str(uuid.uuid4()), "f": job_id, "c": str(uuid.uuid4()),
                 "t": CLOCK - timedelta(days=2)})
        peak.label = "reconciliation"
        reconciled, _refused = service.reconcile(as_of=CLOCK)
        peak.label = None
        assert reconciled == 1

        queue_manual_request(observer, history)
        peak.label = "manual research"
        tick = service.fire_manual_research(FIRE)
        peak.label = None
        assert tick.report.outcome.value == "succeeded"
    finally:
        peak.close()
        service.stop()
        engine.dispose()
    assert peak.by_label == {"collection": 2, "research": 2, "report": 2, "delivery": 3,
                             "reconciliation": 1, "manual research": 3}, peak.by_label
