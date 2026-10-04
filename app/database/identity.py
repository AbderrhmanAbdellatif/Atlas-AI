"""Canonical identity for scheduled jobs and deliveries (Phase 6, step 2).

Three identities are defined here, and nowhere else:

``config_identity``
    the deterministic text that describes *what a job was configured to do*;
``logical_job_key``
    the SHA-256 that says *this is the same scheduled unit of work*;
``recipient_key``
    the fingerprint that says *this is the same audience*, without storing
    who they are.

Two rules shaped this module.

**One algorithm, not two.** ``config_identity`` is stored verbatim as the
canonical text, and ``logical_job_key`` hashes that same text. There is no
second serialisation anywhere that could disagree with the stored one: a
reader who distrusts the key can recompute it from the column next to it,
exactly as :class:`~app.database.models.AnalysisReport` stores the payload
its ``report_hash`` was taken over.

**No application imports.** This module sits underneath the model layer and
uses only the standard library. The repository's other canonical spellings
live in ``app.backtest.config`` (Phase 3) and ``app.evaluation.report``
(Phase 5), and importing either of them here would point the bottom layer of
the schema at a phase above it. The cost of not importing them is a second
copy of "how an instant is spelled", so
``tests/unit/test_phase6_schema.py`` asserts character-for-character
agreement with ``canonical_utc_text`` over a battery of inputs. A duplicate
that is *proven* equal is a different thing from one that is assumed to be.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

#: Separates the fields of the hashed identity string. Unit Separator is used
#: rather than the ``|`` the design document sketched because ``|`` is a
#: perfectly legal character *inside* a JSON string, so ``("a|b", "c")`` and
#: ``("a", "b|c")`` would hash alike. Canonical JSON escapes every control
#: character (``\u001f``), so this byte cannot occur in a field and the
#: concatenation is unambiguous by construction rather than by convention.
FIELD_SEPARATOR = "\x1f"


class IdentityError(ValueError):
    """A value cannot take part in an identity, and was not guessed at."""


def canonical_utc(value: datetime) -> str:
    """One spelling for an instant that takes part in an identity.

    The same instant written ``+00:00`` and written ``+03:00`` is one
    instant, and an identity must not be able to tell them apart. A naive
    value is *read* as UTC rather than converted from the host's local zone:
    ``astimezone`` on a naive datetime assumes local time, which would make a
    key depend on the machine that computed it - and SQLite hands naive
    datetimes back, so that is a real path and not a defensive one.
    """
    if not isinstance(value, datetime):
        raise IdentityError(f"expected a datetime, got {type(value).__name__}")
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()


def _check(value: Any, path: str) -> None:
    """Refuse anything whose text form is not fixed by the value itself."""
    if value is None or isinstance(value, str):
        return
    if isinstance(value, bool):
        # Before ``int``: ``bool`` is a subclass of it, and ``True`` and ``1``
        # must stay distinguishable. JSON already spells them differently.
        return
    if isinstance(value, int):
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise IdentityError(
                    f"{path}: object keys must be strings, got {type(key).__name__}"
                )
            _check(item, f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _check(item, f"{path}[{index}]")
        return
    raise IdentityError(
        f"{path}: {type(value).__name__} cannot appear in a job's configuration "
        "identity; spell it first (a decimal as canonical text, an instant as "
        "canonical UTC text) so the identity does not depend on how it was "
        "rendered"
    )


def canonical_config_identity(config: dict[str, Any]) -> str:
    """The exact persisted text of ``scheduled_jobs.config_identity``.

    Canonical JSON, by the conventions this repository already uses for the
    bytes a hash is taken over: ``sort_keys`` removes insertion order from
    identity, the tight separators remove whitespace, and
    ``ensure_ascii=False`` keeps one encoding of a non-ASCII symbol rather
    than two. The result is both the readable description of the job's
    configuration *and* the input to :func:`logical_job_key`; it is not a
    rendering of some other stored form, so the two cannot drift.

    ``float`` is rejected rather than serialised, for the reason Phase 5
    rejects it in a report payload: ``repr(0.1)`` is a property of the
    binary representation, not of the number the caller meant, and a cadence
    or a threshold that arrives as a float would silently give one
    configuration two identities. So are ``Decimal`` and ``datetime`` - both
    have a canonical text form in this project, and the caller is required to
    have applied it, because guessing here would be a second algorithm.
    """
    if not isinstance(config, dict):
        raise IdentityError(
            f"config identity must be an object, got {type(config).__name__}"
        )
    _check(config, "config")
    return json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def logical_job_key(
    *, job_type: str, scheduled_for: datetime, config_identity: str
) -> str:
    """``sha256(job_type | scheduled_for | config_identity)``, as §8 defines it.

    ``config_identity`` is the *text* produced by
    :func:`canonical_config_identity` - the same characters the column holds.
    Passing a dictionary here would mean serialising it a second time, and a
    second serialisation is exactly what this module exists to prevent.

    What is deliberately **not** in the key: the attempt number. An attempt
    is an execution of this job, not a different job, and folding it in would
    make a retry a new logical unit and destroy the duplicate guard.
    """
    if not isinstance(job_type, str) or not job_type:
        raise IdentityError("job_type must be a non-empty string")
    if not isinstance(config_identity, str):
        raise IdentityError(
            "config_identity must be the canonical text from "
            f"canonical_config_identity(), got {type(config_identity).__name__}"
        )
    material = FIELD_SEPARATOR.join(
        (job_type, canonical_utc(scheduled_for), config_identity)
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def recipient_key(*, channel: str, recipient_reference: str) -> str:
    """A stable fingerprint of an audience, with no plaintext audience in it.

    ``deliveries`` needs to say "this report has already gone to this
    recipient on this channel" without the database row being an address
    book. So the column holds ``sha256(channel | reference)`` where
    ``reference`` is the configured allowlist entry's stable identifier, and
    the real destination is resolved at send time from the startup-validated
    allowlist (docs/phase-6.md §11) - never read back out of a row.

    The channel is inside the hash rather than only beside it, so the same
    reference on two channels cannot produce one key.
    """
    if not isinstance(channel, str) or not channel:
        raise IdentityError("channel must be a non-empty string")
    if not isinstance(recipient_reference, str) or not recipient_reference:
        raise IdentityError("recipient_reference must be a non-empty string")
    material = FIELD_SEPARATOR.join((channel, recipient_reference))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


# --- Phase 7 step 5B1a: the identity of a manual research run --------------

#: The job type a manual research run becomes. ``JobType.RUN_RESEARCH``; a
#: literal here because this module imports nothing from the application.
MANUAL_RESEARCH_JOB_TYPE = "run_research"
#: Marks a manual run's configuration. Scheduled configurations never carry a
#: ``trigger`` key, so no historical identity changes; readers tell the two
#: apart relationally (``research_run_requests.logical_job_key``), never by it.
MANUAL_RESEARCH_TRIGGER = "manual"
#: ``app.database.models.MANUAL_RESEARCH_ROLES``, repeated for the same reason
#: as ``canonical_utc``; a test asserts the two are equal.
MANUAL_RESEARCH_ROLES = ("development", "validation")
#: ``specification_version`` is a PostgreSQL ``integer``.
_MAX_SPECIFICATION_VERSION = 2**31 - 1
_MAX_SPECIFICATION_ID = 36


@dataclass(frozen=True)
class ManualResearchIdentity:
    """What a manual research run is, as the job tables will know it."""

    config_identity: str
    scheduled_for: datetime
    logical_job_key: str


def _manual_text(name: str, value: object, *, limit: int) -> str:
    if type(value) is not str or not 0 < len(value) <= limit:
        raise IdentityError(f"{name} must be a string of 1-{limit} characters")
    if any(unicodedata.category(character) in ("Cc", "Cs") for character in value):
        raise IdentityError(f"{name} must not contain control characters")
    return value


def manual_research_config(
    *, run_request_id: str, specification_id: str, specification_version: int, split_role: str
) -> dict[str, Any]:
    """The trusted configuration of one manual research run - a new dict each call.

    Every value is server-owned: ``run_request_id`` is the UUID the server
    assigned the request, and the subject is the one it validated. Nothing a
    client sends besides that subject reaches it, and ``trigger`` is fixed.
    ``run_request_id`` makes the identity unique by construction, so it never
    depends on two requests happening to be recorded at different instants.
    """
    if type(run_request_id) is not str:
        raise IdentityError("run_request_id must be a canonical UUID string")
    try:
        canonical_id = str(uuid.UUID(run_request_id))
    except ValueError:
        raise IdentityError("run_request_id must be a canonical UUID string") from None
    if canonical_id != run_request_id:
        raise IdentityError("run_request_id must be a canonical UUID string")
    _manual_text("specification_id", specification_id, limit=_MAX_SPECIFICATION_ID)
    if type(specification_version) is not int or not (
        1 <= specification_version <= _MAX_SPECIFICATION_VERSION
    ):
        raise IdentityError(
            f"specification_version must be an integer 1-{_MAX_SPECIFICATION_VERSION}"
        )
    if split_role not in MANUAL_RESEARCH_ROLES:
        raise IdentityError(f"split_role must be one of {', '.join(MANUAL_RESEARCH_ROLES)}")
    return {
        "run_request_id": run_request_id,
        "specification_id": specification_id,
        "specification_version": specification_version,
        "split_role": split_role,
        "trigger": MANUAL_RESEARCH_TRIGGER,
    }


def manual_research_identity(
    *,
    run_request_id: str,
    specification_id: str,
    specification_version: int,
    split_role: str,
    requested_at: datetime,
) -> ManualResearchIdentity:
    """The manual run's ``config_identity``, ``scheduled_for`` and ``logical_job_key``.

    ``scheduled_for`` is the instant the server recorded the request, in UTC;
    the key hashes its canonical spelling exactly as every scheduled job's
    does. A naive instant is refused rather than read as UTC: the server
    always records an aware one, so a naive value here is a bug, not a path.
    """
    config = manual_research_config(
        run_request_id=run_request_id,
        specification_id=specification_id,
        specification_version=specification_version,
        split_role=split_role,
    )
    if not isinstance(requested_at, datetime) or requested_at.utcoffset() is None:
        raise IdentityError("requested_at must be a timezone-aware instant")
    scheduled_for = requested_at.astimezone(UTC)
    config_identity = canonical_config_identity(config)
    return ManualResearchIdentity(
        config_identity=config_identity,
        scheduled_for=scheduled_for,
        logical_job_key=logical_job_key(
            job_type=MANUAL_RESEARCH_JOB_TYPE,
            scheduled_for=scheduled_for,
            config_identity=config_identity,
        ),
    )
