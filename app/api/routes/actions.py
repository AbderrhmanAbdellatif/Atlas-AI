"""The one intentional mutation: request a manual simulation research run (Phase 7 step 5B1b).

``POST /actions/research-runs`` records a durable request in
``research_run_requests`` and returns. It executes nothing: no research, no
job, no attempt, no report, no delivery. The scheduler process executes
recorded requests (step 5B2). This module imports nothing from
``app.scheduler``, ``app.reporting``, the research or evaluation services, or
the exchange collectors - an import-boundary test holds that.

**Trust model: a local operator, not authentication.** There is still no
authentication anywhere in this API. What this route adds is a refusal of
requests that cannot come from a local operator's own browser or tools:

* ``Host`` must be ``localhost``, ``127.0.0.1`` or ``[::1]`` (optional port
  1-65535) - a DNS-rebinding page arrives with its own host name;
* a present ``Origin`` must be exactly ``http://<that Host>`` - not ``null``,
  not another host, port or scheme - and ``Sec-Fetch-Site: cross-site`` is
  refused. An absent ``Origin`` is a local non-browser client and is allowed;
* the body must be JSON and the ``Idempotency-Key`` header is required, so a
  cross-origin browser request needs a CORS preflight this API never grants.

The request is read raw rather than through FastAPI's body handling so that
the order of these checks, the size bound and duplicate-key refusal are this
module's, and so that no validation message can echo what was sent.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import get_db, settings_from_request
from app.api.routes.operations import ClosedModel, ResearchRequestView
from app.config import Settings
from app.database import manual_research_write as writes
from app.database.operations_read import is_series_text
from app.errors import classify_database_error, error_context
from app.observability import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/actions", tags=["actions"])

#: The largest request body accepted, in bytes. The real body is under 200.
MAX_BODY_BYTES = 4096
IDEMPOTENCY_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{16,64}")
#: The loopback names a local operator reaches the API by, with an optional
#: port. The port has no leading zero; its range is checked numerically.
_LOCAL_AUTHORITY = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(?::([1-9][0-9]{0,4}))?")
_JSON_MEDIA_TYPE = "application/json"
_UTF8 = {"utf-8", "utf8"}
_DEFAULT_HTTP_PORT = 80

RefusalReason = Literal[
    "host_not_allowed",
    "origin_not_allowed",
    "actions_disabled",
    "unsupported_media_type",
    "invalid_idempotency_key",
    "request_too_large",
    "invalid_request",
    "unknown_specification",
    "specification_not_runnable",
    "idempotency_key_reused",
    "run_already_pending",
    "queue_full",
]

#: Each refusal's status and its one fixed, sanitised detail.
_REFUSALS: dict[str, tuple[int, str]] = {
    "host_not_allowed": (
        status.HTTP_403_FORBIDDEN, "this action is only accepted on a loopback host"),
    "origin_not_allowed": (
        status.HTTP_403_FORBIDDEN, "this action is only accepted from the same local origin"),
    "actions_disabled": (
        status.HTTP_403_FORBIDDEN, "new research run requests are disabled on this API"),
    "unsupported_media_type": (
        status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "the request body must be application/json"),
    "invalid_idempotency_key": (
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        "one Idempotency-Key header of 16-64 letters, digits, '-' or '_' is required"),
    "request_too_large": (
        status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        f"the request body must be at most {MAX_BODY_BYTES} bytes"),
    "invalid_request": (
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        "the body must be exactly specification_id, specification_version and split_role"),
    "unknown_specification": (
        status.HTTP_422_UNPROCESSABLE_ENTITY, "no specification has that id and version"),
    "specification_not_runnable": (
        status.HTTP_422_UNPROCESSABLE_ENTITY, "that specification version is not accepted"),
    "idempotency_key_reused": (
        status.HTTP_409_CONFLICT,
        "this Idempotency-Key was already used for a different request body"),
    "run_already_pending": (
        status.HTTP_409_CONFLICT,
        "a request for this specification and role is already queued or running"),
    "queue_full": (
        status.HTTP_409_CONFLICT, "the limit of active research run requests is reached"),
}


class ResearchRunRequestBody(BaseModel):
    """The whole request: which accepted specification, and on which in-sample role.

    Closed and strict. Everything else about the run - its identity, its
    time, its job - is the server's.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    specification_id: str = Field(min_length=1, max_length=36)
    specification_version: int = Field(ge=1, le=2**31 - 1)
    split_role: Literal["development", "validation"]

    @field_validator("specification_id")
    @classmethod
    def _printable(cls, value: str) -> str:
        if not is_series_text(value, 36):
            raise ValueError("specification_id contains a refused character")
        return value


class ActionRefusal(ClosedModel):
    """A refused action, at the top level. ``run_request_id`` only for ``run_already_pending``."""

    reason: RefusalReason
    detail: str
    run_request_id: str | None = Field(
        default=None,
        description="Present only for run_already_pending: the request still active.",
    )


class _Refused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def refuse(reason: str, *, run_request_id: str | None = None) -> JSONResponse:
    code, detail = _REFUSALS[reason]
    body = ActionRefusal(reason=reason, detail=detail, run_request_id=run_request_id)  # type: ignore[arg-type]
    return JSONResponse(status_code=code, content=body.model_dump(exclude_none=True))


# --- the local trust boundary ------------------------------------------------


def local_authority(value: str | None) -> tuple[str, int] | None:
    """``(host, port)`` for a loopback authority, or ``None``. No userinfo, no path."""
    if value is None:
        return None
    match = _LOCAL_AUTHORITY.fullmatch(value.lower())
    if match is None:
        return None
    port = int(match.group(2)) if match.group(2) else _DEFAULT_HTTP_PORT
    if port > 65535:
        return None
    return match.group(1), port


def check_local_caller(request: Request) -> None:
    hosts = request.headers.getlist("host")
    host = local_authority(hosts[0]) if len(hosts) == 1 else None
    if host is None:
        raise _Refused("host_not_allowed")
    origins = request.headers.getlist("origin")
    if origins:
        origin = origins[0].lower()
        if len(origins) != 1 or not origin.startswith("http://"):
            raise _Refused("origin_not_allowed")
        if local_authority(origin.removeprefix("http://")) != host:
            raise _Refused("origin_not_allowed")
    # Fetch metadata: absent - continue; exactly one - refuse cross-site; more
    # than one - refuse, whatever the values. Duplicates are never merged or
    # picked from, like every other trust header here (P7S5B1B-02).
    #
    # Counted from the raw ASGI headers with an ASCII case-insensitive name
    # match: Headers.getlist() compares against raw names verbatim, so
    # "Sec-Fetch-Site" twice was invisible to it and was not a duplicate.
    fetch_sites = [value for name, value in request.scope["headers"]
                   if name.lower() == b"sec-fetch-site"]
    if len(fetch_sites) > 1:
        raise _Refused("origin_not_allowed")
    if fetch_sites and fetch_sites[0].decode("latin-1").strip().lower() == "cross-site":
        raise _Refused("origin_not_allowed")


# --- the request body ----------------------------------------------------------


def check_media_type(request: Request) -> None:
    """``application/json``, optionally ``; charset=utf-8``. Nothing else."""
    values = request.headers.getlist("content-type")
    if len(values) != 1:
        raise _Refused("unsupported_media_type")
    media, *parameters = values[0].split(";")
    if media.strip().lower() != _JSON_MEDIA_TYPE:
        raise _Refused("unsupported_media_type")
    for parameter in parameters:
        name, separator, raw = parameter.partition("=")
        charset = raw.strip().strip('"').lower()
        if not separator or name.strip().lower() != "charset" or charset not in _UTF8:
            raise _Refused("unsupported_media_type")


def idempotency_key(request: Request) -> str:
    values = request.headers.getlist("idempotency-key")
    if len(values) != 1 or IDEMPOTENCY_KEY_PATTERN.fullmatch(values[0]) is None:
        raise _Refused("invalid_idempotency_key")
    return values[0]


async def read_bounded_body(request: Request) -> bytes:
    """The raw body, refused as soon as it is known to exceed the bound."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY_BYTES):
        raise _Refused("request_too_large" if declared.isdigit() else "invalid_request")
    received = bytearray()
    async for chunk in request.stream():
        received.extend(chunk)
        if len(received) > MAX_BODY_BYTES:
            raise _Refused("request_too_large")
    return bytes(received)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _no_constant(_name: str) -> Any:
    raise ValueError("non-standard JSON constant")


def parse_body(raw: bytes) -> ResearchRunRequestBody:
    """Strict JSON (UTF-8, no duplicate keys, no NaN/Infinity), then the closed model."""
    try:
        document = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_no_constant,
        )
        if not isinstance(document, dict):
            raise ValueError("not an object")
        return ResearchRunRequestBody.model_validate(document)
    except (ValueError, ValidationError, RecursionError):
        # ValidationError is a ValueError; listed for the reader. The message
        # is never returned - it can quote what was sent.
        raise _Refused("invalid_request") from None


# --- the route -------------------------------------------------------------------

_ACCEPTED_DESCRIPTION = (
    "The request was recorded and is queued. Accepted is not succeeded: the "
    "scheduler executes it later, and its outcome is read from "
    "GET /operations/research-requests."
)


@router.post(
    "/research-runs",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request a manual simulation research run",
    response_model=ResearchRequestView,
    responses={
        status.HTTP_200_OK: {
            "model": ResearchRequestView,
            "description": "A replay: this Idempotency-Key and body were already accepted.",
        },
        status.HTTP_202_ACCEPTED: {"description": _ACCEPTED_DESCRIPTION},
        403: {"model": ActionRefusal, "description": "Not a local caller, or disabled."},
        409: {"model": ActionRefusal, "description": "Conflicts with a stored request."},
        413: {"model": ActionRefusal, "description": "The body is too large."},
        415: {"model": ActionRefusal, "description": "The body is not JSON."},
        422: {"model": ActionRefusal, "description": "The request is not acceptable."},
    },
    openapi_extra={
        "parameters": [{
            "name": "Idempotency-Key", "in": "header", "required": True,
            "schema": {"type": "string", "pattern": IDEMPOTENCY_KEY_PATTERN.pattern},
        }],
        "requestBody": {
            "required": True,
            "content": {"application/json": {
                "schema": ResearchRunRequestBody.model_json_schema(),
            }},
        },
    },
)
async def submit_research_run(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(settings_from_request)],
) -> JSONResponse:
    """Record one request for a simulation research run. Executes nothing."""
    try:
        check_local_caller(request)
        check_media_type(request)
        key = idempotency_key(request)
        body = parse_body(await read_bounded_body(request))
    except _Refused as refused:
        return refuse(refused.reason)

    try:
        submission = await run_in_threadpool(
            writes.submit_research_run,
            session,
            idempotency_key=key,
            specification_id=body.specification_id,
            specification_version=body.specification_version,
            split_role=body.split_role,
            submissions_enabled=settings.research_run_requests_enabled,
            max_active=settings.research_run_max_active,
        )
    except writes.SubmissionRefused as refused:
        return refuse(refused.reason, run_request_id=refused.run_request_id)
    except OperationalError as error:
        # The database could not answer (unreachable, or the bounded lock wait
        # ran out). Nothing was committed; the cause stays in the server log.
        logger.warning(
            "research_run_request_unavailable",
            **error_context(error, classify_database_error(error)),
        )
        request_id = getattr(request.state, "request_id", None)
        content: dict[str, str] = {"detail": "dependency unavailable"}
        headers: dict[str, str] = {}
        if request_id:
            content["request_id"] = request_id
            headers["x-request-id"] = request_id
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            content=content, headers=headers)

    accepted = submission.outcome == writes.OUTCOME_ACCEPTED
    logger.info(
        "research_run_request_accepted" if accepted else "research_run_request_replayed",
        run_request_id=submission.request.run_request_id,
        status=submission.request.status,
    )
    view = ResearchRequestView.model_validate(submission.request)
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED if accepted else status.HTTP_200_OK,
        content=view.model_dump(mode="json"),
    )
