"""Central redaction primitives.

One implementation, used by configuration dumps, log events and error
responses alike. Redaction that lives in several places drifts apart, and the
weakest copy becomes the leak.

Three layers, applied together:

1. **Key-based** - a mapping key whose *name* marks it as a credential, at any
   nesting depth.
2. **URL-based** - userinfo *and* credential-bearing query parameters in a
   connection string. Database URLs are parsed with SQLAlchemy's own parser,
   because that is the parser that decides what the password actually is: a
   generic URL splitter disagrees with it on passwords containing ``#`` or
   ``/``, and the disagreement is a leak (F-01).
3. **Pattern-based** - ``password=<value>`` style text inside free-form
   strings, including quoted values, values containing spaces, and
   ``Authorization: Bearer <token>`` headers (F-02). These reach the logs
   through rendered exception messages, where no key-based rule can see them.

Every public function here is fail-closed: when the input cannot be parsed
with confidence, it is redacted more aggressively rather than passed through.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from sqlalchemy.engine import make_url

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

_SECRET_WORD = r"(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)"

# An Authorization header or field: the whole value is the credential,
# including the scheme's argument, so it is consumed to the end of the line.
_AUTH_FIELD = re.compile(
    r"(?i)\b(proxy-authorization|authorization)(\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\n,;}]+)"
)

# `Bearer <token>` / `Basic <token>` wherever it appears, even without a
# preceding field name.
_AUTH_SCHEME = re.compile(r"(?i)\b(bearer|basic|digest|apikey)(\s+)([^\s,;\"'}\]]+)")

# `password=value`, `password='value'`, `password="two words"`, `"secret": "v"`.
# The quoted alternatives come first so a quoted value is consumed whole,
# spaces included - matching the bare alternative first would stop at the
# first space and leave the rest of the secret in the clear.
_INLINE_SECRET = re.compile(
    rf"(?i)(\"?{_SECRET_WORD}\"?)(\s*[:=]\s*)"
    r"(?:\"([^\"]*)\"|'([^']*)'|([^\s,;&\"'}\)\]]+))"
)

# userinfo inside any URL that appears in free text.
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^/\s:@]+)(:[^\s@]*)?@")


def is_sensitive_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(part in lowered for part in SENSITIVE_KEY_PARTS)


def _redact_query(query: str) -> tuple[str, bool]:
    """Redact credential query parameters. Returns (query, changed)."""
    if not query:
        return query, False
    pairs = parse_qsl(query, keep_blank_values=True)
    if not any(key.lower() in SENSITIVE_QUERY_PARAMS for key, _ in pairs):
        return query, False
    return (
        "&".join(
            f"{key}={REDACTED}" if key.lower() in SENSITIVE_QUERY_PARAMS else f"{key}={value}"
            for key, value in pairs
        ),
        True,
    )


def _redact_query_mapping(query: object) -> tuple[dict[str, object], bool]:
    """Redact SQLAlchemy's already-parsed query mapping."""
    if not isinstance(query, Mapping) or not query:
        return {}, False
    changed = any(key.lower() in SENSITIVE_QUERY_PARAMS for key in query)
    if not changed:
        return dict(query), False
    return (
        {
            key: (_PLACEHOLDER if key.lower() in SENSITIVE_QUERY_PARAMS else value)
            for key, value in query.items()
        },
        True,
    )


# Substituted after rendering. SQLAlchemy percent-encodes whatever it is
# given, so `***` would come out as `%2A%2A%2A`; an alphanumeric placeholder
# passes through untouched and is swapped for the real marker afterwards.
_PLACEHOLDER = "ATLASREDACTEDVALUE"


def _is_ambiguous_authority(url: str) -> bool:
    """True when the authority section cannot be split with confidence.

    More than one ``@`` before the path means the host/password boundary
    depends on the parser, and parsers disagree. Anything ambiguous is
    redacted wholesale rather than guessed at.
    """
    after_scheme = url.split("://", 1)[1]
    authority = re.split(r"[/?#]", after_scheme, maxsplit=1)[0]
    return authority.count("@") > 1


def _redact_database_url(url: str) -> str | None:
    """Redact a URL using SQLAlchemy's parser, or return None if it is not one.

    SQLAlchemy's parser is authoritative here: whatever it reports as the
    password is what the driver will send, regardless of which characters it
    contains. A generic URL splitter disagrees with it on ``#`` and ``/``,
    and that disagreement was F-01.
    """
    try:
        parsed = make_url(url)
    except Exception:
        return None

    password = parsed.password
    # SQLAlchemy has already parsed the query; re-splitting the raw string
    # with urlsplit would raise on values it accepts but RFC-3986 does not
    # (a bracket, for instance, is read as a malformed IPv6 literal).
    redacted_query, query_changed = _redact_query_mapping(parsed.query)

    if _is_ambiguous_authority(url):
        return f"{parsed.drivername}://{REDACTED}"

    if password is None and not query_changed:
        # Nothing to redact; returned verbatim so that a SQLite path such as
        # ``sqlite:///./local.db`` is not normalised into something else.
        return url

    redacted = parsed
    if password is not None:
        redacted = redacted.set(password=_PLACEHOLDER)
    if query_changed:
        redacted = redacted.set(query=redacted_query)

    result = redacted.render_as_string(hide_password=False).replace(_PLACEHOLDER, REDACTED)

    # Fail closed: if the original credential survived rendering, fall back to
    # something that cannot contain it. Only the part after the scheme is
    # examined - a one-character password would otherwise match a letter of
    # the driver name and make every URL collapse to the conservative form.
    if password and password in result.split("://", 1)[-1]:
        return f"{parsed.drivername}://{REDACTED}"
    return result


def redact_url(url: str) -> str:
    """Redact userinfo and credential query parameters in a URL.

    Non-URL input is returned unchanged. A URL that cannot be parsed with
    confidence is scrubbed by the text rules rather than trusted.

    This function must never raise: it runs inside the /info handler and
    inside the logging pipeline, where an exception would either turn a
    configuration read into a 500 or lose the log line entirely.
    """
    if not isinstance(url, str) or "://" not in url:
        return url

    try:
        return _redact_url_unsafe(url)
    except Exception:  # noqa: BLE001 - fail closed, never fail loud
        scheme = url.split("://", 1)[0]
        return f"{scheme}://{REDACTED}"


def _redact_url_unsafe(url: str) -> str:
    from_database_parser = _redact_database_url(url)
    if from_database_parser is not None:
        return from_database_parser

    # Not a URL SQLAlchemy recognises: fall back to a generic split.
    try:
        parts = urlsplit(url)
    except ValueError:
        return scrub_text(url)

    netloc = parts.netloc
    has_userinfo = "@" in netloc
    if has_userinfo:
        netloc = f"{REDACTED}:{REDACTED}@{netloc.rsplit('@', 1)[1]}"

    query, query_changed = _redact_query(parts.query)
    if not has_userinfo and not query_changed:
        return scrub_text(url)

    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def _inline_replacement(match: re.Match[str]) -> str:
    key, separator = match.group(1), match.group(2)
    if match.group(3) is not None:  # double-quoted value
        return f'{key}{separator}"{REDACTED}"'
    if match.group(4) is not None:  # single-quoted value
        return f"{key}{separator}'{REDACTED}'"
    return f"{key}{separator}{REDACTED}"


def scrub_text(text: str) -> str:
    """Remove credential-looking substrings from free-form text.

    Applied to exception messages, tracebacks and log messages, where a
    secret can appear with no key name attached to it.
    """
    if not isinstance(text, str) or not text:
        return text
    scrubbed = _URL_USERINFO.sub(rf"\1{REDACTED}:{REDACTED}@", text)
    scrubbed = _AUTH_FIELD.sub(rf"\1\2{REDACTED}", scrubbed)
    scrubbed = _AUTH_SCHEME.sub(rf"\1\2{REDACTED}", scrubbed)
    scrubbed = _INLINE_SECRET.sub(_inline_replacement, scrubbed)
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
