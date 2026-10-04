"""Phase 7 step 5B1a on real PostgreSQL: manual research persistence and reads.

What SQLite cannot prove: the Alembic-built table with its composite foreign
key, unique and CHECK constraints; the append-only trigger, exercised with raw
SQL so the ORM guard cannot be what refuses; the relational anti-join and
provenance join over ``timestamptz``; keyset ties; the read-only transaction;
and the migration's round trip and its clean removal.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from app.database.models import ImmutableExperimentError
from tests.integration.conftest import _alembic_config, _reset, database_url
from tests.manual_research_support import KEY_PREFIX, ResearchOps, fire
from tests.operations_support import DETAIL_SENTINEL, T0

pytestmark = pytest.mark.integration

PHASE_6_HEAD = "dffa20836c26"
STEP_5B1A_HEAD = "a523b4d673a9"
TABLE = "research_run_requests"
SPECS = "/research/specifications"
REQUESTS = "/operations/research-requests"
ATTEMPTS = "/operations/attempts"
GROUPS = "/operations/scheduled-groups"
EXPECTED_SELECTS = {SPECS: 1, REQUESTS: 2, ATTEMPTS: 1, GROUPS: 3}

RESTRICT_VIOLATION = "23001"
FOREIGN_KEY_VIOLATION = "23503"
UNIQUE_VIOLATION = "23505"
CHECK_VIOLATION = "23514"


@pytest.fixture
def settings(pg_schema: Engine) -> Iterator[Settings]:
    session_module.dispose_engine()
    yield Settings(_env_file=None, environment="test", database_url=database_url())
    session_module.dispose_engine()


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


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
def statements(client: TestClient, settings: Settings) -> Iterator[list[str]]:
    engine = session_module.get_engine(settings)
    seen: list[str] = []

    def record(_conn, _cursor, statement, _params, _context, _many) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    yield seen
    event.remove(engine, "before_cursor_execute", record)


def get(client: TestClient, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def walk(client: TestClient, path: str, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = None
    for _ in range(100):
        query = dict(params)
        if cursor:
            query["cursor"] = cursor
        body = get(client, path, **query)
        items.extend(body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            return items
    raise AssertionError("paging did not terminate")


def iso(value) -> str:
    return value.isoformat().replace("+00:00", "Z")


# --- raw SQL, so the database - not the ORM - is what refuses ---------------


def _row(**overrides: Any) -> dict[str, Any]:
    values = {
        "run_request_id": str(uuid.uuid4()), "idempotency_key": "raw-key-" + "0" * 8,
        "request_fingerprint": "f" * 64, "specification_id": "spec-1",
        "specification_version": 1, "split_role": "validation", "requested_at": T0,
        "logical_job_key": "a" * 64, "created_at": T0,
    }
    values.update(overrides)
    return values


def insert_raw(engine: Engine, **overrides: Any) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                f"INSERT INTO {TABLE} (run_request_id, idempotency_key, request_fingerprint, "
                "specification_id, specification_version, split_role, requested_at, "
                "logical_job_key, created_at) VALUES (:run_request_id, :idempotency_key, "
                ":request_fingerprint, :specification_id, :specification_version, "
                ":split_role, :requested_at, :logical_job_key, :created_at)"
            ),
            _row(**overrides),
        )


def refused_with(engine: Engine, sqlstate: str, **overrides: Any) -> None:
    with pytest.raises(DBAPIError) as caught:
        insert_raw(engine, **overrides)
    assert caught.value.orig.sqlstate == sqlstate, caught.value.orig


# --------------------------------------------------------------------------
# 1. Schema: constraints, indexes, trigger
# --------------------------------------------------------------------------


def test_the_table_has_exactly_the_approved_columns(pg_schema: Engine) -> None:
    columns = {column["name"]: column for column in inspect(pg_schema).get_columns(TABLE)}
    assert set(columns) == {
        "id", "run_request_id", "idempotency_key", "request_fingerprint", "specification_id",
        "specification_version", "split_role", "requested_at", "logical_job_key", "created_at",
    }
    assert all(not column["nullable"] for column in columns.values())
    assert str(columns["requested_at"]["type"]) == "TIMESTAMP"
    assert columns["requested_at"]["type"].timezone is True


def test_constraints_and_indexes_are_the_approved_ones(pg_schema: Engine) -> None:
    inspector = inspect(pg_schema)
    uniques = {
        item["name"]: item["column_names"]
        for item in inspector.get_unique_constraints(TABLE)
    }
    assert uniques == {
        "research_run_request_identity": ["run_request_id"],
        "research_run_request_idempotency": ["idempotency_key"],
        "research_run_request_job": ["logical_job_key"],
    }
    (foreign,) = inspector.get_foreign_keys(TABLE)
    assert foreign["name"] == "research_run_request_specification"
    assert foreign["constrained_columns"] == ["specification_id", "specification_version"]
    assert foreign["referred_table"] == "strategy_specifications"
    assert foreign["referred_columns"] == ["specification_id", "version"]
    assert foreign["options"].get("ondelete") == "RESTRICT"
    checks = {item["name"] for item in inspector.get_check_constraints(TABLE)}
    assert checks == {
        "ck_research_run_requests_idempotency_key_length",
        "ck_research_run_requests_fingerprint_is_a_sha256",
        "ck_research_run_requests_version_positive",
        "ck_research_run_requests_split_role_allowed_values",
        "ck_research_run_requests_logical_job_key_is_a_sha256",
    }
    indexes = {item["name"]: item["column_names"] for item in inspector.get_indexes(TABLE)}
    assert indexes["ix_research_run_requests_subject"] == [
        "specification_id", "specification_version", "split_role", "id",
    ]
    # Both sides of the provenance join are unique, hence indexed.
    job_uniques = {item["name"] for item in inspector.get_unique_constraints("scheduled_jobs")}
    assert "scheduled_job_logical_identity" in job_uniques


def test_the_append_only_trigger_is_installed(pg_schema: Engine) -> None:
    with pg_schema.connect() as connection:
        triggers = connection.execute(text(
            "SELECT tgname, pg_get_triggerdef(oid) FROM pg_trigger "
            "WHERE tgrelid = 'research_run_requests'::regclass AND NOT tgisinternal"
        )).all()
    assert [name for name, _ in triggers] == ["research_run_requests_immutable"]
    definition = triggers[0][1]
    assert "BEFORE DELETE OR UPDATE" in definition
    assert "atlas_reject_run_request_mutation()" in definition


# --------------------------------------------------------------------------
# 2. Constraint enforcement (raw SQL)
# --------------------------------------------------------------------------


def test_a_valid_raw_row_is_accepted(pg_schema: Engine, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    insert_raw(pg_schema)
    with pg_schema.connect() as connection:
        assert connection.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one() == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"specification_id": "no-such-spec"},
        {"specification_version": 2},
    ],
)
def test_the_composite_foreign_key_refuses_an_unknown_specification(
    pg_schema: Engine, ops: ResearchOps, overrides: dict[str, Any]
) -> None:
    ops.specification("spec-1")
    refused_with(pg_schema, FOREIGN_KEY_VIOLATION, **overrides)


def test_a_referenced_specification_cannot_be_deleted(pg_schema: Engine, ops: ResearchOps) -> None:
    """RESTRICT; the Phase 4 trigger refuses the delete first, which is also a refusal."""
    ops.specification("spec-1")
    insert_raw(pg_schema)
    with pytest.raises(DBAPIError), pg_schema.begin() as connection:
        connection.execute(text("DELETE FROM strategy_specifications"))


@pytest.mark.parametrize(
    "column", ["run_request_id", "idempotency_key", "logical_job_key"],
)
def test_each_unique_constraint_refuses_a_duplicate(
    pg_schema: Engine, ops: ResearchOps, column: str
) -> None:
    ops.specification("spec-1")
    first = _row()
    insert_raw(pg_schema, **first)
    second = _row(run_request_id=str(uuid.uuid4()), idempotency_key="raw-key-" + "1" * 8,
                  logical_job_key="b" * 64)
    second[column] = first[column]
    refused_with(pg_schema, UNIQUE_VIOLATION, **second)


@pytest.mark.parametrize(
    "overrides",
    [
        {"idempotency_key": "k" * 15},
        {"request_fingerprint": "f" * 63},
        {"specification_version": 0},
        {"split_role": "test"},
        {"split_role": "full"},
        {"logical_job_key": "a" * 63},
    ],
    ids=["key-15", "fingerprint-63", "version-0", "role-test", "role-full", "job-key-63"],
)
def test_check_constraints_refuse_out_of_shape_rows(
    pg_schema: Engine, ops: ResearchOps, overrides: dict[str, Any]
) -> None:
    ops.specification("spec-1")
    refused_with(pg_schema, CHECK_VIOLATION, **overrides)


def test_the_idempotency_key_bounds_are_inclusive(pg_schema: Engine, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    insert_raw(pg_schema, idempotency_key="k" * 16)
    insert_raw(pg_schema, run_request_id=str(uuid.uuid4()), idempotency_key="m" * 64,
               logical_job_key="b" * 64)


# --------------------------------------------------------------------------
# 3. Append-only: the trigger (raw SQL) and the ORM guard
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        f"UPDATE {TABLE} SET split_role = 'development'",
        f"UPDATE {TABLE} SET requested_at = requested_at",
        f"DELETE FROM {TABLE}",
    ],
    ids=["update-value", "update-no-op", "delete"],
)
def test_the_trigger_refuses_every_update_and_delete(
    pg_schema: Engine, ops: ResearchOps, statement: str
) -> None:
    ops.specification("spec-1")
    insert_raw(pg_schema)
    with pytest.raises(DBAPIError) as caught, pg_schema.begin() as connection:
        connection.execute(text(statement))
    assert caught.value.orig.sqlstate == RESTRICT_VIOLATION
    assert "append-only" in str(caught.value.orig)
    with pg_schema.connect() as connection:
        row = connection.execute(text(f"SELECT split_role FROM {TABLE}")).one()
    assert row.split_role == "validation"


def test_the_orm_guard_refuses_before_the_database(ops: ResearchOps) -> None:
    request = ops.request(ops.specification("spec-1"))
    request.split_role = "development"
    with pytest.raises(ImmutableExperimentError):
        ops.session.commit()
    ops.session.rollback()
    ops.session.delete(request)
    with pytest.raises(ImmutableExperimentError):
        ops.session.commit()
    ops.session.rollback()


# --------------------------------------------------------------------------
# 4. Reads on PostgreSQL
# --------------------------------------------------------------------------

STATES = ("queued", "claimed_without_attempt", "running", "succeeded", "skipped", "failed")
DERIVED = {"queued": "queued", "claimed_without_attempt": "running", "running": "running",
           "succeeded": "succeeded", "skipped": "skipped", "failed": "failed"}


def test_status_derivation_on_postgres(client: TestClient, ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    made = {state: ops.request_in_state(spec, state) for state in STATES}
    served = {item["run_request_id"]: item for item in get(client, REQUESTS)["items"]}
    for state, (request, attempt_id) in made.items():
        assert served[request.run_request_id]["status"] == DERIVED[state], state
        assert served[request.run_request_id]["job_attempt_id"] == attempt_id, state


def test_the_latest_attempt_wins_on_postgres(client: TestClient, ops: ResearchOps) -> None:
    request = ops.request(ops.specification("spec-1"))
    job = ops.manual_job(request)
    ops.attempt(job, "SUCCEEDED")
    latest = ops.attempt(job, "FAILED")
    (item,) = get(client, REQUESTS)["items"]
    assert item["status"] == "failed" and item["job_attempt_id"] == latest.job_attempt_id


def test_attempt_provenance_on_postgres(client: TestClient, ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    scheduled = ops.attempt(ops.job("run_research", fire(1)), "SUCCEEDED")
    request, manual_attempt = ops.request_in_state(spec, "running")
    served = {item["job_attempt_id"]: item for item in get(client, ATTEMPTS)["items"]}
    assert (served[scheduled.job_attempt_id]["trigger"],
            served[scheduled.job_attempt_id]["run_request_id"]) == ("scheduled", None)
    assert (served[manual_attempt]["trigger"],
            served[manual_attempt]["run_request_id"]) == ("manual", request.run_request_id)


def test_the_groups_anti_join_on_postgres(client: TestClient, ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    shared = ops.job("run_research", fire(3))
    ops.attempt(shared, "SUCCEEDED")
    alongside = ops.request(spec, requested_at=fire(3))
    ops.attempt(ops.manual_job(alongside), "FAILED")
    alone = ops.request(spec, requested_at=fire(4))
    ops.attempt(ops.manual_job(alone), "SUCCEEDED")
    ops.attempt(ops.job("collect_market_data", fire(1)), "SUCCEEDED")

    groups = walk(client, GROUPS, limit=1)
    assert [group["scheduled_for"] for group in groups] == [iso(fire(3)), iso(fire(1))]
    research = next(stage for stage in groups[0]["stages"] if stage["stage"] == "research")
    assert [job["scheduled_job_id"] for job in research["jobs"]] == [shared.scheduled_job_id]
    assert research["state"] == "succeeded"


def test_keyset_ties_page_exactly_on_postgres(client: TestClient, ops: ResearchOps) -> None:
    tie = T0 + timedelta(days=2)
    for name in ("s-1", "s-2", "s-3"):
        ops.specification(name, created_at=tie)
    spec = ops.specification("s-0", created_at=T0)
    expected_specs = ["s-3", "s-2", "s-1", "s-0"]
    requests = [ops.request(spec, requested_at=tie) for _ in range(3)]
    expected_requests = [row.run_request_id for row in reversed(requests)]
    for limit in (1, 2, 3):
        assert [item["specification_id"] for item in walk(client, SPECS, limit=limit)] == \
            expected_specs
        assert [item["run_request_id"] for item in walk(client, REQUESTS, limit=limit)] == \
            expected_requests


@pytest.mark.parametrize("path", list(EXPECTED_SELECTS))
def test_reads_are_read_only_and_fixed_in_count(
    client: TestClient, ops: ResearchOps, statements: list[str], path: str
) -> None:
    spec = ops.specification("spec-1")
    for index in range(4):
        ops.specification(f"spec-x{index}")
        ops.attempt(ops.job("collect_market_data", fire(index * 2)), "SUCCEEDED")
    for state in ("queued", "running", "succeeded", "failed"):
        ops.request_in_state(spec, state)
    counts = {}
    for limit in (1, 4):
        statements.clear()
        get(client, path, limit=limit)
        assert statements[0] == "SET TRANSACTION READ ONLY", statements[:2]
        assert statements[1].startswith("SET LOCAL statement_timeout"), statements[:2]
        counts[limit] = sum(1 for sql in statements if sql.lstrip().upper().startswith("SELECT"))
    assert counts[1] == counts[4] == EXPECTED_SELECTS[path], counts


def test_the_anti_join_is_relational_not_textual(
    client: TestClient, ops: ResearchOps, statements: list[str]
) -> None:
    ops.attempt(ops.job("collect_market_data", fire(1)), "SUCCEEDED")
    statements.clear()
    get(client, GROUPS)
    keys_query = next(sql for sql in statements if "GROUP BY scheduled_jobs.scheduled_for" in sql)
    lowered = keys_query.lower()
    assert "not (exists" in lowered and "research_run_requests.logical_job_key = " \
        "scheduled_jobs.logical_job_key" in lowered
    assert "config_identity" not in lowered and " like " not in lowered


def test_no_internal_value_reaches_a_postgres_response(
    client: TestClient, ops: ResearchOps
) -> None:
    spec = ops.specification("spec-1")
    for state in STATES:
        ops.request_in_state(spec, state)
    with ops.session.bind.connect() as connection:
        rows = connection.execute(text(
            f"SELECT request_fingerprint, logical_job_key FROM {TABLE}"
        )).all()
    text_out = client.get(REQUESTS).text + client.get(ATTEMPTS).text
    for needle in [KEY_PREFIX, DETAIL_SENTINEL, *[value for row in rows for value in row]]:
        assert needle not in text_out, needle


def test_reading_changes_no_row(client: TestClient, ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    for state in STATES:
        ops.request_in_state(spec, state)

    def snapshot() -> list[Any]:
        with ops.session.bind.connect() as connection:
            return [
                connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).all()
                for table in (TABLE, "scheduled_jobs", "job_attempts", "strategy_specifications")
            ]

    before = snapshot()
    for path in (SPECS, REQUESTS, ATTEMPTS, GROUPS):
        walk(client, path, limit=1)
    assert snapshot() == before


# --------------------------------------------------------------------------
# 5. The migration
# --------------------------------------------------------------------------


def _function_count(connection: Any) -> int:
    return int(connection.execute(text(
        "SELECT count(*) FROM pg_proc WHERE proname = 'atlas_reject_run_request_mutation'"
    )).scalar_one())


def test_the_migration_round_trips_and_removes_everything_it_created(pg_engine: Engine) -> None:
    config = _alembic_config(pg_engine)
    _reset(pg_engine)
    try:
        command.upgrade(config, PHASE_6_HEAD)
        with pg_engine.connect() as connection:
            assert TABLE not in inspect(connection).get_table_names()
            assert _function_count(connection) == 0

        command.upgrade(config, STEP_5B1A_HEAD)
        command.check(config)
        with pg_engine.connect() as connection:
            assert TABLE in inspect(connection).get_table_names()
            assert _function_count(connection) == 1
            assert connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one() == STEP_5B1A_HEAD

        command.downgrade(config, PHASE_6_HEAD)
        with pg_engine.connect() as connection:
            assert TABLE not in inspect(connection).get_table_names()
            assert _function_count(connection) == 0
            # Phase 6's own guards are untouched by this revision's downgrade.
            assert int(connection.execute(text(
                "SELECT count(*) FROM pg_proc WHERE proname = 'atlas_reject_identity_mutation'"
            )).scalar_one()) == 1

        command.upgrade(config, "head")
        command.check(config)
    finally:
        command.downgrade(config, "base")
        _reset(pg_engine)
