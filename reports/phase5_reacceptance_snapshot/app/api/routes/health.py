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
from pydantic import BaseModel, Field

from app.api.dependencies import settings_from_request
from app.config import Settings
from app.database.session import check_database_connection
from app.observability import get_logger

logger = get_logger(__name__)

router = APIRouter(tags=["health"])

# What a client is told when a dependency is unavailable. The real reason is
# logged server-side with a request id; exposing the driver's exception text
# to an unauthenticated caller leaks host names, ports and configuration
# (QA-002).
_UNAVAILABLE_DETAIL = "dependency unavailable"


class ComponentHealth(BaseModel):
    status: Literal["ok", "error", "disabled"]
    detail: str | None = None


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"
    app: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    components: dict[str, ComponentHealth] = Field(default_factory=dict)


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

    overall: Literal["ok", "degraded"] = "ok" if db_ok else "degraded"
    if overall != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(status=overall, version=settings.app_version, components=components)


class InfoResponse(BaseModel):
    app: str
    version: str
    environment: str
    dry_run_only: bool
    live_trading_supported: Literal[False] = False
    config: dict[str, object]


@router.get("/info", response_model=InfoResponse, tags=["meta"])
def info(settings: Settings = Depends(settings_from_request)) -> InfoResponse:
    """Non-sensitive runtime configuration snapshot (secrets redacted)."""
    return InfoResponse(
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        dry_run_only=settings.dry_run_only,
        config=settings.safe_dump(),
    )
