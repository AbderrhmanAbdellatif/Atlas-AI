"""Phase 7 step 2B on real PostgreSQL: the operational read API.

The unit suite proves the contract on SQLite. This proves the parts SQLite
cannot: ``timestamptz`` grouping and keyset comparison, the Alembic-built
schema (with its attempt triggers) as the source of rows, the read-only
transaction, and that a read leaves every row exactly as it found it.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from app.database.identity import canonical_utc
from tests.integration.conftest import database_url
from tests.operations_support import (
    RECIPIENT_NAME,
    T0,
    Ops,
    all_sentinels,
    fire,
    populate_everything,
    populate_many,
)

pytestmark = pytest.mark.integration

ENDPOINTS = {
    "attempts": "/operations/attempts",
    "scheduled-groups": "/operations/scheduled-groups",
    "report-summaries": "/research/report-summaries",
    "deliveries": "/operations/deliveries",
}
EXPECTED_SELECTS = {"attempts": 1, "scheduled-groups": 3, "report-summaries": 3, "deliveries": 2}
TABLES = ("scheduled_jobs", "job_attempts", "analysis_reports", "deliveries", "delivery_attempts")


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
def ops(pg_schema: Engine) -> Iterator[Ops]:
    engine = create_engine(database_url(), poolclass=NullPool)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield Ops(session)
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
    while True:
        query = dict(params)
        if cursor:
            query["cursor"] = cursor
        page = get(client, path, **query)
        items.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return items


def snapshot() -> dict[str, list[dict[str, Any]]]:
    """Every row with its xmin: any write, even a no-op UPDATE, changes xmin."""
    engine = create_engine(database_url(), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            return {
                table: [dict(row) for row in connection.execute(text(
                    f"SELECT xmin::text AS _xmin, * FROM {table} ORDER BY id")).mappings()]
                for table in TABLES
            }
    finally:
        engine.dispose()


def test_every_endpoint_pages_newest_first_on_postgres(client: TestClient, ops: Ops) -> None:
    populate_many(ops, 5)
    attempts = walk(client, ENDPOINTS["attempts"], limit=3)
    assert len(attempts) == 5 * 5
    assert len({item["job_attempt_id"] for item in attempts}) == len(attempts)
    groups = walk(client, ENDPOINTS["scheduled-groups"], limit=2)
    assert [group["scheduled_for_key"] for group in groups] == [
        canonical_utc(fire(index * 60)) for index in reversed(range(5))
    ]
    reports = walk(client, ENDPOINTS["report-summaries"], limit=2)
    generated = [item["generated_at"] for item in reports]
    assert generated == sorted(generated, reverse=True) and len(reports) == 5
    deliveries = walk(client, ENDPOINTS["deliveries"], limit=2)
    assert [item["state"] for item in deliveries] == ["confirmed"] * 5


def test_timestamptz_grouping_is_exact_to_the_microsecond(client: TestClient, ops: Ops) -> None:
    ops.job("collect_market_data", T0)
    ops.job("run_research", T0)
    ops.job("build_report", T0 + timedelta(microseconds=1))
    keys = [group["scheduled_for_key"]
            for group in get(client, ENDPOINTS["scheduled-groups"])["items"]]
    assert keys == [canonical_utc(T0 + timedelta(microseconds=1)), canonical_utc(T0)]


def test_group_report_selection_and_bounded_reuse_on_postgres(
    client: TestClient, ops: Ops
) -> None:
    reused = ops.report()
    for minute in (0, 60, 120):
        ops.attempt(ops.job("build_report", fire(minute)), "SUCCEEDED", report_id=reused)
    ops.attempt(ops.job("build_report", fire(180)), "FAILED", report_id=reused)
    unrelated = ops.report(generated_at=T0 + timedelta(days=30))
    groups = {group["scheduled_for_key"]: group["report_ids"]
              for group in get(client, ENDPOINTS["scheduled-groups"])["items"]}
    assert groups[canonical_utc(fire(180))] == []
    assert all(ids in ([], [reused]) for ids in groups.values())
    summaries = {item["report_id"]: item
                 for item in get(client, ENDPOINTS["report-summaries"])["items"]}
    assert summaries[reused]["produced_by_fire_count"] == 3
    assert summaries[reused]["latest_produced_for"] == fire(120).isoformat().replace(
        "+00:00", "Z")
    assert summaries[unrelated]["produced_by_fire_count"] == 0
    assert summaries[unrelated]["latest_produced_for"] is None


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_no_sentinel_reaches_a_postgres_response(
    client: TestClient, ops: Ops, endpoint: str
) -> None:
    secrets = populate_everything(ops)
    response = client.get(ENDPOINTS[endpoint])
    assert response.status_code == 200 and response.json()["items"]
    for value in (*all_sentinels(), RECIPIENT_NAME, *secrets.values()):
        assert value not in response.text


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_reads_are_read_only_bounded_and_fixed_in_count(
    client: TestClient, ops: Ops, statements: list[str], endpoint: str
) -> None:
    populate_many(ops, 4)
    counts = {}
    for limit in (1, 4):
        statements.clear()
        get(client, ENDPOINTS[endpoint], limit=limit)
        assert statements[0] == "SET TRANSACTION READ ONLY", statements[:2]
        assert statements[1].startswith("SET LOCAL statement_timeout"), statements[:2]
        counts[limit] = sum(1 for sql in statements if sql.lstrip().upper().startswith("SELECT"))
    assert counts[1] == counts[4] == EXPECTED_SELECTS[endpoint], counts


def test_report_summaries_never_select_the_payload_on_postgres(
    client: TestClient, ops: Ops, statements: list[str]
) -> None:
    populate_everything(ops)
    statements.clear()
    get(client, ENDPOINTS["report-summaries"])
    joined = " ".join(statements).lower()
    assert "payload" not in joined and "cited_" not in joined


def test_reading_changes_no_row(client: TestClient, ops: Ops) -> None:
    populate_everything(ops)
    populate_many(ops, 2, start=10)
    before = snapshot()
    for path in ENDPOINTS.values():
        walk(client, path, limit=1)
    assert snapshot() == before


def test_bad_cursors_are_refused_on_postgres(client: TestClient, ops: Ops) -> None:
    populate_many(ops, 3)
    cursor = get(client, ENDPOINTS["report-summaries"], limit=1)["next_cursor"]
    assert cursor
    for path in (ENDPOINTS["attempts"], ENDPOINTS["deliveries"], ENDPOINTS["scheduled-groups"]):
        response = client.get(path, params={"cursor": cursor})
        assert response.status_code == 422
        assert response.json() == {
            "reason": "invalid_cursor", "detail": "the cursor was issued by another endpoint"
        }


def _raw_cursor(endpoint: str, keys: list) -> str:
    text_value = json.dumps({"v": 1, "e": endpoint, "k": keys}, separators=(",", ":"))
    return base64.urlsafe_b64encode(text_value.encode()).decode().rstrip("=")


def test_nul_report_id_is_a_422_on_postgres_not_a_driver_error(
    client: TestClient, ops: Ops
) -> None:
    """P7S2B-04: PostgreSQL text cannot hold NUL; the filter is refused before SQL."""
    populate_many(ops, 1)
    response = client.get(ENDPOINTS["deliveries"], params={"report_id": "x" + chr(0) + "y"})
    assert response.status_code == 422, response.text
    assert response.json() == {
        "reason": "invalid_filter", "detail": "report_id must be a report identifier"
    }


def test_astra_cursor_probes_are_422_on_postgres(client: TestClient, ops: Ops) -> None:
    """P7S2B-01/02/03 on the real driver: refused, never a 500."""
    populate_many(ops, 2)
    bang = client.get(ENDPOINTS["attempts"],
                      params={"cursor": "!!!!eyJ2IjoxLCJlIjoiYXR0ZW1wdHMiLCJrIjpbMV19"})
    assert bang.status_code == 422 and bang.json()["reason"] == "invalid_cursor"
    for endpoint in ("scheduled-groups", "report-summaries"):
        keys = ["0001-01-01T00:00:00+23:00"] + ([1] if endpoint == "report-summaries" else [])
        response = client.get(ENDPOINTS[endpoint], params={"cursor": _raw_cursor(endpoint, keys)})
        assert response.status_code == 422 and response.json()["reason"] == "invalid_cursor"
    for endpoint in ("attempts", "deliveries", "report-summaries"):
        prefix = [canonical_utc(T0)] if endpoint == "report-summaries" else []
        # The id columns are PostgreSQL `integer`: 2^31 and above would raise
        # in the driver, so each is refused before SQL - including 2^63-1.
        for value in (2**31, 2**63 - 1, 2**63):
            too_big = client.get(ENDPOINTS[endpoint],
                                 params={"cursor": _raw_cursor(endpoint, [*prefix, value])})
            assert too_big.status_code == 422, (value, too_big.text)
            assert too_big.json() == {"reason": "invalid_cursor",
                                      "detail": "the cursor's key is out of range"}
        top = client.get(ENDPOINTS[endpoint],
                         params={"cursor": _raw_cursor(endpoint, [*prefix, 2**31 - 1])})
        assert top.status_code == 200, top.text
