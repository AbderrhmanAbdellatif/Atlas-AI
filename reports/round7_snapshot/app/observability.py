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
from app.redaction import (
    REDACTED,
    is_sensitive_key,
    normalize_binary,
    redact_value,
    sanitize_text,
    to_safe_json_value,
)

_configured = False

# Keys carrying data that is verbose rather than secret, and is dropped from
# the final event rather than redacted.
_INTERNAL_KEYS = ("_record", "_from_structlog")

# Fields holding a rendered traceback. Sanitized line by line so the frames
# survive even when one line has to be suppressed.
_TRACEBACK_KEYS = ("exception", "stack")


# Keys holding live objects that later processors need intact, and which
# must therefore not be walked by the binary policy.
_OPAQUE_KEYS = ("exc_info", "_record", "_from_structlog")


def enforce_binary_policy(
    _logger: Any, _method: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Reduce every binary value to a description, before anything decodes it.

    This is the **first** processor in the chain. Order is the whole point:
    a decoding stage ahead of the policy turns bytes into text that the
    policy can no longer recognise as binary, and the content then flows on
    to the sink. That was AC-01, and it is why
    ``structlog.processors.UnicodeDecoder`` is no longer installed - its
    entire purpose (decode bytes to str) contradicts the policy (never
    render byte content).

    ``exc_info`` and structlog's own bookkeeping keys are skipped: they hold
    live objects that ``format_exc_info`` and ``remove_processors_meta``
    consume later.
    """
    for key in list(event_dict):
        if key in _OPAQUE_KEYS:
            continue
        event_dict[key] = normalize_binary(event_dict[key])
    return event_dict


class BinaryPolicyFilter(logging.Filter):
    """Apply the binary policy to a LogRecord before its message is rendered.

    ``ProcessorFormatter`` builds the event by calling
    ``LogRecord.getMessage()``, which runs ``str(self.msg)`` and
    ``self.msg % self.args``. Both happen inside the formatter, i.e. after
    every structlog processor has had its chance, so bytes passed as the
    message or as an argument were rendered as ``b'...'`` and reached the
    sink (R6-01).

    A handler filter is the narrowest hook that still runs earlier:
    ``Handler.handle()`` applies filters, then calls ``emit()``, which
    formats. Installing it on this project's handler leaves Python's
    logging machinery and every other handler untouched.

    Only binary values are rewritten. ``%``-formatting, exception info,
    stack info and every other attribute are left exactly as they were, so
    ``logger.warning("count=%d", 3)`` still renders ``count=3``.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, (bytes, bytearray, memoryview)):
            record.msg = normalize_binary(record.msg)
        elif not isinstance(record.msg, str):
            # A dict or object used as the message may itself contain bytes.
            record.msg = normalize_binary(record.msg)

        if record.args:
            # normalize_binary preserves the container type, so a tuple of
            # positional args stays a tuple and a mapping for %(name)s
            # formatting stays a mapping.
            record.args = normalize_binary(record.args)

        return True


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
        elif key in _TRACEBACK_KEYS and isinstance(event_dict[key], str):
            event_dict[key] = _sanitize_traceback(event_dict[key])
        else:
            event_dict[key] = redact_value(event_dict[key])
    return event_dict


def _sanitize_traceback(text: str) -> str:
    """Sanitize a rendered traceback one line at a time.

    Treating the traceback as a single blob meant that one unsafe line -
    typically the exception message, or a source line that happens to
    contain a credential - suppressed the entire field, discarding the
    frames that make it worth logging. Per-line handling keeps the
    structure: only the lines that cannot be made safe are replaced, and
    the suppression decision is still per-line fail-closed.
    """
    return "\n".join(sanitize_text(line) for line in text.split("\n"))


def _scrub_event_message(
    _logger: Any, _method: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Scrub the message itself, which callers build by interpolation.

    The event is normalised first: a caller may pass a dict or bytes as the
    message, and those must go through the same sanitizer as a string.
    """
    event = event_dict.get("event")
    if isinstance(event, str):
        event_dict["event"] = sanitize_text(event)
    elif event is not None:
        event_dict["event"] = sanitize_text(str(to_safe_json_value(event)))
    return event_dict


def normalize_for_serialization(
    _logger: Any, _method: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Last stage before rendering: guarantee JSON-safe types.

    Without this, the renderer falls back on ``repr`` for any value it does
    not understand - which happens *after* every sanitization stage and so
    can reintroduce text that was never checked. That was RF-02: nested
    ``bytes`` survived redaction untouched and the JSON renderer turned them
    into ``b'{"password": "..."}'`` in the final line.
    """
    return {str(key): to_safe_json_value(value) for key, value in event_dict.items()}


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
        # First, before any stage can decode or stringify a value.
        enforce_binary_policy,
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        # No UnicodeDecoder: decoding bytes to str is exactly what the
        # binary policy forbids, and it ran before the policy could see
        # them (AC-01). Binary values are described, never decoded.
    ]

    # `default` is a belt-and-braces guard: normalize_for_serialization
    # should already have removed every non-JSON type, so this must never
    # fire. If it ever does, it emits a type name, never a repr.
    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer(default=lambda obj: f"<{type(obj).__name__}>")
        if settings.log_format == "json"
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    # Order matters: exceptions are rendered to text first, then redaction
    # runs over that text, then the event is rendered.
    tail_processors: list[structlog.types.Processor] = [
        structlog.processors.format_exc_info,
        _scrub_event_message,
        redact_event,
        # Runs last, so nothing between it and the renderer can reintroduce
        # an unrenderable type (RF-02).
        normalize_for_serialization,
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
    # Runs before the formatter calls getMessage(), which is the only place
    # binary msg/args can still be caught (R6-01). Scoped to this handler.
    handler.addFilter(BinaryPolicyFilter())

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
