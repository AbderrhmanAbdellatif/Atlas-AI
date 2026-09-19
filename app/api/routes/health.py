"""Health and readiness endpoints.

Split deliberately:
  /health/live  - is the process up? (never touches the database)
  /health/ready - can it actually serve? (checks dependencies)
Container orchestrators must not restart a healthy app because Postgres is
briefly unavailable, so liveness stays dependency-free.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.database.session import check_database_connection

router = APIRouter(tags=["health"])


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
def liveness(settings: Settings = Depends(get_settings)) -> LivenessResponse:
    return LivenessResponse(
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
    )


@router.get("/health/ready", response_model=ReadinessResponse, summary="Readiness probe")
def readiness(response: Response) -> ReadinessResponse:
    settings = get_settings()
    components: dict[str, ComponentHealth] = {}

    db_ok, db_error = check_database_connection(settings)
    components["database"] = ComponentHealth(
        status="ok" if db_ok else "error", detail=None if db_ok else db_error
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
def info() -> InfoResponse:
    """Non-sensitive runtime configuration snapshot (secrets redacted)."""
    settings = get_settings()
    return InfoResponse(
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        dry_run_only=settings.dry_run_only,
        config=settings.safe_dump(),
    )
