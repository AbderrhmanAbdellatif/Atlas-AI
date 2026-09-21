"""The research-database schema, grown one Alembic revision per phase.

Phase 1 left only the audit table. Market data arrived in Phase 2,
experiments in Phase 3, the research records in Phase 4, and the two
cross-run analysis tables in Phase 5. The schema grows by migration, never
by hand-editing a live database.

Every table added from Phase 3 onwards is **append-only**: an ORM guard
(`_reject_mutation`) refuses UPDATE and DELETE for any session in any
process, and PostgreSQL refuses the same operations from a trigger, which
also covers writers that never touch the ORM.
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
    ForeignKeyConstraint,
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


# ---------------------------------------------------------------------------
# Phase 4: research hypotheses, strategy specifications and evaluations.
#
# Every table here is append-only and versioned. A hypothesis is research
# metadata - what someone believed, why, and what would falsify it - and a
# status change writes a new version rather than editing the old one, so the
# record of what was believed *at the time* survives. The same applies to a
# specification: changed rules mean a new row with a new hash, never an
# in-place edit of the document a result already cites.
#
# Nothing in these tables is executable. A specification is stored as JSON
# describing indicators and comparisons (app/strategies/spec.py); there is no
# column that holds code, a path, a command or a URL that this system fetches.
# ---------------------------------------------------------------------------


class HypothesisRecord(Base):
    """One immutable version of one research hypothesis.

    ``(hypothesis_id, version)`` is the identity. A transition inserts
    ``version + 1`` with the new status and the same content hash, so the
    lifecycle is readable as a sequence of rows.
    """

    __tablename__ = "research_hypotheses"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: Stable external identifier, shared by every version.
    hypothesis_id: Mapped[str] = mapped_column(String(36), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    #: SHA-256 over the canonical hypothesis content. Two versions that
    #: differ only in status share it; a reworded hypothesis does not.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    #: The full canonical document: assumptions, features, entry/exit prose,
    #: risk, failure conditions, periods. Kept whole so a later reader does
    #: not have to reassemble a hypothesis from columns.
    content: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)

    symbol_list: Mapped[str] = mapped_column(String(256), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)

    status: Mapped[str] = mapped_column(String(16), nullable=False)
    author_type: Mapped[str] = mapped_column(String(16), nullable=False)
    #: Provider/model/prompt-version/output-hash when a model wrote it, and
    #: NULL when a human did. Never a credential - ModelProvenance refuses
    #: any sensitive key.
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    #: Why this version exists: "created", "validated", "rejected: <code>".
    transition_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("hypothesis_id", "version", name="hypothesis_version_identity"),
        Index("ix_research_hypotheses_lookup", "hypothesis_id", "version"),
        Index("ix_research_hypotheses_status", "status", "created_at"),
        CheckConstraint(
            "status IN ('draft', 'validated', 'rejected', 'tested', 'archived')",
            name="status_allowed_values",
        ),
        CheckConstraint(
            "author_type IN ('human', 'model', 'system')", name="author_type_allowed_values"
        ),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<HypothesisRecord {self.hypothesis_id} v{self.version} {self.status}>"


class EvidenceRecord(Base):
    """One citation attached to one hypothesis version.

    ``kind`` carries the epistemic status - FACT, SOURCE_CLAIM, HYPOTHESIS,
    INFERENCE - because a measurement and a model's sentence must not be
    stored as the same thing. ``locator`` is text this system never fetches,
    opens or executes.
    """

    __tablename__ = "research_evidence"

    id: Mapped[int] = mapped_column(primary_key=True)
    hypothesis_row_id: Mapped[int] = mapped_column(
        ForeignKey("research_hypotheses.id", ondelete="CASCADE"), nullable=False
    )
    hypothesis_id: Mapped[str] = mapped_column(String(36), nullable=False)
    hypothesis_version: Mapped[int] = mapped_column(Integer, nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)

    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    reference_type: Mapped[str] = mapped_column(String(32), nullable=False)
    locator: Mapped[str] = mapped_column(String(512), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("hypothesis_row_id", "sequence", name="evidence_sequence_identity"),
        Index("ix_research_evidence_hypothesis", "hypothesis_id", "hypothesis_version"),
        CheckConstraint(
            "kind IN ('fact', 'source_claim', 'hypothesis', 'inference')",
            name="kind_allowed_values",
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<EvidenceRecord {self.kind} {self.locator[:40]}>"


class SpecificationRecord(Base):
    """One immutable version of one strategy specification.

    The stored ``document`` is exactly what the validator accepted and what
    the compiler reads; ``specification_hash`` is its SHA-256. A changed rule
    produces a new version and a new hash - the row a result cites can never
    come to mean something else.
    """

    __tablename__ = "strategy_specifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    specification_id: Mapped[str] = mapped_column(String(36), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    specification_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    hypothesis_id: Mapped[str] = mapped_column(String(36), nullable=False)
    hypothesis_version: Mapped[int] = mapped_column(Integer, nullable=False)

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    declared_version: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    symbol_list: Mapped[str] = mapped_column(String(256), nullable=False)
    document: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)

    #: accepted / rejected. A rejected document is kept with its issues:
    #: "the model produced something invalid" is a research finding, and
    #: throwing the payload away would make it unreviewable.
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    validator_version: Mapped[str] = mapped_column(String(32), nullable=False)
    compiler_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    validation_issues: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    required_lookback: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    effective_warmup: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    author_type: Mapped[str] = mapped_column(String(16), nullable=False)
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("specification_id", "version", name="specification_version_identity"),
        Index("ix_strategy_specifications_hash", "specification_hash"),
        Index("ix_strategy_specifications_hypothesis", "hypothesis_id", "hypothesis_version"),
        # The hypothesis version this document was accepted for must exist.
        # It used to be two loose columns, so a specification could cite a
        # hypothesis nobody had written (defect P4-05) - and a result citing
        # that specification would have been unauditable. The composite key
        # is exactly the identity research_hypotheses already guarantees to
        # be unique.
        ForeignKeyConstraint(
            ["hypothesis_id", "hypothesis_version"],
            ["research_hypotheses.hypothesis_id", "research_hypotheses.version"],
            name="specification_hypothesis_version",
            # Append-only: nothing deletes a hypothesis version, so there is
            # no cascade to define. RESTRICT states that rather than leaving
            # the default to be inferred.
            ondelete="RESTRICT",
        ),
        CheckConstraint("status IN ('accepted', 'rejected')", name="status_allowed_values"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("required_lookback >= 0", name="lookback_not_negative"),
        CheckConstraint(
            "author_type IN ('human', 'model', 'system')", name="author_type_allowed_values"
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<SpecificationRecord {self.name} v{self.version} "
            f"{self.specification_hash[:12]} {self.status}>"
        )


class ResearchVerdict(StrEnum):
    """What a *simulation* showed. Never a prediction or a recommendation.

    The names say "in sample" where that is what happened, because a verdict
    that hides which window it came from is how an in-sample result gets
    read as a forecast.
    """

    SUPPORTED_IN_SAMPLE = "supported_in_sample"
    NOT_SUPPORTED = "not_supported"
    INVALID_DATA = "invalid_data"
    INSUFFICIENT_DATA = "insufficient_data"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class HypothesisEvaluation(Base):
    """One evaluation of one hypothesis version against one experiment.

    Append-only, and every identity needed to reproduce the run is on the
    row: hypothesis version, specification hash, validator and compiler
    versions, the Phase 3 experiment id, its config hash and the dataset
    fingerprint. A later reader can rebuild the run without trusting this
    table's numbers.
    """

    __tablename__ = "hypothesis_evaluations"

    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[str] = mapped_column(String(36), nullable=False)

    hypothesis_id: Mapped[str] = mapped_column(String(36), nullable=False)
    hypothesis_version: Mapped[int] = mapped_column(Integer, nullable=False)
    specification_id: Mapped[str] = mapped_column(String(36), nullable=False)
    specification_version: Mapped[int] = mapped_column(Integer, nullable=False)
    specification_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    validator_version: Mapped[str] = mapped_column(String(32), nullable=False)
    compiler_version: Mapped[str] = mapped_column(String(32), nullable=False)

    #: The Phase 3 experiment this verdict reads. Nullable because an
    #: evaluation can exist without one - INVALID_DATA is a verdict too.
    experiment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    experiment_row_id: Mapped[int | None] = mapped_column(
        ForeignKey("experiments.id", ondelete="SET NULL"), nullable=True
    )
    config_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dataset_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    #: Which research window this ran on. The guard that stops the test
    #: period being used during construction lives in the service layer.
    split_role: Mapped[str] = mapped_column(String(16), nullable=False)
    period_start: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    verdict: Mapped[str] = mapped_column(String(32), nullable=False)
    #: The dataset policy's answer: ok / the InvalidDatasetError reason.
    data_quality_verdict: Mapped[str] = mapped_column(String(64), nullable=False)
    validation_status: Mapped[str] = mapped_column(String(16), nullable=False)

    total_return: Mapped[Decimal | None] = mapped_column(SIGNED_AMOUNT_TYPE, nullable=True)
    benchmark_return: Mapped[Decimal | None] = mapped_column(SIGNED_AMOUNT_TYPE, nullable=True)
    excess_return: Mapped[Decimal | None] = mapped_column(SIGNED_AMOUNT_TYPE, nullable=True)
    max_drawdown: Mapped[Decimal | None] = mapped_column(PRICE_TYPE, nullable=True)
    sharpe_ratio: Mapped[Decimal | None] = mapped_column(SIGNED_AMOUNT_TYPE, nullable=True)
    exposure: Mapped[Decimal | None] = mapped_column(PRICE_TYPE, nullable=True)
    turnover: Mapped[Decimal | None] = mapped_column(PRICE_TYPE, nullable=True)
    fees_paid: Mapped[Decimal | None] = mapped_column(PRICE_TYPE, nullable=True)
    trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: The full metric payload as the experiment stored it, so this table
    #: never becomes the only copy of a number.
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    #: Stored on the row rather than assumed by a reader.
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    evaluated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("evaluation_id", name="evaluation_identity"),
        # The same class of error, for the same reason: an evaluation cites
        # a hypothesis version and a specification version, and both must
        # exist for the citation to mean anything.
        ForeignKeyConstraint(
            ["hypothesis_id", "hypothesis_version"],
            ["research_hypotheses.hypothesis_id", "research_hypotheses.version"],
            name="evaluation_hypothesis_version",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["specification_id", "specification_version"],
            ["strategy_specifications.specification_id", "strategy_specifications.version"],
            name="evaluation_specification_version",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_hypothesis_evaluations_hypothesis",
            "hypothesis_id",
            "hypothesis_version",
            "evaluated_at",
        ),
        Index("ix_hypothesis_evaluations_specification", "specification_hash", "split_role"),
        CheckConstraint(
            "verdict IN ('supported_in_sample', 'not_supported', 'invalid_data', "
            "'insufficient_data')",
            name="verdict_allowed_values",
        ),
        CheckConstraint(
            "split_role IN ('development', 'validation', 'test', 'full')",
            name="split_role_allowed_values",
        ),
        CheckConstraint("trades >= 0", name="trades_not_negative"),
        CheckConstraint("simulated", name="simulated_only"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<HypothesisEvaluation {self.hypothesis_id} v{self.hypothesis_version} "
            f"{self.split_role} {self.verdict}>"
        )


# The same append-only guarantee the Phase 3 experiment tables have, for the
# same reason: a research record that can be edited in place is a record that
# cannot be cited. PostgreSQL gets the trigger in the Phase 4 migration;
# every session gets this guard.
for _immutable_research in (
    HypothesisRecord,
    EvidenceRecord,
    SpecificationRecord,
    HypothesisEvaluation,
):
    event.listen(_immutable_research, "before_update", _reject_mutation)
    event.listen(_immutable_research, "before_delete", _reject_mutation)


# ---------------------------------------------------------------------------
# Phase 5: cross-run evaluation artefacts.
#
# Two tables, and deliberately only two. Everything derivable stays derived:
# aggregates, rankings, provenance chains and the test-consultation count are
# computed from the rows above, because a stored copy is a second truth that
# can drift from the first. What is *not* derivable is recorded here - a
# report that was produced, and a decision that was taken.
# ---------------------------------------------------------------------------


class ReportKind(StrEnum):
    """What a report payload answers. Fixed, because a reader filters on it."""

    WALK_FORWARD_SUMMARY = "walk_forward_summary"
    SELECTION_RANKING = "selection_ranking"
    SUITABILITY = "suitability"
    PROVENANCE = "provenance"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class SelectionDecisionKind(StrEnum):
    """What was decided about a rule. Not a recommendation to trade it."""

    PROMOTED = "promoted"
    HELD = "held"
    RETIRED = "retired"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class DecidedBy(StrEnum):
    """Who decided. Audit metadata only - Phase 5 has no approval gate."""

    SYSTEM = "system"
    HUMAN = "human"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class AnalysisReport(Base):
    """One produced report payload, with the hash that identifies it.

    Append-only and immutable. A changed input produces a *new* report; a
    regenerated identical report has the same ``report_hash`` and a new
    ``generated_at``, so the audit shows both what a figure was and when it
    was produced.

    ``generated_at`` is deliberately **not** part of the hashed payload: wall
    clock must not enter identity, or the determinism claim would be untestable.
    """

    __tablename__ = "analysis_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: Stable external identifier, so a decision (or Phase 6) can cite a
    #: report before its serial id is known.
    report_id: Mapped[str] = mapped_column(String(36), nullable=False)
    report_kind: Mapped[ReportKind] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)

    #: The instant the report commits to. Supplied by the caller, never the
    #: clock, and part of the hashed payload.
    as_of: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)

    #: The exact query, the comparability key it was computed under, and the
    #: payload that was hashed - stored verbatim so the hash is checkable.
    filters: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)
    comparability_key: Mapped[dict[str, Any] | None] = mapped_column(
        JSONVariant, nullable=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)
    #: SHA-256 over the canonical JSON of ``payload``. Indexed, not unique:
    #: regenerating the same report is legitimate and is audited, not refused.
    report_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    aggregator_version: Mapped[str] = mapped_column(String(32), nullable=False)
    #: What the code was. Null when it could not be determined, never a guess.
    code_version: Mapped[str | None] = mapped_column(String(64), nullable=True)

    cited_experiment_ids: Mapped[list[str] | None] = mapped_column(
        JSONVariant, nullable=True
    )
    cited_evaluation_ids: Mapped[list[str] | None] = mapped_column(
        JSONVariant, nullable=True
    )

    #: Stored rather than assumed by a reader.
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    generated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("report_id", name="analysis_report_identity"),
        CheckConstraint(
            "report_kind IN ('walk_forward_summary', 'selection_ranking', "
            "'suitability', 'provenance')",
            name="report_kind_allowed_values",
        ),
        Index("ix_analysis_reports_hash", "report_hash"),
        Index("ix_analysis_reports_kind_as_of", "report_kind", "as_of"),
    )

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (
            f"<AnalysisReport {self.report_kind} {self.report_id} "
            f"{self.report_hash[:12]}>"
        )


class SelectionDecision(Base):
    """One decision about one rule, with the evidence that produced it.

    Append-only. ``evidence`` cites the persisted evaluation and experiment
    rows, so a reader who distrusts every derived artefact can still rebuild
    why a rule was promoted; ``report_id`` is a convenience pointer and is
    optional by design.

    ``decided_by``/``approver_id``/``approved_at`` are **audit metadata**.
    Phase 5 has no mandatory human-approval gate, and a ``system`` decision
    with no approver is a first-class decision.
    """

    __tablename__ = "selection_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    decision_id: Mapped[str] = mapped_column(String(36), nullable=False)

    hypothesis_id: Mapped[str] = mapped_column(String(36), nullable=False)
    hypothesis_version: Mapped[int] = mapped_column(Integer, nullable=False)
    specification_id: Mapped[str] = mapped_column(String(36), nullable=False)
    specification_version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: The rule the decision is about, by content rather than by row.
    specification_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    decision: Mapped[SelectionDecisionKind] = mapped_column(String(16), nullable=False)
    decided_by: Mapped[DecidedBy] = mapped_column(String(16), nullable=False)
    approver_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    #: A code from a fixed vocabulary, plus optional free text that is stored
    #: and never interpreted - the same rule the specification document has.
    reason_code: Mapped[str] = mapped_column(String(48), nullable=False)
    reason_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: Optional pointer at a report. The decision does not depend on it.
    report_id: Mapped[str | None] = mapped_column(
        ForeignKey("analysis_reports.report_id", ondelete="RESTRICT"), nullable=True
    )
    #: Mandatory: the source rows this decision rests on.
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)

    #: Selection metadata, as at decision time. Recorded because a decision
    #: taken after twenty comparisons is not the same decision as one taken
    #: after two, and nothing else in the schema would show the difference.
    candidates_compared: Mapped[int] = mapped_column(Integer, nullable=False)
    test_consultations: Mapped[int] = mapped_column(Integer, nullable=False)
    comparability_key: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False
    )
    ranking_criterion: Mapped[str] = mapped_column(String(64), nullable=False)

    as_of: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, nullable=False
    )
    selection_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("decision_id", name="selection_decision_identity"),
        ForeignKeyConstraint(
            ["hypothesis_id", "hypothesis_version"],
            ["research_hypotheses.hypothesis_id", "research_hypotheses.version"],
            name="decision_hypothesis_version",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["specification_id", "specification_version"],
            ["strategy_specifications.specification_id", "strategy_specifications.version"],
            name="decision_specification_version",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "decision IN ('promoted', 'held', 'retired')",
            name="decision_allowed_values",
        ),
        CheckConstraint(
            "decided_by IN ('system', 'human')", name="decided_by_allowed_values"
        ),
        # Audit consistency, not an approval gate: an approver implies a human
        # decision, and a system decision carries no approver. A *missing*
        # approver is always valid.
        CheckConstraint(
            "(approver_id IS NULL AND decided_by = 'system') "
            "OR (approver_id IS NOT NULL AND decided_by = 'human') "
            "OR (approver_id IS NULL AND decided_by = 'human')",
            name="approver_matches_decided_by",
        ),
        CheckConstraint("candidates_compared >= 0", name="candidates_compared_non_negative"),
        CheckConstraint("test_consultations >= 0", name="test_consultations_non_negative"),
        Index("ix_selection_decisions_specification", "specification_hash", "decided_at"),
        Index("ix_selection_decisions_hypothesis", "hypothesis_id", "hypothesis_version"),
    )

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (
            f"<SelectionDecision {self.decision} {self.specification_hash[:12]} "
            f"by {self.decided_by}>"
        )


# The same append-only guarantee, for the same reason: an analysis a reader
# cannot re-derive from unedited rows is not evidence. PostgreSQL gets the
# trigger in the Phase 5 migration; every session gets this guard.
for _immutable_analysis in (AnalysisReport, SelectionDecision):
    event.listen(_immutable_analysis, "before_update", _reject_mutation)
    event.listen(_immutable_analysis, "before_delete", _reject_mutation)
