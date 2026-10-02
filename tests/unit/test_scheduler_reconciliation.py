"""Lease validation and read-only discovery; SQLite proves no liveness."""
import inspect
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine

from app.config import Settings
from app.database.base import Base
from app.scheduler.locks import UnsupportedLockBackend
from app.scheduler.reconciliation import (
    AttemptLease,
    discover_candidates,
    reconcile_attempt,
    reconcile_stale_attempts,
)
from tests.reconciliation_support import LEASE, NOW, OLD, seed


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'step7.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.mark.parametrize("bad", [None, True, False, 0, -1, 1.1, 3600.0, "3600", [], {}])
@pytest.mark.parametrize("field", ["seconds", "longest_expected_job_seconds"])
def test_lease_requires_positive_exact_integers(bad, field):
    values = {"seconds": 3600, "longest_expected_job_seconds": 1800, field: bad}
    with pytest.raises(ValueError):
        AttemptLease(**values)


@pytest.mark.parametrize("lease", [1, 1799, 1800, 10**30])
def test_lease_exceeds_expected_duration_and_fits_calendar(lease):
    with pytest.raises(ValueError):
        AttemptLease(lease, 1800)


def test_config_is_explicit_no_production_duration_chosen(monkeypatch):
    monkeypatch.delenv("SCHEDULER_ATTEMPT_LEASE_SECONDS", raising=False)
    monkeypatch.delenv("SCHEDULER_LONGEST_EXPECTED_JOB_SECONDS", raising=False)
    settings = Settings(_env_file=None)
    assert settings.scheduler_attempt_lease_seconds is None
    with pytest.raises(ValueError):
        AttemptLease.from_settings(settings)
    monkeypatch.setenv("SCHEDULER_ATTEMPT_LEASE_SECONDS", "3600")
    monkeypatch.setenv("SCHEDULER_LONGEST_EXPECTED_JOB_SECONDS", "1800")
    assert AttemptLease.from_settings(Settings(_env_file=None)) == LEASE


@pytest.mark.parametrize("value", [True, False, 1.5, 3600.0, " 3600 ", "3e3", "٣٦٠٠",
                                   "true", "", "-1", "0", "secret"])
def test_settings_do_not_coerce_ambiguous_duration(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, scheduler_attempt_lease_seconds=value)


def test_discovery_strict_boundary_paging_no_mutation(engine):
    ids = [seed(engine, started_at=NOW - timedelta(seconds=age),
                fire=OLD + timedelta(minutes=i)) for i, age in enumerate([3601, 3600, 3599, 7200])]
    page = discover_candidates(engine=engine, lease=LEASE, as_of=NOW, limit=1)
    assert [c.attempt_id for c in page] == [ids[0]]
    page2 = discover_candidates(engine=engine, lease=LEASE, as_of=NOW,
                                after_id=page[-1].attempt_id, limit=1)
    assert [c.attempt_id for c in page2] == [ids[3]]
    assert not discover_candidates(engine=engine, lease=LEASE, as_of=NOW, after_id=ids[3])
    assert page[0].context().config == {}
    assert "PRIVATE" not in repr(page)
    assert engine.pool.checkedout() == 0


@pytest.mark.parametrize("bad", [True, -1, 0.5, "1"])
def test_discovery_rejects_invalid_cursor(engine, bad):
    with pytest.raises(ValueError):
        discover_candidates(engine=engine, lease=LEASE, as_of=NOW, after_id=bad)


@pytest.mark.parametrize("bad", [datetime(2026, 1, 1), "2026-01-01", None])
def test_discovery_requires_aware_clock(engine, bad):
    with pytest.raises(ValueError):
        discover_candidates(engine=engine, lease=LEASE, as_of=bad)


def test_sqlite_discovery_does_not_authorize_automatic_close(engine):
    attempt_id = seed(engine)
    with pytest.raises(UnsupportedLockBackend):
        reconcile_attempt(engine=engine, attempt_id=attempt_id, lease=LEASE, as_of=NOW)
    with pytest.raises(UnsupportedLockBackend):
        reconcile_stale_attempts(engine=engine, lease=LEASE, as_of=NOW)
    assert len(discover_candidates(engine=engine, lease=LEASE, as_of=NOW)) == 1


def test_api_accepts_no_work_payload_or_stale_handle():
    for function in (reconcile_attempt, reconcile_stale_attempts):
        assert not {"work", "callback", "config", "payload", "detail", "lock", "handle"} & set(
            inspect.signature(function).parameters)
