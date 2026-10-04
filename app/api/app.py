"""FastAPI application factory."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.api.routes import actions, health, operations, research
from app.config import Settings, get_settings
from app.database.session import check_database_connection, dispose_engine
from app.errors import ErrorCode, error_context
from app.observability import configure_logging, get_logger

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup/shutdown. Startup logs dependency state but does not hard-fail:
    the readiness probe is what reports an unavailable database."""
    settings: Settings = app.state.settings
    logger.info(
        "application_starting",
        app=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        dry_run_only=settings.dry_run_only,
    )

    db_ok, db_error_code = check_database_connection(settings)
    if db_ok:
        logger.info("database_reachable")
    else:
        logger.warning("database_unreachable_at_startup", error_code=db_error_code)

    try:
        yield
    finally:
        # Only this application's engine: another app in the same process may
        # still be serving from its own pool (F-03).
        dispose_engine(settings)
        logger.info("application_stopped")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Autonomous cryptocurrency market research and paper-trading system. "
            "Research and simulation only - this service places no real orders."
        ),
        lifespan=lifespan,
        docs_url="/docs" if settings.environment != "production" else None,
        redoc_url=None,
    )
    app.state.settings = settings

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Bind a request id to the log context and record latency."""
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        structlog.contextvars.clear_contextvars()
        # The path from the ASGI scope, not request.url: building the URL
        # parses the Host header, and a malformed one ("[::1") raised here,
        # before any route could refuse it (Phase 7 step 5B1b).
        structlog.contextvars.bind_contextvars(
            request_id=request_id, method=request.method, path=request.scope.get("path", "")
        )
        request.state.request_id = request_id
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("request_failed", duration_ms=_ms_since(started))
            # Build the 500 here rather than re-raising, so that an error
            # response carries the same x-request-id as a success does and
            # the client has something to quote in a bug report (QA-009).
            return JSONResponse(
                status_code=500,
                content={"detail": "Internal server error", "request_id": request_id},
                headers={"x-request-id": request_id},
            )
        response.headers["x-request-id"] = request_id
        logger.info(
            "request_completed",
            status_code=response.status_code,
            duration_ms=_ms_since(started),
        )
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        """Never leak internals (paths, SQL, credentials) to a client."""
        request_id = getattr(request.state, "request_id", None)
        logger.error("unhandled_exception", **error_context(exc, ErrorCode.INTERNAL_ERROR))
        content: dict[str, str] = {"detail": "Internal server error"}
        headers: dict[str, str] = {}
        if request_id:
            content["request_id"] = request_id
            headers["x-request-id"] = request_id
        return JSONResponse(status_code=500, content=content, headers=headers)

    app.include_router(health.router)
    # Phase 5: read-only views over the research record. No route in it
    # mutates anything, and none serves a stored hostile document.
    app.include_router(research.router)
    # Phase 7: read-only operational views over the Phase 6 tables, through
    # app.database.operations_read. Like /research, nothing in it mutates.
    app.include_router(operations.router)
    # Phase 7 step 5B1b: the one intentional mutation. It records a manual
    # research request and executes nothing (app/api/routes/actions.py).
    app.include_router(actions.router)
    return app


def _ms_since(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)
