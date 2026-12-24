"""Phase 7 step 5B1b: POST /actions/research-runs (SQLite).

The contract of the one intentional mutation, through the real route:

* exactly one row per accepted request, nothing executed, nothing else written;
* idempotency - replay, key reuse, and replay surviving a disabled flag;
* the specification, duplicate-subject and active-cap rules;
* the closed body, every forbidden field, media type, size, duplicate keys;
* the local trust boundary - Host, Origin, Sec-Fetch-Site;
* sanitised refusals and database failures;
* the method boundary: this is the only non-GET operation.

Concurrency, query counts and the advisory lock are PostgreSQL facts:
tests/integration/test_research_run_submission_postgres.py.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError, ProgrammingError

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from app.database import manual_research_read as reads
from app.database import manual_research_write as writes
from app.database.identity import manual_research_identity
from app.database.models import (
    AnalysisReport,
    Delivery,
    DeliveryAttempt,
    Experiment,
    HypothesisEvaluation,
    JobAttempt,
    ResearchRunRequest,
    ScheduledJob,
)
from tests.manual_research_support import (
    DOCUMENT_SENTINEL,
    NAME_SENTINEL,
    PROVENANCE_SENTINEL,
    ResearchOps,
)

PATH = "/actions/research-runs"
LOCAL = "http://127.0.0.1:8000"
KEY = "key-0123456789abcdef"
BODY = {"specification_id": "spec-1", "specification_version": 1, "split_role": "validation"}
RESPONSE_FIELDS = {
    "run_request_id", "requested_at", "specification_id", "specification_version",
    "split_role", "status", "job_attempt_id",
}
SIDE_EFFECT_TABLES = (ScheduledJob, JobAttempt, HypothesisEvaluation, Experiment,
                      AnalysisReport, Delivery, DeliveryAttempt)


@pytest.fixture
def ops(test_settings: Settings, db_engine: None) -> Iterator[ResearchOps]:
    session = session_module.get_session_factory(test_settings)()
    try:
        yield ResearchOps(session)
    finally:
        session.close()


@pytest.fixture
def make_client(test_settings: Settings, db_engine: None) -> Callable[..., Any]:
    @contextmanager
    def build(*, enabled: bool = True, max_active: int = 5,
              raise_server_exceptions: bool = True) -> Iterator[TestClient]:
        settings = test_settings.model_copy(update={
            "research_run_requests_enabled": enabled, "research_run_max_active": max_active,
        })
        with TestClient(create_app(settings), base_url=LOCAL,
                        raise_server_exceptions=raise_server_exceptions) as client:
            yield client

    return build


@pytest.fixture
def api(make_client: Callable[..., Any]) -> Iterator[TestClient]:
    with make_client() as client:
        yield client


def post(
    client: TestClient,
    body: Any = BODY,
    *,
    key: str | None = KEY,
    headers: dict[str, str] | None = None,
    content: bytes | str | None = None,
):
    sent = {"content-type": "application/json"}
    if key is not None:
        sent["idempotency-key"] = key
    sent.update(headers or {})
    payload = content if content is not None else json.dumps(body)
    return client.post(PATH, content=payload, headers=sent)


def raw_post(app: Any, headers: list[tuple[bytes, bytes]], body: bytes) -> tuple[int, Any]:
    """One POST straight into the ASGI app, headers exactly as given."""
    import anyio

    messages: list[dict[str, Any]] = []
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": PATH, "raw_path": PATH.encode(), "query_string": b"",
        "root_path": "", "headers": headers, "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }
    sent = {"done": False}

    async def receive() -> dict[str, Any]:
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    anyio.run(app, scope, receive, send)
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    payload = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, json.loads(payload)


def refused(response, status: int, reason: str) -> dict[str, Any]:
    assert response.status_code == status, (response.status_code, response.text)
    body = response.json()
    assert body["reason"] == reason, body
    assert set(body) <= {"reason", "detail", "run_request_id"}
    return body


def count(ops: ResearchOps, model: Any) -> int:
    ops.session.expire_all()
    return ops.session.execute(select(func.count()).select_from(model)).scalar_one()


def stored(ops: ResearchOps) -> list[ResearchRunRequest]:
    ops.session.expire_all()
    return list(ops.session.query(ResearchRunRequest).order_by(ResearchRunRequest.id))


# --------------------------------------------------------------------------
# 1. Accepting a request
# --------------------------------------------------------------------------


def test_a_new_request_is_accepted_queued_and_persisted_once(
    api: TestClient, ops: ResearchOps
) -> None:
    ops.specification("spec-1")
    before = {model.__tablename__: count(ops, model) for model in SIDE_EFFECT_TABLES}
    response = post(api)
    assert response.status_code == 202, response.text
    body = response.json()
    assert set(body) == RESPONSE_FIELDS
    assert body["status"] == "queued" and body["job_attempt_id"] is None
    assert (body["specification_id"], body["specification_version"], body["split_role"]) == (
        "spec-1", 1, "validation")
    assert str(uuid.UUID(body["run_request_id"])) == body["run_request_id"]

    (row,) = stored(ops)
    assert row.run_request_id == body["run_request_id"]
    assert row.idempotency_key == KEY
    assert row.request_fingerprint == writes.request_fingerprint(
        specification_id="spec-1", specification_version=1, split_role="validation")
    # The stored key is the trusted manual identity; the idempotency key is not in it.
    identity = manual_research_identity(
        run_request_id=row.run_request_id, specification_id="spec-1",
        specification_version=1, split_role="validation", requested_at=row.requested_at)
    assert row.logical_job_key == identity.logical_job_key
    assert KEY not in identity.config_identity
    # Nothing else was written: no job, attempt, evaluation, report or delivery.
    after = {model.__tablename__: count(ops, model) for model in SIDE_EFFECT_TABLES}
    assert after == before


def test_the_response_is_the_read_models_view_of_the_request(
    api: TestClient, ops: ResearchOps
) -> None:
    ops.specification("spec-1")
    accepted = post(api).json()
    (listed,) = api.get("/operations/research-requests").json()["items"]
    assert listed == accepted


def test_the_research_code_is_never_called(
    api: TestClient, ops: ResearchOps, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.research.service as research_service
    import app.scheduler.research_jobs as research_jobs
    import app.scheduler.runner as runner

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the API executed research")

    monkeypatch.setattr(research_service, "evaluate_specification", forbidden)
    monkeypatch.setattr(research_jobs, "run_research_job", forbidden)
    monkeypatch.setattr(runner, "run_scheduled_job", forbidden)
    ops.specification("spec-1")
    assert post(api).status_code == 202


# --------------------------------------------------------------------------
# 2. Idempotency and the submission flag
# --------------------------------------------------------------------------


def test_the_same_key_and_body_replays_the_same_request(api: TestClient, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    first = post(api)
    again = post(api)
    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json() == first.json()
    assert len(stored(ops)) == 1


def test_a_replay_reports_the_derived_status(api: TestClient, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    accepted = post(api).json()
    (row,) = stored(ops)
    job = ops.manual_job(row)
    running = ops.attempt(job, "RUNNING")
    replay = post(api).json()
    assert (replay["status"], replay["job_attempt_id"]) == ("running", running.job_attempt_id)
    assert replay["run_request_id"] == accepted["run_request_id"]


def test_the_same_key_with_another_body_is_refused(api: TestClient, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    post(api)
    other = dict(BODY, split_role="development")
    body = refused(post(api, other), 409, "idempotency_key_reused")
    assert "run_request_id" not in body
    assert len(stored(ops)) == 1


def test_replay_survives_disabling_submissions(make_client, ops: ResearchOps) -> None:
    """The mandatory sequence: accepted while enabled, replayed while disabled."""
    ops.specification("spec-1")
    with make_client(enabled=True) as enabled:
        accepted = post(enabled)
        assert accepted.status_code == 202
    with make_client(enabled=False) as disabled:
        replay = post(disabled)
        assert replay.status_code == 200 and replay.json() == accepted.json()
        refused(post(disabled, key="another-key-000001"), 403, "actions_disabled")
        refused(post(disabled, dict(BODY, split_role="development")), 409,
                "idempotency_key_reused")
    assert len(stored(ops)) == 1


def test_submissions_are_disabled_by_default(test_settings: Settings, db_engine: None) -> None:
    assert test_settings.research_run_requests_enabled is False
    with TestClient(create_app(test_settings), base_url=LOCAL) as client:
        refused(post(client), 403, "actions_disabled")


# --------------------------------------------------------------------------
# 3. Specification, duplicate subject, active cap
# --------------------------------------------------------------------------


def test_an_unknown_specification_is_refused(api: TestClient, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    refused(post(api, dict(BODY, specification_id="nope")), 422, "unknown_specification")
    refused(post(api, dict(BODY, specification_version=2), key="key-version-0000002"), 422,
            "unknown_specification")
    assert stored(ops) == []


def test_a_rejected_specification_is_not_runnable_and_not_described(
    api: TestClient, ops: ResearchOps
) -> None:
    ops.specification("spec-1", status="rejected")
    response = post(api)
    refused(response, 422, "specification_not_runnable")
    for sentinel in (NAME_SENTINEL, DOCUMENT_SENTINEL, PROVENANCE_SENTINEL):
        assert sentinel not in response.text


@pytest.mark.parametrize("state", ["queued", "claimed_without_attempt", "running"])
def test_an_active_request_for_the_subject_is_pending(
    api: TestClient, ops: ResearchOps, state: str
) -> None:
    spec = ops.specification("spec-1")
    existing, _ = ops.request_in_state(spec, state)
    body = refused(post(api), 409, "run_already_pending")
    assert body["run_request_id"] == existing.run_request_id
    assert len(stored(ops)) == 1


@pytest.mark.parametrize("state", ["succeeded", "skipped", "failed"])
def test_a_finished_request_does_not_block_a_new_one(
    api: TestClient, ops: ResearchOps, state: str
) -> None:
    spec = ops.specification("spec-1")
    ops.request_in_state(spec, state)
    assert post(api).status_code == 202
    assert len(stored(ops)) == 2


def test_other_subjects_are_independent(api: TestClient, ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    ops.request_in_state(spec, "queued", split_role="development")
    assert post(api).status_code == 202


def test_the_active_cap_counts_queued_and_running_only(make_client, ops: ResearchOps) -> None:
    specs = [ops.specification(f"spec-{index}") for index in range(4)]
    ops.request_in_state(specs[0], "queued")
    ops.request_in_state(specs[1], "running")
    ops.request_in_state(specs[2], "succeeded")
    ops.request_in_state(specs[2], "failed", split_role="development")
    with make_client(max_active=3) as client:
        assert post(client, dict(BODY, specification_id="spec-3")).status_code == 202
        refused(post(client, dict(BODY, specification_id="spec-2"), key="key-third-00000001"),
                409, "queue_full")
    with make_client(max_active=4) as client:
        assert post(client, dict(BODY, specification_id="spec-2"),
                    key="key-third-00000001").status_code == 202


def test_the_active_sql_agrees_with_the_read_models_status(ops: ResearchOps) -> None:
    """active_request_condition and run_request_status are one rule, twice."""
    spec = ops.specification("spec-1")
    states = ("queued", "claimed_without_attempt", "running", "succeeded", "skipped", "failed")
    made = {ops.request_in_state(spec, state)[0].run_request_id: state for state in states}
    ops.session.expire_all()
    active = set(ops.session.execute(
        select(ResearchRunRequest.run_request_id).where(writes.active_request_condition())
    ).scalars())
    page = reads.read_run_requests(ops.session)
    derived = {item.run_request_id for item in page.items if item.status in ("queued", "running")}
    assert active == derived == {
        run_id for run_id, state in made.items()
        if state in ("queued", "claimed_without_attempt", "running")
    }


# --------------------------------------------------------------------------
# 4. The body
# --------------------------------------------------------------------------

FORBIDDEN_FIELDS = (
    "scheduled_for", "dry_run", "live_trading", "callable", "module", "class", "path",
    "recipient", "telegram", "telegram_chat_id", "test_authorised", "test_authorization",
    "budget", "job_attempt_id", "correlation_id", "logical_job_key", "run_request_id",
    "trigger", "report_id", "evaluation_id", "api_key", "exchange", "order", "idempotency_key",
)


@pytest.mark.parametrize("field", FORBIDDEN_FIELDS)
def test_every_forbidden_field_is_refused_and_not_echoed(
    api: TestClient, ops: ResearchOps, field: str
) -> None:
    ops.specification("spec-1")
    marker = f"PLANTED-{field}-VALUE"
    response = post(api, dict(BODY, **{field: marker}))
    refused(response, 422, "invalid_request")
    assert marker not in response.text and field not in response.text
    assert stored(ops) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"specification_id": "spec-1", "specification_version": 1},
        dict(BODY, split_role="test"),
        dict(BODY, split_role="full"),
        dict(BODY, split_role="VALIDATION"),
        dict(BODY, specification_version=0),
        dict(BODY, specification_version=2**31),
        dict(BODY, specification_version=True),
        dict(BODY, specification_version="1"),
        dict(BODY, specification_version=1.0),
        dict(BODY, specification_id=""),
        dict(BODY, specification_id="x" * 37),
        dict(BODY, specification_id="spec\u0000"),
        dict(BODY, specification_id="spec\u0085"),
        dict(BODY, specification_id=7),
        [BODY],
        "spec-1",
        None,
    ],
    ids=lambda body: repr(body)[:50],
)
def test_out_of_shape_bodies_are_invalid(api: TestClient, ops: ResearchOps, body: Any) -> None:
    ops.specification("spec-1")
    response = post(api, body)
    refused(response, 422, "invalid_request")
    assert stored(ops) == []


@pytest.mark.parametrize(
    "content",
    [
        '{"specification_id": "spec-1", "specification_id": "spec-2", '
        '"specification_version": 1, "split_role": "validation"}',
        '{"specification_id": "spec-1", "specification_version": NaN, "split_role": "validation"}',
        '{"specification_id": "spec-1", "specification_version": Infinity, "split_role": "x"}',
        "not json",
        b'{"specification_id": "\xff", "specification_version": 1, "split_role": "validation"}',
        "",
    ],
    ids=["duplicate-key", "nan", "infinity", "not-json", "invalid-utf8", "empty"],
)
def test_malformed_json_is_invalid(api: TestClient, ops: ResearchOps, content: Any) -> None:
    ops.specification("spec-1")
    refused(post(api, content=content), 422, "invalid_request")
    assert stored(ops) == []


def test_the_body_bound_is_4096_bytes(api: TestClient, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    text = json.dumps(BODY)
    at_bound = text + " " * (4096 - len(text))
    assert post(api, content=at_bound).status_code == 202
    over = text + " " * (4097 - len(text))
    refused(post(api, content=over, key="key-over-bound-0001"), 413, "request_too_large")
    refused(post(api, content="x" * 100_000, key="key-over-bound-0002"), 413, "request_too_large")


@pytest.mark.parametrize(
    "value", ["application/json", "application/json; charset=utf-8",
              "Application/JSON; Charset=UTF-8", 'application/json; charset="utf-8"',
              "application/json;charset=utf8"],
)
def test_json_media_types_are_accepted(api: TestClient, ops: ResearchOps, value: str) -> None:
    ops.specification("spec-1")
    assert post(api, headers={"content-type": value}).status_code == 202


@pytest.mark.parametrize(
    "value", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data",
              "application/json-patch+json", "application/json; charset=latin-1",
              "application/json; charset=utf-16", "application/json; boundary=x",
              "application/jsonx", "application/json; charset"],
)
def test_other_media_types_are_unsupported(api: TestClient, ops: ResearchOps, value: str) -> None:
    ops.specification("spec-1")
    refused(post(api, headers={"content-type": value}), 415, "unsupported_media_type")


def test_a_missing_media_type_is_unsupported(api: TestClient, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    response = api.post(PATH, content=json.dumps(BODY).encode(),
                        headers={"idempotency-key": KEY})
    refused(response, 415, "unsupported_media_type")


@pytest.mark.parametrize(
    "key", [None, "k" * 15, "k" * 65, "key with spaces!!", "key.with.dots.0000",
            "key/slash/000000000", "ключ-0123456789abcd"],
    ids=["missing", "15", "65", "space", "dot", "slash", "non-ascii"],
)
def test_invalid_idempotency_keys_are_refused(
    api: TestClient, ops: ResearchOps, key: str | None
) -> None:
    ops.specification("spec-1")
    if key is not None and not key.isascii():
        response = api.post(PATH, content=json.dumps(BODY).encode(), headers=[
            ("content-type", "application/json"), ("idempotency-key", key.encode("utf-8")),
        ])
    else:
        response = post(api, key=key)
    refused(response, 422, "invalid_idempotency_key")


def test_a_uuid_and_the_bounds_are_valid_keys(api: TestClient, ops: ResearchOps) -> None:
    for index in range(3):
        ops.specification(f"spec-{index}")
    for index, key in enumerate((str(uuid.uuid4()), "k" * 16, "K_-" + "9" * 61)):
        assert post(api, dict(BODY, specification_id=f"spec-{index}"), key=key).status_code == 202


def test_two_idempotency_key_headers_are_refused(api: TestClient, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    response = api.post(PATH, content=json.dumps(BODY), headers=[
        ("content-type", "application/json"),
        ("idempotency-key", KEY), ("idempotency-key", "key-second-00000001"),
    ])
    refused(response, 422, "invalid_idempotency_key")


# --------------------------------------------------------------------------
# 5. The local trust boundary
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host", ["localhost", "localhost:8000", "127.0.0.1", "127.0.0.1:8000", "[::1]",
             "[::1]:8000", "LOCALHOST:65535", "127.0.0.1:1"],
)
def test_loopback_hosts_are_accepted(api: TestClient, ops: ResearchOps, host: str) -> None:
    ops.specification("spec-1")
    assert post(api, headers={"host": host}).status_code == 202


@pytest.mark.parametrize(
    "host",
    ["evil.example", "127.0.0.1.evil.example", "localhost.evil", "user@127.0.0.1",
     "127.0.0.1@evil.example", "127.0.0.1:0", "127.0.0.1:65536", "127.0.0.1:99999",
     "127.0.0.1:080", "127.0.0.1:", "127.0.0.1:abc", "127.0.0.1:80:80", "[::1", "::1",
     "[::1]x", "[0:0:0:0:0:0:0:1]", "127.0.0.2", "0.0.0.0", "", "testserver",
     "localhost/path", " localhost"],
)
def test_other_hosts_are_refused(api: TestClient, ops: ResearchOps, host: str) -> None:
    """Sent as raw ASGI so the exact Host bytes arrive; an HTTP client would
    refuse to build some of these (an unclosed ``[::1``) before sending."""
    ops.specification("spec-1")
    status, body = raw_post(api.app, [
        (b"host", host.encode("latin-1")), (b"content-type", b"application/json"),
        (b"idempotency-key", KEY.encode()),
    ], json.dumps(BODY).encode())
    assert (status, body["reason"]) == (403, "host_not_allowed"), (status, body)
    assert stored(ops) == []


def test_same_origin_is_accepted_and_absent_origin_allowed(
    api: TestClient, ops: ResearchOps
) -> None:
    for index in range(3):
        ops.specification(f"spec-{index}")
    assert post(api, dict(BODY, specification_id="spec-0"),
                headers={"origin": LOCAL}).status_code == 202
    assert post(api, dict(BODY, specification_id="spec-1"), key="key-no-origin-0001",
                headers={"host": "localhost", "origin": "http://localhost"}).status_code == 202
    assert post(api, dict(BODY, specification_id="spec-2"), key="key-no-origin-0002",
                headers={"sec-fetch-site": "same-origin"}).status_code == 202


@pytest.mark.parametrize(
    "origin",
    ["http://evil.example", "http://127.0.0.1:5173", "http://localhost:8000",
     "https://127.0.0.1:8000", "null", "http://127.0.0.1:8000/", "127.0.0.1:8000",
     "http://user@127.0.0.1:8000", "http://127.0.0.1:8000.evil.example", "file://", ""],
)
def test_other_origins_are_refused(api: TestClient, ops: ResearchOps, origin: str) -> None:
    ops.specification("spec-1")
    refused(post(api, headers={"origin": origin}), 403, "origin_not_allowed")
    assert stored(ops) == []


def test_cross_site_fetch_metadata_is_refused(api: TestClient, ops: ResearchOps) -> None:
    ops.specification("spec-1")
    refused(post(api, headers={"sec-fetch-site": "cross-site"}), 403, "origin_not_allowed")


def _fetch_site_post(api: TestClient, values: list[bytes]) -> tuple[int, Any]:
    """Raw ASGI, so each Sec-Fetch-Site header arrives separately and unmerged."""
    headers = [(b"host", b"127.0.0.1:8000"), (b"content-type", b"application/json"),
               (b"idempotency-key", KEY.encode())]
    headers += [(b"sec-fetch-site", value) for value in values]
    return raw_post(api.app, headers, json.dumps(BODY).encode())


@pytest.mark.parametrize(
    "values",
    [[], [b"same-origin"], [b"same-site"], [b"none"], [b"SAME-ORIGIN"], [b" same-origin "]],
    ids=["absent", "same-origin", "same-site", "none", "upper-case", "padded"],
)
def test_one_non_cross_site_fetch_metadata_value_is_allowed(
    api: TestClient, ops: ResearchOps, values: list[bytes]
) -> None:
    ops.specification("spec-1")
    status, body = _fetch_site_post(api, values)
    assert status == 202, body


@pytest.mark.parametrize(
    "values",
    [
        [b"cross-site"], [b"Cross-Site"], [b" cross-site "],
        # Astra's three reproductions (P7S5B1B-02): no cross-site value at all.
        [b"same-origin", b"same-origin"],
        [b"same-origin", b"none"],
        [b"same-origin, cross-site", b"none"],
        # Already refused before the fix; must stay refused.
        [b"same-origin", b"cross-site"],
        [b"cross-site", b"same-origin"],
        [b"none", b"none"],
        [b"same-site", b"same-origin"],
        [b"", b""],
        [b"", b"same-origin"],
        [b"same-origin", b"same-origin", b"same-origin"],
    ],
    ids=["cross-site", "cross-site-case", "cross-site-padded",
         "astra-a-same-origin-twice", "astra-b-same-origin-none",
         "astra-c-list-then-none", "allowed-then-cross", "cross-then-allowed",
         "none-twice", "same-site-same-origin", "empty-twice", "empty-and-allowed",
         "three-headers"],
)
def test_cross_site_or_any_duplicate_fetch_metadata_is_refused(
    api: TestClient, ops: ResearchOps, values: list[bytes]
) -> None:
    """Any Sec-Fetch-Site header count above one fails closed (P7S5B1B-02)."""
    ops.specification("spec-1")
    before = {model.__tablename__: count(ops, model) for model in SIDE_EFFECT_TABLES}
    status, body = _fetch_site_post(api, values)
    assert (status, body["reason"]) == (403, "origin_not_allowed"), body
    assert stored(ops) == []
    assert {model.__tablename__: count(ops, model) for model in SIDE_EFFECT_TABLES} == before


def _raw_fetch_site_post(api: TestClient,
                         pairs: list[tuple[bytes, bytes]]) -> tuple[int, Any]:
    """Raw ASGI with the Sec-Fetch-Site header *names* exactly as given."""
    headers = [(b"host", b"127.0.0.1:8000"), (b"content-type", b"application/json"),
               (b"idempotency-key", KEY.encode()), *pairs]
    return raw_post(api.app, headers, json.dumps(BODY).encode())


#: Header-name casings for a duplicate pair (P7S5B1B-02, case-insensitive).
NAME_PAIRS = {
    "lower+lower": (b"sec-fetch-site", b"sec-fetch-site"),
    "title+title": (b"Sec-Fetch-Site", b"Sec-Fetch-Site"),
    "upper+upper": (b"SEC-FETCH-SITE", b"SEC-FETCH-SITE"),
    "lower+mixed": (b"sec-fetch-site", b"SeC-FeTcH-SiTe"),
    "mixed+upper": (b"SeC-FeTcH-SiTe", b"SEC-FETCH-SITE"),
    "title+lower": (b"Sec-Fetch-Site", b"sec-fetch-site"),
}
VALUE_PAIRS = {
    "same-origin+same-origin": (b"same-origin", b"same-origin"),
    "same-origin+none": (b"same-origin", b"none"),
    "none+none": (b"none", b"none"),
    "same-site+same-origin": (b"same-site", b"same-origin"),
    "allowed+cross-site": (b"same-origin", b"cross-site"),
    "cross-site+allowed": (b"cross-site", b"same-origin"),
    "empty+empty": (b"", b""),
}


@pytest.mark.parametrize(
    "pairs",
    [
        # Astra's three remaining reproductions.
        [(b"Sec-Fetch-Site", b"same-origin"), (b"Sec-Fetch-Site", b"none")],
        [(b"sec-fetch-site", b"same-origin"), (b"SeC-FeTcH-SiTe", b"none")],
        [(b"SEC-FETCH-SITE", b"same-origin"), (b"SEC-FETCH-SITE", b"none")],
        # Three instances, three casings.
        [(b"sec-fetch-site", b"same-origin"), (b"Sec-Fetch-Site", b"same-origin"),
         (b"SEC-FETCH-SITE", b"same-origin")],
    ],
    ids=["astra-a-title", "astra-b-mixed", "astra-c-upper", "three-casings"],
)
def test_duplicate_fetch_metadata_is_refused_whatever_the_name_casing(
    api: TestClient, ops: ResearchOps, pairs: list[tuple[bytes, bytes]]
) -> None:
    ops.specification("spec-1")
    before = {model.__tablename__: count(ops, model) for model in SIDE_EFFECT_TABLES}
    status, body = _raw_fetch_site_post(api, pairs)
    assert (status, body["reason"]) == (403, "origin_not_allowed"), body
    assert stored(ops) == []
    assert {model.__tablename__: count(ops, model) for model in SIDE_EFFECT_TABLES} == before


@pytest.mark.parametrize("names", list(NAME_PAIRS.values()), ids=list(NAME_PAIRS))
@pytest.mark.parametrize("values", list(VALUE_PAIRS.values()), ids=list(VALUE_PAIRS))
def test_every_cased_duplicate_pair_is_refused(
    api: TestClient, ops: ResearchOps, names: tuple[bytes, bytes], values: tuple[bytes, bytes]
) -> None:
    ops.specification("spec-1")
    status, body = _raw_fetch_site_post(api, list(zip(names, values, strict=True)))
    assert (status, body["reason"]) == (403, "origin_not_allowed"), body
    assert stored(ops) == []


@pytest.mark.parametrize("name", [b"sec-fetch-site", b"Sec-Fetch-Site", b"SEC-FETCH-SITE",
                                  b"SeC-FeTcH-SiTe"])
@pytest.mark.parametrize(
    "value,allowed",
    [(b"same-origin", True), (b"same-site", True), (b"none", True), (b"cross-site", False),
     (b"CROSS-SITE", False)],
)
def test_one_fetch_metadata_header_is_judged_the_same_whatever_its_name_casing(
    api: TestClient, ops: ResearchOps, name: bytes, value: bytes, allowed: bool
) -> None:
    ops.specification("spec-1")
    status, body = _raw_fetch_site_post(api, [(name, value)])
    if allowed:
        assert status == 202, body
    else:
        assert (status, body["reason"]) == (403, "origin_not_allowed"), body
        assert stored(ops) == []


def test_the_trust_checks_come_before_everything_else(api: TestClient, db_engine: None) -> None:
    """A foreign caller learns nothing about the body, the key or the flag."""
    response = api.post(PATH, content="garbage", headers={"host": "evil.example"})
    refused(response, 403, "host_not_allowed")
    response = api.post(PATH, content="garbage", headers={"origin": "http://evil.example"})
    refused(response, 403, "origin_not_allowed")


# --------------------------------------------------------------------------
# 6. Refusals and failures are sanitised
# --------------------------------------------------------------------------


def test_refusal_bodies_carry_no_internal_value(api: TestClient, ops: ResearchOps) -> None:
    spec = ops.specification("spec-1")
    existing, _ = ops.request_in_state(spec, "queued", idempotency_key="key-existing-000001")
    texts = [
        post(api).text,  # run_already_pending
        post(api, dict(BODY, split_role="development"), key="key-existing-000001").text,
    ]
    for text in texts:
        for needle in (existing.idempotency_key, existing.request_fingerprint,
                       existing.logical_job_key, "SELECT", "research_run_requests"):
            assert needle not in text, needle


def test_a_database_outage_before_commit_is_503_and_writes_nothing(
    make_client, ops: ResearchOps, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops.specification("spec-1")

    def outage(**_kwargs: Any) -> None:
        raise OperationalError("INSERT INTO secret_table", {}, Exception("password=hunter2"))

    monkeypatch.setattr(writes, "manual_research_identity", outage)
    with make_client() as client:
        response = post(client, headers={"x-request-id": "trace-5b1b"})
    assert response.status_code == 503
    assert response.json() == {"detail": "dependency unavailable", "request_id": "trace-5b1b"}
    assert response.headers["x-request-id"] == "trace-5b1b"
    for needle in ("secret_table", "hunter2", "INSERT", "password"):
        assert needle not in response.text
    assert stored(ops) == []


def test_any_other_database_error_is_the_sanitised_500(
    make_client, ops: ResearchOps, monkeypatch: pytest.MonkeyPatch
) -> None:
    ops.specification("spec-1")

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise ProgrammingError("SELECT secret_column", {}, Exception("dbhost.internal"))

    monkeypatch.setattr(writes, "active_request_condition", broken)
    with make_client(raise_server_exceptions=False) as client:
        response = post(client, headers={"x-request-id": "trace-5b1b-500"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error", "request_id": "trace-5b1b-500"}
    assert "secret_column" not in response.text and "dbhost" not in response.text
    assert stored(ops) == []


# --------------------------------------------------------------------------
# 7. The method boundary
# --------------------------------------------------------------------------


def test_this_is_the_only_mutation_in_the_application(api: TestClient) -> None:
    mutations = sorted(
        (route.path, method)
        for route in iter_route_contexts(api.app.routes)
        for method in (getattr(route, "methods", None) or ())
        if method not in {"GET", "HEAD"}
    )
    assert mutations == [(PATH, "POST")]
    paths = api.get("/openapi.json").json()["paths"]
    operations = sorted((path, verb) for path, ops_ in paths.items() for verb in ops_)
    assert [entry for entry in operations if entry[1] != "get"] == [(PATH, "post")]
    assert set(paths[PATH]) == {"post"}


@pytest.mark.parametrize("method", ["get", "put", "patch", "delete"])
def test_the_action_accepts_no_other_method(api: TestClient, method: str) -> None:
    assert getattr(api, method)(PATH).status_code == 405


def test_the_openapi_contract_is_closed(api: TestClient) -> None:
    spec = api.get("/openapi.json").json()
    operation = spec["paths"][PATH]["post"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert set(schema["properties"]) == {"specification_id", "specification_version",
                                         "split_role"}
    assert schema["additionalProperties"] is False
    assert schema["properties"]["split_role"]["enum"] == ["development", "validation"]
    assert {"202", "200", "403", "409", "413", "415", "422"} <= set(operation["responses"])
    refusal = spec["components"]["schemas"]["ActionRefusal"]
    assert set(refusal["properties"]) == {"reason", "detail", "run_request_id"}
    assert refusal["additionalProperties"] is False
    assert set(refusal["properties"]["reason"]["enum"]) == {
        "host_not_allowed", "origin_not_allowed", "actions_disabled", "unsupported_media_type",
        "invalid_idempotency_key", "request_too_large", "invalid_request",
        "unknown_specification", "specification_not_runnable", "idempotency_key_reused",
        "run_already_pending", "queue_full",
    }
