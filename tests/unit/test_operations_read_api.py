"""Phase 7 step 2B: the operational read API (docs/phase-7.md, design 2A rev 2).

Four GET endpoints over persisted Phase 5/6 rows. What is asserted here:

* order is newest first, pages are keyset pages, and a row inserted while a
  reader is paging can neither repeat nor hide an older row;
* every cursor the API did not issue for *this* endpoint is refused;
* stage state follows the approved priority, with counts for mixed stages;
* a group is exact ``scheduled_for`` equality, and its reports come only from
  its own SUCCEEDED ``build_report`` attempts - never "the newest report";
* report summaries are bounded, never select the payload, and say 0/null for
  a report made outside the scheduler;
* delivery ``UNKNOWN`` is preserved and a confirmation takes precedence;
* nothing planted in a recipient, a ``detail``, a payload or a citation
  reaches a response, and the typed projections expose exactly their fields;
* each endpoint runs a fixed number of statements whatever the page size;
* the routers are GET-only and import nothing from Phase 6.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import event

import app.database.session as session_module
from app.config import Settings
from app.database import operations_read as reads
from app.database.identity import canonical_utc, recipient_key
from app.database.models import JobAttempt
from tests.import_graph import build_import_graph, descendants_of, find_path
from tests.operations_support import (
    RECIPIENT_NAME,
    T0,
    Ops,
    all_sentinels,
    fire,
    populate_everything,
    populate_many,
)

ENDPOINTS = {
    "attempts": "/operations/attempts",
    "scheduled-groups": "/operations/scheduled-groups",
    "report-summaries": "/research/report-summaries",
    "deliveries": "/operations/deliveries",
}


# --------------------------------------------------------------------------
# fixtures and helpers
# --------------------------------------------------------------------------


@pytest.fixture
def ops(test_settings: Settings, db_engine: None) -> Iterator[Ops]:
    session = session_module.get_session_factory(test_settings)()
    try:
        yield Ops(session)
    finally:
        session.close()


@pytest.fixture
def statements(test_settings: Settings, db_engine: None) -> Iterator[list[str]]:
    """Every SQL statement the test database executes, in order."""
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


def refused(client: TestClient, path: str, reason: str, **params: Any) -> None:
    response = client.get(path, params=params)
    assert response.status_code == 422, response.text
    body = response.json()
    assert set(body) == {"reason", "detail"}, response.text
    assert body["reason"] == reason, response.text


def walk(client: TestClient, path: str, **params: Any) -> list[dict[str, Any]]:
    """Every item, following next_cursor to the end."""
    items: list[dict[str, Any]] = []
    cursor = None
    for _ in range(100):
        query = dict(params)
        if cursor:
            query["cursor"] = cursor
        page = get(client, path, **query)
        items.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return items
    raise AssertionError("pagination did not terminate")


def raw_cursor(body: Any) -> str:
    text = json.dumps(body, separators=(",", ":"))
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def keys_in(value: Any) -> set[str]:
    """Every object key anywhere in a JSON value."""
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in keys_in(item)}
    if isinstance(value, list):
        return {key for item in value for key in keys_in(item)}
    return set()


def make_attempts(ops: Ops, count: int, *, start: int = 0) -> list[str]:
    ids = []
    for index in range(start, start + count):
        job = ops.job("collect_market_data", fire(index))
        ids.append(ops.attempt(job, "SUCCEEDED").job_attempt_id)
    return ids


# --------------------------------------------------------------------------
# 1. attempts: order, paging, filters
# --------------------------------------------------------------------------


def test_attempts_are_newest_first_by_insertion(client: TestClient, ops: Ops) -> None:
    ids = make_attempts(ops, 4)
    page = get(client, ENDPOINTS["attempts"])
    assert [item["job_attempt_id"] for item in page["items"]] == list(reversed(ids))
    assert page["next_cursor"] is None and page["limit"] == 50


def test_attempts_keyset_pages_cover_every_row_once(client: TestClient, ops: Ops) -> None:
    ids = make_attempts(ops, 5)
    items = walk(client, ENDPOINTS["attempts"], limit=2)
    assert [item["job_attempt_id"] for item in items] == list(reversed(ids))


def test_attempts_inserted_while_paging_neither_repeat_nor_hide_rows(
    client: TestClient, ops: Ops
) -> None:
    ids = make_attempts(ops, 5)
    first = get(client, ENDPOINTS["attempts"], limit=2)
    newer = make_attempts(ops, 3, start=100)  # lands *before* the cursor in newest-first order
    rest = walk(client, ENDPOINTS["attempts"], limit=2, cursor=first["next_cursor"])
    seen = [item["job_attempt_id"] for item in first["items"] + rest]
    assert seen == list(reversed(ids))
    assert not set(newer) & set(seen)
    # A fresh read starts with them.
    assert get(client, ENDPOINTS["attempts"], limit=3)["items"][0]["job_attempt_id"] == newer[-1]


def test_attempt_filters_are_repeatable_and_exact(client: TestClient, ops: Ops) -> None:
    collect = ops.job("collect_market_data", fire(0))
    research = ops.job("run_research", fire(0))
    report = ops.job("build_report", fire(0))
    failed = ops.attempt(collect, "FAILED")
    skipped = ops.attempt(research, "SKIPPED")
    ops.attempt(report, "SUCCEEDED", report_id=ops.report())
    running = ops.attempt(ops.job("deliver_report", fire(0)), "RUNNING")

    page = get(client, ENDPOINTS["attempts"], status=["FAILED", "SKIPPED"])
    assert [item["job_attempt_id"] for item in page["items"]] == [
        skipped.job_attempt_id, failed.job_attempt_id
    ]
    assert {item["error_class"] for item in page["items"]} == {
        "unhandled_error", "no_qualifying_evidence"
    }
    page = get(client, ENDPOINTS["attempts"], job_type="deliver_report")
    assert [item["job_attempt_id"] for item in page["items"]] == [running.job_attempt_id]
    assert page["items"][0]["finished_at"] is None and page["items"][0]["error_class"] is None
    page = get(client, ENDPOINTS["attempts"], job_type=["run_research"], status="FAILED")
    assert page["items"] == []


def test_attempt_rows_carry_the_approved_fields_only(client: TestClient, ops: Ops) -> None:
    report_id = ops.report()
    job = ops.job("build_report", fire(0))
    ops.attempt(job, "SUCCEEDED", report_id=report_id)
    item = get(client, ENDPOINTS["attempts"])["items"][0]
    assert set(item) == {
        "job_attempt_id", "scheduled_job_id", "job_type", "scheduled_for", "attempt", "status",
        "error_class", "started_at", "finished_at", "report_id", "correlation_id",
        # Phase 7 step 5B1a: derived provenance (approved addition).
        "trigger", "run_request_id",
    }
    assert item["report_id"] == report_id and item["attempt"] == 1
    assert item["trigger"] == "scheduled" and item["run_request_id"] is None


MAXIMUM = {
    "attempts": reads.LIST_MAX_LIMIT,
    "scheduled-groups": reads.GROUPS_MAX_LIMIT,
    "report-summaries": reads.LIST_MAX_LIMIT,
    "deliveries": reads.LIST_MAX_LIMIT,
}
FULLWIDTH_FIVE = chr(0xFF15)  # isdigit() is true for it; it is not an ASCII integer


def _invalid_limits(endpoint: str) -> dict[str, list[str]]:
    """Every malformed or out-of-range form, as raw query values."""
    return {
        "zero": ["0"],
        "negative": ["-1"],
        "above maximum": [str(MAXIMUM[endpoint] + 1)],
        "far above maximum": ["99999999999999999999"],
        "word": ["abc"],
        "decimal": ["1.5"],
        "exponent": ["1e2"],
        "empty": [""],
        "padded": [" 5"],
        "plus sign": ["+5"],
        "lone minus": ["-"],
        "non-ascii digit": [FULLWIDTH_FIVE],
        "repeated": ["5", "6"],
        "repeated identical": ["5", "5"],
    }


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_every_invalid_limit_gets_the_invalid_limit_shape(
    client: TestClient, db_engine: None, endpoint: str
) -> None:
    for name, values in _invalid_limits(endpoint).items():
        response = client.get(ENDPOINTS[endpoint], params=[("limit", value) for value in values])
        assert response.status_code == 422, (name, response.text)
        body = response.json()
        assert set(body) == {"reason", "detail"}, (name, body)
        assert body["reason"] == "invalid_limit", (name, body)
        assert isinstance(body["detail"], str) and body["detail"], name


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_valid_limits_at_both_bounds_are_applied(
    client: TestClient, db_engine: None, endpoint: str
) -> None:
    assert get(client, ENDPOINTS[endpoint], limit="1")["limit"] == 1
    top = MAXIMUM[endpoint]
    assert get(client, ENDPOINTS[endpoint], limit=str(top))["limit"] == top


EXACT_REFUSALS = {
    "attempts": {
        "limit": ("limit=abc", {"reason": "invalid_limit",
                                "detail": "limit must be a single integer between 1 and 200"}),
        "cursor": ("cursor=abc", {"reason": "invalid_cursor",
                                  "detail": "the cursor is malformed"}),
        "filter": ("status=NOPE", {"reason": "invalid_filter",
                                   "detail": "status must be one of RUNNING, SUCCEEDED, "
                                             "FAILED, SKIPPED"}),
    },
    "scheduled-groups": {
        "limit": ("limit=abc", {"reason": "invalid_limit",
                                "detail": "limit must be a single integer between 1 and 50"}),
        "cursor": ("cursor=abc", {"reason": "invalid_cursor",
                                  "detail": "the cursor is malformed"}),
    },
    "report-summaries": {
        "limit": ("limit=abc", {"reason": "invalid_limit",
                                "detail": "limit must be a single integer between 1 and 200"}),
        "cursor": ("cursor=abc", {"reason": "invalid_cursor",
                                  "detail": "the cursor is malformed"}),
        "filter": ("report_kind=NOPE", {"reason": "invalid_filter",
                                        "detail": "report_kind must be one of "
                                                  "walk_forward_summary, selection_ranking, "
                                                  "suitability, provenance"}),
    },
    "deliveries": {
        "limit": ("limit=abc", {"reason": "invalid_limit",
                                "detail": "limit must be a single integer between 1 and 200"}),
        "cursor": ("cursor=abc", {"reason": "invalid_cursor",
                                  "detail": "the cursor is malformed"}),
        "filter": ("channel=email", {"reason": "invalid_filter",
                                     "detail": "channel must be one of telegram"}),
    },
}


@pytest.mark.parametrize(
    ("endpoint", "kind"),
    [(endpoint, kind) for endpoint, kinds in EXACT_REFUSALS.items() for kind in kinds],
)
def test_refusals_are_the_exact_top_level_body(
    client: TestClient, db_engine: None, endpoint: str, kind: str
) -> None:
    """The approved contract: 422 and exactly {"reason", "detail"} - not nested."""
    query, expected = EXACT_REFUSALS[endpoint][kind]
    response = client.get(f"{ENDPOINTS[endpoint]}?{query}")
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/json"
    assert response.json() == expected


def test_scheduled_groups_has_no_filter_to_refuse(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    names = {p["name"] for p in spec["paths"][ENDPOINTS["scheduled-groups"]]["get"]["parameters"]}
    assert names == {"limit", "cursor"}


def test_openapi_documents_the_refusal_body_for_422(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    schema = spec["components"]["schemas"]["OperationsErrorView"]
    assert set(schema["properties"]) == {"reason", "detail"}
    assert schema["properties"]["reason"]["enum"] == [
        "invalid_limit", "invalid_cursor", "invalid_filter"
    ]
    assert schema.get("additionalProperties") is False
    for path in ENDPOINTS.values():
        unprocessable = spec["paths"][path]["get"]["responses"]["422"]
        assert unprocessable["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/OperationsErrorView"
        }, path


def test_existing_research_routes_keep_framework_validation(
    client: TestClient, db_engine: None
) -> None:
    """The local limit handling must not leak into the Phase 5 routes."""
    response = client.get("/research/reports", params={"limit": "abc"})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)  # FastAPI's own shape
    # And an existing route's own refusal keeps its HTTPException wrapper.
    missing = client.get("/research/reports/no-such-report")
    assert missing.status_code == 404
    assert missing.json() == {"detail": {"reason": "report_absent", "detail": "no such report"}}


def test_openapi_documents_limit_as_a_bounded_integer(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    for endpoint, path in ENDPOINTS.items():
        (parameter,) = [p for p in spec["paths"][path]["get"]["parameters"]
                        if p["name"] == "limit"]
        schema = parameter["schema"]
        assert schema["type"] == "integer", (path, schema)
        assert schema["minimum"] == 1 and schema["maximum"] == MAXIMUM[endpoint], (path, schema)


def test_the_default_limits_are_applied(client: TestClient, db_engine: None) -> None:
    assert get(client, ENDPOINTS["attempts"])["limit"] == 50
    assert get(client, ENDPOINTS["report-summaries"])["limit"] == 50
    assert get(client, ENDPOINTS["deliveries"])["limit"] == 50
    assert get(client, ENDPOINTS["scheduled-groups"])["limit"] == 10


@pytest.mark.parametrize(
    ("path", "params"),
    [
        (ENDPOINTS["attempts"], {"status": "PENDING"}),
        (ENDPOINTS["attempts"], {"status": ["FAILED", "failed"]}),
        (ENDPOINTS["attempts"], {"job_type": "collect"}),
        (ENDPOINTS["report-summaries"], {"report_kind": "summary"}),
        (ENDPOINTS["deliveries"], {"channel": "email"}),
        (ENDPOINTS["deliveries"], {"report_id": "x" * 37}),
    ],
)
def test_values_outside_the_vocabularies_are_refused(
    client: TestClient, db_engine: None, path, params
) -> None:
    refused(client, path, "invalid_filter", **params)


# --------------------------------------------------------------------------
# 2. cursors
# --------------------------------------------------------------------------


GOOD_KEYS = {
    "attempts": [1],
    "scheduled-groups": [canonical_utc(T0)],
    "report-summaries": [canonical_utc(T0), 1],
    "deliveries": [1],
}


def _bad_cursors(endpoint: str) -> dict[str, str]:
    key = GOOD_KEYS[endpoint]
    other = "deliveries" if endpoint != "deliveries" else "attempts"
    wrong_type = [str(part) if isinstance(part, int) else 7 for part in key]
    return {
        "not base64": "!!!not-a-cursor!!!",
        "empty": "",
        "base64 of non-json": base64.urlsafe_b64encode(b"\xff\xfe").decode().rstrip("="),
        "json array": raw_cursor([1, 2]),
        "missing key": raw_cursor({"v": 1, "e": endpoint}),
        "extra field": raw_cursor({"v": 1, "e": endpoint, "k": key, "x": 1}),
        "version 2": raw_cursor({"v": 2, "e": endpoint, "k": key}),
        "version true": raw_cursor({"v": True, "e": endpoint, "k": key}),
        "version string": raw_cursor({"v": "1", "e": endpoint, "k": key}),
        "other endpoint": raw_cursor({"v": 1, "e": other, "k": GOOD_KEYS[other]}),
        "too short": raw_cursor({"v": 1, "e": endpoint, "k": key[:-1]}),
        "too long": raw_cursor({"v": 1, "e": endpoint, "k": [*key, 1]}),
        "key not a list": raw_cursor({"v": 1, "e": endpoint, "k": key[0]}),
        "wrong types": raw_cursor({"v": 1, "e": endpoint, "k": wrong_type}),
        "oversized": "A" * (reads.MAX_CURSOR_LENGTH + 1),
    }


def _bad_values(endpoint: str) -> dict[str, str]:
    """Right shape, wrong values: booleans, non-positive ids, non-canonical instants."""
    if endpoint in ("attempts", "deliveries"):
        return {
            "bool id": raw_cursor({"v": 1, "e": endpoint, "k": [True]}),
            "zero id": raw_cursor({"v": 1, "e": endpoint, "k": [0]}),
            "negative id": raw_cursor({"v": 1, "e": endpoint, "k": [-5]}),
            "float id": raw_cursor({"v": 1, "e": endpoint, "k": [1.5]}),
        }
    tail = [1] if endpoint == "report-summaries" else []
    return {
        "Z spelling": raw_cursor({"v": 1, "e": endpoint, "k": ["2026-10-01T00:00:00Z", *tail]}),
        "naive": raw_cursor({"v": 1, "e": endpoint, "k": ["2026-10-01T00:00:00", *tail]}),
        "other zone": raw_cursor(
            {"v": 1, "e": endpoint, "k": ["2026-10-01T03:00:00+03:00", *tail]}
        ),
        "not a date": raw_cursor({"v": 1, "e": endpoint, "k": ["yesterday", *tail]}),
    }


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_cursors_not_issued_for_this_endpoint_are_refused(
    client: TestClient, db_engine: None, endpoint: str
) -> None:
    for name, cursor in {**_bad_cursors(endpoint), **_bad_values(endpoint)}.items():
        response = client.get(ENDPOINTS[endpoint], params={"cursor": cursor})
        assert response.status_code == 422, (name, response.text)
        assert response.json()["reason"] == "invalid_cursor", name


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_a_well_formed_cursor_is_accepted(
    client: TestClient, db_engine: None, endpoint: str
) -> None:
    cursor = raw_cursor({"v": 1, "e": endpoint, "k": GOOD_KEYS[endpoint]})
    assert get(client, ENDPOINTS[endpoint], cursor=cursor)["items"] == []


def test_a_real_cursor_from_one_endpoint_is_refused_by_another(
    client: TestClient, ops: Ops
) -> None:
    make_attempts(ops, 3)
    cursor = get(client, ENDPOINTS["attempts"], limit=1)["next_cursor"]
    assert cursor is not None
    refused(client, ENDPOINTS["deliveries"], "invalid_cursor", cursor=cursor)
    refused(client, ENDPOINTS["scheduled-groups"], "invalid_cursor", cursor=cursor)


def test_cursor_encoding_round_trips() -> None:
    token = reads.encode_cursor(reads.ENDPOINT_REPORT_SUMMARIES, [T0, 42])
    assert reads.decode_cursor(reads.ENDPOINT_REPORT_SUMMARIES, token) == (T0, 42)
    assert reads.decode_cursor(reads.ENDPOINT_ATTEMPTS, None) is None


# --------------------------------------------------------------------------
# 2b. Astra remediation: P7S2B-01..04 (input boundary, never a 500)
# --------------------------------------------------------------------------

#: Astra's exact P7S2B-01 probe: four "!" before the valid attempts cursor.
ASTRA_BANG_CURSOR = "!!!!eyJ2IjoxLCJlIjoiYXR0ZW1wdHMiLCJrIjpbMV19"
#: Astra's exact P7S2B-02 key: a day before year 1 once converted to UTC.
ASTRA_OVERFLOW_INSTANT = "0001-01-01T00:00:00+23:00"
NOT_BASE64 = {"reason": "invalid_cursor", "detail": "the cursor is not URL-safe Base64"}
NOT_CANONICAL = {"reason": "invalid_cursor",
                 "detail": "the cursor's key is not a canonical UTC instant"}
OUT_OF_RANGE = {"reason": "invalid_cursor", "detail": "the cursor's key is out of range"}
NUL = chr(0)


def _valid_token(endpoint: str) -> str:
    return raw_cursor({"v": 1, "e": endpoint, "k": GOOD_KEYS[endpoint]})


def test_astras_bang_cursor_decodes_to_a_valid_attempts_cursor_without_the_bangs() -> None:
    """Guards the guard: without the prefix the probe value is a cursor we accept."""
    assert ASTRA_BANG_CURSOR[4:] == raw_cursor({"v": 1, "e": "attempts", "k": [1]})
    assert reads.decode_cursor(reads.ENDPOINT_ATTEMPTS, ASTRA_BANG_CURSOR[4:]) == (1,)


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_non_alphabet_characters_are_refused_not_discarded(
    client: TestClient, db_engine: None, endpoint: str
) -> None:
    token = _valid_token(endpoint)
    variants = {
        "astra bang prefix": "!!!!" + token,
        "bang suffix": token + "!!!!",
        "inner space": token[:4] + " " + token[4:],
        "standard alphabet plus": token[:4] + "+" + token[5:],
        "standard alphabet slash": token[:4] + "/" + token[5:],
        "dot": token[:4] + "." + token[5:],
        "non-ascii letter": token[:4] + chr(0xE9) + token[5:],
        "nul": token[:4] + NUL + token[5:],
    }
    if endpoint == "attempts":
        variants["astra exact"] = ASTRA_BANG_CURSOR
    for name, cursor in variants.items():
        response = client.get(ENDPOINTS[endpoint], params={"cursor": cursor})
        assert response.status_code == 422, (name, response.text)
        assert response.json() == NOT_BASE64, (name, response.text)


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_padding_and_non_canonical_encodings_are_refused(
    client: TestClient, db_engine: None, endpoint: str
) -> None:
    token = _valid_token(endpoint)
    # A final character that differs only in bits the decoder ignores decodes
    # to the same bytes: a second spelling of one cursor, which is refused.
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    unused_bits = len(token) % 4 in (2, 3)
    variants = {
        "one pad": token + "=",
        "two pads": token + "==",
        "three pads": token + "===",
        "pad inside": token[:4] + "=" + token[4:],
        "impossible length": token + "A" * ((1 - len(token)) % 4),
    }
    if unused_bits:
        last = alphabet.index(token[-1])
        variants["non-zero trailing bits"] = token[:-1] + alphabet[last ^ 1]
    for name, cursor in variants.items():
        if cursor == token:
            continue
        response = client.get(ENDPOINTS[endpoint], params={"cursor": cursor})
        assert response.status_code == 422, (name, response.text)
        assert response.json() == NOT_BASE64, (name, response.text)
    # The canonical spelling itself is still accepted.
    assert get(client, ENDPOINTS[endpoint], cursor=token)["items"] == []


@pytest.mark.parametrize("endpoint", ["scheduled-groups", "report-summaries"])
@pytest.mark.parametrize(
    "instant", [ASTRA_OVERFLOW_INSTANT, "9999-12-31T23:59:59-23:59", "0001-01-01T00:00:00+00:01"]
)
def test_instants_outside_datetime_range_are_refused_not_500(
    client: TestClient, db_engine: None, endpoint: str, instant: str
) -> None:
    keys = [instant, 1] if endpoint == "report-summaries" else [instant]
    response = client.get(
        ENDPOINTS[endpoint], params={"cursor": raw_cursor({"v": 1, "e": endpoint, "k": keys})}
    )
    assert response.status_code == 422, response.text
    assert response.json() == NOT_CANONICAL


def test_overflow_instant_is_refused_by_the_parser_itself() -> None:
    for endpoint in (reads.ENDPOINT_GROUPS, reads.ENDPOINT_REPORT_SUMMARIES):
        tail = [1] if endpoint == reads.ENDPOINT_REPORT_SUMMARIES else []
        keys = [ASTRA_OVERFLOW_INSTANT, *tail]
        with pytest.raises(reads.CursorError):
            reads.decode_cursor(endpoint, raw_cursor({"v": 1, "e": endpoint, "k": keys}))


def _id_cursor(endpoint: str, value: int) -> str:
    keys = [canonical_utc(T0), value] if endpoint == "report-summaries" else [value]
    return raw_cursor({"v": 1, "e": endpoint, "k": keys})


def test_the_cursor_id_bound_is_the_id_columns_storage_range() -> None:
    """The keyset ids are sa.Integer(): signed 32-bit on PostgreSQL."""
    from sqlalchemy import Integer

    from app.database.models import AnalysisReport, Delivery, JobAttempt

    assert reads.MAX_CURSOR_ID == 2**31 - 1
    for model in (JobAttempt, Delivery, AnalysisReport):
        assert type(model.__table__.c.id.type) is Integer, model


@pytest.mark.parametrize("endpoint", ["attempts", "deliveries", "report-summaries"])
def test_cursor_ids_are_held_to_the_id_columns_storage_range(
    client: TestClient, ops: Ops, endpoint: str
) -> None:
    populate_many(ops, 2)
    top = get(client, ENDPOINTS[endpoint], cursor=_id_cursor(endpoint, 2**31 - 1))
    assert top["items"] or endpoint == "report-summaries"  # every row is below 2^31-1
    for value in (2**31, 2**63 - 1, 2**63, 2**63 + 1, 2**64, 10**30):
        response = client.get(ENDPOINTS[endpoint], params={"cursor": _id_cursor(endpoint, value)})
        assert response.status_code == 422, (value, response.text)
        assert response.json() == OUT_OF_RANGE, value
    for value in (0, -1, -(2**63)):
        response = client.get(ENDPOINTS[endpoint], params={"cursor": _id_cursor(endpoint, value)})
        assert response.status_code == 422, (value, response.text)
        assert response.json() == OUT_OF_RANGE, value


def test_the_largest_id_cursor_pages_from_the_top(client: TestClient, ops: Ops) -> None:
    ids = make_attempts(ops, 3)
    page = get(client, ENDPOINTS["attempts"], cursor=_id_cursor("attempts", 2**31 - 1))
    assert [item["job_attempt_id"] for item in page["items"]] == list(reversed(ids))


@pytest.mark.parametrize(
    "report_id",
    ["x" + NUL + "y", NUL, "abc" + chr(0x1F), chr(0x7F), "line" + chr(10) + "break", "", "x" * 37],
)
def test_unstorable_report_ids_are_refused_before_sql(
    client: TestClient, db_engine: None, statements: list[str], report_id: str
) -> None:
    statements.clear()
    response = client.get(ENDPOINTS["deliveries"], params={"report_id": report_id})
    assert response.status_code == 422, response.text
    assert response.json() == {
        "reason": "invalid_filter", "detail": "report_id must be a report identifier"
    }
    assert not [sql for sql in statements if "deliveries" in sql.lower()]


def test_a_36_character_report_id_is_still_a_valid_filter(
    client: TestClient, db_engine: None
) -> None:
    assert get(client, ENDPOINTS["deliveries"], report_id="r" * 36)["items"] == []


# --------------------------------------------------------------------------
# 3. scheduled groups: priority, counts, grouping, report selection
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("counts", "state"),
    [
        ({}, "not_scheduled"),
        ({"failed": 1, "running": 1, "no_attempt": 1, "skipped": 1, "succeeded": 1}, "failed"),
        ({"running": 1, "no_attempt": 1, "skipped": 1, "succeeded": 1}, "running"),
        ({"no_attempt": 1, "skipped": 1, "succeeded": 1}, "no_attempt"),
        ({"skipped": 1, "succeeded": 3}, "skipped"),
        ({"succeeded": 2}, "succeeded"),
    ],
)
def test_stage_state_priority(counts: dict[str, int], state: str) -> None:
    full = {"failed": 0, "running": 0, "no_attempt": 0, "skipped": 0, "succeeded": 0, **counts}
    assert reads.stage_state(full) == state


def test_stage_counts_use_each_jobs_latest_attempt() -> None:
    assert reads.stage_counts(["FAILED", "RUNNING", None, "SKIPPED", "SUCCEEDED", None]) == {
        "failed": 1, "running": 1, "no_attempt": 2, "skipped": 1, "succeeded": 1,
    }


def _stage(group: dict[str, Any], name: str) -> dict[str, Any]:
    return next(stage for stage in group["stages"] if stage["stage"] == name)


def test_a_group_shows_mixed_stages_with_their_counts(client: TestClient, ops: Ops) -> None:
    when = fire(0)
    # collection: one success, one skip -> skipped
    ops.attempt(ops.job("collect_market_data", when), "SUCCEEDED")
    ops.attempt(ops.job("collect_market_data", when, {"cadence_seconds": 1, "x": 1}), "SKIPPED")
    # research: running beside failed -> failed wins
    ops.attempt(ops.job("run_research", when), "RUNNING")
    ops.attempt(ops.job("run_research", when, {"specification_id": "spec-2"}), "FAILED")
    # report: a job with no attempt beside a skipped one -> no_attempt
    ops.job("build_report", when)
    ops.attempt(ops.job("build_report", when, {"split_role": "development"}), "SKIPPED")
    # delivery: nothing scheduled

    group = get(client, ENDPOINTS["scheduled-groups"])["items"][0]
    assert [stage["stage"] for stage in group["stages"]] == [
        "collection", "research", "report", "delivery"
    ]
    expected = {
        "collection": ("skipped", {"succeeded": 1, "skipped": 1}),
        "research": ("failed", {"running": 1, "failed": 1}),
        "report": ("no_attempt", {"no_attempt": 1, "skipped": 1}),
        "delivery": ("not_scheduled", {}),
    }
    for name, (state, counts) in expected.items():
        stage = _stage(group, name)
        assert stage["state"] == state, name
        zero = {"failed": 0, "running": 0, "no_attempt": 0, "skipped": 0, "succeeded": 0}
        assert stage["counts"] == {**zero, **counts}, name
        assert len(stage["jobs"]) == sum(counts.values())


def test_running_beats_no_attempt_and_skipped(client: TestClient, ops: Ops) -> None:
    when = fire(0)
    ops.attempt(ops.job("run_research", when), "RUNNING")
    ops.job("run_research", when, {"specification_id": "spec-2"})
    ops.attempt(ops.job("run_research", when, {"specification_id": "spec-3"}), "SKIPPED")
    group = get(client, ENDPOINTS["scheduled-groups"])["items"][0]
    assert _stage(group, "research")["state"] == "running"


def test_a_retried_job_is_judged_by_its_latest_attempt(client: TestClient, ops: Ops) -> None:
    job = ops.job("collect_market_data", fire(0))
    ops.attempt(job, "FAILED")
    ops.attempt(job, "SUCCEEDED")
    stage = _stage(get(client, ENDPOINTS["scheduled-groups"])["items"][0], "collection")
    assert stage["state"] == "succeeded"
    (entry,) = stage["jobs"]
    assert entry["attempt_count"] == 2
    assert entry["latest_attempt"]["attempt"] == 2
    assert entry["latest_attempt"]["status"] == "SUCCEEDED"


def test_a_job_without_attempts_has_no_latest_attempt(client: TestClient, ops: Ops) -> None:
    ops.job("collect_market_data", fire(0))
    (entry,) = _stage(get(client, ENDPOINTS["scheduled-groups"])["items"][0], "collection")["jobs"]
    assert entry["attempt_count"] == 0 and entry["latest_attempt"] is None


def test_groups_are_exact_scheduled_for_equality(client: TestClient, ops: Ops) -> None:
    ops.job("collect_market_data", T0)
    ops.job("run_research", T0)
    ops.job("build_report", T0 + timedelta(seconds=1))
    ops.job("build_report", T0 + timedelta(microseconds=1), {"split_role": "development"})
    groups = get(client, ENDPOINTS["scheduled-groups"])["items"]
    assert [group["scheduled_for_key"] for group in groups] == [
        canonical_utc(T0 + timedelta(seconds=1)),
        canonical_utc(T0 + timedelta(microseconds=1)),
        canonical_utc(T0),
    ]
    oldest = groups[-1]
    assert _stage(oldest, "collection")["counts"]["no_attempt"] == 1
    assert _stage(oldest, "research")["counts"]["no_attempt"] == 1
    assert _stage(oldest, "report")["state"] == "not_scheduled"


def test_group_pages_cover_every_group_once(client: TestClient, ops: Ops) -> None:
    for minute in range(5):
        ops.job("collect_market_data", fire(minute * 60))
    first = get(client, ENDPOINTS["scheduled-groups"], limit=2)
    ops.job("collect_market_data", fire(999 * 60))  # newer, arrives mid-walk
    rest = walk(client, ENDPOINTS["scheduled-groups"], limit=2, cursor=first["next_cursor"])
    keys = [group["scheduled_for_key"] for group in first["items"] + rest]
    assert keys == [canonical_utc(fire(minute * 60)) for minute in reversed(range(5))]


def test_report_ids_come_only_from_the_groups_own_succeeded_report_jobs(
    client: TestClient, ops: Ops
) -> None:
    older, middle, newest = fire(0), fire(60), fire(120)
    reused = ops.report()
    # The oldest group records `reused`; the middle group reuses it.
    ops.attempt(ops.job("build_report", older), "SUCCEEDED", report_id=reused)
    ops.attempt(ops.job("build_report", middle), "SUCCEEDED", report_id=reused)
    # The newest group's report job was skipped, and an unrelated report was
    # generated later than everything else. Neither may become its report.
    ops.attempt(ops.job("build_report", newest), "SKIPPED")
    unrelated = ops.report(generated_at=T0 + timedelta(days=30))
    # A research attempt in the newest group cannot contribute a report either.
    ops.attempt(ops.job("run_research", newest), "SUCCEEDED")

    groups = {group["scheduled_for_key"]: group for group in
              get(client, ENDPOINTS["scheduled-groups"])["items"]}
    assert groups[canonical_utc(newest)]["report_ids"] == []
    assert groups[canonical_utc(middle)]["report_ids"] == [reused]
    assert groups[canonical_utc(older)]["report_ids"] == [reused]
    assert all(unrelated not in group["report_ids"] for group in groups.values())


def test_a_report_job_contributes_only_its_highest_succeeded_attempt(
    client: TestClient, ops: Ops, test_settings: Settings
) -> None:
    first, second = ops.report(), ops.report()
    job = ops.job("build_report", fire(0))
    ops.attempt(job, "SUCCEEDED", report_id=first)
    ops.attempt(job, "SUCCEEDED", report_id=second)
    ops.attempt(job, "FAILED")
    group = get(client, ENDPOINTS["scheduled-groups"])["items"][0]
    assert group["report_ids"] == [second]
    # Its latest attempt failed, and the stage says so.
    assert _stage(group, "report")["state"] == "failed"


def test_a_report_on_a_failed_or_skipped_attempt_is_not_the_groups_report(
    client: TestClient, ops: Ops
) -> None:
    """Only SUCCEEDED counts, even when another attempt carries a report_id."""
    cited = ops.report()
    ops.attempt(ops.job("build_report", fire(0)), "FAILED", report_id=cited)
    ops.attempt(ops.job("build_report", fire(0), {"split_role": "development"}),
                "SKIPPED", report_id=cited)
    retried = ops.job("build_report", fire(60))
    ops.attempt(retried, "SUCCEEDED", report_id=ops.report())
    ops.attempt(retried, "FAILED", report_id=cited)
    groups = {group["scheduled_for_key"]: group
              for group in get(client, ENDPOINTS["scheduled-groups"])["items"]}
    assert groups[canonical_utc(fire(0))]["report_ids"] == []
    assert cited not in groups[canonical_utc(fire(60))]["report_ids"]
    assert len(groups[canonical_utc(fire(60))]["report_ids"]) == 1


def test_each_report_job_in_a_group_contributes_once(client: TestClient, ops: Ops) -> None:
    validation, development = ops.report(), ops.report()
    ops.attempt(ops.job("build_report", fire(0)), "SUCCEEDED", report_id=validation)
    ops.attempt(ops.job("build_report", fire(0), {"split_role": "development"}),
                "SUCCEEDED", report_id=development)
    ops.attempt(ops.job("build_report", fire(0), {"split_role": "x"}),
                "SUCCEEDED", report_id=validation)
    group = get(client, ENDPOINTS["scheduled-groups"])["items"][0]
    assert sorted(group["report_ids"]) == sorted([validation, development])


def test_subjects_are_the_allowlist_and_nothing_else(client: TestClient, ops: Ops) -> None:
    when = fire(0)
    for job_type in ("collect_market_data", "run_research", "build_report", "deliver_report"):
        ops.attempt(ops.job(job_type, when), "SUCCEEDED")
    group = get(client, ENDPOINTS["scheduled-groups"])["items"][0]
    subjects = {stage["stage"]: stage["jobs"][0]["subject"] for stage in group["stages"]}
    allowlist = {"specification_id", "specification_version", "specification_hash",
                 "split_role", "report_kind"}
    assert all(set(subject) == allowlist for subject in subjects.values())
    assert subjects["research"] == {
        "specification_id": "spec-1", "specification_version": 2, "specification_hash": None,
        "split_role": "validation", "report_kind": None,
    }
    assert subjects["report"]["specification_hash"] == "a" * 64
    # The delivery job's config names a recipient and nests a report config;
    # none of it is in the allowlist at the top level, so nothing is shown.
    assert subjects["delivery"] == dict.fromkeys(allowlist)
    assert subjects["collection"] == dict.fromkeys(allowlist)


@pytest.mark.parametrize(
    "config_identity",
    [None, "", "not json", "[1, 2]", '{"specification_version": true, "split_role": 3}'],
)
def test_unreadable_configs_project_to_an_empty_subject(config_identity) -> None:
    assert reads.project_subject(config_identity) == reads.JobSubject()


# --------------------------------------------------------------------------
# 4. report summaries
# --------------------------------------------------------------------------

SUMMARY_FIELDS = {
    "report_id", "report_kind", "schema_version", "as_of", "generated_at", "report_hash",
    "simulated", "aggregator_version", "code_version", "market", "scope",
    "produced_by_fire_count", "latest_produced_for", "deliveries",
}


def test_report_summaries_are_newest_first_and_page_by_keyset(
    client: TestClient, ops: Ops
) -> None:
    same = T0 + timedelta(hours=5)
    ids = [ops.report(generated_at=T0 + timedelta(hours=hour)) for hour in range(4)]
    tied = [ops.report(generated_at=same), ops.report(generated_at=same)]
    items = walk(client, ENDPOINTS["report-summaries"], limit=2)
    # Equal generated_at falls back to insertion order, newest first.
    assert [item["report_id"] for item in items] == [*reversed(tied), *reversed(ids)]


def test_report_summaries_inserted_while_paging_do_not_disturb_the_walk(
    client: TestClient, ops: Ops
) -> None:
    ids = [ops.report(generated_at=T0 + timedelta(hours=hour)) for hour in range(5)]
    first = get(client, ENDPOINTS["report-summaries"], limit=2)
    ops.report(generated_at=T0 + timedelta(days=9))
    rest = walk(client, ENDPOINTS["report-summaries"], limit=2, cursor=first["next_cursor"])
    assert [item["report_id"] for item in first["items"] + rest] == list(reversed(ids))


def test_report_summaries_filter_by_kind(client: TestClient, ops: Ops) -> None:
    ops.report(kind="walk_forward_summary")
    suitability = ops.report(kind="suitability")
    page = get(client, ENDPOINTS["report-summaries"], report_kind="suitability")
    assert [item["report_id"] for item in page["items"]] == [suitability]


def test_a_reused_report_has_bounded_production_fields(client: TestClient, ops: Ops) -> None:
    reused = ops.report()
    for minute in (0, 60, 120):
        ops.attempt(ops.job("build_report", fire(minute)), "SUCCEEDED", report_id=reused)
    # Two attempts of one job in one group count that group once.
    again = ops.job("build_report", fire(120), {"split_role": "development"})
    ops.attempt(again, "SUCCEEDED", report_id=reused)
    # A failed attempt that somehow cites it does not count.
    ops.attempt(ops.job("build_report", fire(500)), "FAILED", report_id=reused)
    (item,) = get(client, ENDPOINTS["report-summaries"])["items"]
    assert set(item) == SUMMARY_FIELDS
    assert item["produced_by_fire_count"] == 3
    assert item["latest_produced_for"] == fire(120).isoformat().replace("+00:00", "Z")


def test_a_report_made_outside_the_scheduler_says_so(client: TestClient, ops: Ops) -> None:
    ops.report()
    (item,) = get(client, ENDPOINTS["report-summaries"])["items"]
    assert item["produced_by_fire_count"] == 0
    assert item["latest_produced_for"] is None
    assert item["deliveries"] == {
        "total": 0, "confirmed": 0, "unknown": 0, "failed": 0, "in_progress": 0,
        "no_attempt": 0,
    }


def test_report_market_and_scope_are_typed_projections(client: TestClient, ops: Ops) -> None:
    with_market = ops.report(filters={
        "specification_hash": "b" * 64, "split_role": "validation", "symbol": "ETH/USDT",
        "not_allowlisted": "SENTINEL-SCOPE", "exchange": 7,
    })
    without_market = ops.report(market=None, filters={})
    page = get(client, ENDPOINTS["report-summaries"])
    items = {item["report_id"]: item for item in page["items"]}
    assert items[with_market]["market"] == {
        "exchange": "binance", "symbol": "BTC/USDT", "timeframe": "1h"
    }
    assert items[with_market]["scope"] == {
        "specification_hash": "b" * 64, "split_role": "validation", "exchange": None,
        "symbol": "ETH/USDT", "timeframe": None,
    }
    assert items[without_market]["market"] is None
    assert items[without_market]["scope"] == dict.fromkeys(
        ["specification_hash", "split_role", "exchange", "symbol", "timeframe"]
    )
    assert "SENTINEL-SCOPE" not in json.dumps(list(items.values()))


def test_report_summaries_roll_up_delivery_states(client: TestClient, ops: Ops) -> None:
    report_id = ops.report()
    confirmed = ops.delivery(report_id, reference="a")
    ops.delivery_attempt(confirmed, "FAILED")
    ops.delivery_attempt(confirmed, "CONFIRMED_SUCCESS")
    ops.delivery_attempt(ops.delivery(report_id, reference="b"), "UNKNOWN")
    ops.delivery(report_id, reference="c")
    ops.delivery_attempt(ops.delivery(report_id, reference="d"), "RUNNING")
    ops.delivery_attempt(ops.delivery(report_id, reference="e"), "FAILED")
    (item,) = get(client, ENDPOINTS["report-summaries"])["items"]
    assert item["deliveries"] == {
        "total": 5, "confirmed": 1, "unknown": 1, "failed": 1, "in_progress": 1,
        "no_attempt": 1,
    }


def test_report_summaries_never_select_the_payload(
    client: TestClient, ops: Ops, statements: list[str]
) -> None:
    report_id = ops.report()
    ops.attempt(ops.job("build_report", fire(0)), "SUCCEEDED", report_id=report_id)
    ops.delivery_attempt(ops.delivery(report_id), "CONFIRMED_SUCCESS")
    statements.clear()
    body = client.get(ENDPOINTS["report-summaries"]).text
    assert statements, "the request ran no SQL"
    for sql in statements:
        lowered = sql.lower()
        assert "payload" not in lowered and "cited_" not in lowered, sql
    assert "hash_verified" not in body


def test_the_existing_reports_endpoint_is_unchanged(client: TestClient, ops: Ops) -> None:
    old = ops.report(generated_at=T0)
    new = ops.report(generated_at=T0 + timedelta(days=1))
    rows = get(client, "/research/reports")
    assert [row["report_id"] for row in rows] == [old, new]  # still oldest first
    assert "hash_verified" in rows[0] and "payload" in rows[0]


# --------------------------------------------------------------------------
# 5. deliveries
# --------------------------------------------------------------------------


def _delivery_states(client: TestClient) -> dict[str, dict[str, Any]]:
    return {item["delivery_id"]: item for item in get(client, ENDPOINTS["deliveries"])["items"]}


def test_unknown_is_preserved_and_confirmation_takes_precedence(
    client: TestClient, ops: Ops
) -> None:
    report_id = ops.report()
    cases = {
        "unknown": ["FAILED", "UNKNOWN"],
        "confirmed": ["CONFIRMED_SUCCESS", "FAILED"],
        "confirmed_after_unknown": ["UNKNOWN", "CONFIRMED_SUCCESS"],
        "failed": ["UNKNOWN", "FAILED"],
        "in_progress": ["RUNNING"],
        "no_attempt": [],
    }
    made = {}
    for name, history in cases.items():
        delivery = ops.delivery(report_id, reference=name)
        for status in history:
            ops.delivery_attempt(delivery, status)
        made[name] = delivery.delivery_id
    states = _delivery_states(client)
    assert states[made["unknown"]]["state"] == "unknown"
    assert states[made["unknown"]]["latest_attempt"]["status"] == "UNKNOWN"
    assert states[made["unknown"]]["latest_attempt"]["error_class"] == "transport_timeout"
    assert states[made["confirmed"]]["state"] == "confirmed"
    assert states[made["confirmed_after_unknown"]]["state"] == "confirmed"
    assert states[made["failed"]]["state"] == "failed"
    assert states[made["in_progress"]]["state"] == "in_progress"
    assert states[made["no_attempt"]]["state"] == "no_attempt"
    assert states[made["no_attempt"]]["latest_attempt"] is None
    assert states[made["no_attempt"]]["last_activity_at"] is None
    assert states[made["confirmed"]]["attempt_count"] == 2


def test_delivery_rows_are_newest_first_with_last_activity(client: TestClient, ops: Ops) -> None:
    report_id = ops.report()
    first = ops.delivery(report_id, reference="a")
    second = ops.delivery(report_id, reference="b")
    ops.delivery_attempt(first, "FAILED")
    last = ops.delivery_attempt(first, "RUNNING")
    items = get(client, ENDPOINTS["deliveries"])["items"]
    assert [item["delivery_id"] for item in items] == [second.delivery_id, first.delivery_id]
    # While the latest attempt runs, activity is its start.
    assert items[1]["last_activity_at"] == last.started_at.isoformat().replace("+00:00", "Z")
    assert items[1]["state"] == "in_progress"


def test_delivery_filters(client: TestClient, ops: Ops) -> None:
    one, two = ops.report(), ops.report()
    mine = ops.delivery(one)
    ops.delivery(two)
    page = get(client, ENDPOINTS["deliveries"], report_id=one, channel="telegram")
    assert [item["delivery_id"] for item in page["items"]] == [mine.delivery_id]
    assert get(client, ENDPOINTS["deliveries"], report_id="no-such-report")["items"] == []


def test_delivery_pages_cover_every_row_once(client: TestClient, ops: Ops) -> None:
    report_id = ops.report()
    made = [ops.delivery(report_id, reference=str(index)).delivery_id for index in range(5)]
    first = get(client, ENDPOINTS["deliveries"], limit=2)
    ops.delivery(report_id, reference="late")
    rest = walk(client, ENDPOINTS["deliveries"], limit=2, cursor=first["next_cursor"])
    assert [item["delivery_id"] for item in first["items"] + rest] == list(reversed(made))


# --------------------------------------------------------------------------
# 6. exclusions, from the actual JSON
# --------------------------------------------------------------------------

FORBIDDEN_KEYS = {
    "id", "detail", "config_identity", "logical_job_key", "recipient_key", "recipient",
    "payload", "cited_experiment_ids", "cited_evaluation_ids", "hash_verified", "filters",
    "comparability_key", "scheduled_job_fk", "delivery_fk", "fire_id", "token", "chat_id",
    "url",
}


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_no_sentinel_or_internal_field_reaches_a_response(
    client: TestClient, ops: Ops, endpoint: str
) -> None:
    secrets = populate_everything(ops)
    response = client.get(ENDPOINTS[endpoint])
    assert response.status_code == 200
    body = response.json()
    assert body["items"], "the populated database produced an empty page"
    text = response.text
    for sentinel in all_sentinels():
        assert sentinel not in text, sentinel
    assert RECIPIENT_NAME not in text
    assert recipient_key(channel="telegram", recipient_reference=RECIPIENT_NAME) not in text
    for name, value in secrets.items():
        assert value not in text, name
    assert not keys_in(body) & FORBIDDEN_KEYS, keys_in(body) & FORBIDDEN_KEYS


def test_the_persisted_rows_really_hold_the_sentinels(ops: Ops) -> None:
    """Guards the guard: the leak tests above would pass vacuously otherwise."""
    secrets = populate_everything(ops)
    assert RECIPIENT_NAME in secrets["config_identity"]
    details = [row.detail for row in ops.session.query(JobAttempt) if row.detail]
    assert any("SENTINEL-ATTEMPT-DETAIL" in json.dumps(detail) for detail in details)


# --------------------------------------------------------------------------
# 7. fixed statement count per endpoint
# --------------------------------------------------------------------------

EXPECTED_STATEMENTS = {
    "attempts": 1,
    "scheduled-groups": 3,
    "report-summaries": 3,
    "deliveries": 2,
}


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_statement_count_does_not_grow_with_page_size(
    client: TestClient, ops: Ops, statements: list[str], endpoint: str
) -> None:
    populate_many(ops, 6)
    counts = {}
    for limit in (1, 6):
        statements.clear()
        page = get(client, ENDPOINTS[endpoint], limit=limit)
        assert len(page["items"]) == limit
        selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
        counts[limit] = len(selects)
    assert counts[1] == counts[6] == EXPECTED_STATEMENTS[endpoint], counts


# --------------------------------------------------------------------------
# 8. surface: GET only, OpenAPI, typed projections
# --------------------------------------------------------------------------


def test_the_new_routes_are_get_only(client: TestClient) -> None:
    routes = [route for route in iter_route_contexts(client.app.routes)
              if (route.path or "").startswith(("/operations", "/research/report-"))]
    assert {route.path for route in routes} == {
        "/operations/attempts", "/operations/scheduled-groups", "/operations/deliveries",
        "/research/report-summaries",
        # Phase 7 step 3B (approved additions; GET-only like the rest).
        "/operations/market-summary", "/operations/market-series",
        "/operations/collection-runs", "/operations/quality-issues",
        # Phase 7 step 5B1a (approved addition; GET-only like the rest).
        "/operations/research-requests",
    }
    for route in routes:
        assert route.methods <= {"GET", "HEAD"}, (route.path, route.methods)
    for path in ENDPOINTS.values():
        for method in ("post", "put", "patch", "delete"):
            assert getattr(client, method)(path).status_code == 405, (method, path)


def test_no_route_accepts_a_scheduled_for_or_identity_input(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    forbidden = {"scheduled_for", "scheduled_for_key", "logical_job_key", "recipient",
                 "job_attempt_id", "scheduled_job_id", "config_identity"}
    for path in ENDPOINTS.values():
        names = {parameter["name"] for parameter in spec["paths"][path]["get"]["parameters"]}
        assert not names & forbidden, (path, names & forbidden)
        assert "requestBody" not in spec["paths"][path]["get"]


def test_openapi_documents_scheduled_for_key_as_grouping_only(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    description = schemas["ScheduledGroupView"]["properties"]["scheduled_for_key"]["description"]
    for phrase in ("grouping key ONLY", "NOT a persisted run ID", "NOT a fire ID",
                   "NOT a pipeline identity", "never accepted as request input"):
        assert phrase in description, phrase


def test_typed_projections_expose_only_the_approved_fields(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    expected = {
        "JobSubjectView": {"specification_id", "specification_version", "specification_hash",
                           "split_role", "report_kind"},
        "ReportScopeView": {"specification_hash", "split_role", "exchange", "symbol",
                            "timeframe"},
        "MarketRefView": {"exchange", "symbol", "timeframe"},
    }
    for name, fields in expected.items():
        assert set(schemas[name]["properties"]) == fields, name
        assert schemas[name].get("additionalProperties") is False, name
    summary = schemas["ReportSummaryView"]
    assert set(summary["properties"]) == SUMMARY_FIELDS
    assert summary["properties"]["scope"] == {"$ref": "#/components/schemas/ReportScopeView"}


# --------------------------------------------------------------------------
# 9. layering
# --------------------------------------------------------------------------

PHASE_6_PACKAGES = ("app.scheduler", "app.reporting")
NEW_MODULES = (
    "app.database.operations_read",
    "app.api.routes.operations",
    "app.api.routes.research",
    "app.api.app",
)
#: The read model and the operations router reach none of these, transitively.
#: (``app.api.routes.research`` legitimately imports Phase 5 evaluation for its
#: existing routes, so it is held to the Phase 6 rule only.)
READ_MODEL_FORBIDDEN = ("app.scheduler", "app.reporting", "app.evaluation")
#: The only application modules the read model may import (approved, step 2B).
READ_MODEL_ALLOWED_IMPORTS = {"app.database.models", "app.database.identity"}


def test_the_new_modules_reach_no_phase_6_module() -> None:
    root = Path(__file__).resolve().parents[2]
    graph = build_import_graph(root, scope="all")
    is_phase_6 = descendants_of(PHASE_6_PACKAGES)
    phase_6_nodes = {module for module in graph if is_phase_6(module)}
    for module in NEW_MODULES:
        assert module in graph, module
        trail = find_path(graph, module, phase_6_nodes)
        assert trail is None, " -> ".join(trail or [])


def test_the_read_model_imports_only_the_approved_persistence_modules() -> None:
    root = Path(__file__).resolve().parents[2]
    graph = build_import_graph(root, scope="all")
    internal = {edge for edge in graph["app.database.operations_read"] if edge.startswith("app")}
    assert internal == READ_MODEL_ALLOWED_IMPORTS, internal


@pytest.mark.parametrize("module", ["app.database.operations_read", "app.api.routes.operations"])
def test_the_read_path_reaches_no_scheduler_reporting_or_evaluation(module: str) -> None:
    root = Path(__file__).resolve().parents[2]
    graph = build_import_graph(root, scope="all")
    forbidden_nodes = {name for name in graph if descendants_of(READ_MODEL_FORBIDDEN)(name)}
    assert any(name.startswith("app.evaluation") for name in forbidden_nodes)
    trail = find_path(graph, module, forbidden_nodes)
    assert trail is None, " -> ".join(trail or [])
