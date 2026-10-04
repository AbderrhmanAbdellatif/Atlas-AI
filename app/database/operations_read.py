"""Read models for the operational dashboard (Phase 7 step 2B).

Four reads, each a fixed number of queries whatever the page size:

* attempts          - ``job_attempts`` with their job's type and fire time;
* scheduled groups  - jobs grouped by exact ``scheduled_for``, by stage;
* report summaries  - ``analysis_reports`` without their payload;
* deliveries        - ``deliveries`` with their transport attempts.

This module sits in the persistence layer for the same reason
``scheduler_status`` does: the API may not import ``app.scheduler`` or
``app.reporting`` (docs/phase-6.md S1.4), so the dashboard's reads are queries
over the table definitions alone. Nothing here imports either package, takes a
lock, claims a job or writes a row.

**What is never read out.** ``scheduled_jobs.config_identity`` is parsed only
to build :class:`JobSubject`, whose fields are a fixed allowlist - a delivery
job's config names its recipient, and that name never leaves this module.
``logical_job_key``, the ``detail`` columns, ``deliveries.recipient_key`` and
every serial id stay inside. ``analysis_reports.payload`` and the citation
columns are not even selected: a summary has no use for evidence, and a column
that is never read cannot leak.

**What a scheduled group is not.** Atlas persists no fire-level run identity:
no run id, no fire correlation id. The pipeline writes one canonical
``scheduled_for`` for every stage of a fire, so grouping jobs by *exact*
``scheduled_for`` equality shows what was scheduled together. The group's
``scheduled_for_key`` is a presentation key derived from that value - not a
persisted run id, not a fire id, not a pipeline identity, and never accepted
as input.
"""

from __future__ import annotations

import base64
import binascii
import json
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, and_, distinct, exists, func, or_, select, text
from sqlalchemy.orm import Session

from app.database.identity import canonical_utc
from app.database.models import (
    AnalysisReport,
    Delivery,
    DeliveryAttempt,
    DeliveryAttemptStatus,
    DeliveryChannel,
    JobAttempt,
    JobAttemptStatus,
    JobType,
    ReportKind,
    ResearchRunRequest,
    ScheduledJob,
)

#: PostgreSQL only: a dashboard read must answer, not wait behind DDL.
READ_STATEMENT_TIMEOUT_MS = 5000

#: Page sizes. Defaults are what a dashboard panel shows; maxima bound a read.
LIST_DEFAULT_LIMIT = 50
LIST_MAX_LIMIT = 200
GROUPS_DEFAULT_LIMIT = 10
GROUPS_MAX_LIMIT = 50

ENDPOINT_ATTEMPTS = "attempts"
ENDPOINT_GROUPS = "scheduled-groups"
ENDPOINT_REPORT_SUMMARIES = "report-summaries"
ENDPOINT_DELIVERIES = "deliveries"
# Phase 7 step 3B (app/database/market_data_read.py).
ENDPOINT_MARKET_SERIES = "market-series"
ENDPOINT_COLLECTION_RUNS = "collection-runs"
ENDPOINT_QUALITY_ISSUES = "quality-issues"
# Phase 7 step 5B1a (app/database/manual_research_read.py).
ENDPOINT_SPECIFICATIONS = "specifications"
ENDPOINT_RUN_REQUESTS = "run-requests"

#: The stage each job type belongs to, in pipeline order (S9.9).
STAGE_OF_JOB_TYPE: dict[str, str] = {
    JobType.COLLECT_MARKET_DATA.value: "collection",
    JobType.RUN_RESEARCH.value: "research",
    JobType.BUILD_REPORT.value: "report",
    JobType.DELIVER_REPORT.value: "delivery",
}
STAGES: tuple[str, ...] = ("collection", "research", "report", "delivery")


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class OperationsReadError(ValueError):
    """A read request this module refuses. ``reason`` is a stable code."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class CursorError(OperationsReadError):
    def __init__(self, detail: str) -> None:
        super().__init__("invalid_cursor", detail)


def _filter_error(detail: str) -> OperationsReadError:
    return OperationsReadError("invalid_filter", detail)


def check_limit(limit: int | None, *, default: int, maximum: int) -> int:
    """The page size actually applied, or ``invalid_limit``."""
    if limit is None:
        return default
    if type(limit) is not int or not 1 <= limit <= maximum:
        raise OperationsReadError("invalid_limit", f"limit must be between 1 and {maximum}")
    return limit


def parse_limit(raw: Sequence[str], *, default: int, maximum: int) -> int:
    """A page size from the raw query values, or ``invalid_limit``.

    The routes hand over every ``limit`` value as text so that each malformed
    form - ``abc``, ``1.5``, an empty value, a repeated parameter - gets the
    same refusal as an out-of-range number, instead of the framework's own
    validation shape.
    """
    if not raw:
        return default
    message = f"limit must be a single integer between 1 and {maximum}"
    if len(raw) != 1:
        raise OperationsReadError("invalid_limit", message)
    text_value = raw[0]
    digits = text_value[1:] if text_value.startswith("-") else text_value
    if not digits or not digits.isascii() or not digits.isdigit() or len(digits) > 9:
        raise OperationsReadError("invalid_limit", message)
    return check_limit(int(text_value), default=default, maximum=maximum)


def check_values(
    name: str, values: Iterable[str] | None, allowed: Sequence[str]
) -> tuple[str, ...]:
    """Validate a repeatable filter against a fixed vocabulary."""
    chosen = tuple(values or ())
    unknown = sorted({value for value in chosen if value not in allowed})
    if unknown:
        raise _filter_error(f"{name} must be one of {', '.join(allowed)}")
    # Order-preserving de-duplication keeps the applied filter readable.
    return tuple(dict.fromkeys(chosen))


# --------------------------------------------------------------------------
# Cursors
# --------------------------------------------------------------------------

CURSOR_VERSION = 1
#: Generous for every key this module issues; bounds the work a hostile one costs.
MAX_CURSOR_LENGTH = 512


#: Unicode general categories a series value may not contain: ``Cc`` is every
#: control character - C0 (NUL included: PostgreSQL text cannot hold it), DEL
#: and C1 such as U+0085 and U+009F (P7S3B-02) - and ``Cs`` is a lone
#: surrogate, which cannot be encoded as UTF-8 to bind at all.
_REFUSED_CATEGORIES = frozenset({"Cc", "Cs"})


def is_series_text(value: object, max_length: int) -> bool:
    """A series identity value: 1..max_length characters, none of them refused.

    The one predicate for series filters and text cursor keys. Printable
    characters of any script - and emoji outside the BMP - are accepted.
    """
    if not isinstance(value, str) or not 0 < len(value) <= max_length:
        return False
    return not any(
        unicodedata.category(character) in _REFUSED_CATEGORIES for character in value
    )

#: The URL-safe Base64 alphabet, without padding: exactly what encode_cursor
#: emits. Anything else - ``!``, ``+``, ``/``, ``=``, whitespace - is refused
#: rather than silently discarded by the decoder (P7S2B-01).
_CURSOR_ALPHABET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)

#: Keyset ids are serial primary keys declared ``sa.Integer()`` - a signed
#: 32-bit ``integer`` on PostgreSQL, which binds the cursor value with that
#: type. A larger value raises in the driver instead of comparing, so a cursor
#: id is held to the column's storage range, 1..2^31-1, before any SQL. No row
#: can carry a larger id, so no cursor this API issued can either (P7S2B-03).
MAX_CURSOR_ID = 2**31 - 1

#: The key shape each endpoint issues: a tuple of "int" / "instant".
_CURSOR_SHAPES: dict[str, tuple[str, ...]] = {
    ENDPOINT_MARKET_SERIES: ("text:64", "text:64", "text:16"),
    ENDPOINT_COLLECTION_RUNS: ("int",),
    ENDPOINT_QUALITY_ISSUES: ("int",),
    ENDPOINT_ATTEMPTS: ("int",),
    ENDPOINT_GROUPS: ("instant",),
    ENDPOINT_REPORT_SUMMARIES: ("instant", "int"),
    ENDPOINT_DELIVERIES: ("int",),
    ENDPOINT_SPECIFICATIONS: ("instant", "int"),
    ENDPOINT_RUN_REQUESTS: ("instant", "int"),
}


#: The widest character a text key may hold, as the cursor's JSON spells it.
#: ``json.dumps`` escapes every non-ASCII character; one outside the BMP becomes
#: a surrogate pair - twelve characters - which no other accepted character
#: exceeds. U+10FFFF is such a character and is accepted by is_series_text.
_WIDEST_TEXT_CHARACTER = chr(0x10FFFF)


def _worst_case_token_length(shape: tuple[str, ...]) -> int:
    """The longest token encode_cursor can issue for this shape (P7S3B-01).

    Built by serialising the widest accepted key the same way encode_cursor
    does, so the decoder's bound is a fact about the encoder, not a guess.
    """
    key: list[int | str] = []
    for kind in shape:
        if kind.startswith("text:"):
            key.append(_WIDEST_TEXT_CHARACTER * int(kind.removeprefix("text:")))
        elif kind == "int":
            key.append(MAX_CURSOR_ID)
        else:
            key.append(canonical_utc(datetime.max.replace(tzinfo=UTC)))
    body = json.dumps(
        {"v": CURSOR_VERSION, "e": "x" * max(len(name) for name in _CURSOR_SHAPES), "k": key},
        separators=(",", ":"),
        sort_keys=True,
    )
    return len(base64.urlsafe_b64encode(body.encode("utf-8")).rstrip(b"="))


#: Endpoints with text keys accept exactly the longest token they can issue.
#: Every other endpoint - all of Step 2B - keeps MAX_CURSOR_LENGTH unchanged.
_CURSOR_LENGTH_FOR: dict[str, int] = {
    endpoint: max(MAX_CURSOR_LENGTH, _worst_case_token_length(shape))
    for endpoint, shape in _CURSOR_SHAPES.items()
    if any(kind.startswith("text:") for kind in shape)
}


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def encode_cursor(endpoint: str, key: Sequence[int | datetime]) -> str:
    """An opaque read position. It names the endpoint that issued it."""
    shape = _CURSOR_SHAPES[endpoint]
    if len(key) != len(shape):  # pragma: no cover - a programming error
        raise ValueError("cursor key does not match the endpoint's shape")
    encoded: list[int | str] = []
    for kind, part in zip(shape, key, strict=True):
        if kind == "instant":
            encoded.append(canonical_utc(_as_utc(part)))  # type: ignore[arg-type]
        elif kind.startswith("text:"):
            encoded.append(str(part))
        else:
            encoded.append(int(part))  # type: ignore[arg-type]
    body = json.dumps(
        {"v": CURSOR_VERSION, "e": endpoint, "k": encoded},
        separators=(",", ":"),
        sort_keys=True,
    )
    return base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii").rstrip("=")


def _parse_instant(value: object) -> datetime:
    if not isinstance(value, str):
        raise CursorError("the cursor's key has the wrong type")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise CursorError("the cursor's key is not an instant") from None
    if parsed.tzinfo is None:
        raise CursorError("the cursor's key is not a canonical UTC instant")
    # Converting to UTC can leave datetime's range - 0001-01-01T00:00:00+23:00
    # is a day before year 1 - so the canonical spelling is computed inside
    # the refusal boundary, never left to reach the middleware (P7S2B-02).
    try:
        canonical = canonical_utc(parsed)
    except (OverflowError, ValueError, ArithmeticError):
        raise CursorError("the cursor's key is not a canonical UTC instant") from None
    # Only the exact spelling this module issues: a cursor is not a place to
    # smuggle a different instant format, or a naive one, into a query.
    if canonical != value:
        raise CursorError("the cursor's key is not a canonical UTC instant")
    return parsed


def _decode_token(token: str) -> bytes:
    """Strict URL-safe Base64: the alphabet, a possible length, the one encoding.

    ``base64.urlsafe_b64decode`` discards characters outside the alphabet, so
    ``!!!!`` + a valid cursor decodes to the valid cursor. Every character is
    checked first; then the bytes must re-encode to exactly the token, which
    also refuses non-zero trailing bits and any other second spelling of the
    same bytes.
    """
    if any(character not in _CURSOR_ALPHABET for character in token) or len(token) % 4 == 1:
        raise CursorError("the cursor is not URL-safe Base64")
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except (binascii.Error, ValueError):
        raise CursorError("the cursor is not URL-safe Base64") from None
    if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != token:
        raise CursorError("the cursor is not URL-safe Base64")
    return raw


def decode_cursor(endpoint: str, token: str | None) -> tuple[Any, ...] | None:
    """The key a cursor carries, or :class:`CursorError`. ``None`` means page one."""
    if token is None:
        return None
    longest = _CURSOR_LENGTH_FOR.get(endpoint, MAX_CURSOR_LENGTH)
    if not isinstance(token, str) or not token or len(token) > longest:
        raise CursorError("the cursor is malformed")
    raw = _decode_token(token)
    try:
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise CursorError("the cursor is malformed") from None
    if not isinstance(body, dict) or set(body) != {"v", "e", "k"}:
        raise CursorError("the cursor is malformed")
    version = body["v"]
    if type(version) is not int or version != CURSOR_VERSION:
        raise CursorError("the cursor's version is not supported")
    if body["e"] != endpoint:
        raise CursorError("the cursor was issued by another endpoint")
    shape = _CURSOR_SHAPES[endpoint]
    key = body["k"]
    if not isinstance(key, list) or len(key) != len(shape):
        raise CursorError("the cursor's key has the wrong shape")
    decoded: list[Any] = []
    for kind, part in zip(shape, key, strict=True):
        if kind == "int":
            if type(part) is not int:
                raise CursorError("the cursor's key has the wrong type")
            if not 1 <= part <= MAX_CURSOR_ID:
                raise CursorError("the cursor's key is out of range")
            decoded.append(part)
        elif kind.startswith("text:"):
            if not is_series_text(part, int(kind.removeprefix("text:"))):
                raise CursorError("the cursor's key is not a valid series value")
            decoded.append(part)
        else:
            decoded.append(_parse_instant(part))
    return tuple(decoded)


# --------------------------------------------------------------------------
# Allowlisted projections
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class JobSubject:
    """What a job is about, from ``config_identity``. Exactly these fields.

    Anything else in the stored config - a delivery's recipient, a nested
    report config, a cadence, a collection's settings - is dropped here.
    """

    specification_id: str | None = None
    specification_version: int | None = None
    specification_hash: str | None = None
    split_role: str | None = None
    report_kind: str | None = None


_SUBJECT_STR_FIELDS = ("specification_id", "specification_hash", "split_role", "report_kind")


def project_subject(config_identity: str | None) -> JobSubject:
    """Read only the allowlisted keys; anything unreadable is simply absent."""
    try:
        config = json.loads(config_identity) if config_identity else None
    except (TypeError, ValueError):
        config = None
    if not isinstance(config, dict):
        return JobSubject()
    values: dict[str, Any] = {}
    for name in _SUBJECT_STR_FIELDS:
        value = config.get(name)
        if isinstance(value, str):
            values[name] = value
    version = config.get("specification_version")
    if type(version) is int:
        values["specification_version"] = version
    return JobSubject(**values)


@dataclass(frozen=True)
class ReportScope:
    """The query a report was built for, from ``filters``. Exactly these fields."""

    specification_hash: str | None = None
    split_role: str | None = None
    exchange: str | None = None
    symbol: str | None = None
    timeframe: str | None = None


_SCOPE_FIELDS = ("specification_hash", "split_role", "exchange", "symbol", "timeframe")


def project_scope(filters: Any) -> ReportScope:
    if not isinstance(filters, dict):
        return ReportScope()
    return ReportScope(**{
        name: filters[name] for name in _SCOPE_FIELDS if isinstance(filters.get(name), str)
    })


@dataclass(frozen=True)
class MarketRef:
    exchange: str
    symbol: str
    timeframe: str


def project_market(comparability_key: Any) -> MarketRef | None:
    """The series a report's comparability key names, when it names one."""
    if not isinstance(comparability_key, dict):
        return None
    parts = [comparability_key.get(name) for name in ("exchange", "symbol", "timeframe")]
    if not all(isinstance(part, str) and part for part in parts):
        return None
    return MarketRef(*parts)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# State rules
# --------------------------------------------------------------------------

#: S2A rev 2: the first state whose condition holds wins.
STAGE_STATE_PRIORITY = ("failed", "running", "no_attempt", "skipped")

_COUNT_OF_STATUS = {
    JobAttemptStatus.FAILED.value: "failed",
    JobAttemptStatus.RUNNING.value: "running",
    JobAttemptStatus.SKIPPED.value: "skipped",
    JobAttemptStatus.SUCCEEDED.value: "succeeded",
}


def stage_counts(latest_statuses: Iterable[str | None]) -> dict[str, int]:
    """Counts over each job's latest attempt; ``None`` is a job with no attempt."""
    counts = {"failed": 0, "running": 0, "no_attempt": 0, "skipped": 0, "succeeded": 0}
    for status in latest_statuses:
        counts["no_attempt" if status is None else _COUNT_OF_STATUS[status]] += 1
    return counts


def stage_state(counts: dict[str, int]) -> str:
    """not_scheduled > failed > running > no_attempt > skipped > succeeded."""
    if sum(counts.values()) == 0:
        return "not_scheduled"
    for state in STAGE_STATE_PRIORITY:
        if counts[state]:
            return state
    return "succeeded"


_DELIVERY_STATE_OF_LATEST = {
    DeliveryAttemptStatus.UNKNOWN.value: "unknown",
    DeliveryAttemptStatus.FAILED.value: "failed",
    DeliveryAttemptStatus.RUNNING.value: "in_progress",
    DeliveryAttemptStatus.CONFIRMED_SUCCESS.value: "confirmed",
}


def delivery_state(statuses_by_attempt: Sequence[tuple[int, str]]) -> str:
    """Any confirmation wins; otherwise the latest attempt decides.

    ``UNKNOWN`` stays ``unknown``: the send may have arrived, so it is neither
    a failure nor a confirmation (docs/phase-6.md S14.2).
    """
    if not statuses_by_attempt:
        return "no_attempt"
    if any(status == DeliveryAttemptStatus.CONFIRMED_SUCCESS.value
           for _, status in statuses_by_attempt):
        return "confirmed"
    _, latest = max(statuses_by_attempt)
    return _DELIVERY_STATE_OF_LATEST[latest]


# --------------------------------------------------------------------------
# Read models
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    items: list[Any]
    next_cursor: str | None
    limit: int


@dataclass(frozen=True)
class AttemptRow:
    job_attempt_id: str
    scheduled_job_id: str
    job_type: str
    scheduled_for: datetime
    attempt: int
    status: str
    error_class: str | None
    started_at: datetime
    finished_at: datetime | None
    report_id: str | None
    correlation_id: str
    #: ``manual`` when a research_run_requests row names this attempt's job
    #: (by logical_job_key), otherwise ``scheduled``. Derived, never stored.
    trigger: str
    run_request_id: str | None


@dataclass(frozen=True)
class AttemptSummary:
    attempt: int
    status: str
    error_class: str | None
    started_at: datetime
    finished_at: datetime | None
    report_id: str | None


@dataclass(frozen=True)
class GroupJob:
    scheduled_job_id: str
    job_type: str
    subject: JobSubject
    attempt_count: int
    latest_attempt: AttemptSummary | None


@dataclass(frozen=True)
class StageCounts:
    failed: int
    running: int
    no_attempt: int
    skipped: int
    succeeded: int


@dataclass(frozen=True)
class Stage:
    stage: str
    state: str
    counts: StageCounts
    jobs: list[GroupJob]


@dataclass(frozen=True)
class ScheduledGroup:
    scheduled_for_key: str
    scheduled_for: datetime
    stages: list[Stage]
    report_ids: list[str]


@dataclass(frozen=True)
class DeliveryRollup:
    total: int = 0
    confirmed: int = 0
    unknown: int = 0
    failed: int = 0
    in_progress: int = 0
    no_attempt: int = 0


@dataclass(frozen=True)
class ReportSummary:
    report_id: str
    report_kind: str
    schema_version: str
    as_of: datetime
    generated_at: datetime
    report_hash: str
    simulated: bool
    aggregator_version: str
    code_version: str | None
    market: MarketRef | None
    scope: ReportScope
    produced_by_fire_count: int
    latest_produced_for: datetime | None
    deliveries: DeliveryRollup = field(default_factory=DeliveryRollup)


@dataclass(frozen=True)
class DeliveryAttemptSummary:
    attempt: int
    status: str
    error_class: str | None
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class DeliveryRow:
    delivery_id: str
    report_id: str
    channel: str
    created_at: datetime
    attempt_count: int
    state: str
    latest_attempt: DeliveryAttemptSummary | None
    last_activity_at: datetime | None


# --------------------------------------------------------------------------
# Shared plumbing
# --------------------------------------------------------------------------


def _begin_read_only(session: Session) -> None:
    """On PostgreSQL, make the request's transaction read-only and bounded.

    Only when this read opens the transaction: ``SET TRANSACTION`` must be its
    first statement, and a caller that already started one keeps its own.
    """
    if session.get_bind().dialect.name != "postgresql" or session.in_transaction():
        return
    session.execute(text("SET TRANSACTION READ ONLY"))
    session.execute(text(f"SET LOCAL statement_timeout = {READ_STATEMENT_TIMEOUT_MS}"))


def _page(rows: list[Any], limit: int) -> tuple[list[Any], bool]:
    """Rows fetched with ``limit + 1``: the page, and whether another follows."""
    return rows[:limit], len(rows) > limit


def _attempt_summary(row: Any) -> AttemptSummary | None:
    if row.attempt is None:
        return None
    return AttemptSummary(
        attempt=row.attempt,
        status=row.status,
        error_class=row.error_class,
        started_at=_as_utc(row.started_at),
        finished_at=_as_utc(row.finished_at) if row.finished_at else None,
        report_id=row.report_id,
    )


#: How a job came to exist, as the attempts projection reports it.
TRIGGER_SCHEDULED = "scheduled"
TRIGGER_MANUAL = "manual"


def _scheduled_not_manual() -> Any:
    """``scheduled_jobs`` rows that no manual research request names.

    Relational provenance: ``NOT EXISTS`` on the unique
    ``research_run_requests.logical_job_key``. ``config_identity`` is never
    parsed or matched for this.
    """
    return ~exists().where(
        ResearchRunRequest.logical_job_key == ScheduledJob.logical_job_key
    )


# --------------------------------------------------------------------------
# 1. Attempts
# --------------------------------------------------------------------------


def read_attempts(
    session: Session,
    *,
    job_types: Iterable[str] | None = None,
    statuses: Iterable[str] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> Page:
    """Attempts newest first, by insertion order. One query.

    A manual research run is recognised relationally - its job's
    ``logical_job_key`` is a ``research_run_requests`` row's - never from
    the stored configuration.
    """
    types = check_values("job_type", job_types, JobType.values())
    wanted = check_values("status", statuses, JobAttemptStatus.values())
    size = check_limit(limit, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_ATTEMPTS, cursor)
    _begin_read_only(session)

    statement = (
        select(
            JobAttempt.id,
            JobAttempt.job_attempt_id,
            ScheduledJob.scheduled_job_id,
            ScheduledJob.job_type,
            ScheduledJob.scheduled_for,
            JobAttempt.attempt,
            JobAttempt.status,
            JobAttempt.error_class,
            JobAttempt.started_at,
            JobAttempt.finished_at,
            JobAttempt.report_id,
            JobAttempt.correlation_id,
            ResearchRunRequest.run_request_id,
        )
        .join(ScheduledJob, ScheduledJob.id == JobAttempt.scheduled_job_fk)
        .outerjoin(
            ResearchRunRequest,
            ResearchRunRequest.logical_job_key == ScheduledJob.logical_job_key,
        )
        .order_by(JobAttempt.id.desc())
        .limit(size + 1)
    )
    if types:
        statement = statement.where(ScheduledJob.job_type.in_(types))
    if wanted:
        statement = statement.where(JobAttempt.status.in_(wanted))
    if after is not None:
        statement = statement.where(JobAttempt.id < after[0])

    rows, more = _page(list(session.execute(statement)), size)
    items = [
        AttemptRow(
            job_attempt_id=row.job_attempt_id,
            scheduled_job_id=row.scheduled_job_id,
            job_type=row.job_type,
            scheduled_for=_as_utc(row.scheduled_for),
            attempt=row.attempt,
            status=row.status,
            error_class=row.error_class,
            started_at=_as_utc(row.started_at),
            finished_at=_as_utc(row.finished_at) if row.finished_at else None,
            report_id=row.report_id,
            correlation_id=row.correlation_id,
            trigger=TRIGGER_MANUAL if row.run_request_id is not None else TRIGGER_SCHEDULED,
            run_request_id=row.run_request_id,
        )
        for row in rows
    ]
    next_cursor = encode_cursor(ENDPOINT_ATTEMPTS, [rows[-1].id]) if more else None
    return Page(items=items, next_cursor=next_cursor, limit=size)


# --------------------------------------------------------------------------
# 2. Scheduled groups
# --------------------------------------------------------------------------


def read_scheduled_groups(
    session: Session, *, limit: int | None = None, cursor: str | None = None
) -> Page:
    """Jobs grouped by exact ``scheduled_for``, newest first. Three queries.

    1. the page of distinct ``scheduled_for`` values;
    2. every job in those groups with its latest attempt and attempt count;
    3. the report each group's ``build_report`` jobs recorded on a SUCCEEDED
       attempt - the pipeline's own rule (``_fired_report_id``), never "the
       newest report".

    A manual research run is not a scheduler fire, so its job is excluded
    from all three - relationally, by ``NOT EXISTS`` against
    ``research_run_requests`` on ``logical_job_key``. The filter is in the
    keys query itself, so a manual-only instant is never a page key and the
    keyset walk stays exact.
    """
    size = check_limit(limit, default=GROUPS_DEFAULT_LIMIT, maximum=GROUPS_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_GROUPS, cursor)
    _begin_read_only(session)

    keys_statement = (
        select(ScheduledJob.scheduled_for)
        .where(_scheduled_not_manual())
        .group_by(ScheduledJob.scheduled_for)
        .order_by(ScheduledJob.scheduled_for.desc())
        .limit(size + 1)
    )
    if after is not None:
        keys_statement = keys_statement.where(ScheduledJob.scheduled_for < after[0])
    found = [_as_utc(value) for value in session.execute(keys_statement).scalars()]
    keys, more = _page(found, size)
    if not keys:
        return Page(items=[], next_cursor=None, limit=size)

    in_page = and_(ScheduledJob.scheduled_for.in_(keys), _scheduled_not_manual())
    page_jobs = select(ScheduledJob.id).where(in_page).scalar_subquery()
    latest = (
        select(
            JobAttempt.scheduled_job_fk.label("job_fk"),
            func.max(JobAttempt.attempt).label("latest"),
            func.count().label("attempts"),
        )
        .where(JobAttempt.scheduled_job_fk.in_(page_jobs))
        .group_by(JobAttempt.scheduled_job_fk)
        .subquery()
    )
    jobs_statement = (
        select(
            ScheduledJob.scheduled_job_id,
            ScheduledJob.job_type,
            ScheduledJob.scheduled_for,
            ScheduledJob.config_identity,
            latest.c.attempts,
            JobAttempt.attempt,
            JobAttempt.status,
            JobAttempt.error_class,
            JobAttempt.started_at,
            JobAttempt.finished_at,
            JobAttempt.report_id,
        )
        .outerjoin(latest, latest.c.job_fk == ScheduledJob.id)
        .outerjoin(
            JobAttempt,
            and_(JobAttempt.scheduled_job_fk == ScheduledJob.id,
                 JobAttempt.attempt == latest.c.latest),
        )
        .where(in_page)
        .order_by(ScheduledJob.scheduled_for.desc(), ScheduledJob.id)
    )
    reports_statement = (
        select(
            ScheduledJob.scheduled_for,
            ScheduledJob.id.label("job_id"),
            JobAttempt.report_id,
        )
        .join(JobAttempt, JobAttempt.scheduled_job_fk == ScheduledJob.id)
        .where(
            in_page,
            ScheduledJob.job_type == JobType.BUILD_REPORT.value,
            JobAttempt.status == JobAttemptStatus.SUCCEEDED.value,
            JobAttempt.report_id.is_not(None),
        )
        .order_by(ScheduledJob.scheduled_for, ScheduledJob.id, JobAttempt.attempt.desc())
    )

    jobs_by_group: dict[datetime, dict[str, list[GroupJob]]] = {
        key: {stage: [] for stage in STAGES} for key in keys
    }
    for row in session.execute(jobs_statement):
        stage = STAGE_OF_JOB_TYPE.get(row.job_type)
        if stage is None:  # pragma: no cover - the CHECK constraint forbids it
            continue
        jobs_by_group[_as_utc(row.scheduled_for)][stage].append(GroupJob(
            scheduled_job_id=row.scheduled_job_id,
            job_type=row.job_type,
            subject=project_subject(row.config_identity),
            attempt_count=row.attempts or 0,
            latest_attempt=_attempt_summary(row),
        ))

    reports_by_group: dict[datetime, list[str]] = {key: [] for key in keys}
    seen_jobs: set[int] = set()
    for row in session.execute(reports_statement):
        if row.job_id in seen_jobs:
            continue  # only the job's highest SUCCEEDED attempt counts
        seen_jobs.add(row.job_id)
        group = reports_by_group[_as_utc(row.scheduled_for)]
        if row.report_id not in group:
            group.append(row.report_id)

    items = []
    for key in keys:
        stages = []
        for stage in STAGES:
            jobs = jobs_by_group[key][stage]
            counts = stage_counts(
                job.latest_attempt.status if job.latest_attempt else None for job in jobs
            )
            stages.append(Stage(stage=stage, state=stage_state(counts),
                                counts=StageCounts(**counts), jobs=jobs))
        items.append(ScheduledGroup(
            scheduled_for_key=canonical_utc(key),
            scheduled_for=key,
            stages=stages,
            report_ids=reports_by_group[key],
        ))
    next_cursor = encode_cursor(ENDPOINT_GROUPS, [keys[-1]]) if more else None
    return Page(items=items, next_cursor=next_cursor, limit=size)


# --------------------------------------------------------------------------
# 3. Report summaries
# --------------------------------------------------------------------------

#: Named columns only. ``payload`` and ``cited_*`` are deliberately absent.
_SUMMARY_COLUMNS = (
    AnalysisReport.id,
    AnalysisReport.report_id,
    AnalysisReport.report_kind,
    AnalysisReport.schema_version,
    AnalysisReport.as_of,
    AnalysisReport.generated_at,
    AnalysisReport.report_hash,
    AnalysisReport.simulated,
    AnalysisReport.aggregator_version,
    AnalysisReport.code_version,
    AnalysisReport.filters,
    AnalysisReport.comparability_key,
)


def _keyset_before(columns: tuple[Any, Any], key: tuple[Any, Any]) -> Any:
    """``(a, b) < (x, y)`` spelt portably (SQLite has no row-value compare here)."""
    first, second = columns
    return or_(first < key[0], and_(first == key[0], second < key[1]))


def _delivery_rollups(session: Session, report_ids: list[str]) -> dict[str, DeliveryRollup]:
    """One query: every delivery of these reports with its attempts' statuses."""
    statement = (
        select(Delivery.id, Delivery.report_id, DeliveryAttempt.attempt, DeliveryAttempt.status)
        .outerjoin(DeliveryAttempt, DeliveryAttempt.delivery_fk == Delivery.id)
        .where(Delivery.report_id.in_(report_ids))
    )
    attempts: dict[int, list[tuple[int, str]]] = {}
    report_of: dict[int, str] = {}
    for row in session.execute(statement):
        report_of[row.id] = row.report_id
        bucket = attempts.setdefault(row.id, [])
        if row.attempt is not None:
            bucket.append((row.attempt, row.status))
    tallies: dict[str, dict[str, int]] = {}
    for delivery, statuses in attempts.items():
        tally = tallies.setdefault(report_of[delivery], {"total": 0})
        tally["total"] += 1
        state = delivery_state(statuses)
        tally[state] = tally.get(state, 0) + 1
    return {report: DeliveryRollup(**tally) for report, tally in tallies.items()}


def read_report_summaries(
    session: Session,
    *,
    report_kinds: Iterable[str] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> Page:
    """Reports newest first, without payloads. Three queries.

    ``produced_by_fire_count`` and ``latest_produced_for`` are bounded
    aggregates over SUCCEEDED ``build_report`` attempts that recorded the
    report: a reused report changes the numbers, never the size of the row.
    """
    kinds = check_values("report_kind", report_kinds, ReportKind.values())
    size = check_limit(limit, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_REPORT_SUMMARIES, cursor)
    _begin_read_only(session)

    statement: Select[Any] = (
        select(*_SUMMARY_COLUMNS)
        .order_by(AnalysisReport.generated_at.desc(), AnalysisReport.id.desc())
        .limit(size + 1)
    )
    if kinds:
        statement = statement.where(AnalysisReport.report_kind.in_(kinds))
    if after is not None:
        statement = statement.where(
            _keyset_before((AnalysisReport.generated_at, AnalysisReport.id), after)
        )
    rows, more = _page(list(session.execute(statement)), size)
    if not rows:
        return Page(items=[], next_cursor=None, limit=size)

    ids = [row.report_id for row in rows]
    produced_statement = (
        select(
            JobAttempt.report_id,
            func.count(distinct(ScheduledJob.scheduled_for)).label("fires"),
            func.max(ScheduledJob.scheduled_for).label("latest"),
        )
        .join(ScheduledJob, ScheduledJob.id == JobAttempt.scheduled_job_fk)
        .where(
            JobAttempt.report_id.in_(ids),
            JobAttempt.status == JobAttemptStatus.SUCCEEDED.value,
            ScheduledJob.job_type == JobType.BUILD_REPORT.value,
        )
        .group_by(JobAttempt.report_id)
    )
    produced = {
        row.report_id: (row.fires, row.latest) for row in session.execute(produced_statement)
    }
    rollups = _delivery_rollups(session, ids)

    items = []
    for row in rows:
        fires, latest = produced.get(row.report_id, (0, None))
        items.append(ReportSummary(
            report_id=row.report_id,
            report_kind=row.report_kind,
            schema_version=row.schema_version,
            as_of=_as_utc(row.as_of),
            generated_at=_as_utc(row.generated_at),
            report_hash=row.report_hash,
            simulated=row.simulated,
            aggregator_version=row.aggregator_version,
            code_version=row.code_version,
            market=project_market(row.comparability_key),
            scope=project_scope(row.filters),
            produced_by_fire_count=fires,
            latest_produced_for=_as_utc(latest) if latest is not None else None,
            deliveries=rollups.get(row.report_id, DeliveryRollup()),
        ))
    last = rows[-1]
    next_cursor = (
        encode_cursor(ENDPOINT_REPORT_SUMMARIES, [_as_utc(last.generated_at), last.id])
        if more else None
    )
    return Page(items=items, next_cursor=next_cursor, limit=size)


# --------------------------------------------------------------------------
# 4. Deliveries
# --------------------------------------------------------------------------


def _is_storable_identifier(value: str) -> bool:
    """1-36 characters, none of them a control character.

    NUL in particular cannot be bound to a PostgreSQL text parameter - the
    driver raises - so it is refused here as a filter value (P7S2B-04).
    """
    return 0 < len(value) <= 36 and not any(
        ord(character) < 0x20 or ord(character) == 0x7F for character in value
    )


def read_deliveries(
    session: Session,
    *,
    report_id: str | None = None,
    channel: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> Page:
    """Deliveries newest first, with transport state. Two queries.

    Never reads ``recipient_key`` or either ``detail`` column.
    """
    if channel is not None:
        check_values("channel", [channel], DeliveryChannel.values())
    if report_id is not None and not _is_storable_identifier(report_id):
        raise _filter_error("report_id must be a report identifier")
    size = check_limit(limit, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_DELIVERIES, cursor)
    _begin_read_only(session)

    statement = (
        select(Delivery.id, Delivery.delivery_id, Delivery.report_id, Delivery.channel,
               Delivery.created_at)
        .order_by(Delivery.id.desc())
        .limit(size + 1)
    )
    if report_id is not None:
        statement = statement.where(Delivery.report_id == report_id)
    if channel is not None:
        statement = statement.where(Delivery.channel == channel)
    if after is not None:
        statement = statement.where(Delivery.id < after[0])
    rows, more = _page(list(session.execute(statement)), size)
    if not rows:
        return Page(items=[], next_cursor=None, limit=size)

    attempts_statement = (
        select(
            DeliveryAttempt.delivery_fk,
            DeliveryAttempt.attempt,
            DeliveryAttempt.status,
            DeliveryAttempt.error_class,
            DeliveryAttempt.started_at,
            DeliveryAttempt.finished_at,
        )
        .where(DeliveryAttempt.delivery_fk.in_([row.id for row in rows]))
        .order_by(DeliveryAttempt.delivery_fk, DeliveryAttempt.attempt)
    )
    by_delivery: dict[int, list[Any]] = {}
    for attempt in session.execute(attempts_statement):
        by_delivery.setdefault(attempt.delivery_fk, []).append(attempt)

    items = []
    for row in rows:
        history = by_delivery.get(row.id, [])
        latest = history[-1] if history else None
        activity = [
            _as_utc(attempt.finished_at or attempt.started_at) for attempt in history
        ]
        items.append(DeliveryRow(
            delivery_id=row.delivery_id,
            report_id=row.report_id,
            channel=row.channel,
            created_at=_as_utc(row.created_at),
            attempt_count=len(history),
            state=delivery_state([(attempt.attempt, attempt.status) for attempt in history]),
            latest_attempt=None if latest is None else DeliveryAttemptSummary(
                attempt=latest.attempt,
                status=latest.status,
                error_class=latest.error_class,
                started_at=_as_utc(latest.started_at),
                finished_at=_as_utc(latest.finished_at) if latest.finished_at else None,
            ),
            last_activity_at=max(activity) if activity else None,
        ))
    next_cursor = encode_cursor(ENDPOINT_DELIVERIES, [rows[-1].id]) if more else None
    return Page(items=items, next_cursor=next_cursor, limit=size)


# Public names for the shared plumbing reused by app/database/market_data_read.py.
as_utc = _as_utc
begin_read_only = _begin_read_only
page_rows = _page
keyset_before = _keyset_before
