"""Report delivery: allowlist, adapters and the S14.2 guarantees (docs/phase-6.md, step 11).

One call delivers one persisted report to one configured recipient on one
channel, at most once per invocation:

    advisory lock (Step 3) on the logical delivery
      -> short transaction: claim the ``deliveries`` row, read the attempts,
         decide, insert one RUNNING attempt, format the report (Step 10)
      -> outside any transaction: allowlist, integrity and credential gates,
         channel adaptation, transport
      -> short transaction: close the attempt exactly once
      -> release

**What is guaranteed (S14.2), and what is not.** Telegram offers no
transactional exactly-once delivery, and nothing here claims it.

1. After ``CONFIRMED_SUCCESS`` no further attempt is ever created.
2. Concurrent senders of one logical delivery cannot both send: the unique
   ``deliveries`` row is the identity and the advisory lock serialises them;
   the loser returns ``NOT_RUN`` and writes nothing.
3. ``UNKNOWN`` is never resent under the default ``never_resend`` policy; with
   ``resend_after`` it is resent only after the configured age (S14.3).
4. Every attempt is append-only; a closed attempt is never edited.
5. A timeout after Telegram accepted a message is indistinguishable from a
   failure: it is recorded ``UNKNOWN``, never ``FAILED``, so the default policy
   prefers a missing message to a duplicate one. A multi-part delivery that
   fails after some parts were confirmed is ``UNKNOWN`` for the same reason.

**Recipients (S11).** The caller names an allowlist entry; the destination is
only ever resolved from the startup-validated allowlist, never from a report,
a payload or a row. A name that is not on the list is refused and recorded
(``FAILED`` / ``recipient_not_allowed``) without any transport call, and the
adapter re-checks at its own boundary. The database holds only
``recipient_key`` = ``sha256(channel | name)``.

**Independence (S14.4).** Delivery reads the persisted report and writes only
``deliveries`` and ``delivery_attempts``. It never changes a report, its hash,
a job attempt or a TEST budget, and a failed delivery re-runs nothing.

**Security (S16).** The bot token is used only to build the request URL and is
never logged, stored or put in an exception. Transport exceptions are
classified by type; their messages (which can contain the URL) are never read.
Attempt ``detail`` holds only counts, codes and provider message ids.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal, Protocol

import httpx
from pydantic import SecretStr
from sqlalchemy import Engine, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.base import utcnow
from app.database.identity import FIELD_SEPARATOR, recipient_key
from app.database.models import (
    AnalysisReport,
    Delivery,
    DeliveryAttempt,
    DeliveryAttemptStatus,
    DeliveryChannel,
    DeliveryErrorClass,
)
from app.observability import get_logger
from app.reporting.formatter import format_report
from app.reporting.outbound import (
    MAX_PARTS,
    OversizedMessage,
    adapt,
    residual_credential,
    scan_row,
)
from app.scheduler.locks import job_lock

logger = get_logger(__name__)

TELEGRAM_API = "https://api.telegram.org"
_NAME_RULE = re.compile(r"[a-z0-9][a-z0-9_\-]{0,31}")
_CHAT_RULE = re.compile(r"-?[0-9]{1,20}|@[A-Za-z][A-Za-z0-9_]{4,31}")


class DeliveryConfigurationError(ValueError):
    """Telegram is enabled but its configuration is incomplete or invalid (S16)."""


class DeliveryNotClosed(RuntimeError):
    """The attempt could not be closed; it stays RUNNING and is treated as UNKNOWN later."""


# --- recipients (S11) ---------------------------------------------------------------

@dataclass(frozen=True)
class Recipient:
    """One allowlist entry. The destination never leaves this object except to the adapter."""

    name: str
    destination: str = field(repr=False)

    def key(self, channel: DeliveryChannel = DeliveryChannel.TELEGRAM) -> str:
        return recipient_key(channel=channel.value, recipient_reference=self.name)


@dataclass(frozen=True)
class RecipientAllowlist:
    """The startup-validated set of permitted recipients, by name."""

    entries: Mapping[str, Recipient]

    def __post_init__(self) -> None:
        if not self.entries:
            raise DeliveryConfigurationError("the recipient allowlist is empty")

    def get(self, name: str) -> Recipient | None:
        return self.entries.get(name) if isinstance(name, str) else None

    def permits(self, recipient: Recipient) -> bool:
        return self.entries.get(recipient.name) == recipient

    @classmethod
    def parse(cls, spec: str) -> RecipientAllowlist:
        """``name=destination,name2=destination2``; names and destinations validated."""
        entries: dict[str, Recipient] = {}
        for item in (part.strip() for part in spec.split(",")):
            if not item:
                continue
            name, sep, destination = item.partition("=")
            name, destination = name.strip(), destination.strip()
            if not sep or not _NAME_RULE.fullmatch(name) or not _CHAT_RULE.fullmatch(destination):
                # The entry itself is not echoed: it contains a destination.
                raise DeliveryConfigurationError("an allowlist entry is malformed")
            if name in entries:
                raise DeliveryConfigurationError("an allowlist name is repeated")
            entries[name] = Recipient(name, destination)
        return cls(entries)


@dataclass(frozen=True)
class DeliveryPolicy:
    """Retry bound and the S14.3 UNKNOWN policy. Configuration, not behaviour."""

    max_attempts: int = 1
    unknown_policy: Literal["never_resend", "resend_after"] = "never_resend"
    unknown_resend_after: timedelta | None = None

    def __post_init__(self) -> None:
        if type(self.max_attempts) is not int or not 1 <= self.max_attempts <= 10:
            raise DeliveryConfigurationError("max_attempts must be an integer from 1 to 10")
        if self.unknown_policy not in ("never_resend", "resend_after"):
            raise DeliveryConfigurationError("unknown delivery UNKNOWN policy")
        if (self.unknown_policy == "resend_after") != (self.unknown_resend_after is not None):
            raise DeliveryConfigurationError(
                "resend_after needs a positive age; never_resend takes none")
        if self.unknown_resend_after is not None and self.unknown_resend_after <= timedelta(0):
            raise DeliveryConfigurationError("the resend age must be positive")

    @classmethod
    def from_settings(cls, settings: Settings) -> DeliveryPolicy:
        age = settings.delivery_unknown_resend_after_seconds
        return cls(max_attempts=settings.delivery_max_attempts,
                   unknown_policy=settings.delivery_unknown_policy,
                   unknown_resend_after=None if age is None else timedelta(seconds=age))


# --- transport ----------------------------------------------------------------------

@dataclass(frozen=True)
class TransportResult:
    """What one adapter call achieved. Codes and counts only."""

    status: DeliveryAttemptStatus
    error_class: DeliveryErrorClass | None = None
    parts_confirmed: int = 0
    http_status: int | None = None
    provider_error_code: int | None = None
    message_ids: tuple[int, ...] = ()


class DeliveryAdapter(Protocol):
    channel: DeliveryChannel

    def send(self, recipient: Recipient, parts: Sequence[str]) -> TransportResult: ...


def _failed_or_partial(confirmed: int, error: DeliveryErrorClass, **kw: Any) -> TransportResult:
    """Nothing delivered -> FAILED; some parts delivered -> UNKNOWN (never auto-resent)."""
    status = DeliveryAttemptStatus.UNKNOWN if confirmed else DeliveryAttemptStatus.FAILED
    return TransportResult(status, error, parts_confirmed=confirmed, **kw)


class NullAdapter:
    """Sends nothing and never claims success. The disabled/development stand-in."""

    channel = DeliveryChannel.TELEGRAM

    def send(self, recipient: Recipient, parts: Sequence[str]) -> TransportResult:
        return TransportResult(DeliveryAttemptStatus.FAILED,
                               DeliveryErrorClass.TRANSPORT_UNAVAILABLE)


class TelegramAdapter:
    """Outbound ``sendMessage`` only (S13): no polling, webhook or command parsing."""

    channel = DeliveryChannel.TELEGRAM

    def __init__(self, *, token: SecretStr, allowlist: RecipientAllowlist,
                 timeout_seconds: float = 30.0, client: httpx.Client | None = None,
                 api_base: str = TELEGRAM_API) -> None:
        if not isinstance(token, SecretStr) or not token.get_secret_value():
            raise DeliveryConfigurationError("a Telegram bot token is required")
        self._token = token
        self._allowlist = allowlist
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._api_base = api_base.rstrip("/")

    def __repr__(self) -> str:  # never render the token
        return "<TelegramAdapter>"

    def send(self, recipient: Recipient, parts: Sequence[str]) -> TransportResult:
        if not self._allowlist.permits(recipient):  # the adapter boundary check (S11)
            return TransportResult(DeliveryAttemptStatus.FAILED,
                                   DeliveryErrorClass.RECIPIENT_NOT_ALLOWED)
        url = f"{self._api_base}/bot{self._token.get_secret_value()}/sendMessage"
        ids: list[int] = []
        for part in parts:
            try:
                response = self._client.post(url, json={
                    "chat_id": recipient.destination, "text": part,
                    "disable_web_page_preview": True})
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
                # The request never reached Telegram: this part was not sent.
                return _failed_or_partial(len(ids), DeliveryErrorClass.TRANSPORT_UNAVAILABLE,
                                          message_ids=tuple(ids))
            except (httpx.ReadTimeout, httpx.WriteTimeout):
                # Sent, or partly sent, with no answer: undecidable.
                return TransportResult(DeliveryAttemptStatus.UNKNOWN,
                                       DeliveryErrorClass.TRANSPORT_TIMEOUT,
                                       parts_confirmed=len(ids), message_ids=tuple(ids))
            except Exception:  # noqa: BLE001 - TransportError and anything unexpected
                # Never re-raised: an httpx exception message can contain the URL,
                # and the URL contains the token. Undecidable, so UNKNOWN.
                return TransportResult(DeliveryAttemptStatus.UNKNOWN,
                                       DeliveryErrorClass.TRANSPORT_UNAVAILABLE,
                                       parts_confirmed=len(ids), message_ids=tuple(ids))
            outcome = self._classify(response, len(ids), tuple(ids))
            if outcome is not None:
                return outcome
            ids.append(int(response.json()["result"]["message_id"]))
        return TransportResult(DeliveryAttemptStatus.CONFIRMED_SUCCESS, None,
                               parts_confirmed=len(ids), http_status=200, message_ids=tuple(ids))

    @staticmethod
    def _classify(response: httpx.Response, confirmed: int, ids: tuple[int, ...]
                  ) -> TransportResult | None:
        """None when this part is confirmed; otherwise the attempt's outcome."""
        status = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = None
        code = body.get("error_code") if isinstance(body, dict) else None
        code = code if isinstance(code, int) and not isinstance(code, bool) else None
        common = dict(http_status=status, provider_error_code=code, message_ids=ids)
        if status == 200:
            confirmed_body = isinstance(body, dict) and body.get("ok") is True
            result = body.get("result") if confirmed_body else None
            message_id = result.get("message_id") if isinstance(result, dict) else None
            if isinstance(message_id, int) and not isinstance(message_id, bool):
                return None
            # A 200 we cannot read may well have been delivered.
            return TransportResult(DeliveryAttemptStatus.UNKNOWN,
                                   DeliveryErrorClass.RESPONSE_UNCONFIRMED,
                                   parts_confirmed=confirmed, **common)
        if status >= 500:
            return TransportResult(DeliveryAttemptStatus.UNKNOWN,
                                   DeliveryErrorClass.TRANSPORT_UNAVAILABLE,
                                   parts_confirmed=confirmed, **common)
        if status == 403:
            return _failed_or_partial(confirmed, DeliveryErrorClass.RECIPIENT_NOT_ALLOWED, **common)
        if status == 400:
            return _failed_or_partial(confirmed, DeliveryErrorClass.PAYLOAD_REJECTED, **common)
        # 401/404 (token), 429 (rate limit) and anything else were refused before delivery.
        return _failed_or_partial(confirmed, DeliveryErrorClass.TRANSPORT_UNAVAILABLE, **common)


# --- composition and startup validation (S16) --------------------------------------------

@dataclass(frozen=True)
class DeliveryConfig:
    allowlist: RecipientAllowlist
    adapter: DeliveryAdapter
    policy: DeliveryPolicy


def delivery_config_from_settings(settings: Settings, *, client: httpx.Client | None = None
                                  ) -> DeliveryConfig | None:
    """The startup validation of S16. ``None`` when Telegram is disabled.

    Enabled with a missing token, a missing destination or an empty/invalid
    allowlist raises :class:`DeliveryConfigurationError` - at startup, not at
    the first send. ``TELEGRAM_CHAT_ID`` alone is the one-entry allowlist
    named ``default``; ``TELEGRAM_RECIPIENTS`` lists named entries.
    """
    if not settings.telegram_enabled:
        return None
    token = settings.telegram_bot_token
    if token is None or not token.get_secret_value():
        raise DeliveryConfigurationError("TELEGRAM_BOT_TOKEN is required when Telegram is enabled")
    if settings.telegram_recipients is not None:
        allowlist = RecipientAllowlist.parse(settings.telegram_recipients.get_secret_value())
    elif settings.telegram_chat_id:
        allowlist = RecipientAllowlist.parse(f"default={settings.telegram_chat_id}")
    else:
        raise DeliveryConfigurationError(
            "a recipient allowlist is required when Telegram is enabled")
    adapter = TelegramAdapter(token=token, allowlist=allowlist, client=client,
                              timeout_seconds=settings.telegram_request_timeout_seconds)
    return DeliveryConfig(allowlist, adapter, DeliveryPolicy.from_settings(settings))


# --- the delivery lifecycle ----------------------------------------------------------------

class DeliveryOutcome(StrEnum):
    CONFIRMED_SUCCESS = "confirmed_success"   # this call sent it and it was confirmed
    FAILED = "failed"                         # this call's attempt failed
    UNKNOWN = "unknown"                       # this call's attempt is undecidable
    ALREADY_DELIVERED = "already_delivered"   # confirmed earlier; nothing sent (S14.2.1)
    UNKNOWN_NOT_RESENT = "unknown_not_resent" # earlier UNKNOWN; policy forbids resend
    ATTEMPTS_EXHAUSTED = "attempts_exhausted" # retry bound reached; nothing sent
    REPORT_NOT_FOUND = "report_not_found"     # no such persisted report; nothing written
    NOT_RUN = "not_run"                       # another sender holds this delivery


@dataclass(frozen=True)
class DeliveryReport:
    outcome: DeliveryOutcome
    delivery_id: str | None = None
    attempt: int | None = None
    error_class: str | None = None


def _lock_name(report_id: str, channel: DeliveryChannel, key: str) -> str:
    return FIELD_SEPARATOR.join(("delivery", report_id, channel.value, key))


def _claim(session: Session, report_id: str, channel: DeliveryChannel, key: str) -> Delivery:
    table = Delivery.__table__
    values = dict(delivery_id=str(uuid.uuid4()), report_id=report_id, channel=channel.value,
                  recipient_key=key, created_at=utcnow())
    dialect = session.get_bind().dialect.name
    insert = postgresql.insert if dialect == "postgresql" else sqlite.insert
    session.execute(insert(table).values(**values).on_conflict_do_nothing(
        index_elements=["report_id", "channel", "recipient_key"]))
    return session.scalars(select(Delivery).where(
        Delivery.report_id == report_id, Delivery.channel == channel.value,
        Delivery.recipient_key == key)).one()


def _detail(result: TransportResult, parts_total: int, reason: str | None) -> dict[str, Any]:
    detail: dict[str, Any] = {"parts_total": parts_total, "parts_confirmed": result.parts_confirmed}
    if reason:
        detail["reason"] = reason
    if result.http_status is not None:
        detail["http_status"] = result.http_status
    if result.provider_error_code is not None:
        detail["provider_error_code"] = result.provider_error_code
    if result.message_ids:
        detail["message_ids"] = list(result.message_ids[:MAX_PARTS])
    return detail


def _close(session_factory: Callable[[], Session], attempt_id: int, result: TransportResult,
           detail: dict[str, Any], finished_at: datetime) -> None:
    try:
        with session_factory() as session:
            row = session.get(DeliveryAttempt, attempt_id)
            row.status = result.status
            row.error_class = result.error_class
            row.detail = detail
            row.finished_at = finished_at
            session.commit()
    except BaseException as error:
        raise DeliveryNotClosed(
            f"delivery attempt could not be closed ({type(error).__name__}); it stays RUNNING"
        ) from None


def deliver_report(*, engine: Engine, session_factory: Callable[[], Session], report_id: str,
                   recipient: str, config: DeliveryConfig, correlation_id: str | None = None,
                   now: Callable[[], datetime] = utcnow) -> DeliveryReport:
    """Deliver one persisted report to one allowlist entry, at most one attempt."""
    if not isinstance(report_id, str) or not report_id:
        raise ValueError("report_id must be a non-empty string")
    channel = config.adapter.channel
    entry = config.allowlist.get(recipient)
    key = recipient_key(channel=channel.value, recipient_reference=str(recipient))
    correlation = correlation_id or str(uuid.uuid4())

    with job_lock(engine, _lock_name(report_id, channel, key)) as lock:
        if lock is None:
            return DeliveryReport(DeliveryOutcome.NOT_RUN)

        # --- transaction one: claim, decide, open one attempt, format -------------
        with session_factory() as session:
            row = session.scalars(select(AnalysisReport).where(
                AnalysisReport.report_id == report_id)).one_or_none()
            if row is None:
                return DeliveryReport(DeliveryOutcome.REPORT_NOT_FOUND)
            delivery = _claim(session, report_id, channel, key)
            attempts = list(session.scalars(select(DeliveryAttempt).where(
                DeliveryAttempt.delivery_fk == delivery.id).order_by(DeliveryAttempt.attempt)))
            latest = attempts[-1] if attempts else None
            if latest is not None and latest.status == DeliveryAttemptStatus.RUNNING:
                # We hold the lock, so whoever opened it is gone mid-send (S14.2.5).
                latest.status = DeliveryAttemptStatus.UNKNOWN
                latest.error_class = DeliveryErrorClass.INTERRUPTED
                latest.finished_at = max(now(), latest.started_at)
                session.flush()
            refusal = _refusal(latest, len(attempts), config.policy, now())
            if refusal is not None:
                session.commit()
                return DeliveryReport(refusal, delivery.delivery_id,
                                      latest.attempt if latest else None)
            started = now()
            attempt = DeliveryAttempt(
                delivery_attempt_id=str(uuid.uuid4()), delivery_fk=delivery.id,
                attempt=len(attempts) + 1, status=DeliveryAttemptStatus.RUNNING,
                correlation_id=correlation, started_at=started)
            session.add(attempt)
            session.flush()
            attempt_id, number = attempt.id, attempt.attempt
            delivery_id = delivery.delivery_id
            # Format while the row is loaded; the formatter never queries.
            message = format_report(row)
            try:
                gate = scan_row(row)
            except OversizedMessage:
                gate = "oversized"
            session.commit()

        # --- outside any transaction: gates, adaptation, transport ----------------
        parts: tuple[str, ...] = ()
        reason: str | None = None
        try:
            if entry is None:
                result = TransportResult(DeliveryAttemptStatus.FAILED,
                                         DeliveryErrorClass.RECIPIENT_NOT_ALLOWED)
            elif not message.integrity_verified:
                reason = "unverified_report"
            elif gate is not None:
                reason = gate
            else:
                try:
                    parts = adapt(message)
                except OversizedMessage:
                    reason = "oversized"
                else:
                    reason = next((code for code in map(residual_credential, parts) if code), None)
            if reason is not None:
                result = TransportResult(DeliveryAttemptStatus.FAILED,
                                         DeliveryErrorClass.PAYLOAD_REJECTED)
                parts = ()
            elif entry is not None:
                result = config.adapter.send(entry, parts)
        except BaseException:
            # Interrupted around the transport: whether anything left is undecidable.
            _close(session_factory, attempt_id,
                   TransportResult(DeliveryAttemptStatus.UNKNOWN, DeliveryErrorClass.INTERRUPTED),
                   {"parts_total": len(parts), "parts_confirmed": 0}, max(now(), started))
            raise

        # --- transaction two: close exactly once ------------------------------------
        _close(session_factory, attempt_id, result, _detail(result, len(parts), reason),
               max(now(), started))
        logger.info("delivery.attempt_closed", channel=channel.value, delivery_id=delivery_id,
                    attempt=number, outcome=result.status.value, recipient_key=key,
                    correlation_id=correlation,
                    error_class=None if result.error_class is None else result.error_class.value)
        outcome = {DeliveryAttemptStatus.CONFIRMED_SUCCESS: DeliveryOutcome.CONFIRMED_SUCCESS,
                   DeliveryAttemptStatus.FAILED: DeliveryOutcome.FAILED,
                   DeliveryAttemptStatus.UNKNOWN: DeliveryOutcome.UNKNOWN}[result.status]
        return DeliveryReport(outcome, delivery_id, number,
                              None if result.error_class is None else result.error_class.value)


def _refusal(latest: DeliveryAttempt | None, count: int, policy: DeliveryPolicy,
             at: datetime) -> DeliveryOutcome | None:
    """Whether this call must not send, and why (S14.2, S14.3)."""
    if latest is None:
        return None
    if latest.status == DeliveryAttemptStatus.CONFIRMED_SUCCESS:
        return DeliveryOutcome.ALREADY_DELIVERED
    # The S14.3 policy speaks first: an UNKNOWN is "not resent", not "exhausted".
    if latest.status == DeliveryAttemptStatus.UNKNOWN and (
            policy.unknown_policy == "never_resend"
            or at - latest.finished_at < policy.unknown_resend_after):
        return DeliveryOutcome.UNKNOWN_NOT_RESENT
    if count >= policy.max_attempts:
        return DeliveryOutcome.ATTEMPTS_EXHAUSTED
    return None


__all__ = ["DeliveryAdapter", "DeliveryConfig", "DeliveryConfigurationError", "DeliveryNotClosed",
           "DeliveryOutcome", "DeliveryPolicy", "DeliveryReport", "NullAdapter", "Recipient",
           "RecipientAllowlist", "TelegramAdapter", "TransportResult", "deliver_report",
           "delivery_config_from_settings"]
