"""Phase 7 step 5B1b on real PostgreSQL: recording manual research requests.

What SQLite cannot prove: that the global transaction advisory lock really
serialises concurrent submissions - one row per key, one active request per
subject, never more active requests than the cap - and that a bounded lock
wait fails cleanly. Also the exact statement and transaction budget of each
submission path, measured on the real driver.

Concurrency is driven through the write function itself, one session per
thread, released together by a barrier: the route only validates the request
and calls it, and the HTTP tests here and in the unit suite cover that layer.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from app.database import manual_research_write as writes
from app.database.models import ResearchRunRequest
from tests.integration.conftest import database_url
from tests.manual_research_support import ResearchOps

pytestmark = pytest.mark.integration

PATH = "/actions/research-runs"
LOCAL = "http://127.0.0.1:8000"
BODY = {"specification_id": "spec-1", "specification_version": 1, "split_role": "validation"}
SIDE_TABLES = ("scheduled_jobs", "job_attempts", "hypothesis_evaluations", "experiments",
               "analysis_reports", "deliveries", "delivery_attempts")
THREADS = 8


@pytest.fixture
def ops(pg_schema: Engine) -> Iterator[ResearchOps]:
    engine = create_engine(database_url(), poolclass=NullPool)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield ResearchOps(session)
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def engine(pg_schema: Engine) -> Iterator[Engine]:
    concurrent = create_engine(database_url(), pool_size=THREADS + 2, max_overflow=0)
    yield concurrent
    concurrent.dispose()


def settings(*, enabled: bool = True, max_active: int = 5) -> Settings:
    return Settings(_env_file=None, environment="test", database_url=database_url(),
                    research_run_requests_enabled=enabled, research_run_max_active=max_active)


@pytest.fixture
def client_for(pg_schema: Engine) -> Iterator[Any]:
    session_module.dispose_engine()
    opened: list[TestClient] = []

    def build(**kwargs: Any) -> TestClient:
        client = TestClient(create_app(settings(**kwargs)), base_url=LOCAL)
        client.__enter__()
        opened.append(client)
        return client

    yield build
    for client in opened:
        client.__exit__(None, None, None)
    session_module.dispose_engine()


def post(client: TestClient, body: dict[str, Any] = BODY, key: str = "key-0123456789abcdef"):
    return client.post(PATH, content=json.dumps(body),
                       headers={"content-type": "application/json", "idempotency-key": key})


def rows(engine: Engine) -> list[Any]:
    with engine.connect() as connection:
        return connection.execute(text(
            "SELECT run_request_id, idempotency_key, specification_id, split_role "
            "FROM research_run_requests ORDER BY id"
        )).all()


def side_counts(engine: Engine) -> dict[str, int]:
    with engine.connect() as connection:
        return {table: int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())
                for table in SIDE_TABLES}


def race(engine: Engine, calls: list[dict[str, Any]], **limits: Any) -> list[tuple[str, Any]]:
    """Run every submission at once, each in its own session; return outcomes in order."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    barrier = threading.Barrier(len(calls))

    def one(call: dict[str, Any]) -> tuple[str, Any]:
        session: Session = factory()
        try:
            barrier.wait(timeout=30)
            result = writes.submit_research_run(
                session, submissions_enabled=limits.get("enabled", True),
                max_active=limits.get("max_active", 50), **call,
            )
            return result.outcome, result.request.run_request_id
        except writes.SubmissionRefused as refusal:
            return refusal.reason, refusal.run_request_id
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(one, calls))


def call(key: str, specification_id: str = "spec-1", split_role: str = "validation") -> dict:
    return {"idempotency_key": key, "specification_id": specification_id,
            "specification_version": 1, "split_role": split_role}


# --------------------------------------------------------------------------
# 1. Concurrency (A-D)
# --------------------------------------------------------------------------


def test_a_same_key_same_body_gives_one_row(engine: Engine, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    outcomes = race(engine, [call("key-concurrent-same-1")] * THREADS)
    assert sorted(outcome for outcome, _ in outcomes) == ["accepted"] + ["replayed"] * (THREADS - 1)
    assert len({run_id for _, run_id in outcomes}) == 1
    assert len(rows(engine)) == 1


def test_b_same_key_different_bodies_store_one_row(engine: Engine, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    calls = [call("key-concurrent-diff-1", split_role=("validation", "development")[i % 2])
             for i in range(THREADS)]
    outcomes = race(engine, calls)
    (stored,) = rows(engine)
    for submitted, (outcome, run_id) in zip(calls, outcomes, strict=True):
        if submitted["split_role"] == stored.split_role:
            assert outcome in ("accepted", "replayed") and run_id == stored.run_request_id
        else:
            assert (outcome, run_id) == ("idempotency_key_reused", None)
    assert sum(outcome == "accepted" for outcome, _ in outcomes) == 1


def test_c_different_keys_same_subject_admit_one(engine: Engine, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    outcomes = race(engine, [call(f"key-concurrent-subj-{i:02d}") for i in range(THREADS)])
    accepted = [run_id for outcome, run_id in outcomes if outcome == "accepted"]
    assert len(accepted) == 1
    assert sorted(outcome for outcome, _ in outcomes).count("run_already_pending") == THREADS - 1
    assert {run_id for outcome, run_id in outcomes if outcome == "run_already_pending"} == \
        set(accepted)
    assert len(rows(engine)) == 1


def test_d_different_subjects_never_exceed_the_active_cap(
    engine: Engine, ops: ResearchOps
) -> None:
    for index in range(THREADS):
        ops.specification(f"spec-{index}")
    cap = 3
    outcomes = race(engine, [call(f"key-concurrent-cap-{i:02d}", f"spec-{i}")
                             for i in range(THREADS)], max_active=cap)
    assert sum(outcome == "accepted" for outcome, _ in outcomes) == cap
    assert sum(outcome == "queue_full" for outcome, _ in outcomes) == THREADS - cap
    with engine.connect() as connection:
        active = connection.execute(
            select(func.count()).select_from(ResearchRunRequest)
            .where(writes.active_request_condition())
        ).scalar_one()
    assert active == len(rows(engine)) == cap


def test_d_the_cap_holds_with_existing_active_and_finished_requests(
    engine: Engine, ops: ResearchOps
) -> None:
    specs = [ops.specification(f"spec-{index}") for index in range(THREADS + 2)]
    ops.request_in_state(specs[0], "running")
    ops.request_in_state(specs[1], "succeeded")
    outcomes = race(engine, [call(f"key-concurrent-mix-{i:02d}", f"spec-{i + 2}")
                             for i in range(THREADS)], max_active=4)
    assert sum(outcome == "accepted" for outcome, _ in outcomes) == 3  # 1 running + 3 = 4


# --------------------------------------------------------------------------
# 2. The flag and replay contract, over HTTP
# --------------------------------------------------------------------------


def test_replay_survives_disabling_submissions_on_postgres(
    client_for: Any, ops: ResearchOps
) -> None:
    ops.specification("spec-1")
    enabled = client_for(enabled=True)
    accepted = post(enabled, key="key-flag-replay-0001")
    assert accepted.status_code == 202
    disabled = client_for(enabled=False)
    replay = post(disabled, key="key-flag-replay-0001")
    assert replay.status_code == 200 and replay.json() == accepted.json()
    assert post(disabled, key="key-flag-replay-0002").json()["reason"] == "actions_disabled"
    reused = post(disabled, dict(BODY, split_role="development"), key="key-flag-replay-0001")
    assert (reused.status_code, reused.json()["reason"]) == (409, "idempotency_key_reused")
    assert len(rows(ops.session.bind)) == 1


def test_an_accepted_request_executes_nothing(client_for: Any, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    engine = ops.session.bind
    before = side_counts(engine)
    assert post(client_for()).status_code == 202
    assert len(rows(engine)) == 1
    assert side_counts(engine) == before


def test_the_lock_is_released_after_every_path(client_for: Any, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    client = client_for()
    post(client, key="key-lock-release-001")                     # accepted
    post(client, key="key-lock-release-001")                     # replayed
    post(client, key="key-lock-release-002")                     # pending
    with ops.session.bind.connect() as connection:
        held = connection.execute(text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'"
        )).scalar_one()
    assert held == 0


# --------------------------------------------------------------------------
# 3. A bounded wait fails cleanly
# --------------------------------------------------------------------------


def test_a_held_lock_times_out_into_503_and_writes_nothing(
    client_for: Any, ops: ResearchOps, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops.specification("spec-1")
    monkeypatch.setattr(writes, "SUBMIT_LOCK_TIMEOUT_MS", 200)
    blocker = create_engine(database_url(), poolclass=NullPool)
    try:
        with blocker.connect() as connection:
            transaction = connection.begin()
            connection.execute(text("SELECT pg_advisory_xact_lock(:key)"),
                               {"key": writes.SUBMIT_LOCK_KEY})
            response = client_for().post(PATH, content=json.dumps(BODY), headers={
                "content-type": "application/json", "idempotency-key": "key-lock-timeout-01",
                "x-request-id": "trace-lock-timeout",
            })
            transaction.rollback()
    finally:
        blocker.dispose()
    assert response.status_code == 503
    assert response.json() == {"detail": "dependency unavailable",
                               "request_id": "trace-lock-timeout"}
    assert "lock" not in response.text.lower().replace("trace-lock-timeout", "")
    assert rows(ops.session.bind) == []


# --------------------------------------------------------------------------
# 4. The statement and transaction budget of each path
# --------------------------------------------------------------------------

#: SELECTs include the advisory-lock call; the two SET LOCALs bound the wait.
BUDGET = {
    "accepted": {"select": 5, "insert": 1, "set": 2, "commit": 1, "rollback": 0},
    "replayed": {"select": 3, "insert": 0, "set": 2, "commit": 0, "rollback": 1},
    "run_already_pending": {"select": 4, "insert": 0, "set": 2, "commit": 0, "rollback": 1},
    "queue_full": {"select": 5, "insert": 0, "set": 2, "commit": 0, "rollback": 1},
    "actions_disabled": {"select": 2, "insert": 0, "set": 2, "commit": 0, "rollback": 1},
}


def _measure(client: TestClient, body: dict[str, Any], key: str) -> tuple[Any, dict[str, int]]:
    app_settings = client.app.state.settings
    target = session_module.get_engine(app_settings)
    seen: list[str] = []
    ends = {"commit": 0, "rollback": 0}

    def record(_conn, _cursor, statement, _params, _context, _many) -> None:
        seen.append(statement.lstrip().upper())

    def committed(_conn) -> None:
        ends["commit"] += 1

    def rolled_back(_conn) -> None:
        ends["rollback"] += 1

    event.listen(target, "before_cursor_execute", record)
    event.listen(target, "commit", committed)
    event.listen(target, "rollback", rolled_back)
    try:
        response = post(client, body, key)
    finally:
        event.remove(target, "before_cursor_execute", record)
        event.remove(target, "commit", committed)
        event.remove(target, "rollback", rolled_back)
    counts = {
        "select": sum(sql.startswith("SELECT") for sql in seen),
        "insert": sum(sql.startswith("INSERT") for sql in seen),
        "set": sum(sql.startswith("SET LOCAL") for sql in seen),
        **ends,
    }
    assert any("PG_ADVISORY_XACT_LOCK" in sql for sql in seen), seen
    assert all(sql.startswith(("SELECT", "INSERT", "SET LOCAL")) for sql in seen), seen
    return response, counts


def test_each_submission_path_has_a_fixed_budget(client_for: Any, ops: ResearchOps) -> None:
    for index in range(3):
        ops.specification(f"spec-{index}")
    client = client_for(max_active=2)
    first = dict(BODY, specification_id="spec-0")
    measured = {}
    response, measured["accepted"] = _measure(client, first, "key-budget-0000001")
    assert response.status_code == 202
    response, measured["replayed"] = _measure(client, first, "key-budget-0000001")
    assert response.status_code == 200
    response, measured["run_already_pending"] = _measure(client, first, "key-budget-0000002")
    assert response.json()["reason"] == "run_already_pending"
    assert post(client, dict(BODY, specification_id="spec-1"), "key-budget-0000003").status_code \
        == 202
    response, measured["queue_full"] = _measure(
        client, dict(BODY, specification_id="spec-2"), "key-budget-0000004")
    assert response.json()["reason"] == "queue_full"
    disabled = client_for(enabled=False)
    response, measured["actions_disabled"] = _measure(disabled, BODY, "key-budget-0000005")
    assert response.json()["reason"] == "actions_disabled"
    assert measured == BUDGET
