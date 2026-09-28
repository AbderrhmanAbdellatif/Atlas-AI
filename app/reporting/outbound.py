"""Channel adaptation and the outbound credential gate (docs/phase-6.md S11, S15.1, step 11).

Pure functions, no I/O. Two jobs, both at the last point before text leaves the
process:

**Channel adaptation.** Step 10's formatter produces one deterministic text of
any length; a Telegram message holds at most 4096 characters. :func:`adapt`
splits the formatted text into ordered parts, losslessly:

* every part starts with the same header - ``part i/n`` plus ``report_id``,
  ``report_hash`` and ``as_of`` - so each message on its own still carries the
  handles S6 requires;
* the body is split only at line boundaries, in order; a single line longer
  than a part is cut into slices marked ``…`` at the cut, never dropped;
* lengths are counted in UTF-16 code units, the unit Telegram's limit uses, so
  no character outside the Basic Multilingual Plane can overflow a part;
* nothing is summarised, reordered or omitted. A report that would need more
  than :data:`MAX_PARTS` messages is refused with :class:`OversizedMessage`
  rather than truncated - evidence is never dropped silently.

**The outbound credential gate** (Step 10 Advisory A-1). The formatter masks the
credential shapes its contract names. Five further shapes are *detected* here,
on the raw persisted strings and again on the final outbound parts:
``'password' => 'x'``, ``Authorization: <any scheme other than Bearer/Basic>
<token>`` (for example ``Token`` or ``Digest``), a credential value opened by
a typographic quote, and a URL whose userinfo password contains a raw ``/``.

They are detected, not masked, because masking after the formatter cannot be
done safely: the formatter's own masking has already consumed the delimiter of
exactly these shapes (``'password' => 'x'`` renders as ``'password' =*** 'x'``,
indistinguishable from a legitimate ``password=*** next-field``). A report that
matches is refused at the delivery boundary - nothing is sent - which fails
closed without altering Step 10's accepted output.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from app.redaction import SENSITIVE_KEY_PARTS

#: Telegram's ``sendMessage`` text limit, in UTF-16 code units.
TELEGRAM_TEXT_LIMIT = 4096
#: The most messages one delivery may take. Past this the report is refused.
MAX_PARTS = 40
#: Marks where an over-long line was cut; the text on either side is kept.
CUT = "…"
#: Payload values the credential gate will scan before refusing as unscannable.
MAX_SCAN_NODES = 2_000_000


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
    lines = message.text.rstrip("\n").split("\n")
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


# --- the outbound credential gate (Advisory A-1) ---------------------------------------

_PARTS = "|".join(re.escape(part) for part in SENSITIVE_KEY_PARTS)
_NAME = r"[A-Za-z0-9_.\-]*(?:" + _PARTS + r")[A-Za-z0-9_.\-]*"
_QUOTES = "\"'‘’“”"

#: Each entry is (reason code, pattern). A code, never the matched text.
RESIDUAL_SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("arrow_assignment", re.compile(r"(?i)[" + _QUOTES + r"]?" + _NAME + r"[" + _QUOTES
                                    + r"]?\s*=>\s*\S")),
    ("authorization_scheme", re.compile(
        r"(?i)\b[\w.\-]*authorization[" + _QUOTES + r"]?\s*[:=]\s*[" + _QUOTES
        + r"]?(?!(?:bearer|basic)\b)[A-Za-z][\w\-]*\s+\S")),
    ("typographic_quote", re.compile(r"(?i)" + _NAME + r"[" + _QUOTES + r"]?\s*(?:=>|[:=])\s*"
                                     r"[‘“„‚«‹]")),
    ("url_password_slash", re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s/@:]*:[^\s@]*/[^\s@]*@")),
)


def residual_credential(text: str) -> str | None:
    """The reason code of the first residual credential shape in ``text``."""
    for code, pattern in RESIDUAL_SHAPES:
        if pattern.search(text):
            return code
    return None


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

    Raises :class:`OversizedMessage` if the payload is too large to scan.
    """
    for text in _row_strings(row):
        code = residual_credential(text)
        if code is not None:
            return code
    return None


__all__ = ["CUT", "MAX_PARTS", "TELEGRAM_TEXT_LIMIT", "OversizedMessage", "adapt",
           "residual_credential", "scan_row", "units"]
