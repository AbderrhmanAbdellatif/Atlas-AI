"""Structured logging setup.

JSON in production (one object per line, ready for any log shipper), coloured
key=value in development. Configured once at startup; every module then uses
``structlog.get_logger(__name__)``.
"""

from __future__ import annotations

import logging
import sys
from typing import Any, TextIO, cast

import structlog

from app.config import Settings

_configured = False

# Keys whose values must never reach a log line, whatever a caller passes.
_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "telegram_bot_token",
        "llm_api_key",
        "database_url",
    }
)


def _redact_sensitive(
    _logger: Any, _method: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Last line of defence: blank out sensitive keys anywhere in the event."""
    for key in list(event_dict):
        if key.lower() in _SENSITIVE_KEYS:
            event_dict[key] = "***"
    return event_dict


def configure_logging(
    settings: Settings, *, force: bool = False, stream: TextIO | None = None
) -> None:
    """Install the structlog + stdlib logging pipeline. Idempotent.

    ``stream`` overrides the output sink (used by tests); production always
    writes to stdout so the container runtime collects the logs.
    """
    global _configured
    if _configured and not force:
        return

    level = getattr(logging, settings.log_level)

    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
        _redact_sensitive,
    ]

    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer()
        if settings.log_format == "json"
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    # Emit through stdlib logging (not PrintLogger) so that uvicorn,
    # sqlalchemy and alembic records share one sink and one format, and so
    # add_logger_name has a real logger to read the name from.
    logging.basicConfig(
        format="%(message)s",
        stream=stream or sys.stdout,
        level=level,
        force=True,
    )

    structlog.configure(
        processors=[*shared_processors, structlog.processors.format_exc_info, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
    )
    for noisy in ("uvicorn.access", "uvicorn.error"):
        logging.getLogger(noisy).setLevel(max(level, logging.INFO))
    # SQLAlchemy at INFO logs every statement and its bound parameters, which
    # is both noisy and a data-leak risk. Statement logging is opt-in via
    # DATABASE_ECHO only.
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.database_echo else logging.WARNING
    )

    _configured = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name))
