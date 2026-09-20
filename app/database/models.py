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
    event,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, validates
from sqlalchemy.types import JSON

from app.database.base import (
    Base,
    ExactDecimal,
    SignedExactDecimal,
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
# A realised profit or loss is signed; prices and volumes are not. See
# SignedExactDecimal for why they are two types rather than one lenient one.
SIGNED_AMOUNT_TYPE = SignedExactDecimal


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


# ---------------------------------------------------------------------------
# Phase 3: backtesting and strategy research.
#
# An experiment is a record of a simulation that already happened, so these
# rows are written once and never changed. Immutability is enforced twice -
# by a trigger on PostgreSQL (see the Phase 3 migration) and by the ORM guard
# at the bottom of this module - because "we never update it" is a habit,
# not a guarantee, and a silently edited experiment makes every result that
# cites it unverifiable.
# ---------------------------------------------------------------------------


class ExperimentStatus(StrEnum):
    COMPLETED = "completed"
    #: The input did not meet the data-quality policy. Recorded rather than
    #: discarded: "we could not evaluate this" is a research finding.
    INVALID = "invalid"
    #: The run raised. Kept for the same reason a failed CollectionRun is.
    FAILED = "failed"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class Experiment(Base):
    """One immutable backtest.

    Deliberately not using TimestampMixin: ``updated_at`` would be a field
    that must never change, which invites exactly the update this table
    forbids. ``executed_at`` is the only instant that matters.
    """

    __tablename__ = "experiments"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: Stable external identifier, generated by the application so a result
    #: can be cited before the row's serial id is known.
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False)

    strategy_name: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    strategy_parameters: Mapped[dict[str, Any] | None] = mapped_column(
        JSONVariant, nullable=True
    )
    engine: Mapped[str] = mapped_column(String(64), nullable=False)
    #: What the code was when this ran. Null when it could not be determined,
    #: never a guess.
    code_version: Mapped[str | None] = mapped_column(String(64), nullable=True)

    exchange: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    #: What the caller asked for ...
    requested_start: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    requested_end: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: ... and what the data actually covered. They differ whenever the store
    #: does not reach that far back, and a report that conflated them would
    #: overstate the period tested.
    period_start: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    dataset_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dataset_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dataset_parent_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    split_role: Mapped[str | None] = mapped_column(String(16), nullable=True)
    split_index: Mapped[int | None] = mapped_column(Integer, nullable=True)

    initial_capital: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    fee_bps: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    slippage_bps: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)
    #: SHA-256 over the config plus the strategy identity. Two experiments
    #: with the same hash and the same dataset fingerprint must produce the
    #: same metrics; that is the reproducibility claim, and it is testable.
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    status: Mapped[ExperimentStatus] = mapped_column(String(16), nullable=False)
    invalid_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    invalid_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_quality_warnings: Mapped[dict[str, Any] | None] = mapped_column(
        JSONVariant, nullable=True
    )

    trades_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    orders_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    #: The simulated-only marker, stored on the row rather than assumed by a
    #: reader. There is no code path that writes False.
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    executed_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("experiment_id", name="experiment_identity"),
        Index("ix_experiments_series_executed", "exchange", "symbol", "timeframe",
              "executed_at"),
        #: Not unique: re-running the same configuration is allowed and must
        #: create a *new* row. The index makes "find every run of this exact
        #: experiment" cheap without ever overwriting one.
        Index("ix_experiments_reproducibility", "config_hash", "dataset_fingerprint"),
        CheckConstraint(
            "status IN ('completed', 'invalid', 'failed')", name="status_allowed_values"
        ),
        CheckConstraint("initial_capital > 0", name="capital_positive"),
        CheckConstraint("fee_bps >= 0", name="fee_not_negative"),
        CheckConstraint("slippage_bps >= 0", name="slippage_not_negative"),
        CheckConstraint("dataset_rows >= 0", name="dataset_rows_not_negative"),
        CheckConstraint("trades_count >= 0", name="trades_not_negative"),
        CheckConstraint("orders_count >= 0", name="orders_not_negative"),
        # Just the column: true on PostgreSQL, 1 on SQLite, and no
        # dialect-specific literal that only one of them can parse.
        CheckConstraint("simulated", name="simulated_only"),
    )

    @validates("status")
    def _validate_status(self, _key: str, value: object) -> str:
        if isinstance(value, ExperimentStatus):
            return value.value
        try:
            return ExperimentStatus(value).value
        except ValueError:
            raise ValueError(
                f"invalid status {value!r}; allowed values are {ExperimentStatus.values()}"
            ) from None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<Experiment {self.experiment_id} {self.strategy_name}"
            f"@{self.strategy_version} {self.status}>"
        )


class SimulatedOrderStatus(StrEnum):
    FILLED = "filled"
    EXPIRED_NO_NEXT_BAR = "expired_no_next_bar"
    SKIPPED_MIN_NOTIONAL = "skipped_min_notional"
    SKIPPED_INSUFFICIENT_CASH = "skipped_insufficient_cash"
    SKIPPED_ALREADY_OPEN = "skipped_already_open"
    SKIPPED_NO_POSITION = "skipped_no_position"


class SimulatedOrder(Base):
    """One simulated order: the bar that decided it, and the bar it filled on.

    Both bars are stored because the gap between them *is* the look-ahead
    protection. A reader can verify from the database alone that no order
    ever executed on the bar that produced its signal.
    """

    __tablename__ = "simulated_orders"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    experiment_id: Mapped[int] = mapped_column(
        ForeignKey("experiments.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)

    signal_bar_open_time: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    #: When the signal bar closed. Stored so the "no fill before the signal
    #: closed" rule is checkable from the row itself: comparing the two open
    #: times cannot establish it, because a candle claiming a longer span
    #: than its timeframe still opens earlier than the bar after it (P3-03).
    signal_bar_close_time: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    execution_bar_open_time: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    reference_price: Mapped[Decimal | None] = mapped_column(PRICE_TYPE, nullable=True)
    fill_price: Mapped[Decimal | None] = mapped_column(PRICE_TYPE, nullable=True)
    quantity: Mapped[Decimal] = mapped_column(VOLUME_TYPE, nullable=False)
    notional: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    fee: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("experiment_id", "sequence", name="order_sequence_identity"),
        Index("ix_simulated_orders_experiment", "experiment_id", "sequence"),
        CheckConstraint("side IN ('buy', 'sell')", name="side_allowed_values"),
        CheckConstraint(
            "execution_bar_open_time IS NULL OR execution_bar_open_time > signal_bar_open_time",
            name="fill_after_signal",
        ),
        # The stronger statement, and the one that matters: a fill may not
        # happen before the bar that produced it had closed. On a consistent
        # series the two are equal (the signal bar closes exactly when the
        # execution bar opens), so this is >=, not >.
        CheckConstraint(
            "execution_bar_open_time IS NULL "
            "OR execution_bar_open_time >= signal_bar_close_time",
            name="fill_after_signal_close",
        ),
        CheckConstraint(
            "signal_bar_close_time > signal_bar_open_time", name="signal_bar_closes_after_open"
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<SimulatedOrder {self.side} {self.status} seq={self.sequence}>"


class SimulatedTrade(Base):
    """A matched entry/exit pair, or an entry still open at the end."""

    __tablename__ = "simulated_trades"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    experiment_id: Mapped[int] = mapped_column(
        ForeignKey("experiments.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)

    entry_open_time: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    entry_price: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    entry_fee: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    exit_open_time: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    exit_price: Mapped[Decimal | None] = mapped_column(PRICE_TYPE, nullable=True)
    exit_fee: Mapped[Decimal] = mapped_column(PRICE_TYPE, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(VOLUME_TYPE, nullable=False)
    #: Net of both fees. Signed, so a loss is negative rather than a
    #: magnitude a reader has to interpret.
    #: Signed: a loss is negative. SignedExactDecimal rather than
    #: ExactDecimal because the latter deliberately refuses negatives (it
    #: holds prices), and recording a loss as a magnitude plus a direction
    #: column is how a sign convention gets misread later.
    pnl_quote: Mapped[Decimal] = mapped_column(SIGNED_AMOUNT_TYPE, nullable=False)
    return_fraction: Mapped[Decimal] = mapped_column(SIGNED_AMOUNT_TYPE, nullable=False)
    #: True when the position was never exited. Marked to the final close,
    #: never force-sold at a price no order could have reached.
    open_at_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    exit_reason: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("experiment_id", "sequence", name="trade_sequence_identity"),
        Index("ix_simulated_trades_experiment", "experiment_id", "sequence"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("entry_price > 0", name="entry_price_positive"),
        CheckConstraint(
            "exit_open_time IS NULL OR exit_open_time >= entry_open_time",
            name="exit_after_entry",
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<SimulatedTrade seq={self.sequence} pnl={self.pnl_quote} "
            f"open_at_end={self.open_at_end}>"
        )


class ImmutableExperimentError(RuntimeError):
    """An experiment row was updated or deleted. Both are forbidden.

    A backtest result is evidence. Editing it in place would mean a report
    could cite numbers that no longer exist anywhere, with nothing in the
    schema to show it happened. Re-running an experiment is always allowed -
    it creates a new row with the same ``config_hash``.
    """


def _reject_mutation(_mapper: object, _connection: object, target: object) -> None:
    raise ImmutableExperimentError(
        f"{type(target).__name__} rows are immutable; "
        "record a new experiment instead of changing one"
    )


# Mapper-level rather than session-level, so the guard fires for any session
# in any process that uses these classes - including a helper script that
# never goes through the service layer. PostgreSQL enforces the same rule
# with a trigger (Phase 3 migration), which also covers writers that do not
# use the ORM at all; SQLite has only this guard, and docs/phase-3.md says so.
for _immutable in (Experiment, SimulatedOrder, SimulatedTrade):
    event.listen(_immutable, "before_update", _reject_mutation)
    event.listen(_immutable, "before_delete", _reject_mutation)
