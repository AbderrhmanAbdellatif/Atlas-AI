"""Persisted Phase 5 report row -> deterministic message payload (S15, step 10).

The formatter may read a persisted report. It may not produce one (S6). It
selects, orders, labels, renders and truncates - and nothing else:

* **no recomputation.** Every value is rendered from what the row stores:
  numbers from their stored canonical strings, counts from their stored
  integers. It computes no metric, aggregate, rank or verdict, and it never
  re-orders a stored list - ``ranking.ranked`` in particular (S6);
* **no query.** It takes no session, and it reads only attributes the row
  already has loaded (``vars(row)``), so an expired ORM instance cannot make it
  issue a lazy SELECT. A missing attribute is rendered as an absence;
* **no clock, locale, randomness, network or model.** Same row, same bytes,
  any machine (S15). Mapping keys are sorted; lists keep their stored order;
  labels are fixed ASCII and contain no digits, so every number in the output
  comes from the row (S19's property test);
* **total.** Any row renders and nothing here raises. Every traversal is
  bounded: rendering stops at :data:`MAX_DEPTH` levels of nesting and after
  :data:`MAX_RENDERED_NODES` values, saying so; the integrity preflight is
  iterative, so no stored depth can exhaust the Python stack (P6S10-04);
* **absence is explicit.** ``None`` renders as ``not available``, never ``0``
  or a dash (S15). An empty section says ``none``;
* **truncation says so, at every depth.** Any list longer than
  :data:`MAX_LIST_ITEMS` shows its first entries and then :data:`TRUNCATED`.
  There is no second rendering path that could skip the rule (P6S10-03).

**Display safety is the formatter's own, not the log redactor's** (P6S10-01,
P6S10-02). Every string that reaches the text - values, mapping keys,
``report_id``, ``report_kind``, ``report_hash``, unknown-field names - passes
through :func:`display_text`, which

1. masks only recognisable credential material, in place: URL userinfo
   passwords, ``Bearer``/``Basic`` tokens, and ``name=value`` or
   ``"name": "value"`` assignments whose name is in the shared sensitive-key
   vocabulary (``app.redaction.SENSITIVE_KEY_PARTS``). Nothing is parsed, so
   non-secret text - JSON-looking strings, decimal spellings, identifiers,
   hashes, citations - is kept byte-for-byte;
2. escapes the string if it contains any character ``str.splitlines`` treats
   as a line boundary or any other control character, so stored text can
   never start a new line of the message.

A mapping entry whose key is itself sensitive renders its value as ``***``.

Integrity is reported, not assumed: the stored ``report_hash`` is compared with
the SHA-256 of the payload's canonical JSON, spelled exactly as Phase 5 spells
it. That is a check on the row, not a Phase 5 number. It is computed here
because ``app.evaluation.report`` transitively imports the modules S6 keeps out
of this package; a test proves the two spellings agree.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.redaction import SENSITIVE_KEY_PARTS, is_sensitive_key

#: Entries shown per list before the rest are summarised as omitted.
MAX_LIST_ITEMS = 20
#: Levels of nesting rendered; deeper structure is summarised as omitted.
MAX_DEPTH = 32
#: Values rendered per message; beyond it the rest is summarised as omitted.
MAX_RENDERED_NODES = 100_000
#: Deepest payload the integrity check will serialise. A real report is about
#: ten levels deep; anything past this is reported unverified, not hashed.
MAX_VERIFY_DEPTH = 256
#: Values the integrity preflight will visit before giving up (unverified).
MAX_VERIFY_NODES = 2_000_000

ABSENT = "not available"
EMPTY = "none"
MASK = "***"
TRUNCATED = "... list truncated: further entries omitted"
DEPTH_TRUNCATED = "... nesting truncated: deeper levels omitted"
OUTPUT_TRUNCATED = "... output truncated: further values omitted"
TITLE = "Atlas AI research report"
UNVERIFIED = "NOT VERIFIED - the stored report_hash does not match this payload"

#: Payload sections, in the order they are rendered. Anything else the payload
#: carries is rendered afterwards under "other", so nothing is dropped.
SECTIONS = (
    ("filters", "Filters"),
    ("comparability_key", "Comparability key"),
    ("aggregates", "Aggregates"),
    ("ranking", "Ranking"),
    ("suitability", "Suitability"),
    ("provenance", "Provenance"),
    ("citations", "Citations"),
    ("versions", "Versions"),
)
#: Payload fields already shown in the header when they agree with the row.
HEADER_FIELDS = ("schema_version", "report_kind", "as_of", "disclaimer")

# --- display safety -----------------------------------------------------------

_NAMES = "|".join(re.escape(part) for part in SENSITIVE_KEY_PARTS)
#: Bound the URL authority before looking for userinfo. Quotes, backslashes
#: (including JSON-escaped quotes), commas and whitespace end the URL in text;
#: path/query/fragment delimiters end its authority. An adjacent citation's
#: ``@`` must never be mistaken for the end of this URL's password.
_URL_AUTHORITY = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^\s/\"'\\,?#<>]+)")
#: ``Bearer <token>`` / ``Basic <token>``.
_AUTH_SCHEME = re.compile(r"(?i)\b(bearer|basic)(\s+)([A-Za-z0-9._~+/\-]+=*)")
#: Match only the assignment prefix. Value boundaries are scanned separately
#: so a nested JSON escape cannot terminate the credential prematurely.
_ASSIGNMENT = re.compile(
    r"(?i)(\\*[\"']|)([A-Za-z0-9_.\-]*(?:" + _NAMES + r")[A-Za-z0-9_.\-]*)\1"
    r"\s*[:=]\s*"
)
_BARE_VALUE = re.compile(r"[^\s\"',;&}\]]+")
#: Every character ``str.splitlines`` splits on, plus the remaining controls.
_LINE_BREAKING = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85  ")


def _unsafe_char(ch: str) -> bool:
    return ch in _LINE_BREAKING or ord(ch) < 0x20 or ch == "\x7f"


def _mask_urls(text: str) -> str:
    pieces: list[str] = []
    copied = cursor = 0
    while match := _URL_AUTHORITY.search(text, cursor):
        authority = match.group(2)
        colon, at = authority.find(":"), authority.rfind("@")
        # Search again after the scheme/userinfo, not after the whole match:
        # a pathless URL may be followed immediately by ";scheme://...".
        # Consuming the first authority's public suffix could eat that scheme
        # and prevent the next password from ever being inspected.
        cursor = match.start(2)
        if 0 <= colon < at:
            start, end = match.start(2) + colon + 1, match.start(2) + at
            pieces.extend((text[copied:start], MASK))
            copied, cursor = end, end + 1
    pieces.append(text[copied:])
    return "".join(pieces)


def _credential_value(text: str, start: int) -> tuple[int, str]:
    """Return the value's end and replacement without decoding stored text.

    A quote encoded through d JSON string layers has 2**d - 1 leading
    backslashes. At that layer a closing quote's run is B modulo 2*(B+1),
    where B is the opening run: original even runs close, odd runs escape.
    This also handles a password ending in literal backslashes. Only the
    delimiters survive; an unclosed credential is masked through end of text.
    """
    opening = start
    while opening < len(text) and text[opening] == "\\":
        opening += 1
    if opening >= len(text) or text[opening] not in "\"'":
        bare = _BARE_VALUE.match(text, start)
        return (bare.end(), MASK) if bare else (start, "")

    quote = text[opening]
    backslashes = opening - start
    delimiter = text[start:opening + 1]
    stride = 2 * (backslashes + 1)
    index = opening + 1
    while index < len(text):
        run_start = index
        while index < len(text) and text[index] == "\\":
            index += 1
        run = index - run_start
        if index < len(text) and text[index] == quote and run % stride == backslashes:
            return index + 1, delimiter + MASK + delimiter
        index += 1
    return len(text), delimiter + MASK


def _mask_assignments(text: str) -> str:
    pieces: list[str] = []
    cursor = 0
    while match := _ASSIGNMENT.search(text, cursor):
        end, replacement = _credential_value(text, match.end())
        pieces.extend((text[cursor:match.end()], replacement))
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def _mask(text: str) -> str:
    text = _mask_urls(text)
    text = _AUTH_SCHEME.sub(lambda m: m.group(1) + m.group(2) + MASK, text)
    return _mask_assignments(text)


def display_text(value: str) -> str:
    """Credential-masked, single-line text. Non-secret text is unchanged."""
    masked = _mask(value)
    if not any(_unsafe_char(ch) for ch in masked):
        return masked
    escaped = json.dumps(masked, ensure_ascii=False)
    # json.dumps leaves these alone; each would still split a line.
    for ch in ("\x7f", "\x85", " ", " "):
        escaped = escaped.replace(ch, f"\\u{ord(ch):04x}")
    return escaped


def _scalar(value: Any) -> str:
    if value is None:
        return ABSENT
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return display_text(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # Never valid in a report; one fixed spelling so the output stays total.
        return repr(value)
    return f"<{type(value).__name__}>"


# --- rendering --------------------------------------------------------------------

class _Renderer:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.truncated = False
        self.nodes = 0
        self.exhausted = False

    def emit(self, *lines: str) -> None:
        """The sole output sink: global exhaustion is terminal for every path."""
        if not self.exhausted:
            self.lines.extend(lines)

    def take(self, pad: str) -> bool:
        """The one output budget (P6S10R-01).

        Every rendered payload value - each mapping entry and each list item,
        scalar or container, at any depth - costs exactly one unit, here and
        nowhere else. A container is paid for where it appears, never again
        when its body renders. Section roots, the header and the disclaimer
        are fixed in number and outside the budget. Value 100001 is never
        rendered: the marker is emitted once instead, and nothing follows.
        """
        if self.exhausted:
            return False
        if self.nodes < MAX_RENDERED_NODES:
            self.nodes += 1
            return True
        self.emit(pad + OUTPUT_TRUNCATED)
        self.exhausted = self.truncated = True
        return False

    def value(self, value: Any, indent: int, depth: int = 0) -> None:
        if self.exhausted:
            return
        pad = "  " * indent
        if isinstance(value, dict | list | tuple) and value and depth >= MAX_DEPTH:
            self.emit(pad + DEPTH_TRUNCATED)
            self.truncated = True
            return
        if isinstance(value, dict):
            if not value:
                self.emit(pad + EMPTY)
            for key in sorted(value, key=str):
                self.entry(key, value[key], indent, depth)
                if self.exhausted:
                    return
            return
        if isinstance(value, list | tuple):
            if not value:
                self.emit(pad + EMPTY)
            for item in list(value[:MAX_LIST_ITEMS]):
                if not self.take(pad):
                    return
                if not isinstance(item, dict | list | tuple):
                    self.emit(pad + "- " + _scalar(item))
                elif not item:
                    self.emit(pad + "- " + EMPTY)
                else:
                    self.emit(pad + "-")
                    self.value(item, indent + 1, depth + 1)
                if self.exhausted:
                    return
            if len(value) > MAX_LIST_ITEMS:
                self.emit(pad + TRUNCATED)
                self.truncated = True
            return
        self.emit(pad + _scalar(value))

    def entry(self, key: Any, value: Any, indent: int, depth: int) -> None:
        pad = "  " * indent
        if not self.take(pad):
            return
        name = display_text(str(key))
        if is_sensitive_key(str(key)):
            self.emit(f"{pad}{name}: {MASK}")
        elif isinstance(value, dict | list | tuple) and value:
            self.emit(f"{pad}{name}:")
            self.value(value, indent + 1, depth + 1)
        elif isinstance(value, dict | list | tuple):
            self.emit(f"{pad}{name}: {EMPTY}")
        else:
            self.emit(f"{pad}{name}: {_scalar(value)}")


# --- row access and integrity ---------------------------------------------------------

def _loaded(row: Any, name: str) -> Any:
    """An attribute the row already holds, or None - never a lazy load."""
    try:
        return vars(row).get(name)
    except TypeError:  # an object without __dict__
        return None


def _as_of_text(value: Any) -> str:
    # Same spelling as app.database.identity.canonical_utc (a test pins the
    # agreement): naive is read as UTC, anything else is converted to it.
    if isinstance(value, datetime):
        instant = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return instant.isoformat()
    return ABSENT if value is None else _scalar(value)


def _hashable_shape(payload: Any) -> bool:
    """Iteratively: JSON types only, no float, within the depth/size budget."""
    stack: list[tuple[Any, int]] = [(payload, 0)]
    visited = 0
    while stack:
        value, depth = stack.pop()
        visited += 1
        if depth > MAX_VERIFY_DEPTH or visited > MAX_VERIFY_NODES:
            return False
        # Key types are left to json.dumps below, exactly as Phase 5 leaves them.
        if isinstance(value, dict):
            stack.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list | tuple):
            stack.extend((item, depth + 1) for item in value)
        elif value is not None and not isinstance(value, str | int):
            return False  # a float (Phase 5 refuses it) or a non-JSON type
    return True


def payload_matches_hash(payload: Any, stored_hash: Any) -> bool:
    """Does the stored hash identify this payload, as Phase 5 computes it?

    Phase 5 hashes ``json.dumps(payload, sort_keys=True, separators=(",",
    ":"), ensure_ascii=False, allow_nan=False)`` and refuses a float outright;
    a payload it could not hash cannot match. A payload deeper or larger than
    this check will serialise is reported unverified rather than risked.
    """
    if not isinstance(payload, dict) or not isinstance(stored_hash, str):
        return False
    if not _hashable_shape(payload):
        return False
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return False
    return hashlib.sha256(text.encode("utf-8")).hexdigest() == stored_hash


def format_report(row: Any) -> MessagePayload:
    """Render one persisted ``analysis_reports`` row. Pure and total (S15)."""
    payload = _loaded(row, "payload")
    stored_hash = _loaded(row, "report_hash")
    verified = payload_matches_hash(payload, stored_hash)
    body = payload if isinstance(payload, dict) else {}

    report_id = _scalar(_loaded(row, "report_id"))
    report_hash = _scalar(stored_hash)
    kind = _scalar(_loaded(row, "report_kind"))
    as_of = _as_of_text(_loaded(row, "as_of"))

    out = _Renderer()
    out.emit(
        TITLE,
        f"report_kind: {kind}",
        f"report_id: {report_id}",
        f"report_hash: {report_hash}",
        f"as_of: {as_of}",
        f"simulated: {_scalar(_loaded(row, 'simulated'))}",
        f"schema_version: {_scalar(body.get('schema_version'))}",
        f"integrity: {'verified' if verified else UNVERIFIED}",
    )
    if not isinstance(payload, dict):
        out.emit(f"payload: {ABSENT}")

    # A payload header that disagrees with the row is shown, never hidden.
    for name, row_text in (("report_kind", kind), ("as_of", as_of)):
        if name in body and _scalar(body[name]) != row_text:
            out.emit(f"payload_{name}: {_scalar(body[name])}")

    for name, label in SECTIONS:
        if out.exhausted:
            break
        out.emit("", f"== {label} ==")
        out.value(body.get(name), 0)

    if not out.exhausted:
        known = {name for name, _ in SECTIONS} | set(HEADER_FIELDS)
        other = {key: body[key] for key in body if key not in known}
        if other:
            out.emit("", "== Other ==")
            out.value(other, 0)

    if not out.exhausted:
        out.emit("", "== Disclaimer ==", _scalar(body.get("disclaimer")))
    return MessagePayload(
        report_id=report_id,
        report_hash=report_hash,
        report_kind=kind,
        as_of=as_of,
        text="\n".join(out.lines) + "\n",
        integrity_verified=verified,
        truncated=out.truncated,
    )


@dataclass(frozen=True)
class MessagePayload:
    """What a later delivery step sends. It carries no recipient and no session."""

    report_id: str
    report_hash: str
    report_kind: str
    as_of: str
    text: str
    integrity_verified: bool
    truncated: bool


__all__ = ["MAX_LIST_ITEMS", "MessagePayload", "display_text", "format_report",
           "payload_matches_hash"]
