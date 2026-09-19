"""Structured logging setup.

JSON in production (one object per line, ready for any log shipper), plain
key=value in development. Configured once at startup; every module then uses
``get_logger(__name__)``.

Two properties this module must guarantee, both of which were QA findings:

* **Every** record reaches the sink as one structured event - including
  records emitted by stdlib loggers inside uvicorn, SQLAlchemy, Alembic and
  any third-party library (QA-005).
* **No** credential reaches the sink, whether it sits at the top level of the
  event, nested inside a dict, or embedded in a rendered traceback (QA-004).
"""

from __future__ import annotations

import logging
import sys
from typing import Any, TextIO, cast

import structlog

from app.config import Settings
from app.redaction import REDACTED, is_sensitive_key, redact_value, scrub_text

_configured = False

# Keys carrying data that is verbose rather than secret, and is dropped from
# the final event rather than redacted.
_INTERNAL_KEYS = ("_record", "_from_structlog")


def redact_event(
    _logger: Any, _method: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Redact the whole event, at every depth, including rendered exceptions.

    This runs *after* ``format_exc_info`` so the exception text it produces is
    scrubbed too; a traceback frequently carries a DSN or a ``password=`` in
    its message, which no key-name rule would ever catch.
    """
    for key in list(event_dict):
        if key in _INTERNAL_KEYS:
            continue
        if is_sensitive_key(key):
            event_dict[key] = REDACTED
        else:
            event_dict[key] = redact_value(event_dict[key])
    return event_dict


def _scrub_event_message(
    _logger: Any, _method: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Scrub the message itself, which callers build by interpolation."""
    event = event_dict.get("event")
    if isinstance(event, str):
        event_dict["event"] = scrub_text(event)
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

    # Processors shared by structlog loggers and stdlib records, so a line
    # from uvicorn is shaped exactly like a line from app code.
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.UnicodeDecoder(),
    ]

    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer()
        if settings.log_format == "json"
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    # Order matters: exceptions are rendered to text first, then redaction
    # runs over that text, then the event is rendered.
    tail_processors: list[structlog.types.Processor] = [
        structlog.processors.format_exc_info,
        _scrub_event_message,
        redact_event,
    ]

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *shared_processors,
            *tail_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
    )

    # ProcessorFormatter pulls *stdlib* records through the same processor
    # chain, which is what makes third-party logging structured and redacted.
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=[
            structlog.stdlib.ExtraAdder(),
            *shared_processors,
        ],
        processors=[
            *tail_processors,
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)

    for noisy in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(noisy)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
        uvicorn_logger.setLevel(max(level, logging.INFO))
    # SQLAlchemy at INFO logs every statement and its bound parameters, which
    # is both noisy and a data-leak risk. Statement logging is opt-in via
    # DATABASE_ECHO only.
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.database_echo else logging.WARNING
    )

    _configured = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name))
