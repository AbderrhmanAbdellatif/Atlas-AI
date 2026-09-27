"""Step 9: the shared scheduler read model and the /health/ready component."""
from __future__ import annotations

import ast
import inspect
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

import app.database.scheduler_status as status_module
import app.database.session as session_module
from app.database.models import JobAttemptStatus, JobErrorClass, JobType
from app.database.scheduler_status import SchedulerStatus, read_scheduler_status
from app.scheduler.claims import claim_scheduled_job, create_next_attempt
from app.scheduler.locks import job_lock
from app.scheduler.runner import close_attempt

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
SECRET = "SYNTHETIC-STEP9-SECRET"


def seed(engine, status, *, started_at=NOW - timedelta(minutes=5), fire_minute=0,
         correlation="step9-corr"):
    """One attempt through the real Step 4 helpers, closed as asked."""
    fire = datetime(2026, 9, 27, 0, fire_minute, tzinfo=UTC)
    config = {"api_secret": SECRET, "symbols": ["BTC/USDT"]}
    from app.database.identity import canonical_config_identity, logical_job_key
    key = logical_job_key(job_type=JobType.COLLECT_MARKET_DATA.value, scheduled_for=fire,
                          config_identity=canonical_config_identity(config))
    with job_lock(engine, key, single_process_fallback=True) as lock, Session(engine) as s:
        claim = claim_scheduled_job(s, job_type=JobType.COLLECT_MARKET_DATA,
                                    scheduled_for=fire, config=config, lock=lock)
        row = create_next_attempt(s, claim.scheduled_job, correlation_id=correlation,
                                  started_at=started_at, lock=lock)
        s.flush()
        if status is not JobAttemptStatus.RUNNING:
            code = {JobAttemptStatus.FAILED: JobErrorClass.UNHANDLED_ERROR,
                    JobAttemptStatus.SKIPPED: JobErrorClass.TEST_CONSULTATION_NOT_AUTHORISED}
            close_attempt(s, row, status=status, finished_at=started_at + timedelta(seconds=1),
                          error_class=code.get(status),
                          detail={"error_type": "RuntimeError"} if status is
                          JobAttemptStatus.FAILED else None)
        s.commit()
        return row.id


@pytest.fixture
def engine(test_settings, db_engine):
    return session_module.get_engine(test_settings)


def scheduler(client):
    response = client.get("/health/ready")
    return response, response.json()["components"]["scheduler"]


# --- the read model -------------------------------------------------------------

def test_no_attempt_ever_is_disabled(engine):
    assert read_scheduler_status(engine, now=NOW) == SchedulerStatus("disabled", None, None)


@pytest.mark.parametrize("status,expected", [
    (JobAttemptStatus.SUCCEEDED, "ok"),
    (JobAttemptStatus.SKIPPED, "ok"),      # S12: a skip is correct behaviour
    (JobAttemptStatus.RUNNING, "ok"),      # work in progress
    (JobAttemptStatus.FAILED, "degraded"),
])
def test_latest_attempt_decides_the_state(engine, status, expected):
    seed(engine, status)
    result = read_scheduler_status(engine, now=NOW)
    assert result == SchedulerStatus(expected, status.value, 300)


def test_latest_is_by_insertion_not_by_a_runner_clock(engine):
    seed(engine, JobAttemptStatus.SUCCEEDED, started_at=NOW - timedelta(seconds=10))
    # Written later, with an earlier (skewed) clock: still the latest record.
    seed(engine, JobAttemptStatus.FAILED, started_at=NOW - timedelta(hours=2), fire_minute=1)
    assert read_scheduler_status(engine, now=NOW) == SchedulerStatus("degraded", "FAILED", 7200)


def test_age_is_never_negative(engine):
    seed(engine, JobAttemptStatus.SUCCEEDED, started_at=NOW + timedelta(minutes=1))
    assert read_scheduler_status(engine, now=NOW).last_attempt_age_seconds == 0


def test_the_read_model_issues_only_one_select(engine):
    seed(engine, JobAttemptStatus.SUCCEEDED)
    statements = []
    event.listen(engine, "before_cursor_execute",
                 lambda c, cur, st, *a: statements.append(" ".join(st.split()).lower()))
    read_scheduler_status(engine, now=NOW)
    assert len(statements) == 1 and statements[0].startswith("select job_attempts.status")
    assert "detail" not in statements[0] and "correlation" not in statements[0]


def test_the_read_model_source_is_read_only_and_imports_no_phase_6():
    source = inspect.getsource(status_module)
    tree = ast.parse(source)
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not {m for m in imported if m and m.startswith(("app.scheduler", "app.reporting"))}
    # Code and SQL only: the docstring rightly says "no advisory lock".
    called = {n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
              for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert not called & {"insert", "update", "delete", "add", "commit", "with_for_update",
                         "job_lock", "try_acquire_job_lock"}
    docstrings = {ast.get_docstring(n, clean=False) for n in ast.walk(tree)
                  if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef))}
    sql = [n.value.lower() for n in ast.walk(tree) if isinstance(n, ast.Constant)
           and isinstance(n.value, str) and n.value not in docstrings]
    for word in ("advisory", "for update", "insert", "update ", "delete"):
        assert not any(word in s for s in sql), word


# --- /health/ready ----------------------------------------------------------------

def test_readiness_reports_a_disabled_scheduler_before_anything_ran(client):
    response, component = scheduler(client)
    assert response.status_code == 200 and response.json()["status"] == "ok"
    assert component == {"status": "disabled", "detail": None, "last_attempt_status": None,
                         "last_attempt_age_seconds": None}
    # The other components keep their exact Phase 1 shape.
    others = response.json()["components"]
    assert others["database"] == {"status": "ok", "detail": None}
    assert others["telegram"] == {"status": "disabled", "detail": None}
    assert others["llm"] == {"status": "disabled", "detail": None}


def test_a_failed_job_degrades_the_component_but_not_readiness(client, engine):
    seed(engine, JobAttemptStatus.FAILED, started_at=datetime.now(UTC) - timedelta(seconds=30))
    response, component = scheduler(client)
    assert response.status_code == 200 and response.json()["status"] == "ok"
    assert component["status"] == "degraded" and component["last_attempt_status"] == "FAILED"
    assert 25 <= component["last_attempt_age_seconds"] <= 600


def test_a_skip_is_visible_and_ok(client, engine):
    seed(engine, JobAttemptStatus.SKIPPED, started_at=datetime.now(UTC))
    _, component = scheduler(client)
    assert (component["status"], component["last_attempt_status"]) == ("ok", "SKIPPED")


def test_database_down_does_not_query_and_reports_degraded(client, monkeypatch):
    monkeypatch.setattr("app.api.routes.health.check_database_connection",
                        lambda settings=None: (False, "database_unavailable"))
    monkeypatch.setattr("app.api.routes.health.read_scheduler_status",
                        lambda *a, **k: pytest.fail("must not query when the database is down"))
    response, component = scheduler(client)
    assert response.status_code == 503
    assert component == {"status": "degraded", "detail": "dependency unavailable",
                         "last_attempt_status": None, "last_attempt_age_seconds": None}


def test_a_failing_read_is_opaque_and_never_raises(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError(f"postgresql://user:{SECRET}@db/atlas exploded")
    monkeypatch.setattr("app.api.routes.health.read_scheduler_status", boom)
    response, component = scheduler(client)
    assert response.status_code == 200
    assert component["status"] == "degraded" and component["detail"] == "dependency unavailable"
    assert SECRET not in response.text


def test_readiness_writes_nothing_and_exposes_no_config_or_correlation(client, engine):
    seed(engine, JobAttemptStatus.SUCCEEDED, correlation=f"password={SECRET}"[:36])
    with engine.connect() as c:
        before = [tuple(r) for r in c.execute(text("SELECT * FROM job_attempts"))] + [
            tuple(r) for r in c.execute(text("SELECT * FROM scheduled_jobs"))]
    statements = []
    event.listen(engine, "before_cursor_execute",
                 lambda c, cur, st, *a: statements.append(st.strip().split()[0].upper()))
    response, _ = scheduler(client)
    with engine.connect() as c:
        after = [tuple(r) for r in c.execute(text("SELECT * FROM job_attempts"))] + [
            tuple(r) for r in c.execute(text("SELECT * FROM scheduled_jobs"))]
    assert before == after
    assert statements and set(statements) <= {"SELECT"}
    body = response.text
    for forbidden in (SECRET, "api_secret", "symbols", "correlation", "step9-corr", "detail\":{"):
        assert forbidden not in body, forbidden


def test_liveness_still_never_touches_the_database(client, monkeypatch):
    monkeypatch.setattr("app.api.routes.health.read_scheduler_status",
                        lambda *a, **k: pytest.fail("liveness must not read"))
    assert client.get("/health").status_code == 200


def test_serving_readiness_loads_no_scheduler_or_reporting_module(tmp_path):
    """Runtime proof, in a fresh interpreter, of the static S17 boundary."""
    script = f"""
import sys
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from app.api.app import create_app
from app.config import Settings
from app.database.base import Base
url = "sqlite+pysqlite:///{(tmp_path / 'fresh.db').as_posix()}"
Base.metadata.create_all(create_engine(url))
with TestClient(create_app(Settings(_env_file=None, environment="test", database_url=url))) as c:
    body = c.get("/health/ready").json()
loaded = sorted(m for m in sys.modules if m.startswith(("app.scheduler", "app.reporting")))
print(body["components"]["scheduler"]["status"], loaded)
"""
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                         check=True).stdout.strip().splitlines()[-1]
    assert out == "disabled []"


def test_openapi_documents_the_scheduler_component(client):
    schema = json.dumps(client.get("/openapi.json").json())
    assert "last_attempt_age_seconds" in schema
