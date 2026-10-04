"""Health and readiness endpoints.

Split deliberately:
  /health/live  - is the process up? (never touches the database)
  /health/ready - can it actually serve? (checks dependencies)
Container orchestrators must not restart a healthy app because Postgres is
briefly unavailable, so liveness stays dependency-free.

Every route takes its settings from the application instance (see
app/api/dependencies.py), never from the process-global accessor.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import settings_from_request
from app.config import Settings
from app.database.base import utcnow
from app.database.scheduler_status import read_scheduler_status
from app.database.session import check_database_connection, get_engine
from app.errors import classify_database_error, error_context
from app.observability import get_logger
from app.redaction import redact_url

logger = get_logger(__name__)

router = APIRouter(tags=["health"])

# What a client is told when a dependency is unavailable. The real reason is
# logged server-side with a request id; exposing the driver's exception text
# to an unauthenticated caller leaks host names, ports and configuration
# (QA-002).
_UNAVAILABLE_DETAIL = "dependency unavailable"


class ComponentHealth(BaseModel):
    status: Literal["ok", "error", "disabled", "degraded"]
    detail: str | None = None


class SchedulerHealth(ComponentHealth):
    """docs/phase-6.md S17: the existing component shape, plus the most recent
    attempt's status and age. Read from the shared persistence layer only -
    this module imports nothing from ``app.scheduler`` (S1.4)."""

    status: Literal["ok", "degraded", "disabled"]
    last_attempt_status: Literal["RUNNING", "SUCCEEDED", "FAILED", "SKIPPED"] | None = None
    last_attempt_age_seconds: int | None = None


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    # A union, so the scheduler component's extra fields are both serialized
    # and documented in the OpenAPI schema.
    components: dict[str, ComponentHealth | SchedulerHealth] = Field(default_factory=dict)


@router.get("/health", response_model=LivenessResponse, summary="Liveness probe")
@router.get("/health/live", response_model=LivenessResponse, include_in_schema=False)
def liveness(settings: Settings = Depends(settings_from_request)) -> LivenessResponse:
    return LivenessResponse(
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
    )


@router.get("/health/ready", response_model=ReadinessResponse, summary="Readiness probe")
def readiness(
    response: Response, settings: Settings = Depends(settings_from_request)
) -> ReadinessResponse:
    components: dict[str, ComponentHealth] = {}

    db_ok, db_error_code = check_database_connection(settings)
    if not db_ok:
        # Diagnosable internally, opaque externally. The code is a fixed
        # enum value, so logging it cannot leak configuration.
        logger.warning("readiness_database_unavailable", error_code=db_error_code)
    components["database"] = ComponentHealth(
        status="ok" if db_ok else "error", detail=None if db_ok else _UNAVAILABLE_DETAIL
    )

    # Reported, but not required for readiness: the app must stay usable with
    # Telegram and the LLM switched off (Phase 1 runs with both disabled).
    components["telegram"] = ComponentHealth(
        status="ok" if settings.telegram_configured else "disabled"
    )
    components["llm"] = ComponentHealth(status="ok" if settings.llm_configured else "disabled")

    # Reported, but not required for readiness either: a failed scheduled job
    # says nothing about whether this API can serve, and a 503 here would get
    # healthy API containers restarted. The API never schedules (S7).
    components["scheduler"] = _scheduler_health(settings, database_ok=db_ok)

    overall: Literal["ok", "degraded"] = "ok" if db_ok else "degraded"
    if overall != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(status=overall, version=settings.app_version, components=components)


def _scheduler_health(settings: Settings, *, database_ok: bool) -> SchedulerHealth:
    """Read scheduler status; never raise, never take a lock, never write."""
    if not database_ok:
        return SchedulerHealth(status="degraded", detail=_UNAVAILABLE_DETAIL)
    try:
        current = read_scheduler_status(get_engine(settings), now=utcnow())
    except Exception as exc:  # noqa: BLE001 - a health probe must answer
        code = classify_database_error(exc)
        logger.warning("readiness_scheduler_status_unavailable", **error_context(exc, code))
        return SchedulerHealth(status="degraded", detail=_UNAVAILABLE_DETAIL)
    return SchedulerHealth(
        status=current.status,
        last_attempt_status=current.last_attempt_status,
        last_attempt_age_seconds=current.last_attempt_age_seconds,
    )


class InfoConfig(BaseModel):
    """The configuration ``/info`` publishes: a closed allowlist, nothing else.

    Every field is named here and copied from ``Settings`` one by one in
    ``public_config``. A setting that is not listed - today's credentials,
    recipients, job definitions and connection details, or any setting added
    later - therefore cannot reach the response: there is no dump to filter
    and no denylist to keep up to date. ``extra="forbid"`` keeps the model
    itself closed, and the OpenAPI schema lists exactly these fields.

    These values come from the API process's own settings. They say nothing
    about how a separately deployed scheduler process is configured.
    """

    model_config = ConfigDict(extra="forbid")

    # Market data
    exchange_id: str
    market_symbols: list[str]
    market_timeframes: list[str]
    collection_interval_seconds: int

    # Scheduler configuration
    scheduler_enabled: bool
    scheduler_timezone: str
    scheduler_collection_enabled: bool
    scheduler_pipeline_interval_seconds: int | None
    scheduler_reconciliation_interval_seconds: int | None
    scheduler_misfire_grace_seconds: int

    # Research policy
    max_test_consultations_per_specification: int
    atlas_allow_new_test_consultation: bool


def _plain(value: str) -> str:
    """An allowlisted text setting, with any URL credentials still removed.

    The allowlist decides which settings are published; this only keeps the
    old value-level guarantee for those few free-text settings, in case one
    is ever misconfigured with a credential-bearing URL.
    """
    return redact_url(value) if "://" in value else value


def public_config(settings: Settings) -> InfoConfig:
    """Copy the allowlisted settings, by name, into the closed model."""
    return InfoConfig(
        exchange_id=_plain(settings.exchange_id),
        market_symbols=[_plain(symbol) for symbol in settings.market_symbols],
        market_timeframes=[_plain(timeframe) for timeframe in settings.market_timeframes],
        collection_interval_seconds=settings.collection_interval_seconds,
        scheduler_enabled=settings.scheduler_enabled,
        scheduler_timezone=_plain(settings.scheduler_timezone),
        scheduler_collection_enabled=settings.scheduler_collection_enabled,
        scheduler_pipeline_interval_seconds=settings.scheduler_pipeline_interval_seconds,
        scheduler_reconciliation_interval_seconds=settings.scheduler_reconciliation_interval_seconds,
        scheduler_misfire_grace_seconds=settings.scheduler_misfire_grace_seconds,
        max_test_consultations_per_specification=settings.max_test_consultations_per_specification,
        atlas_allow_new_test_consultation=settings.atlas_allow_new_test_consultation,
    )


class InfoResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app: str
    version: str
    environment: str
    dry_run_only: bool
    live_trading_supported: Literal[False] = False
    config: InfoConfig


@router.get("/info", response_model=InfoResponse, tags=["meta"])
def info(settings: Settings = Depends(settings_from_request)) -> InfoResponse:
    """Non-sensitive runtime configuration: an explicit allowlist (InfoConfig)."""
    return InfoResponse(
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        dry_run_only=settings.dry_run_only,
        config=public_config(settings),
    )
