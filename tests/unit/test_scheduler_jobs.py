"""Step 8: the collection job's identity, classification and composition."""
from __future__ import annotations

import ast
import inspect
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

import app.scheduler.jobs as jobs
from app.collectors import CollectionSummary, SeriesOutcome
from app.database.base import Base
from app.database.identity import canonical_config_identity
from app.database.models import (
    CollectionStatus,
    JobAttempt,
    JobAttemptStatus,
    JobErrorClass,
    JobType,
    ScheduledJob,
)
from app.scheduler.jobs import (
    COLLECTION_REQUIRES_NEW_TEST_CONSULTATION,
    CollectionJob,
    CollectionJobError,
    collection_result,
    run_collection_job,
)
from app.scheduler.locks import UnsupportedLockBackend
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.runner import JobContext, JobFailure, safe_detail
from tests.collection_support import FIRE, NOW, VenueFactory, settings_for


def outcome(status, *, fetched=3, stored=2, symbol="BTC/USDT"):
    return SeriesOutcome(exchange="fakevenue", symbol=symbol, timeframe="1h", status=status,
                         fetched=fetched, stored=stored)


def summary(*statuses):
    return CollectionSummary(outcomes=[outcome(s) for s in statuses])


# --- identity -----------------------------------------------------------------

def test_identity_comes_from_settings_and_includes_the_cadence():
    job = CollectionJob.from_settings(settings_for())
    assert job.config() == {"cadence_seconds": 3600, "exchange_id": "fakevenue",
                            "symbols": ["BTC/USDT", "ETH/USDT"], "timeframes": ["1h"]}
    # Canonicalisable: no float, Decimal or datetime anywhere (S8.4).
    assert canonical_config_identity(job.config())


@pytest.mark.parametrize("change", [
    {"collection_interval_seconds": 900},
    {"market_symbols": ("ETH/USDT", "BTC/USDT")},
    {"exchange_id": "othervenue"},
    {"market_timeframes": ("1h", "4h")},
])
def test_any_identity_change_is_a_different_logical_job(change):
    base = canonical_config_identity(CollectionJob.from_settings(settings_for()).config())
    other = canonical_config_identity(CollectionJob.from_settings(settings_for(**change)).config())
    assert base != other


def test_identity_holds_no_credential_or_payload_field():
    text = canonical_config_identity(CollectionJob.from_settings(settings_for()).config())
    for word in ("key", "secret", "password", "token", "passphrase", "payload"):
        assert word not in text.lower()


@pytest.mark.parametrize("kwargs", [
    {"exchange_id": ""}, {"exchange_id": 3},
    {"symbols": ()}, {"symbols": ["BTC/USDT"]}, {"symbols": ("",)},
    {"timeframes": ()}, {"timeframes": ("1h", 2)},
    {"cadence_seconds": 0}, {"cadence_seconds": True}, {"cadence_seconds": 60.0},
])
def test_job_definition_rejects_malformed_identity(kwargs):
    values = {"exchange_id": "v", "symbols": ("A/B",), "timeframes": ("1h",),
              "cadence_seconds": 60, **kwargs}
    with pytest.raises(CollectionJobError):
        CollectionJob(**values)


# --- classification (S10.1 / S10.2) -------------------------------------------

def test_clean_pass_succeeds_not_partial_with_bounded_detail():
    result = collection_result(summary(CollectionStatus.SUCCEEDED, CollectionStatus.SUCCEEDED),
                               started=NOW, finished=NOW + timedelta(seconds=2))
    assert result.status is JobAttemptStatus.SUCCEEDED and result.error_class is None
    assert result.detail == {
        "attempted": 2, "markets": 2, "rows": 6, "candles": 4, "partial": False,
        "window_start": "2026-09-27T12:30:00+00:00",
        "window_end": "2026-09-27T12:30:02+00:00", "duration_ms": 2000,
    }
    # Every field is on the durable allow-list: nothing is dropped.
    assert safe_detail(result.detail) == result.detail


@pytest.mark.parametrize("statuses,markets", [
    ((CollectionStatus.SUCCEEDED, CollectionStatus.PARTIAL), 2),
    ((CollectionStatus.SUCCEEDED, CollectionStatus.FAILED), 1),
    ((CollectionStatus.PARTIAL, CollectionStatus.FAILED), 1),
])
def test_a_gap_or_a_failed_series_is_success_that_says_partial(statuses, markets):
    result = collection_result(summary(*statuses), started=NOW, finished=NOW)
    assert result.status is JobAttemptStatus.SUCCEEDED
    assert result.detail["partial"] is True and result.detail["markets"] == markets


def test_every_series_failed_is_upstream_unavailable():
    with pytest.raises(JobFailure) as caught:
        collection_result(summary(CollectionStatus.FAILED, CollectionStatus.FAILED),
                          started=NOW, finished=NOW)
    assert caught.value.error_class is JobErrorClass.UPSTREAM_UNAVAILABLE


def test_an_empty_pass_is_an_error_not_a_verdict():
    with pytest.raises(CollectionJobError):
        collection_result(CollectionSummary(), started=NOW, finished=NOW)


def test_a_backwards_clock_never_stores_a_negative_duration():
    result = collection_result(summary(CollectionStatus.SUCCEEDED), started=NOW,
                               finished=NOW - timedelta(seconds=1))
    assert result.detail["duration_ms"] == 0


# --- composition --------------------------------------------------------------

def test_collection_is_classified_by_code_as_no_new_test_consultation():
    assert COLLECTION_REQUIRES_NEW_TEST_CONSULTATION is False


@pytest.mark.parametrize("bad", [FIRE.replace(tzinfo=None), "2026-09-27T12:30:00Z", None])
def test_fire_time_must_be_an_aware_datetime(bad):
    with pytest.raises(CollectionJobError):
        run_collection_job(engine=None, session_factory=None, scheduled_for=bad,
                           settings=settings_for())


def test_policy_must_be_the_held_out_policy_type():
    with pytest.raises(CollectionJobError):
        run_collection_job(engine=None, session_factory=None, scheduled_for=FIRE,
                           settings=settings_for(), policy=True)


def test_api_accepts_no_config_payload_or_classification_override():
    params = set(inspect.signature(run_collection_job).parameters)
    assert not {"config", "payload", "work", "requires_new_test_consultation",
                "job_type"} & params


@pytest.fixture
def captured(monkeypatch):
    """Capture what the job hands the runner, without a database."""
    seen = {}

    def fake_runner(**kwargs):
        seen.update(kwargs)
        return "report"
    monkeypatch.setattr(jobs, "run_scheduled_job", fake_runner)
    return seen


def context(config):
    return JobContext(JobType.COLLECT_MARKET_DATA.value, FIRE, "k" * 64, "sj", 1, "c", config)


@pytest.mark.parametrize("allow", [False, True])
def test_the_runner_receives_trusted_identity_and_a_guarded_callback(captured, monkeypatch, allow):
    passes = []
    monkeypatch.setattr(jobs, "collect_all", lambda session, exchange, **kw: passes.append(
        (exchange, kw)) or summary(CollectionStatus.SUCCEEDED))
    factory = VenueFactory()
    closed_sessions = []

    class Recording(Session):
        def close(self):
            closed_sessions.append(True)
            super().close()

    assert run_collection_job(
        engine="engine", session_factory=Recording, scheduled_for=FIRE, settings=settings_for(),
        exchange_factory=factory, policy=HeldOutPolicy(allow_new_test_consultation=allow),
    ) == "report"
    assert captured["job_type"] is JobType.COLLECT_MARKET_DATA
    assert captured["config"] == CollectionJob.from_settings(settings_for()).config()
    assert captured["scheduled_for"] is FIRE
    # Nothing was built before the runner invoked the callback.
    assert factory.built == [] and passes == []
    # A context whose config claims to need TEST evidence changes nothing.
    hostile = {"requires_new_test_consultation": True, "symbols": ["EVIL/USDT"]}
    result = captured["work"](context(hostile))
    assert result.status is JobAttemptStatus.SUCCEEDED
    assert len(passes) == 1 and passes[0][1]["settings"].market_symbols == ("BTC/USDT",
                                                                           "ETH/USDT")
    assert factory.built[0].closed and closed_sessions


def test_client_and_session_are_closed_when_collection_raises(captured, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("password=SYNTHETIC")
    monkeypatch.setattr(jobs, "collect_all", boom)
    factory = VenueFactory()
    run_collection_job(engine="e", session_factory=Session, scheduled_for=FIRE,
                       settings=settings_for(), exchange_factory=factory)
    with pytest.raises(RuntimeError):
        captured["work"](context({}))
    assert factory.built[0].closed


def test_all_failed_raises_the_classified_failure_through_the_callback(captured, monkeypatch):
    monkeypatch.setattr(jobs, "collect_all",
                        lambda *a, **k: summary(CollectionStatus.FAILED, CollectionStatus.FAILED))
    run_collection_job(engine="e", session_factory=Session, scheduled_for=FIRE,
                       settings=settings_for(), exchange_factory=VenueFactory())
    with pytest.raises(JobFailure) as caught:
        captured["work"](context({}))
    assert caught.value.error_class is JobErrorClass.UPSTREAM_UNAVAILABLE


# --- SQLite: no cross-process exclusion, so the runner refuses ------------------

def test_sqlite_refuses_before_building_a_client_or_writing(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'step8.db'}")
    Base.metadata.create_all(engine)
    factory = VenueFactory()
    try:
        with pytest.raises(UnsupportedLockBackend):
            run_collection_job(engine=engine, session_factory=sessionmaker(engine),
                               scheduled_for=FIRE, settings=settings_for(),
                               exchange_factory=factory)
        with Session(engine) as s:
            assert s.scalar(select(func.count()).select_from(ScheduledJob)) == 0
            assert s.scalar(select(func.count()).select_from(JobAttempt)) == 0
        assert factory.built == []
    finally:
        engine.dispose()


# --- scope ---------------------------------------------------------------------

def test_the_job_module_imports_no_later_step_or_research_surface():
    tree = ast.parse(inspect.getsource(jobs))
    modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    modules |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    forbidden = ("apscheduler", "telegram", "httpx", "requests", "app.research",
                 "app.evaluation", "app.reporting", "app.tracking", "app.api",
                 "app.scheduler.reconciliation", "app.scheduler.claims", "app.scheduler.locks")
    assert not {m for m in modules if m and m.startswith(forbidden)}


def test_the_job_module_never_names_trading_or_budget_operations():
    source = inspect.getsource(jobs).lower()
    for word in ("create_order", "withdraw", "balance", "authorise_test_consultation",
                 "enforce_held_out_budget", "sleep(", "retry_after", "backoff("):
        assert word not in source, word


def test_fire_time_identity_uses_the_given_instant_not_a_clock(captured):
    run_collection_job(engine="e", session_factory=Session,
                       scheduled_for=datetime.fromisoformat("2026-09-27T15:30:00+03:00"),
                       settings=settings_for(), exchange_factory=VenueFactory())
    assert captured["scheduled_for"].utcoffset() == timedelta(hours=3)
    assert "now" in captured  # the runner, not this module, stamps attempt times
