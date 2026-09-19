"""Central redaction primitives.

One implementation, used by configuration dumps, log events and error
responses alike. Redaction that lives in several places drifts apart, and the
weakest copy becomes the leak - QA-001 and QA-004 were both instances of that.

Three layers, applied together:

1. **Key-based** - a mapping key whose *name* marks it as a credential, at any
   nesting depth.
2. **URL-based** - userinfo *and* credential-bearing query parameters in a
   connection string (``?password=...`` is as much a password as ``:pw@``).
3. **Pattern-based** - ``password=<value>`` style text inside free-form
   strings, including rendered exception messages and tracebacks, which no
   key-based rule can reach.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

REDACTED = "***"

# Key names whose value is a credential. Matched case-insensitively, and also
# as a substring, so `db_password` or `TELEGRAM_BOT_TOKEN` are both covered.
SENSITIVE_KEY_PARTS: tuple[str, ...] = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "access_key",
    "private_key",
    "authorization",
    "credential",
    "dsn",
    "database_url",
)

# Query-parameter names that carry credentials in common database DSNs.
SENSITIVE_QUERY_PARAMS = frozenset(
    {"password", "passwd", "pwd", "sslpassword", "token", "secret", "api_key", "apikey"}
)

# `password=value`, `token: value`, `"secret":"value"` inside free text.
_INLINE_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization)"
    r"(\"?\s*[:=]\s*\"?)"
    r"([^\s,;&'\"}\)]+)"
)

# userinfo inside any URL that appears in free text.
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^/\s:@]+)(:[^/\s@]*)?@")


def is_sensitive_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(part in lowered for part in SENSITIVE_KEY_PARTS)


def redact_url(url: str) -> str:
    """Redact userinfo and credential query parameters in a connection URL.

    Non-URL input is returned unchanged, and a URL that cannot be parsed is
    redacted conservatively by the text scrubber rather than passed through.
    """
    if not isinstance(url, str) or "://" not in url:
        return url

    try:
        parts = urlsplit(url)
    except ValueError:
        return scrub_text(url)

    netloc = parts.netloc
    has_userinfo = "@" in netloc
    if has_userinfo:
        host = netloc.rsplit("@", 1)[1]
        netloc = f"{REDACTED}:{REDACTED}@{host}"

    query = parts.query
    pairs = parse_qsl(query, keep_blank_values=True) if query else []
    has_secret_param = any(key.lower() in SENSITIVE_QUERY_PARAMS for key, _ in pairs)
    if has_secret_param:
        query = "&".join(
            f"{key}={REDACTED}" if key.lower() in SENSITIVE_QUERY_PARAMS else f"{key}={value}"
            for key, value in pairs
        )

    if not has_userinfo and not has_secret_param:
        # Nothing to redact. Returned verbatim rather than round-tripped
        # through urlunsplit, which normalises away meaningful detail - a
        # SQLite path such as ``sqlite:///./local.db`` loses a slash.
        return url

    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def scrub_text(text: str) -> str:
    """Remove credential-looking substrings from free-form text.

    Applied to exception messages and tracebacks, where a secret can appear
    with no key name attached to it.
    """
    if not isinstance(text, str) or not text:
        return text
    scrubbed = _URL_USERINFO.sub(rf"\1{REDACTED}:{REDACTED}@", text)
    scrubbed = _INLINE_SECRET.sub(rf"\1\2{REDACTED}", scrubbed)
    return scrubbed


def redact_value(value: Any, *, _depth: int = 0) -> Any:
    """Recursively redact a value: mappings, sequences and strings alike."""
    if _depth > 12:  # defensive: never recurse without bound on hostile input
        return REDACTED

    if isinstance(value, Mapping):
        return {
            key: REDACTED if is_sensitive_key(key) else redact_value(item, _depth=_depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)) or (
        isinstance(value, Sequence) and not isinstance(value, (str, bytes))
    ):
        redacted = [redact_value(item, _depth=_depth + 1) for item in value]
        return type(value)(redacted) if isinstance(value, (list, tuple)) else redacted
    if isinstance(value, str):
        return scrub_text(redact_url(value) if "://" in value else value)
    return value
