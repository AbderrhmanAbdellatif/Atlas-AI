"""Phase 7 step 5B2: the manual research consumer, without PostgreSQL.

Selection (oldest unclaimed, ties by id, claimed skipped), the trusted
ManualResearchJob and its identity check, one request per tick, the consumer
lock taken before selection, the submission flag never consulted, no write to
research_run_requests, and the scheduled ResearchJob left exactly as it was.

The consumer lock and the runner need PostgreSQL; here the lock is replaced
by a recorder and ``run`` by a recording stand-in, so what reaches the runner
is observed exactly. Real execution, real locks and two consumers at once are
tests/integration/test_manual_research_consumer_postgres.py.
"""

from __future__ import annotations

import ast
import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from structlog.testing import capture_logs

import app.database.session as session_module
from app.config import Settings
from app.database.identity import (
    canonical_config_identity,
    logical_job_key,
    manual_research_identity,
)
from app.database.models import JobType, ResearchRunRequest
from app.scheduler import manual_research
from app.scheduler.manual_research import (
    MANUAL_CONSUMER_LOCK,
    ConsumerOutcome,
    consume_one_manual_request,
    oldest_unclaimed_request,
)
from app.scheduler.research_jobs import (
    RESEARCH_REQUIRES_NEW_TEST_CONSULTATION,
    ManualIdentityMismatch,
    ManualResearchJob,
    ResearchJob,
    ScheduledJobDefinitionError,
    run_research_job,
)
from app.scheduler.runner import RunOutcome, RunReport
from tests.manual_research_support import ResearchOps, fire

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def ops(test_settings: Settings, db_engine: None) -> Iterator[ResearchOps]:
    session = session_module.get_session_factory(test_settings)()
    try:
        yield ResearchOps(session)
    finally:
        session.close()


@pytest.fixture
def lock_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the PostgreSQL consumer lock with a recorder that grants it."""
    calls: list[str] = []

    @contextmanager
    def granted(_engine: Any, name: str, **_kwargs: Any) -> Iterator[object]:
        calls.append(f"acquire:{name}")
        yield object()
        calls.append(f"release:{name}")

    monkeypatch.setattr(manual_research, "job_lock", granted)
    return calls


class Recorder:
    """Stands in for run_research_job and records exactly what it was given."""

    def __init__(self, order: list[str] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.order = order

    def __call__(self, **kwargs: Any) -> RunReport:
        self.calls.append(kwargs)
        if self.order is not None:
            self.order.append("run")
        return RunReport(outcome=RunOutcome.SUCCEEDED,
                         logical_job_key=kwargs["job"].logical_job_key,
                         correlation_id=str(uuid.uuid4()))


def tick(settings: Settings, run: Recorder, **kwargs: Any):
    return consume_one_manual_request(
        engine=session_module.get_engine(settings),
        session_factory=session_module.get_session_factory(settings),
        settings=settings, run=run, **kwargs,
    )


def snapshot(ops: ResearchOps) -> list[tuple]:
    ops.session.expire_all()
    return [(r.id, r.run_request_id, r.idempotency_key, r.request_fingerprint, r.specification_id,
             r.specification_version, r.split_role, r.requested_at, r.logical_job_key,
             r.created_at) for r in ops.session.query(ResearchRunRequest).order_by("id")]


# --------------------------------------------------------------------------
# 1. Selection
# --------------------------------------------------------------------------


def test_nothing_queued_is_a_no_op(test_settings, ops, lock_calls) -> None:
    run = Recorder()
    result = tick(test_settings, run)
    assert result.outcome is ConsumerOutcome.NO_REQUEST and run.calls == []
    assert lock_calls == [f"acquire:{MANUAL_CONSUMER_LOCK}", f"release:{MANUAL_CONSUMER_LOCK}"]


def test_the_oldest_request_is_selected(test_settings, ops) -> None:
    spec = ops.specification("spec-1")
    newer = ops.request(spec, requested_at=fire(5))
    older = ops.request(spec, "development", requested_at=fire(1))
    assert newer.id < older.id  # insertion order is not the order that counts
    selected = oldest_unclaimed_request(ops.session)
    assert selected.run_request_id == older.run_request_id


def test_a_requested_at_tie_goes_to_the_lower_id(test_settings, ops) -> None:
    spec = ops.specification("spec-1")
    first = ops.request(spec, requested_at=fire(2))
    ops.request(spec, "development", requested_at=fire(2))
    assert oldest_unclaimed_request(ops.session).run_request_id == first.run_request_id


def test_a_claimed_request_is_never_selected_again(test_settings, ops) -> None:
    spec = ops.specification("spec-1")
    claimed = ops.request(spec, requested_at=fire(1))
    later = ops.request(spec, "development", requested_at=fire(2))
    ops.manual_job(claimed)  # claimed, no attempt
    assert oldest_unclaimed_request(ops.session).run_request_id == later.run_request_id
    ops.attempt(ops.manual_job(later), "FAILED")  # a failed run is not retried
    assert oldest_unclaimed_request(ops.session) is None


def test_a_scheduled_job_at_the_same_instant_does_not_claim_a_request(test_settings, ops) -> None:
    spec = ops.specification("spec-1")
    request = ops.request(spec, requested_at=fire(1))
    ops.job("run_research", fire(1))  # a scheduled job: another key
    assert oldest_unclaimed_request(ops.session).run_request_id == request.run_request_id


# --------------------------------------------------------------------------
# 2. One tick
# --------------------------------------------------------------------------


def test_one_tick_runs_exactly_the_oldest_request_once(test_settings, ops, lock_calls) -> None:
    spec = ops.specification("spec-1")
    second = ops.request(spec, requested_at=fire(2))
    first = ops.request(spec, "development", requested_at=fire(1))
    order: list[str] = []
    run = Recorder(order)
    result = tick(test_settings, run)
    assert result.outcome is ConsumerOutcome.RAN and result.run_request_id == first.run_request_id
    (call,) = run.calls
    job = call["job"]
    assert isinstance(job, ManualResearchJob)
    assert (job.run_request_id, job.split_role) == (first.run_request_id, "development")
    assert job.logical_job_key == first.logical_job_key
    assert call["scheduled_for"] == first.requested_at.astimezone(UTC)
    assert call["settings"] is test_settings
    assert second.run_request_id not in json.dumps([str(v) for v in call.values()])
    # The lock wraps the whole run.
    assert lock_calls[0].startswith("acquire:") and lock_calls[-1].startswith("release:")


def test_the_lock_is_taken_before_selection_and_held_through_the_run(
    test_settings, ops, monkeypatch
) -> None:
    order: list[str] = []

    @contextmanager
    def granted(_engine: Any, name: str, **_kwargs: Any) -> Iterator[object]:
        order.append("lock")
        yield object()
        order.append("unlock")

    real_select = manual_research.oldest_unclaimed_request

    def selecting(session):
        order.append("select")
        return real_select(session)

    monkeypatch.setattr(manual_research, "job_lock", granted)
    monkeypatch.setattr(manual_research, "oldest_unclaimed_request", selecting)
    ops.request(ops.specification("spec-1"))
    tick(test_settings, Recorder(order))
    assert order == ["lock", "select", "run", "unlock"]


def test_a_busy_lock_selects_and_runs_nothing(test_settings, ops, monkeypatch) -> None:
    @contextmanager
    def busy(_engine: Any, _name: str, **_kwargs: Any) -> Iterator[None]:
        yield None

    def must_not_select(_session):
        raise AssertionError("selected without the consumer lock")

    monkeypatch.setattr(manual_research, "job_lock", busy)
    monkeypatch.setattr(manual_research, "oldest_unclaimed_request", must_not_select)
    ops.request(ops.specification("spec-1"))
    run = Recorder()
    assert tick(test_settings, run).outcome is ConsumerOutcome.LOCK_BUSY and run.calls == []


@pytest.mark.parametrize("role", ["development", "validation"])
def test_both_in_sample_roles_run(test_settings, ops, lock_calls, role) -> None:
    ops.request(ops.specification("spec-1"), role)
    run = Recorder()
    tick(test_settings, run)
    assert run.calls[0]["job"].split_role == role


def test_a_disabled_submission_flag_does_not_stop_draining(test_settings, ops, lock_calls) -> None:
    ops.request(ops.specification("spec-1"))
    scheduler_settings = test_settings.model_copy(update={"research_run_requests_enabled": False})
    run = Recorder()
    assert tick(scheduler_settings, run).outcome is ConsumerOutcome.RAN and len(run.calls) == 1


def test_the_consumer_never_reads_the_submission_flag() -> None:
    for name in ("manual_research.py", "research_jobs.py", "service.py"):
        source = (ROOT / "app" / "scheduler" / name).read_text(encoding="utf-8")
        assert "research_run_requests_enabled" not in source, name


def test_the_request_rows_are_never_written(test_settings, ops, lock_calls) -> None:
    spec = ops.specification("spec-1")
    for hour in range(3):
        ops.request(spec, ("development", "validation")[hour % 2], requested_at=fire(hour),
                    idempotency_key=f"consumer-key-{hour:06d}")
    before = snapshot(ops)
    for _ in range(3):
        tick(test_settings, Recorder())
    assert snapshot(ops) == before


# --------------------------------------------------------------------------
# 3. Identity
# --------------------------------------------------------------------------


def _row(**overrides: Any) -> ResearchRunRequest:
    values = dict(run_request_id=str(uuid.uuid4()), idempotency_key="mismatch-key-000001",
                  request_fingerprint="f" * 64, specification_id="spec-1",
                  specification_version=1, split_role="validation", requested_at=fire(1),
                  logical_job_key="0" * 64)
    values.update(overrides)
    return ResearchRunRequest(**values)


def test_an_identity_mismatch_runs_nothing_and_repairs_nothing(test_settings, ops,
                                                               lock_calls) -> None:
    ops.specification("spec-1")
    ops.session.add(_row())
    ops.session.commit()
    before = snapshot(ops)
    run = Recorder()
    with capture_logs() as logs:
        result = tick(test_settings, run)
    assert result.outcome is ConsumerOutcome.IDENTITY_MISMATCH and run.calls == []
    assert snapshot(ops) == before
    assert ops.session.execute(__import__("sqlalchemy").text(
        "SELECT count(*) FROM scheduled_jobs")).scalar_one() == 0
    (event,) = [e for e in logs if e.get("outcome") == "identity_mismatch"]
    assert set(event) <= {"event", "log_level", "component", "outcome", "run_request_id"}


def test_the_manual_job_recomputes_the_accepted_identity() -> None:
    rid, at = str(uuid.uuid4()), datetime(2026, 10, 4, 12, 0, 0, 7, tzinfo=UTC)
    identity = manual_research_identity(run_request_id=rid, specification_id="s",
                                        specification_version=3, split_role="development",
                                        requested_at=at)
    job = ManualResearchJob(rid, "s", 3, "development", at, identity.logical_job_key)
    assert job.scheduled_for == at
    assert canonical_config_identity(job.config()) == identity.config_identity
    assert logical_job_key(job_type=JobType.RUN_RESEARCH.value, scheduled_for=job.scheduled_for,
                           config_identity=canonical_config_identity(job.config())
                           ) == identity.logical_job_key
    for field, value in [("specification_version", 4), ("split_role", "validation"),
                         ("requested_at", at + timedelta(microseconds=1)),
                         ("run_request_id", str(uuid.uuid4()))]:
        values = dict(run_request_id=rid, specification_id="s", specification_version=3,
                      split_role="development", requested_at=at,
                      logical_job_key=identity.logical_job_key)
        values[field] = value
        with pytest.raises(ManualIdentityMismatch):
            ManualResearchJob(**values)


@pytest.mark.parametrize("role", ["test", "TEST", "full", ""])
def test_the_held_out_role_is_impossible(role) -> None:
    """Refused by the role rule itself - not merely because no identity forms."""
    with pytest.raises(ScheduledJobDefinitionError) as caught:
        ManualResearchJob(str(uuid.uuid4()), "s", 1, role, fire(1), "0" * 64)
    assert not isinstance(caught.value, ManualIdentityMismatch)
    assert RESEARCH_REQUIRES_NEW_TEST_CONSULTATION is False


def test_the_database_refuses_a_test_request_too(ops) -> None:
    ops.specification("spec-1")
    ops.session.add(_row(split_role="test"))
    with pytest.raises(IntegrityError):
        ops.session.commit()
    ops.session.rollback()


def test_the_runner_entry_point_takes_only_trusted_jobs_at_their_own_instant() -> None:
    rid, at = str(uuid.uuid4()), fire(1)
    key = manual_research_identity(run_request_id=rid, specification_id="s",
                                   specification_version=1, split_role="validation",
                                   requested_at=at).logical_job_key
    job = ManualResearchJob(rid, "s", 1, "validation", at, key)
    common = dict(engine=None, session_factory=None, settings=Settings(_env_file=None))
    with pytest.raises(ScheduledJobDefinitionError):
        run_research_job(scheduled_for=at + timedelta(seconds=1), job=job, **common)
    with pytest.raises(ScheduledJobDefinitionError):
        run_research_job(scheduled_for=at, job={"specification_id": "s"}, **common)


# --------------------------------------------------------------------------
# 4. The scheduled ResearchJob is unchanged
# --------------------------------------------------------------------------


def test_scheduled_research_identity_is_unchanged() -> None:
    """Pinned against the value this definition produced before step 5B2."""
    job = ResearchJob("spec-1", 2, "validation", 3600)
    config = canonical_config_identity(job.config())
    assert config == ('{"cadence_seconds":3600,"specification_id":"spec-1",'
                      '"specification_version":2,"split_role":"validation"}')
    key = logical_job_key(job_type="run_research",
                          scheduled_for=datetime(2026, 3, 1, 12, tzinfo=UTC),
                          config_identity=config)
    assert key == SCHEDULED_KEY


#: logical_job_key of ResearchJob("spec-1", 2, "validation", 3600) at
#: 2026-03-01T12:00:00+00:00, computed from the step 5B1b tree.
SCHEDULED_KEY = "ee94bace3432cf00e6dfa925a52173d03eaccd2475f45a019aea2e71ef120139"


# --------------------------------------------------------------------------
# 5. Boundaries
# --------------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
    return names


def test_the_consumer_reaches_no_report_or_delivery_code() -> None:
    imported = _imports(ROOT / "app" / "scheduler" / "manual_research.py")
    assert not any(name.startswith(("app.reporting", "app.evaluation.report",
                                     "app.scheduler.pipeline")) for name in imported)


def test_no_persistence_or_api_module_imports_the_consumer() -> None:
    for folder in ("database", "api"):
        for path in (ROOT / "app" / folder).rglob("*.py"):
            assert not any(name.startswith("app.scheduler") for name in _imports(path)), path


def test_the_consumer_logs_only_safe_fields(test_settings, ops, lock_calls) -> None:
    ops.request(ops.specification("spec-1"), idempotency_key="SECRET-IDEMPOTENCY-01")
    with capture_logs() as logs:
        tick(test_settings, Recorder())
    events = [e for e in logs if e.get("event") == "scheduler.manual_research"]
    assert events and all(set(e) <= {"event", "log_level", "component", "outcome",
                                     "run_request_id", "status", "error_class"} for e in events)
    assert "SECRET-IDEMPOTENCY" not in json.dumps(logs, default=str)
