"""Channel adaptation and the outbound credential gate (docs/phase-6.md S11, S15.1, step 11).

Pure functions, no I/O. Two jobs, both at the last point before text leaves the
process:

**Channel adaptation.** Step 10's formatter produces one deterministic text of
any length; a Telegram message holds at most 4096 characters. :func:`adapt`
splits the formatted text into ordered parts, and :func:`reassemble` inverts
it exactly - every final newline, blank line and literal ``…`` included:

* every part starts with the same header - ``part i/n`` plus ``report_id``,
  ``report_hash`` and ``as_of`` - so each message on its own still carries the
  handles S6 requires;
* the body is split at line boundaries, in order; a single line longer than a
  part is cut into slices, never dropped. At a cut one part ends with ``…`` and
  the next begins with ``…``, so the joined bodies hold :data:`JOINT`
  (``…``, newline, ``…``) exactly where the text was cut;
* **the encoding is injective.** :data:`JOINT` is the one reserved sequence:
  reassembly joins the bodies with newlines and removes every occurrence, left
  to right. A literal ``…``-newline-``…`` in the report is escaped by writing a
  :data:`JOINT` straight after its first ``…``; that inserted copy is the one
  removal consumes, so the literal survives. No two texts share a split;
* lengths are counted in UTF-16 code units, the unit Telegram's limit uses, so
  no character outside the Basic Multilingual Plane can overflow a part;
* nothing is summarised, reordered or omitted. A report that would need more
  than :data:`MAX_PARTS` messages is refused with :class:`OversizedMessage`
  rather than truncated - evidence is never dropped silently.

**The outbound credential gate** (Step 10 Advisory A-1). The formatter masks the
credential shapes its contract names. The shapes it cannot mask whole are
*detected* here and the report is refused - nothing is sent. Detection runs on
the raw persisted strings (every key, value and identity field), before the
formatter has consumed any delimiter, and again on the final outbound parts.

Each string is inspected as stored and through its escape layers (JSON
backslash and ``\\uXXXX`` escapes, HTML entities), so an encoded credential is
seen with the syntax the formatter would have destroyed. Decoding runs to a
fixed point within a finite budget (layers, characters per string, characters
per row). **It fails closed:** a string that is still decoding when a budget
runs out was never fully inspected, and is refused as
``encoding_budget_exhausted`` - even if it is benign. Every quotation mark
counts as a quote - ASCII, typographic (``“ ” ‘ ’ « » „`` ...), fullwidth,
primes - but only the ASCII two delimit a value the formatter masks whole. A
sensitive name (``app.redaction.SENSITIVE_KEY_PARTS``) with an assignment is
refused when:

* its separator is ``=>`` (``arrow_assignment``);
* a typographic quote closes the name or opens the value (``typographic_quote``);
* a quote closes the name that did not open it (``unmatched_quote``);
* it is ``Authorization`` with a scheme other than Bearer/Basic
  (``authorization_scheme``).

URLs are parsed, not pattern-matched: ``scheme://[userinfo@]host[:port]/...``.
A URL ends at whitespace, any quote, a backslash, a comma or a bracket, so it
never runs into an adjacent field. Userinfo with ``@`` inside the authority is
the formatter's to mask. What the formatter cannot see is a password holding a
raw ``/`` - ``https://user:pa/ss@host`` - whose "port" is then not a port: that
is refused (``url_password_slash``). ``host:8443/path@dataset`` has a real port
and is delivered.

Refusal rather than masking: the formatter's masking has already consumed the
delimiters of exactly these shapes (``'password' => 'x'`` renders as
``'password' =*** 'x'``), so no post-formatting mask can be made safe, and
Step 10's accepted output stays unchanged.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterable, Iterator
from typing import Any

from app.redaction import SENSITIVE_KEY_PARTS

#: Telegram's ``sendMessage`` text limit, in UTF-16 code units.
TELEGRAM_TEXT_LIMIT = 4096
#: The most messages one delivery may take. Past this the report is refused.
MAX_PARTS = 40
#: Marks where an over-long line was cut; the text on either side is kept.
CUT = "…"
#: The one reserved sequence: a cut, or the escape that protects a literal copy.
JOINT = CUT + "\n" + CUT
#: Lines in every part's header: ``part i/n``, report_id, report_hash, as_of, blank.
HEADER_LINES = 5
#: Payload values the credential gate will scan before refusing as unscannable.
MAX_SCAN_NODES = 2_000_000
#: Escape layers the gate will decode in one string. A string still changing
#: after this many is refused, not passed (fail closed).
MAX_ESCAPE_LAYERS = 8
#: Characters decoded and inspected for one string, over all its layers.
MAX_DECODE_WORK = 4_000_000
#: Characters decoded and inspected for one whole report row.
MAX_ROW_DECODE_WORK = 64_000_000
#: The refusal when inspection cannot reach a fixed point within the budgets.
ENCODING_BUDGET_EXHAUSTED = "encoding_budget_exhausted"


class OversizedMessage(ValueError):
    """The report does not fit :data:`MAX_PARTS` channel messages."""

    def __init__(self, parts: int) -> None:
        super().__init__(f"the report needs {parts} messages; at most {MAX_PARTS} are sent")
        self.parts = parts


def units(text: str) -> int:
    """Length in UTF-16 code units - how Telegram counts."""
    return len(text.encode("utf-16-le")) // 2


def _header(index: int, total: int, report_id: str, report_hash: str, as_of: str) -> str:
    return (f"Atlas AI report part {index}/{total}\nreport_id: {report_id}\n"
            f"report_hash: {report_hash}\nas_of: {as_of}\n\n")


def _escape(text: str) -> str:
    """Protect every literal ``…``-newline-``…``: a JOINT goes after its first ``…``."""
    return re.sub(re.escape(CUT) + r"(?=\n" + re.escape(CUT) + ")", CUT + JOINT, text)


def _slices(line: str, room: int) -> list[str]:
    """Cut one over-long line into marked slices that each fit ``room`` units."""
    capacity = room - 2 * units(CUT)
    out: list[str] = []
    current, used = [], 0
    for ch in line:
        width = units(ch)
        if used + width > capacity:
            out.append("".join(current))
            current, used = [], 0
        current.append(ch)
        used += width
    out.append("".join(current))
    return [(CUT if i else "") + piece + (CUT if i < len(out) - 1 else "")
            for i, piece in enumerate(out)]


def _pack(lines: list[str], room: int) -> list[list[str]]:
    parts: list[list[str]] = [[]]
    used = 0
    for line in lines:
        pieces = [line] if units(line) <= room else _slices(line, room)
        for piece in pieces:
            width = units(piece) + (1 if parts[-1] else 0)  # the joining newline
            if parts[-1] and used + width > room:
                parts.append([])
                width, used = units(piece), 0
            parts[-1].append(piece)
            used += width
    return parts


def adapt(message: Any, *, limit: int = TELEGRAM_TEXT_LIMIT, max_parts: int = MAX_PARTS
          ) -> tuple[str, ...]:
    """Split a formatter ``MessagePayload`` into ordered, self-identifying parts."""
    ids = (message.report_id, message.report_hash, message.as_of)
    lines = _escape(message.text).split("\n")
    total = 1
    while True:  # the header's width depends on the digit count of the total
        room = limit - units(_header(total, total, *ids))
        packed = _pack(lines, room)
        if len(str(len(packed))) <= len(str(total)):
            break
        total = len(packed)
    total = len(packed)
    if total > max_parts:
        raise OversizedMessage(total)
    return tuple(_header(i, total, *ids) + "\n".join(chunk)
                 for i, chunk in enumerate(packed, start=1))


def reassemble(parts: Iterable[str]) -> str:
    """The formatter text, exactly: drop headers, join bodies, remove every JOINT."""
    bodies = [part.split("\n", HEADER_LINES)[HEADER_LINES] for part in parts]
    return "\n".join(bodies).replace(JOINT, "")


# --- the outbound credential gate (Advisory A-1) ---------------------------------------

_PARTS = "|".join(re.escape(part) for part in SENSITIVE_KEY_PARTS)
_NAME = r"[A-Za-z0-9_.\-]*(?:" + _PARTS + r")[A-Za-z0-9_.\-]*"
#: The two quotes the formatter delimits a value with.
ASCII_QUOTES = "\"'"
#: Every other quotation mark: Unicode initial/final quote punctuation, low-9
#: quotes, fullwidth and CJK quotes, primes and accents used as quotes.
TYPOGRAPHIC_QUOTES = "".join(sorted(
    {chr(c) for c in range(0x80, 0x10000) if unicodedata.category(chr(c)) in ("Pi", "Pf")}
    | set("„‚‟‛〝〞〟＂＇′″‵‶`´")))
_QUOTE = "[" + re.escape(ASCII_QUOTES + TYPOGRAPHIC_QUOTES) + "]"

_ASSIGNMENT = re.compile(
    r"(?P<pre>\\*" + _QUOTE + r")?(?P<name>" + _NAME + r")(?P<post>\\*" + _QUOTE + r")?"
    r"\s*(?P<sep>=>|[:=])\s*\\*(?P<first>.)?", re.IGNORECASE | re.DOTALL)
_AUTHORIZATION = re.compile(
    r"[\w.\-]*authorization(?:\\*" + _QUOTE + r")?\s*[:=]\s*(?:\\*" + _QUOTE + r")?"
    r"(?!(?:bearer|basic)\b)[A-Za-z][\w\-]*\s+\S", re.IGNORECASE)

#: ``scheme://``; the URL runs to the first character that cannot be in one.
_SCHEME = re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://")
_URL_END = re.compile(r"[\s\\,<>{}|^" + re.escape(ASCII_QUOTES + TYPOGRAPHIC_QUOTES) + r"]")
_PORT = re.compile(r"[0-9]{0,5}")

_UNICODE_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_CHARACTER_ESCAPE = re.compile(r"\\([\\\"'/])")


def _decode_once(text: str) -> str:
    """One layer of every supported escape: ``\\uXXXX``, backslash escapes, HTML entities."""
    decoded = _UNICODE_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)
    return html.unescape(_CHARACTER_ESCAPE.sub(r"\1", decoded))


class _Budget:
    """Decoding work one scan may spend, in characters decoded and inspected."""

    def __init__(self, limit: int = MAX_ROW_DECODE_WORK) -> None:
        self.left = limit

    def spend(self, amount: int) -> bool:
        self.left -= amount
        return self.left >= 0


def _inspect(text: str, budget: _Budget) -> str | None:
    """Inspect ``text`` and every escape layer under it, to a fixed point - or refuse.

    The layers are decoded one at a time and each is scanned. Inspection is
    complete only when decoding changes nothing any more: then, and only then,
    ``None`` means no credential shape exists in any layer. If a budget runs
    out while another decode would still change the text - more than
    :data:`MAX_ESCAPE_LAYERS` layers, more than :data:`MAX_DECODE_WORK`
    characters for this string, the row's total, or a layer seen before - part
    of the string was never inspected, and the answer is
    :data:`ENCODING_BUDGET_EXHAUSTED`: refused, never sent (fail closed).
    """
    current, seen, work = text, {text}, 0
    for layer in range(MAX_ESCAPE_LAYERS + 1):
        work += len(current)
        if work > MAX_DECODE_WORK or not budget.spend(len(current)):
            return ENCODING_BUDGET_EXHAUSTED
        code = _shape(current)
        if code is not None:
            return code
        decoded = _decode_once(current)
        if decoded == current:
            return None  # a fixed point: every layer has been inspected
        if layer == MAX_ESCAPE_LAYERS or decoded in seen:
            return ENCODING_BUDGET_EXHAUSTED
        seen.add(decoded)
        current = decoded
    raise AssertionError("unreachable: the loop returns on its last layer")


def _unmaskable_assignment(match: re.Match[str]) -> str | None:
    if match.group("sep") == "=>":
        return "arrow_assignment"
    pre, post, first = match.group("pre") or "", match.group("post") or "", match.group("first")
    if (post and post[-1] in TYPOGRAPHIC_QUOTES) or (first and first in TYPOGRAPHIC_QUOTES):
        return "typographic_quote"
    if post:
        # The formatter masks a quoted name only when the same quote, with no more
        # backslashes than opened it, closes it; anything else is left in the clear.
        opened = pre.lstrip("\\")
        if opened != post.lstrip("\\") or len(post) > len(pre):
            return "unmatched_quote"
    return None


def _port_is_valid(authority: str) -> bool:
    """Is ``authority`` (no ``@``) a host with an optional, valid port?"""
    if authority.startswith("["):  # an IPv6 literal: its colons are the host's
        close = authority.find("]")
        rest = authority[close + 1:] if close >= 0 else ""
        return not rest or (rest[0] == ":" and bool(_PORT.fullmatch(rest[1:])))
    if ":" not in authority:
        return True
    port = authority.split(":", 1)[1]
    return bool(_PORT.fullmatch(port)) and (not port or int(port) <= 65535)


def _url_password_slash(text: str) -> bool:
    for scheme in _SCHEME.finditer(text):
        end = _URL_END.search(text, scheme.end())
        url = text[scheme.end():end.start() if end else len(text)]
        cut = min((i for i in (url.find(c) for c in "/?#") if i >= 0), default=len(url))
        authority, rest = url[:cut], url[cut:]
        if "@" in authority:
            continue  # ordinary userinfo: the formatter masks its password
        if "@" in rest and not _port_is_valid(authority):
            return True  # user:pass/word@host - the "port" is a password prefix
    return False


def _shape(text: str) -> str | None:
    for match in _ASSIGNMENT.finditer(text):
        code = _unmaskable_assignment(match)
        if code is not None:
            return code
    if _AUTHORIZATION.search(text):
        return "authorization_scheme"
    if _url_password_slash(text):
        return "url_password_slash"
    return None


def residual_credential(text: str, budget: _Budget | None = None) -> str | None:
    """The reason code of the first residual credential shape in ``text``, in any layer.

    ``None`` only when every layer was inspected to a fixed point and none has a
    shape; :data:`ENCODING_BUDGET_EXHAUSTED` when inspection could not finish.
    """
    return _inspect(text, budget or _Budget())


def _row_strings(row: Any) -> Iterator[str]:
    """Every string a formatter could render from this row, keys included."""
    for name in ("report_id", "report_kind", "report_hash"):
        value = vars(row).get(name) if hasattr(row, "__dict__") else None
        if isinstance(value, str):
            yield value
    payload = vars(row).get("payload") if hasattr(row, "__dict__") else None
    stack = [payload]
    visited = 0
    while stack:
        value = stack.pop()
        visited += 1
        if visited > MAX_SCAN_NODES:
            raise OversizedMessage(MAX_PARTS + 1)
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for key, item in value.items():
                if isinstance(key, str):
                    yield key
                stack.append(item)
        elif isinstance(value, list | tuple):
            stack.extend(value)


def scan_row(row: Any) -> str | None:
    """The first residual credential shape among the row's raw strings, if any.

    One decoding budget covers the whole row; running out refuses the row.
    Raises :class:`OversizedMessage` if the payload is too large to scan.
    """
    budget = _Budget()
    for text in _row_strings(row):
        code = residual_credential(text, budget)
        if code is not None:
            return code
    return None


__all__ = ["CUT", "ENCODING_BUDGET_EXHAUSTED", "JOINT", "MAX_ESCAPE_LAYERS", "MAX_PARTS",
           "TELEGRAM_TEXT_LIMIT", "OversizedMessage", "adapt", "reassemble",
           "residual_credential", "scan_row", "units"]
