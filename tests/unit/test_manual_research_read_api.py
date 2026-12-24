"""Phase 7 step 5B1a: manual research persistence and read models (SQLite).

What is proved here, without PostgreSQL:

* the trusted manual identity, recomputed independently, and every input it refuses;
* status derivation - the single function, and through the API for every state;
* ``GET /research/specifications`` and ``GET /operations/research-requests``:
  exact fields, ordering and ties, keyset paging, refusals, query counts, and
  no planted sentinel in any body;
* the attempts projection (``trigger``, ``run_request_id``) and the
  scheduled-groups exclusion, both relational;
* the ORM append-only guard;
* the API still has no mutation route.

PostgreSQL semantics - triggers, the composite foreign key, constraints on the
Alembic schema, the anti-join plan - are tests/integration/test_manual_research_postgres.py.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

import app.database.session as session_module
from app.config import Settings
from app.database import identity
from app.database import manual_research_read as manual
from app.database.models import (
    MANUAL_RESEARCH_ROLES,
    ImmutableExperimentError,
    JobType,
    ResearchRunRequest,
)
from tests.manual_research_support import (
    DECLARED_SENTINEL,
    DOCUMENT_SENTINEL,
    ISSUES_SENTINEL,
    KEY_PREFIX,
    NAME_SENTINEL,
    PROVENANCE_SENTINEL,
    ResearchOps,
    fire,
)
from tests.operations_support import DETAIL_SENTINEL, RECIPIENT_NAME, T0

SPECS = "/research/specifications"
REQUESTS = "/operations/research-requests"
ATTEMPTS = "/operations/attempts"
GROUPS = "/operations/scheduled-groups"

SPEC_FIELDS = {"specification_id", "specification_version", "timeframe", "symbols", "created_at"}
REQUEST_FIELDS = {
    "run_request_id", "requested_at", "specification_id", "specification_version",
    "split_role", "status", "job_attempt_id",
}
SPEC_SENTINELS = (NAME_SENTINEL, DOCUMENT_SENTINEL, PROVENANCE_SENTINEL, ISSUES_SENTINEL,
                  DECLARED_SENTINEL)


@pytest.fixture
def ops(test_settings: Settings, db_engine: None) -> Iterator[ResearchOps]:
    session = session_module.get_session_factory(test_settings)()
    try:
        yield ResearchOps(session)
    finally:
        session.close()


@pytest.fixture
def statements(test_settings: Settings, db_engine: None) -> Iterator[list[str]]:
    engine = session_module.get_engine(test_settings)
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


def selects(statements: list[str]) -> int:
    return sum(1 for sql in statements if sql.lstrip().upper().startswith("SELECT"))


# --------------------------------------------------------------------------
# 1. The trusted manual identity
# --------------------------------------------------------------------------

RUN_REQUEST_ID = "6f1c2a8e-3b4d-4c5e-9f60-7a8b9c0d1e2f"
AT = datetime(2026, 10, 4, 12, 0, 0, 123456, tzinfo=UTC)


def _identity(**overrides: Any) -> identity.ManualResearchIdentity:
    values: dict[str, Any] = {
        "run_request_id": RUN_REQUEST_ID, "specification_id": "spec-1",
        "specification_version": 2, "split_role": "validation", "requested_at": AT,
    }
    values.update(overrides)
    return identity.manual_research_identity(**values)


def test_the_manual_identity_recomputes_independently() -> None:
    """Spelled out from the definition, without calling the helpers under test."""
    config_text = json.dumps(
        {"run_request_id": RUN_REQUEST_ID, "specification_id": "spec-1",
         "specification_version": 2, "split_role": "validation", "trigger": "manual"},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    material = "\x1f".join(("run_research", "2026-10-04T12:00:00.123456+00:00", config_text))
    result = _identity()
    assert result.config_identity == config_text
    assert result.scheduled_for == AT
    assert result.logical_job_key == hashlib.sha256(material.encode("utf-8")).hexdigest()


def test_the_same_instant_in_another_zone_is_the_same_identity() -> None:
    elsewhere = AT.astimezone(__import__("zoneinfo").ZoneInfo("Asia/Istanbul"))
    assert _identity(requested_at=elsewhere) == _identity()
    assert _identity(requested_at=elsewhere).scheduled_for.utcoffset() == timedelta(0)


def test_the_run_request_id_alone_makes_two_identities_distinct() -> None:
    other = "0d4e3c2b-1a09-4f8e-8d7c-6b5a49382716"
    assert _identity().logical_job_key != _identity(run_request_id=other).logical_job_key


def test_the_manual_config_is_server_shaped_and_fresh_each_call() -> None:
    first = identity.manual_research_config(
        run_request_id=RUN_REQUEST_ID, specification_id="spec-1",
        specification_version=2, split_role="development",
    )
    assert first == {"run_request_id": RUN_REQUEST_ID, "specification_id": "spec-1",
                     "specification_version": 2, "split_role": "development",
                     "trigger": "manual"}
    first["trigger"] = "scheduled"
    again = identity.manual_research_config(
        run_request_id=RUN_REQUEST_ID, specification_id="spec-1",
        specification_version=2, split_role="development",
    )
    assert again["trigger"] == "manual"


def test_the_duplicated_vocabularies_agree_with_the_models() -> None:
    assert identity.MANUAL_RESEARCH_ROLES == MANUAL_RESEARCH_ROLES
    assert JobType.RUN_RESEARCH.value == identity.MANUAL_RESEARCH_JOB_TYPE


@pytest.mark.parametrize(
    "overrides",
    [
        {"run_request_id": "not-a-uuid"},
        {"run_request_id": RUN_REQUEST_ID.upper()},
        {"run_request_id": RUN_REQUEST_ID.replace("-", "")},
        {"run_request_id": uuid.UUID(RUN_REQUEST_ID)},
        {"specification_id": ""},
        {"specification_id": "x" * 37},
        {"specification_id": "spec\x00"},
        {"specification_id": "spec\x85"},
        {"specification_id": 7},
        {"specification_version": 0},
        {"specification_version": 2**31},
        {"specification_version": True},
        {"specification_version": "2"},
        {"specification_version": 2.0},
        {"split_role": "test"},
        {"split_role": "full"},
        {"split_role": None},
        {"requested_at": datetime(2026, 10, 4, 12)},
        {"requested_at": "2026-10-04T12:00:00+00:00"},
    ],
    ids=lambda overrides: repr(overrides)[:60],
)
def test_untrusted_shapes_are_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(identity.IdentityError):
        _identity(**overrides)


# --------------------------------------------------------------------------
# 2. Status derivation
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("job_exists", "latest", "status"),
    [
        (False, None, "queued"),
        (True, None, "running"),  # unreachable by construction; reported active
        (True, "RUNNING", "running"),
        (True, "SUCCEEDED", "succeeded"),
        (True, "SKIPPED", "skipped"),
        (True, "FAILED", "failed"),
    ],
)
def test_status_derivation(job_exists: bool, latest: str | None, status: str) -> None:
    assert manual.run_request_status(job_exists=job_exists, latest_attempt_status=latest) == status


def test_an_unknown_attempt_status_is_refused_not_guessed() -> None:
    with pytest.raises(ValueError):
        manual.run_request_status(job_exists=True, latest_attempt_status="PENDING")


# --------------------------------------------------------------------------
# 3. GET /research/specifications
# --------------------------------------------------------------------------


def test_specifications_serve_accepted_rows_with_exact_fields(
    client: TestClient, ops: ResearchOps
) -> None:
    accepted = ops.specification("spec-a", 3, timeframe="4h", symbols=("BTC/USDT", "SOL/USDT"))
    ops.specification("spec-rejected", 1, status="rejected")
    body = get(client, SPECS)
    assert [set(item) for item in body["items"]] == [SPEC_FIELDS]
    item = body["items"][0]
    assert item == {
        "specification_id": "spec-a", "specification_version": 3, "timeframe": "4h",
        "symbols": ["BTC/USDT", "SOL/USDT"],
        "created_at": accepted.created_at.isoformat().replace("+00:00", "Z"),
    }


def test_specifications_never_serve_a_planted_sentinel(
    client: TestClient, ops: ResearchOps
) -> None:
    ops.specification("spec-a")
    ops.specification("spec-b", status="rejected")
    text = client.get(SPECS).text
    for sentinel in SPEC_SENTINELS:
        assert sentinel not in text, sentinel
    assert "spec-b" not in text


def test_specifications_order_and_page_through_created_at_ties(
    client: TestClient, ops: ResearchOps
) -> None:
    tie = T0 + timedelta(days=1)
    ops.specification("older", created_at=T0)
    for name in ("tie-1", "tie-2", "tie-3"):
        ops.specification(name, created_at=tie)
    ops.specification("newest", created_at=tie + timedelta(seconds=1))
    expected = ["newest", "tie-3", "tie-2", "tie-1", "older"]
    assert [item["specification_id"] for item in get(client, SPECS)["items"]] == expected
    assert [item["specification_id"] for item in walk(client, SPECS, limit=1)] == expected
    assert [item["specification_id"] for item in walk(client, SPECS, limit=2)] == expected


def test_specifications_are_one_query(
    client: TestClient, ops: ResearchOps, statements: list[str]
) -> None:
    for index in range(6):
        ops.specification(f"spec-{index}")
    counts = {}
    for limit in (1, 6):
        statements.clear()
        get(client, SPECS, limit=limit)
        counts[limit] = selects(statements)
    assert counts == {1: 1, 6: 1}


# --------------------------------------------------------------------------
# 4. GET /operations/research-requests
# --------------------------------------------------------------------------

STATES = ("queued", "claimed_without_attempt", "running", "succeeded", "skipped", "failed")
DERIVED = {"queued": "queued", "claimed_without_attempt": "running", "running": "running",
           "succeeded": "succeeded", "skipped": "skipped", "failed": "failed"}


def test_every_request_state_is_derived_from_the_job_tables(
    client: TestClient, ops: ResearchOps
) -> None:
    spec = ops.specification("spec-1")
    made = {state: ops.request_in_state(spec, state) for state in STATES}
    served = {item["run_request_id"]: item for item in get(client, REQUESTS)["items"]}
    for state, (request, attempt_id) in made.items():
        item = served[request.run_request_id]
        assert set(item) == REQUEST_FIELDS
        assert item["status"] == DERIVED[state], state
        assert item["job_attempt_id"] == attempt_id, state
        assert item["specification_id"] == "spec-1"
        assert item["specification_version"] == 1
        assert item["split_role"] == "validation"


def test_the_latest_attempt_is_the_highest_attempt_number(
    client: TestClient, ops: ResearchOps
) -> None:
    spec = ops.specification("spec-1")
    retried = ops.request(spec)
    job = ops.manual_job(retried)
    ops.attempt(job, "FAILED")
    second = ops.attempt(job, "SUCCEEDED")
    running_again = ops.request(spec, "development")
    job2 = ops.manual_job(running_again)
    ops.attempt(job2, "SUCCEEDED")
    third = ops.attempt(job2, "RUNNING")
    served = {item["run_request_id"]: item for item in get(client, REQUESTS)["items"]}
    assert served[retried.run_request_id]["status"] == "succeeded"
    assert served[retried.run_request_id]["job_attempt_id"] == second.job_attempt_id
    assert served[running_again.run_request_id]["status"] == "running"
    assert served[running_again.run_request_id]["job_attempt_id"] == third.job_attempt_id


def test_a_scheduled_job_is_never_mistaken_for_a_requests_job(
    client: TestClient, ops: ResearchOps
) -> None:
    """Same subject, same instant - but a scheduled config, so another key."""
    spec = ops.specification("spec-1")
    request = ops.request(spec, requested_at=fire(1))
    scheduled = ops.job("run_research", fire(1), {
        "cadence_seconds": 3600, "specification_id": "spec-1",
        "specification_version": 1, "split_role": "validation",
    })
    ops.attempt(scheduled, "SUCCEEDED")
    item = get(client, REQUESTS)["items"][0]
    assert item["run_request_id"] == request.run_request_id
    assert item["status"] == "queued" and item["job_attempt_id"] is None


def test_requests_never_serve_internal_or_free_text_values(
    client: TestClient, ops: ResearchOps
) -> None:
    spec = ops.specification("spec-1")
    for state in STATES:
        ops.request_in_state(spec, state)
    text = client.get(REQUESTS).text
    rows = ops.session.query(ResearchRunRequest).all()
    forbidden = [KEY_PREFIX, DETAIL_SENTINEL, RECIPIENT_NAME, *SPEC_SENTINELS]
    forbidden += [row.request_fingerprint for row in rows]
    forbidden += [row.logical_job_key for row in rows]
    for needle in forbidden:
        assert needle not in text, needle
    for key in ("idempotency_key", "request_fingerprint", "logical_job_key", "correlation_id",
                "evaluation_id", "detail", "error_class", "config_identity", "\"id\""):
        assert key not in text, key


def test_requests_order_and_page_through_requested_at_ties(
    client: TestClient, ops: ResearchOps
) -> None:
    spec = ops.specification("spec-1")
    tie = fire(5)
    older = ops.request(spec, requested_at=fire(1))
    tied = [ops.request(spec, requested_at=tie) for _ in range(3)]
    newest = ops.request(spec, requested_at=fire(6))
    expected = [newest.run_request_id, *[row.run_request_id for row in reversed(tied)],
                older.run_request_id]
    assert [item["run_request_id"] for item in get(client, REQUESTS)["items"]] == expected
    for limit in (1, 2):
        assert [item["run_request_id"] for item in walk(client, REQUESTS, limit=limit)] == expected


def test_requests_are_two_queries_whatever_the_page(
    client: TestClient, ops: ResearchOps, statements: list[str]
) -> None:
    spec = ops.specification("spec-1")
    for state in STATES:
        ops.request_in_state(spec, state)
    counts = {}
    for limit in (1, 6):
        statements.clear()
        get(client, REQUESTS, limit=limit)
        counts[limit] = selects(statements)
    assert counts == {1: 2, 6: 2}


def test_an_empty_request_list_is_one_query(
    client: TestClient, db_engine: None, statements: list[str]
) -> None:
    statements.clear()
    assert get(client, REQUESTS) == {"items": [], "next_cursor": None, "limit": 50}
    assert selects(statements) == 1


# --------------------------------------------------------------------------
# 5. Refusals and the GET-only surface of the two new routes
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path", [SPECS, REQUESTS])
@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"limit": "0"}, "invalid_limit"),
        ({"limit": "201"}, "invalid_limit"),
        ({"limit": "abc"}, "invalid_limit"),
        ({"limit": ["1", "2"]}, "invalid_limit"),
        ({"cursor": "!!!!"}, "invalid_cursor"),
        ({"cursor": "e30"}, "invalid_cursor"),
    ],
)
def test_refusals_are_the_top_level_body(
    client: TestClient, db_engine: None, path: str, params: dict[str, Any], reason: str
) -> None:
    response = client.get(path, params=params)
    assert response.status_code == 422
    assert set(response.json()) == {"reason", "detail"}
    assert response.json()["reason"] == reason


def test_a_cursor_from_one_new_endpoint_is_refused_by_the_other(
    client: TestClient, ops: ResearchOps
) -> None:
    spec = ops.specification("spec-1")
    ops.specification("spec-2")
    ops.request(spec)
    ops.request(spec)
    specs_cursor = get(client, SPECS, limit=1)["next_cursor"]
    requests_cursor = get(client, REQUESTS, limit=1)["next_cursor"]
    assert specs_cursor and requests_cursor
    for path, cursor in ((REQUESTS, specs_cursor), (SPECS, requests_cursor)):
        assert client.get(path, params={"cursor": cursor}).json()["reason"] == "invalid_cursor"


@pytest.mark.parametrize("path", [SPECS, REQUESTS])
@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_the_new_routes_refuse_every_mutation_method(
    client: TestClient, db_engine: None, path: str, method: str
) -> None:
    assert getattr(client, method)(path).status_code == 405


def test_the_openapi_views_are_closed_and_exact(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    assert set(schemas["SpecificationView"]["properties"]) == SPEC_FIELDS
    assert set(schemas["ResearchRequestView"]["properties"]) == REQUEST_FIELDS
    for name in ("SpecificationView", "ResearchRequestView"):
        assert schemas[name]["additionalProperties"] is False
    assert schemas["ResearchRequestView"]["properties"]["status"]["enum"] == [
        "queued", "running", "succeeded", "skipped", "failed"
    ]


# --------------------------------------------------------------------------
# 6. Attempts projection and the scheduled-groups exclusion
# --------------------------------------------------------------------------


def test_attempts_carry_relational_provenance(client: TestClient, ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    scheduled = ops.job("run_research", fire(1))
    scheduled_attempt = ops.attempt(scheduled, "SUCCEEDED")
    request, manual_attempt_id = ops.request_in_state(spec, "succeeded")
    served = {item["job_attempt_id"]: item for item in get(client, ATTEMPTS)["items"]}
    assert served[scheduled_attempt.job_attempt_id]["trigger"] == "scheduled"
    assert served[scheduled_attempt.job_attempt_id]["run_request_id"] is None
    assert served[manual_attempt_id]["trigger"] == "manual"
    assert served[manual_attempt_id]["run_request_id"] == request.run_request_id


def test_attempts_stay_one_query(
    client: TestClient, ops: ResearchOps, statements: list[str]
) -> None:
    spec = ops.specification("spec-1")
    for state in ("running", "succeeded", "failed"):
        ops.request_in_state(spec, state)
    ops.attempt(ops.job("collect_market_data", fire(1)), "SUCCEEDED")
    for limit in (1, 4):
        statements.clear()
        get(client, ATTEMPTS, limit=limit)
        assert selects(statements) == 1


def _research_job_ids(group: dict[str, Any]) -> list[str]:
    stage = next(stage for stage in group["stages"] if stage["stage"] == "research")
    return [job["scheduled_job_id"] for job in stage["jobs"]]


def test_a_manual_only_instant_is_never_a_group(client: TestClient, ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    scheduled = ops.job("collect_market_data", fire(1))
    ops.attempt(scheduled, "SUCCEEDED")
    request = ops.request(spec, requested_at=fire(2))
    ops.attempt(ops.manual_job(request), "SUCCEEDED")
    groups = walk(client, GROUPS)
    assert [group["scheduled_for"] for group in groups] == [
        fire(1).isoformat().replace("+00:00", "Z")
    ]


def test_a_manual_job_sharing_an_instant_is_left_out_of_that_group(
    client: TestClient, ops: ResearchOps
) -> None:
    spec = ops.specification("spec-1")
    scheduled = ops.job("run_research", fire(3))
    ops.attempt(scheduled, "SUCCEEDED")
    request = ops.request(spec, requested_at=fire(3))
    manual_job = ops.manual_job(request)
    ops.attempt(manual_job, "FAILED")
    (group,) = walk(client, GROUPS)
    assert _research_job_ids(group) == [scheduled.scheduled_job_id]
    research = next(stage for stage in group["stages"] if stage["stage"] == "research")
    assert research["counts"]["failed"] == 0 and research["state"] == "succeeded"


def test_group_pages_skip_manual_instants_and_cover_each_fire_once(
    client: TestClient, ops: ResearchOps, statements: list[str]
) -> None:
    spec = ops.specification("spec-1")
    fires = []
    for hour in range(6):
        job = ops.job("collect_market_data", fire(hour * 2))
        ops.attempt(job, "SUCCEEDED")
        fires.append(fire(hour * 2).isoformat().replace("+00:00", "Z"))
        request = ops.request(spec, requested_at=fire(hour * 2 + 1))
        ops.attempt(ops.manual_job(request), "SUCCEEDED")
    expected = list(reversed(fires))
    for limit in (1, 2, 4):
        assert [group["scheduled_for"] for group in walk(client, GROUPS, limit=limit)] == expected
    for limit in (1, 4):
        statements.clear()
        get(client, GROUPS, limit=limit)
        assert selects(statements) == 3


# --------------------------------------------------------------------------
# 7. Append-only and the GET-only API
# --------------------------------------------------------------------------


def test_the_orm_refuses_to_update_a_request(ops: ResearchOps) -> None:
    request = ops.request(ops.specification("spec-1"))
    request.split_role = "development"
    with pytest.raises(ImmutableExperimentError):
        ops.session.commit()
    ops.session.rollback()


def test_the_orm_refuses_to_delete_a_request(ops: ResearchOps) -> None:
    request = ops.request(ops.specification("spec-1"))
    ops.session.delete(request)
    with pytest.raises(ImmutableExperimentError):
        ops.session.commit()
    ops.session.rollback()


def test_sqlite_still_enforces_the_role_check(ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    ops.session.add(ResearchRunRequest(
        run_request_id=str(uuid.uuid4()), idempotency_key="k" * 16,
        request_fingerprint="f" * 64, specification_id=spec.specification_id,
        specification_version=1, split_role="test", requested_at=T0,
        logical_job_key="a" * 64,
    ))
    with pytest.raises(IntegrityError):
        ops.session.commit()
    ops.session.rollback()


def test_the_api_has_exactly_one_mutation_route(client: TestClient) -> None:
    """Step 5B1a made the API entirely GET; step 5B1b adds exactly one action.

    Any second non-GET operation - anywhere, and above all under /research or
    /operations - fails here.
    """
    mutations = []
    for route in iter_route_contexts(client.app.routes):
        methods = getattr(route, "methods", None) or set()
        path = getattr(route, "path", "")
        mutations += [(path, method) for method in methods if method not in {"GET", "HEAD"}]
        if path.startswith(("/research", "/operations")):
            assert methods <= {"GET", "HEAD"}, (path, methods)
    assert sorted(mutations) == [("/actions/research-runs", "POST")]
    paths = client.get("/openapi.json").json()["paths"]
    assert [path for path in paths if path.startswith("/actions")] == ["/actions/research-runs"]
    for path, operations in paths.items():
        expected = {"post"} if path == "/actions/research-runs" else {"get"}
        assert set(operations) == expected, (path, operations)
