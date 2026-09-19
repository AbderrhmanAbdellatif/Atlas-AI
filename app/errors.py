"""Safe error reporting.

The release review's root-cause finding was that the system *put* credentials
into the logging pipeline and then tried to clean the text. A driver's
exception message routinely embeds the whole DSN, so
``f"{type(exc).__name__}: {exc}"`` is a credential-bearing string by
construction - no amount of downstream redaction makes that a sound design.

So error reporting is built from an explicit allow-list of non-sensitive
facts: a stable error code, the exception class name, and the request id.
The exception *message* is never part of the structured payload. A
message-bearing traceback is still emitted for `logger.exception`, but that
is third-party text passing through the defensive sanitizer, not our
diagnostics.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    """Stable, greppable codes. Safe to show a client and to log."""

    DATABASE_UNAVAILABLE = "database_unavailable"
    DATABASE_CONFIG_INVALID = "database_config_invalid"
    MIGRATION_FAILED = "migration_failed"
    INTERNAL_ERROR = "internal_error"


# Exception class names that mean "the configuration itself is wrong" rather
# than "the server is down". Kept as names, not imported types, because the
# driver-specific ones are not all importable at this layer.
_CONFIG_ERROR_NAMES = frozenset(
    {"ArgumentError", "ValueError", "NoSuchModuleError", "TypeError"}
)


def classify_database_error(exc: BaseException) -> ErrorCode:
    """Map a database exception to a code without reading its message."""
    if type(exc).__name__ in _CONFIG_ERROR_NAMES:
        return ErrorCode.DATABASE_CONFIG_INVALID
    return ErrorCode.DATABASE_UNAVAILABLE


def error_context(exc: BaseException, code: ErrorCode) -> dict[str, Any]:
    """The only fields this project logs about an exception.

    Deliberately excludes ``str(exc)``. If a message is genuinely needed to
    diagnose an incident, read the traceback field - which is sanitized and,
    when ambiguous, suppressed entirely.
    """
    return {
        "error_code": str(code),
        "error_type": type(exc).__name__,
        "error_module": type(exc).__module__,
    }
