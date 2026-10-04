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
    # Phase 2: market-data collection. Split by whether a retry could help.
    MARKET_DATA_UNAVAILABLE = "market_data_unavailable"   # transient: network
    MARKET_DATA_REJECTED = "market_data_rejected"         # the request is wrong
    MARKET_DATA_INVALID = "market_data_invalid"           # the response is unusable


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


# --- the allow-list -------------------------------------------------------
#
# Fields this project logs about a failure. Anything not on this list is a
# deliberate decision at a call site, not a default.
#
#   error_code    a fixed ErrorCode enum value
#   error_type    the exception class name
#   error_module  the module that defines it
#   request_id    the id echoed to the client, for correlation
#   duration_ms   elapsed time
#   status_code   the HTTP status
#   dialect/host/port/database   from safe_url_summary, built from parsed
#                                components so no credential is ever read
#
# Explicitly NOT logged, anywhere in this project:
#
#   * raw database URLs (use safe_url_summary)
#   * configuration objects (use Settings.safe_dump)
#   * authentication headers, tokens, keys
#   * HTTP request or response bodies
#   * arbitrary exception messages, i.e. str(exc)
#
# The one message-bearing channel that remains is the traceback attached by
# ``logger.exception``. That is third-party text, so it passes through
# app.redaction.sanitize_text, which parses what it can and suppresses the
# whole field when it cannot.
#
# LIMITATION, stated plainly: free-text credential detection is heuristic
# and cannot be complete. It recognises credentials by key name, by URL
# structure, or by a serialized document it can parse. A bare secret with
# none of those - a token logged on its own, an opaque binary payload -
# is indistinguishable from ordinary data and will pass through. That is
# why this module exists: the defence is not to detect credentials in
# messages, it is to not put them there. Binary payloads are reduced to
# ``<bytes len=N>`` for the same reason.

SAFE_DIAGNOSTIC_FIELDS: frozenset[str] = frozenset(
    {
        # failure diagnostics
        "error_code",
        "error_type",
        "error_module",
        # request correlation and timing
        "request_id",
        "duration_ms",
        "status_code",
        # from safe_url_summary - parsed components, never the credential
        "dialect",
        "host",
        "port",
        "database",
        "engines",
        # startup identity: fixed configuration values, no user data
        "app",
        "version",
        "environment",
        "dry_run_only",
        # audit trail
        "component",
        "event_type",
        # --- Phase 3: backtesting ---------------------------------------
        # Added deliberately, one name at a time, with the reason each one
        # cannot carry a secret or user data:
        #   experiment_id - a UUID this system generated;
        #   strategy      - a class constant from app/strategies;
        #   symbol,
        #   timeframe     - validated configuration values, same category as
        #                   "database" and "host" above;
        #   status,
        #   reason        - members of ExperimentStatus / a fixed set of
        #                   dataset-policy reasons, never free text;
        #   bars, trades,
        #   orders        - integer counts.
        # A free-text field (an exception message, a detail string) is still
        # not on this list and still must not be logged.
        "experiment_id",
        "strategy",
        "symbol",
        "timeframe",
        "status",
        "reason",
        "bars",
        "trades",
        "orders",
        # --- Phase 4: research ------------------------------------------
        # The evaluation log line names the specification it ran, from the
        # verified stored record (P4F-01), so a reader can tie a log entry
        # to a rule without trusting the caller:
        #   specification_hash    - the SHA-256 of a document this system
        #                           canonicalised; a digest, not content,
        #                           and never a credential;
        #   specification_version - an integer row version.
        # Neither can carry user data or model output: both are read off a
        # persisted SpecificationRecord, and the document itself is still
        # not logged.
        "specification_hash",
        "specification_version",
        # --- Phase 5: cross-run evaluation ------------------------------
        # The evaluation layer logs which report it produced, so a figure in
        # a later Telegram message (Phase 6) can be traced to the run that
        # computed it:
        #   report_kind - a member of ReportKind, a fixed vocabulary;
        #   report_hash - the SHA-256 of a canonical payload this system
        #                 assembled. A digest, not content, and computed
        #                 from rows that are themselves already stored.
        # The payload itself is never logged, and neither is any filter a
        # caller supplied.
        "report_kind",
        "report_hash",
        # Phase 6 scheduling identity. A logical job key is a SHA-256 over a
        # job's identity and a lock key is derived from it, so both name a job
        # without disclosing what it was configured to do - the configuration
        # itself is never logged. The remaining three are booleans.
        "logical_job_key",
        "lock_key",
        "acquired",
        "released",
        # Which mechanism provided exclusion, and whether it provided any. Both
        # are fixed vocabulary or a boolean - see LockHandle.
        "backend",
        "exclusion_guaranteed",
        # Phase 6 claim and attempt identifiers. A scheduled job id and a job
        # attempt id are opaque UUIDs, an attempt is a small integer, a
        # correlation id threads log lines together, and claim_outcome and
        # job_type are closed vocabularies. None of them carries the job's
        # configuration, which is what would actually be worth redacting.
        "scheduled_job_id",
        "job_attempt_id",
        "attempt",
        "correlation_id",
        "claim_outcome",
        "job_type",
        # Why an attempt did not succeed. A closed vocabulary (JobErrorClass),
        # never an exception message - which is the field that would actually
        # carry a credential. Distinct from error_code above, which belongs to
        # the Phase 1 failure taxonomy.
        "error_class",
        # Bounded ASCII identifiers only; unsafe keys/values are never logged.
        "dropped_fields",
        "unsafe_dropped_field_count",
        # Phase 6 delivery (S18). A channel and an outcome are closed
        # vocabularies; a delivery id is an opaque UUID; recipient_key is the
        # SHA-256 fingerprint of an allowlist name - never a destination.
        "channel",
        "delivery_id",
        "outcome",
        "recipient_key",
        # Phase 6 scheduler service (step 13). A stage is a fixed label built
        # by trusted code ("collection", "research:development", ...); a fire
        # time is the trigger's canonical UTC instant; the rest are counts or
        # a closed vocabulary. No configuration value, recipient or payload.
        "stage",
        "stages",
        "scheduled_for",
        "jobs",
        "reconciled",
        "refused",
        # Phase 7 step 5B1b. A manual research request's public id: a UUID4
        # the server generated, never a value a client sent - the same
        # category as job_attempt_id. It ties the HTTP request_id to the
        # request it recorded. The idempotency key is deliberately not here.
        "run_request_id",
    }
)


def is_safe_diagnostic_field(name: str) -> bool:
    """True when a field name is on the documented allow-list."""
    return name in SAFE_DIAGNOSTIC_FIELDS
