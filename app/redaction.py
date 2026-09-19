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

import ast
import json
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
# Quoted alternatives understand backslash escapes: `"prefix\"SECRET"` is
# one value, not a value ending at the escaped quote. Getting this wrong is
# what leaked a secret through json.dumps output (R-01).
_QUOTED_VALUE = r"\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'"

_INLINE_SECRET = re.compile(
    rf"(?i)([\"']?{_SECRET_WORD}[\"']?)(\s*[:=]\s*)"
    rf"(?:{_QUOTED_VALUE}|([^\s,;&\"'}}\)\]]+))"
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


def safe_url_summary(url: str) -> dict[str, object]:
    """Allow-listed, non-sensitive facts about a connection URL.

    Preferred over ``redact_url`` for log fields: the result is *built from*
    the harmless components rather than derived by removing the harmful ones,
    so a parser change cannot turn it into a leak. Nothing here can contain
    a password, because the password is never read.
    """
    summary: dict[str, object] = {"dialect": None, "host": None, "port": None, "database": None}
    try:
        parsed = make_url(url)
    except Exception:  # noqa: BLE001 - diagnostics must never raise
        if isinstance(url, str) and "://" in url:
            summary["dialect"] = url.split("://", 1)[0]
        return summary

    summary["dialect"] = parsed.drivername
    summary["host"] = parsed.host
    summary["port"] = parsed.port
    summary["database"] = parsed.database
    return summary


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


SUPPRESSED = "<suppressed: unsafe text>"

# A credential key name followed by a separator, used only to *detect*
# whether a string still carries something credential-shaped. Detection is
# deliberately broader than replacement: a false positive costs a suppressed
# log field, a false negative costs a leaked secret.
_CREDENTIAL_MARKER = re.compile(rf"(?i)[\"']?\b{_SECRET_WORD}\b[\"']?\s*[:=]")

_URL_SCHEME = re.compile(r"[a-zA-Z][a-zA-Z0-9+.\-]*://")
_HOST_AFTER_AT = re.compile(r"[A-Za-z0-9._\-\[\]]+(:\d+)?([/?#]|$|[\s,;\"')\]}])")


def _redact_embedded_urls(text: str) -> str:
    """Redact userinfo in URLs embedded in a sentence.

    This is a small parser, not a pattern: for each ``scheme://`` it takes
    the **last** ``@`` that is followed by something host-shaped, and treats
    everything between as userinfo. That is what makes a password containing
    a space, a ``#`` or a ``/`` fall inside the redacted span - the cases the
    previous regex ended early on.
    """
    result: list[str] = []
    cursor = 0
    for scheme_match in _URL_SCHEME.finditer(text):
        if scheme_match.start() < cursor:
            continue
        authority_start = scheme_match.end()
        rest = text[authority_start:]

        last_at: int | None = None
        for at_match in re.finditer("@", rest):
            if _HOST_AFTER_AT.match(rest[at_match.end() :]):
                last_at = at_match.start()
        if last_at is None:
            continue

        userinfo = rest[:last_at]
        if not userinfo or userinfo == REDACTED:
            continue
        user, separator, password = userinfo.partition(":")
        replacement = f"{user}:{REDACTED}" if separator else REDACTED

        result.append(text[cursor:authority_start])
        result.append(replacement)
        cursor = authority_start + last_at

    result.append(text[cursor:])
    return "".join(result)


def _redact_serialized_structure(text: str) -> str | None:
    """Re-serialise a JSON document or Python literal with values redacted.

    ``json.dumps({"password": 'a"b'})`` and ``repr({'password': 'x'})`` are
    *parseable*, so they are parsed and redacted structurally instead of
    being pattern-matched. That removes the entire class of quoting and
    escaping bugs: the parser, not a regex, decides where a value ends.
    Returns None when the text is not such a document.
    """
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return None

    try:
        parsed = json.loads(stripped)
    except (ValueError, TypeError):
        try:
            parsed = ast.literal_eval(stripped)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            return None
        try:
            return repr(redact_value(parsed))
        except Exception:  # noqa: BLE001 - fail closed
            return SUPPRESSED

    try:
        return json.dumps(redact_value(parsed))
    except (TypeError, ValueError):
        return SUPPRESSED


def _is_fully_redacted_value(tail: str) -> bool:
    """True when the text after a credential key is exactly the marker.

    The check requires a proper terminator after the marker. A partially
    replaced value such as ``"***"SECRET"`` starts with the marker but is not
    the whole value, and must not be treated as safe.
    """
    for form in (f'"{REDACTED}"', f"'{REDACTED}'", REDACTED):
        if not tail.startswith(form):
            continue
        remainder = tail[len(form) :]
        if not remainder or remainder[0] in ",;}])\n\r\t &":
            return True
    return False


def contains_credential_marker(text: str) -> bool:
    """True when the text still looks like it carries a live credential.

    Used as the final gate, after every redaction layer has run. It checks
    for two shapes: a credential key whose value is not the redaction
    marker, and URL userinfo with a password that is not the marker.
    """
    if not isinstance(text, str) or not text:
        return False

    for marker in _CREDENTIAL_MARKER.finditer(text):
        tail = text[marker.end() :].lstrip()
        if not tail:
            continue
        if _is_fully_redacted_value(tail):
            continue
        return True

    for scheme_match in _URL_SCHEME.finditer(text):
        rest = text[scheme_match.end() :]
        for at_match in re.finditer("@", rest):
            if not _HOST_AFTER_AT.match(rest[at_match.end() :]):
                continue
            userinfo = rest[: at_match.start()]
            _, separator, password = userinfo.partition(":")
            if separator and password != REDACTED:
                return True
    return False


def sanitize_text(text: str, *, suppress_if_unsafe: bool = True) -> str:
    """Make free-form text safe to emit, in four layers.

    1. **Structural** - a JSON document or Python literal is parsed and
       re-serialised with its values redacted. The parser decides where a
       value ends, so quoting and escaping cannot be got wrong.
    2. **URL parsing** - userinfo in embedded URLs is located by scanning for
       the last host-anchored ``@``, which tolerates any password character.
    3. **Patterns** - a defensive layer for third-party text that fits
       neither of the above.
    4. **Gate** - if anything credential-shaped survives, the whole string is
       replaced by ``SUPPRESSED``. A suppressed log field costs diagnostics;
       a surviving fragment costs a secret. This is the deliberate trade-off
       the release review asked for.

    Layers 1-3 are best-effort; layer 4 is the boundary. Even so, this is
    not a guarantee for *arbitrary* text: a bare secret carrying no key
    name, no URL and no recognisable structure is indistinguishable from
    ordinary data and will pass. Credentials must not be interpolated into
    messages in the first place - see app/observability.py.
    """
    if not isinstance(text, str) or not text:
        return text

    structural = _redact_serialized_structure(text)
    if structural is not None:
        text = structural

    text = _redact_embedded_urls(text)
    text = _AUTH_FIELD.sub(rf"\1\2{REDACTED}", text)
    text = _AUTH_SCHEME.sub(rf"\1\2{REDACTED}", text)
    text = _INLINE_SECRET.sub(_inline_replacement, text)

    if suppress_if_unsafe and contains_credential_marker(text):
        return SUPPRESSED
    return text


def scrub_text(text: str) -> str:
    """Backwards-compatible alias for :func:`sanitize_text`."""
    return sanitize_text(text)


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
