"""Phase 1 research-database schema.

Only the audit table exists at this stage. Market data, research findings,
strategy proposals and experiment tables arrive in Phases 2, 4 and 5 as
separate Alembic revisions - the schema grows by migration, never by
hand-editing a live database.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, validates
from sqlalchemy.types import JSON

from app.database.base import (
    Base,
    ExactDecimal,
    TimestampMixin,
    UtcDateTime,
    utcnow,
)

# JSONB on PostgreSQL, plain JSON on SQLite (used by the local test suite).
JSONVariant = JSON().with_variant(JSONB(), "postgresql")

# Prices and volumes are exact decimals, never floats. A float cannot hold
# 0.1 exactly, and an accumulated rounding error in a price series becomes a
# fabricated profit or loss in every later phase. ExactDecimal keeps every
# digit on PostgreSQL *and* on the SQLite test database - see its docstring
# for why that second half matters.
PRICE_TYPE = ExactDecimal
VOLUME_TYPE = ExactDecimal


class EventSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class SystemEvent(TimestampMixin, Base):
    """Append-only audit trail of everything the system does.

    Used by the scheduler, collectors and the research agent so that any
    report can be traced back to the run that produced it. Rows are never
    updated or deleted by application code.
    """

    __tablename__ = "system_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, nullable=False, index=True
    )
    component: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[EventSeverity] = mapped_column(
        String(16), default=EventSeverity.INFO, nullable=False
    )
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # Free-form context. Must never contain secrets - see app.observability.
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)

    # Two layers, on purpose. The annotation is only a type hint: SQLAlchemy
    # stores whatever string it is given, so an out-of-range severity used to
    # land in the audit trail silently (QA-008). The validator rejects it in
    # the application, and the CHECK constraint rejects it at the database -
    # including for writers that never go through this class.
    __table_args__ = (
        Index("ix_system_events_component_occurred_at", "component", "occurred_at"),
        CheckConstraint(
            "severity IN ('info', 'warning', 'error')",
            name="severity_allowed_values",
        ),
    )

    @validates("severity")
    def _validate_severity(self, _key: str, value: object) -> str:
        """Reject any severity outside EventSeverity, before it is flushed."""
        if isinstance(value, EventSeverity):
            return value.value
        try:
            return EventSeverity(value).value
        except ValueError:
            raise ValueError(
                f"invalid severity {value!r}; allowed values are {EventSeverity.values()}"
            ) from None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<SystemEvent id={self.id} component={self.component!r} "
            f"type={self.event_type!r} severity={self.severity}>"
        )


class Market(TimestampMixin, Base):
    """A tradable symbol on one exchange, with the venue's own metadata.

    Stored rather than re-fetched so that a candle can always be interpreted
    later: precision and minimum-size rules change, and a research finding made in
    March must still be readable in June.
    """

    __tablename__ = "markets"

    id: Mapped[int] = mapped_column(primary_key=True)
    exchange: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    base: Mapped[str] = mapped_column(String(32), nullable=False)
    quote: Mapped[str] = mapped_column(String(32), nullable=False)
    market_type: Mapped[str] = mapped_column(String(32), nullable=False, default="spot")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # The venue's own precision/limits payload, verbatim, for auditability.
    metadata_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="ccxt")
    retrieved_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("exchange", "symbol", name="exchange_symbol"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Market {self.exchange}:{self.symbol}>"


class OhlcvCandle(Base):
    """One closed OHLCV candle.

    Deliberately **not** using TimestampMixin: a candle carries three
    distinct instants that must not be conflated -

    * ``open_time``    - when the interval the exchange reports began
    * ``exchange_time`` - the exchange's own timestamp for the row
    * ``retrieved_at``  - when this system read it

    Only closed candles are stored. The forming candle is excluded by the
    collector, because its values still change and a stored copy would be
    wrong the moment it was written.
    """

    __tablename__ = "ohlcv_candles"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    exchange: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)

    open_time: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    close_time: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)

    open: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    high: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    low: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    close: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    volume: Mapped[Decimal] = mapped_column(VOLUME_TYPE, nullable=False)

    # Provenance, required by the brief and by any later audit.
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="ccxt")
    exchange_time: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    collection_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("collection_runs.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        # Duplicate detection lives here, in the database, not only in
        # application logic: a second collector process, a retry, or an
        # overlapping backfill page must not be able to create a second row
        # for the same interval.
        UniqueConstraint(
            "exchange", "symbol", "timeframe", "open_time", name="candle_identity"
        ),
        Index(
            "ix_ohlcv_candles_series_time",
            "exchange",
            "symbol",
            "timeframe",
            "open_time",
        ),
        CheckConstraint("high >= low", name="high_at_least_low"),
        CheckConstraint("high >= open AND high >= close", name="high_is_highest"),
        CheckConstraint("low <= open AND low <= close", name="low_is_lowest"),
        CheckConstraint("volume >= 0", name="volume_not_negative"),
        CheckConstraint("close_time > open_time", name="close_after_open"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<OhlcvCandle {self.exchange}:{self.symbol} {self.timeframe} "
            f"{self.open_time.isoformat()}>"
        )


class CollectionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class CollectionRun(TimestampMixin, Base):
    """One attempt to collect one series, with its outcome.

    Every candle points at the run that produced it, so a suspect number in a
    later report can be traced back to the request that fetched it.
    """

    __tablename__ = "collection_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    exchange: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)

    started_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    status: Mapped[CollectionStatus] = mapped_column(
        String(16), nullable=False, default=CollectionStatus.SUCCEEDED
    )

    requested_since: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    candles_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    candles_stored: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # A stable ErrorCode, never a driver or exchange message.
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="ccxt")

    __table_args__ = (
        Index("ix_collection_runs_series_started", "exchange", "symbol", "timeframe",
              "started_at"),
        CheckConstraint(
            "status IN ('succeeded', 'partial', 'failed')", name="status_allowed_values"
        ),
        CheckConstraint("candles_fetched >= 0", name="fetched_not_negative"),
        CheckConstraint("candles_stored >= 0", name="stored_not_negative"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<CollectionRun {self.exchange}:{self.symbol} {self.timeframe} "
            f"{self.status}>"
        )


class DataQualityKind(StrEnum):
    """What went wrong with a candle series.

    Recorded rather than repaired. The brief is explicit that a gap must
    never be filled with a fabricated price, and the same reasoning applies
    to every other defect here: an analysis run on invented data is worse
    than one that knows it has a hole.
    """

    DUPLICATE_CANDLE = "duplicate_candle"
    # A row the venue sent that could not be parsed at all. Recorded rather
    # than raised: one unreadable row must not lose the rest of the page or
    # escape as an untracked exception.
    MALFORMED_ROW = "malformed_row"
    MISSING_INTERVAL = "missing_interval"
    INVALID_TIMESTAMP = "invalid_timestamp"
    UNALIGNED_TIMESTAMP = "unaligned_timestamp"
    INCONSISTENT_OHLC = "inconsistent_ohlc"
    NEGATIVE_VOLUME = "negative_volume"
    NON_POSITIVE_PRICE = "non_positive_price"
    STALE_SERIES = "stale_series"
    INCOMPLETE_CANDLE = "incomplete_candle"
    OUT_OF_ORDER = "out_of_order"


class DataQualitySeverity(StrEnum):
    # A rejected candle never reaches the store.
    REJECTED = "rejected"
    # Stored, but the series is known to be imperfect.
    WARNING = "warning"


class DataQualityIssue(TimestampMixin, Base):
    """A detected defect in a series, with enough context to act on it."""

    __tablename__ = "data_quality_issues"

    id: Mapped[int] = mapped_column(primary_key=True)
    exchange: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)

    kind: Mapped[DataQualityKind] = mapped_column(String(32), nullable=False)
    severity: Mapped[DataQualitySeverity] = mapped_column(String(16), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    # The interval the issue concerns, when it concerns one.
    open_time: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    collection_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("collection_runs.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        Index("ix_data_quality_series_detected", "exchange", "symbol", "timeframe",
              "detected_at"),
        CheckConstraint(
            "severity IN ('rejected', 'warning')", name="severity_allowed_values"
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<DataQualityIssue {self.kind} {self.exchange}:{self.symbol}>"
