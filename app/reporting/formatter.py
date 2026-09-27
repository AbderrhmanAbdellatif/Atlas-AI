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
* **total.** Any row renders; nothing here raises on malformed content;
* **absence is explicit.** ``None`` renders as ``not available``, never ``0``
  or a dash (S15). An empty section says ``none``;
* **truncation says so.** A list longer than :data:`MAX_LIST_ITEMS` shows its
  first entries and then a line stating that entries were omitted - a
  citation is never dropped silently (S15).

Integrity is reported, not assumed: the stored ``report_hash`` is compared with
the SHA-256 of the payload's canonical JSON, spelled exactly as Phase 5 spells
it. That is a check on the row, not a Phase 5 number. It is computed here
because ``app.evaluation.report`` transitively imports the modules S6 keeps out
of this package; a test proves the two spellings agree.

Rendering is a copy of the payload passed through the shared redaction rules,
so a sensitive key that ever reached a stored structure renders masked.
Identifiers, hashes and citations are unaffected by redaction.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.database.identity import IdentityError, canonical_utc
from app.redaction import redact_value

#: Entries shown per list before the rest are summarised as omitted.
MAX_LIST_ITEMS = 20
#: Nesting rendered as lines; anything deeper is shown as canonical JSON text.
MAX_DEPTH = 8

ABSENT = "not available"
EMPTY = "none"
TRUNCATED = "... list truncated: further entries omitted"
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


def _scalar(value: Any) -> str:
    if value is None:
        return ABSENT
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        # A control character would break the line structure; show it escaped.
        if any(ord(ch) < 0x20 or ch == "\x7f" for ch in value):
            return json.dumps(value, ensure_ascii=False)
        return value
    if isinstance(value, int):
        return str(value)
    # A float (never valid in a report) or anything else: one fixed spelling.
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=_type_name)


def _type_name(value: Any) -> str:
    return f"<{type(value).__name__}>"


class _Renderer:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.truncated = False

    def value(self, value: Any, indent: int, depth: int = 0) -> None:
        pad = "  " * indent
        if depth > MAX_DEPTH:
            self.lines.append(pad + json.dumps(
                value, ensure_ascii=False, sort_keys=True, default=_type_name))
            return
        if isinstance(value, dict):
            if not value:
                self.lines.append(pad + EMPTY)
            for key in sorted(value, key=str):
                self.entry(str(key), value[key], indent, depth)
            return
        if isinstance(value, list | tuple):
            if not value:
                self.lines.append(pad + EMPTY)
            for item in list(value)[:MAX_LIST_ITEMS]:
                if not isinstance(item, dict | list | tuple):
                    self.lines.append(pad + "- " + _scalar(item))
                elif not item:
                    self.lines.append(pad + "- " + EMPTY)
                else:
                    self.lines.append(pad + "-")
                    self.value(item, indent + 1, depth + 1)
            if len(value) > MAX_LIST_ITEMS:
                self.lines.append(pad + TRUNCATED)
                self.truncated = True
            return
        self.lines.append(pad + _scalar(value))

    def entry(self, key: str, value: Any, indent: int, depth: int) -> None:
        pad = "  " * indent
        if isinstance(value, dict | list | tuple) and value:
            self.lines.append(f"{pad}{key}:")
            self.value(value, indent + 1, depth + 1)
        elif isinstance(value, dict | list | tuple):
            self.lines.append(f"{pad}{key}: {EMPTY}")
        else:
            self.lines.append(f"{pad}{key}: {_scalar(value)}")


def _loaded(row: Any, name: str) -> Any:
    """An attribute the row already holds, or None - never a lazy load."""
    try:
        return vars(row).get(name)
    except TypeError:  # an object without __dict__
        return None


def _as_of_text(value: Any) -> str:
    if isinstance(value, datetime):
        try:
            return canonical_utc(value)
        except IdentityError:  # pragma: no cover - canonical_utc accepts any datetime
            return ABSENT
    return ABSENT if value is None else _scalar(value)


def _contains_float(value: Any) -> bool:
    if isinstance(value, float):
        return True
    if isinstance(value, dict):
        return any(_contains_float(item) for item in value.values())
    if isinstance(value, list | tuple):
        return any(_contains_float(item) for item in value)
    return False


def payload_matches_hash(payload: Any, stored_hash: Any) -> bool:
    """Does the stored hash identify this payload, as Phase 5 computes it?

    Phase 5 hashes ``json.dumps(payload, sort_keys=True, separators=(",",
    ":"), ensure_ascii=False, allow_nan=False)`` and refuses a float outright;
    a payload it could not hash cannot match.
    """
    if not isinstance(payload, dict) or not isinstance(stored_hash, str):
        return False
    if _contains_float(payload):
        return False
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return hashlib.sha256(text.encode("utf-8")).hexdigest() == stored_hash


def format_report(row: Any) -> MessagePayload:
    """Render one persisted ``analysis_reports`` row. Pure and total (S15)."""
    payload = _loaded(row, "payload")
    stored_hash = _loaded(row, "report_hash")
    verified = payload_matches_hash(payload, stored_hash)
    body = redact_value(payload) if isinstance(payload, dict) else {}

    report_id = _scalar(_loaded(row, "report_id"))
    report_hash = _scalar(stored_hash)
    kind = _scalar(_loaded(row, "report_kind"))
    as_of = _as_of_text(_loaded(row, "as_of"))

    out = _Renderer()
    out.lines += [
        TITLE,
        f"report_kind: {kind}",
        f"report_id: {report_id}",
        f"report_hash: {report_hash}",
        f"as_of: {as_of}",
        f"simulated: {_scalar(_loaded(row, 'simulated'))}",
        f"schema_version: {_scalar(body.get('schema_version'))}",
        f"integrity: {'verified' if verified else UNVERIFIED}",
    ]
    if not isinstance(payload, dict):
        out.lines.append(f"payload: {ABSENT}")

    # A payload header that disagrees with the row is shown, never hidden.
    for name, row_text in (("report_kind", kind), ("as_of", as_of)):
        if name in body and _scalar(body[name]) != row_text:
            out.lines.append(f"payload_{name}: {_scalar(body[name])}")

    for name, label in SECTIONS:
        out.lines += ["", f"== {label} =="]
        out.value(body.get(name), 0)

    known = {name for name, _ in SECTIONS} | set(HEADER_FIELDS)
    other = {key: body[key] for key in body if key not in known}
    if other:
        out.lines += ["", "== Other =="]
        out.value(other, 0)

    out.lines += ["", "== Disclaimer ==", _scalar(body.get("disclaimer"))]
    return MessagePayload(
        report_id=report_id,
        report_hash=report_hash,
        report_kind=kind,
        as_of=as_of,
        text="\n".join(out.lines) + "\n",
        integrity_verified=verified,
        truncated=out.truncated,
    )


__all__ = ["MAX_LIST_ITEMS", "MessagePayload", "format_report", "payload_matches_hash"]
