"""The research-database schema, grown one Alembic revision per phase.

Phase 1 left only the audit table. Market data arrived in Phase 2,
experiments in Phase 3, the research records in Phase 4, the two cross-run
analysis tables in Phase 5, and the scheduling and delivery tables in
Phase 6. The schema grows by migration, never by hand-editing a live
database.

Every table added from Phase 3 to Phase 5 is **append-only and immutable**:
an ORM guard (`_reject_mutation`) refuses UPDATE and DELETE for any session
in any process, and PostgreSQL refuses the same operations from a trigger,
which also covers writers that never touch the ORM.

Phase 6's two *attempt* tables are the one deliberate exception, and the
difference is stated rather than assumed. An attempt row is a log entry
about work, not evidence: it is inserted `RUNNING` and closed exactly once,
so the history is append-only while an individual row admits a single
transition. `_reject_settled_mutation` permits that one close and refuses a
second. The Phase 6 *logical* tables (`scheduled_jobs`, `deliveries`) carry
the full immutability, because their columns are the identity everything
else cites.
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
    select,
)
from sqlalchemy import inspect as sa_inspect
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


# ---------------------------------------------------------------------------
# Phase 6: scheduled jobs, execution attempts, and deliveries.
#
# These four tables are the persistence Phase 6 will run on. They are added
# to the shared model layer because a table definition is *data*, not
# scheduler behaviour - the same reason the Phase 6 boundary test
# (tests/unit/test_phase5_acceptance.py) keeps ``app.database.models`` on the
# Phase 1-5 side of the line. Nothing here imports, or knows about, a runner,
# a lock, a trigger schedule or a transport.
#
# Two identity pairs, and the distinction is the whole design:
#
#     scheduled_jobs  : one row per *logical job* - this job type, at this
#                       fire time, under this configuration. Exactly one, ever.
#     job_attempts    : one row per *execution* - 1..N, append-only.
#
#     deliveries        : one row per *logical delivery* - this report, on
#                         this channel, to this audience. Exactly one, ever.
#     delivery_attempts : one row per *transport attempt* - 1..N, append-only.
#
# Putting the retry count into the logical identity is what makes a retry
# impossible; keeping the two apart is what makes a retry ordinary.
#
# **These tables are NOT immutable, and must not be confused with Phase 5's.**
# ``analysis_reports`` and ``selection_decisions`` are evidence and are
# trigger-protected against every UPDATE. An attempt row is a log entry about
# work: it is inserted RUNNING and closed exactly once. The *history* is
# append-only - a retry is always a new row, never an edit - but an
# individual row has one permitted transition after insert, and
# ``_reject_settled_mutation`` below is what makes it exactly one.
# ---------------------------------------------------------------------------


class JobType(StrEnum):
    """What a scheduled job does. Bounded, because a reader filters on it."""

    COLLECT_MARKET_DATA = "collect_market_data"
    RUN_RESEARCH = "run_research"
    BUILD_REPORT = "build_report"
    DELIVER_REPORT = "deliver_report"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class JobAttemptStatus(StrEnum):
    """The lifecycle of one execution attempt.

    ``PENDING`` is deliberately absent: a logical job that has not been
    claimed has no row at all, so "pending" is the absence of a row rather
    than a state something can get stuck in.
    """

    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)

    @classmethod
    def terminal(cls) -> tuple[str, ...]:
        return (cls.SUCCEEDED.value, cls.FAILED.value, cls.SKIPPED.value)


class JobErrorClass(StrEnum):
    """Why an attempt did not succeed - a code, never free text.

    The vocabulary is docs/phase-6.md section 10. It is validated here rather
    than by a CHECK constraint on purpose: that list grows as Phase 6's steps
    land, and a database constraint would make every new failure mode a
    migration, which is how a system ends up recording the wrong code because
    the right one was inconvenient. What the *schema* enforces is the shape -
    a failed or skipped attempt carries a code and a succeeded one does not
    (``job_attempt_error_class_matches_status``) - which is the part a writer
    bypassing the ORM could otherwise get wrong.
    """

    UPSTREAM_UNAVAILABLE = "upstream_unavailable"
    NO_QUALIFYING_EVIDENCE = "no_qualifying_evidence"
    REPORT_REFUSED = "report_refused"
    TEST_CONSULTATION_NOT_AUTHORISED = "test_consultation_not_authorised"
    LOCK_NOT_ACQUIRED = "lock_not_acquired"
    INTERRUPTED = "interrupted"
    #: A failure the job did not classify. Added in step 5, which is the first
    #: step that can *have* an unclassified failure: the runner must store a
    #: code for every FAILED attempt (the CHECK constraint requires one), and
    #: inventing a specific cause for an exception nobody anticipated would be
    #: a worse lie than admitting the class is unknown.
    UNHANDLED_ERROR = "unhandled_error"
    #: Step 12 (S10.3/S10.4). The Phase 4 research boundary refused the run -
    #: an unaccepted specification, an unverifiable hypothesis, a window the
    #: period guard rejects. A verdict about the inputs, not a fault.
    RESEARCH_REFUSED = "research_refused"
    #: Step 12 (S10.4). Phase 5's derived held-out budget refused the report.
    TEST_BUDGET_EXHAUSTED = "test_budget_exhausted"
    #: Step 12 (S10.4). Phase 5 refused the report's evidence: untrusted,
    #: incomplete provenance, or an ``as_of`` before the evidence it cites.
    REPORT_EVIDENCE_REFUSED = "report_evidence_refused"
    #: Step 13 (S10.8). The Step 11 delivery of this fire's report ended FAILED,
    #: or its attempt bound was already exhausted. The report itself exists.
    DELIVERY_FAILED = "delivery_failed"
    #: Step 13 (S10.9). The Step 11 delivery is UNKNOWN - ambiguous, and by
    #: policy not resent. Not a success, and not invented as one.
    DELIVERY_UNCONFIRMED = "delivery_unconfirmed"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class DeliveryChannel(StrEnum):
    """Where a report is sent. Outbound only; see docs/phase-6.md section 13."""

    TELEGRAM = "telegram"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class DeliveryErrorClass(StrEnum):
    """Why a transport attempt did not confirm. A code, never a raw message.

    Separate from :class:`JobErrorClass` because the two answer different
    questions and sharing one vocabulary would let a delivery record a
    research failure. Validated in the ORM for the same reason as
    :class:`JobErrorClass`.
    """

    TRANSPORT_UNAVAILABLE = "transport_unavailable"
    TRANSPORT_TIMEOUT = "transport_timeout"
    RECIPIENT_NOT_ALLOWED = "recipient_not_allowed"
    PAYLOAD_REJECTED = "payload_rejected"
    INTERRUPTED = "interrupted"
    #: The provider answered, but not with a readable confirmation (step 11).
    #: Always paired with UNKNOWN: a 200 that cannot be read may still have
    #: delivered, so it must never license an automatic resend.
    RESPONSE_UNCONFIRMED = "response_unconfirmed"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class DeliveryAttemptStatus(StrEnum):
    """The outcome of one transport attempt.

    ``UNKNOWN`` is a first-class outcome, not a placeholder: a timeout after
    the remote side may already have accepted the message is genuinely
    undecidable from here, and recording it as ``FAILED`` would licence an
    automatic resend of something that already arrived (docs/phase-6.md
    section 14.2). It is representable so that the ambiguity can be reported
    instead of resolved by guesswork.
    """

    RUNNING = "RUNNING"
    CONFIRMED_SUCCESS = "CONFIRMED_SUCCESS"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)

    @classmethod
    def terminal(cls) -> tuple[str, ...]:
        return (cls.CONFIRMED_SUCCESS.value, cls.FAILED.value, cls.UNKNOWN.value)


def _in_clause(column: str, values: tuple[str, ...]) -> str:
    """``col IN ('a', 'b')`` built from a vocabulary, so the two cannot drift."""
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


class ScheduledJob(Base):
    """One logical unit of scheduled work. Exactly one row, ever.

    ``logical_job_key`` is the duplicate guard: two runners that wake for the
    same fire time compute the same key, and the unique constraint decides
    the race deterministically rather than by timing. Its inputs are the job
    type, the canonical UTC fire time and the configuration identity -
    **never** the attempt number, because a retry is another execution of
    this job, not another job.

    ``scheduled_for`` is the trigger's nominated instant normalised to UTC,
    not ``now()`` truncated to a bucket: truncating an arbitrary wall clock
    would make identity depend on when the process happened to wake up.
    Because identity is UTC, a repeated local hour under DST yields two
    distinct instants and therefore two distinct jobs, and a skipped local
    hour yields none - neither can collide with the other's key.

    ``config_identity`` holds the canonical JSON **text** itself rather than
    a JSON column, and that is the point: a JSON column's byte form is the
    driver's business and is not stable, while this column is literally the
    string that was hashed. A reader who distrusts ``logical_job_key`` can
    recompute it from the column beside it - the same arrangement, for the
    same reason, as ``analysis_reports.payload`` and its ``report_hash``.

    There is **no execution status here.** Whether this job is running, has
    succeeded, or has been retried four times is answered by its attempts; a
    copy on this row would be a second truth able to disagree with the first,
    and it is the audit that must win.
    """

    __tablename__ = "scheduled_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: Stable external identifier, so an attempt or a log line can name this
    #: job before its serial id is known.
    scheduled_job_id: Mapped[str] = mapped_column(String(36), nullable=False)
    #: SHA-256 hex over ``job_type | scheduled_for | config_identity``.
    logical_job_key: Mapped[str] = mapped_column(String(64), nullable=False)

    job_type: Mapped[JobType] = mapped_column(String(64), nullable=False)
    scheduled_for: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    #: The canonical JSON text produced by ``canonical_config_identity``.
    config_identity: Mapped[str] = mapped_column(Text, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("scheduled_job_id", name="scheduled_job_identity"),
        UniqueConstraint("logical_job_key", name="scheduled_job_logical_identity"),
        CheckConstraint(
            _in_clause("job_type", JobType.values()), name="job_type_allowed_values"
        ),
        CheckConstraint(
            "length(logical_job_key) = 64", name="logical_job_key_is_a_sha256"
        ),
        # The reconciliation and retry paths both ask "what was scheduled for
        # this type around this time"; nothing else is indexed speculatively.
        Index("ix_scheduled_jobs_type_scheduled_for", "job_type", "scheduled_for"),
    )

    @validates("job_type")
    def _validate_job_type(self, _key: str, value: object) -> str:
        if isinstance(value, JobType):
            return value.value
        try:
            return JobType(value).value
        except ValueError:
            raise ValueError(
                f"invalid job_type {value!r}; allowed values are {JobType.values()}"
            ) from None

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (
            f"<ScheduledJob {self.job_type} {self.logical_job_key[:12]} "
            f"for {self.scheduled_for}>"
        )


class JobAttempt(Base):
    """One execution of one logical job. The history is append-only.

    ``(scheduled_job_fk, attempt)`` is the identity, and it is the *reason a
    retry is possible*: an earlier draft made the job key unique on this
    table too, which would have made the second attempt's insert collide with
    the first. Attempt numbering is per logical job, so two different jobs
    each having an ``attempt = 1`` is ordinary.

    A row is inserted ``RUNNING`` and closed **once**, into ``SUCCEEDED``,
    ``FAILED`` or ``SKIPPED``. That single permitted transition is the whole
    difference between this table and Phase 5's evidence tables, which admit
    no UPDATE at all; the two guarantees must not be conflated.
    ``_reject_settled_mutation`` refuses a second close, and the PostgreSQL
    trigger added by the Phase 6 migration refuses it for writers that never
    touch the ORM.

    The schema also states the shape a closed row must have: a terminal
    status has a ``finished_at``, a ``RUNNING`` one does not, and time does
    not run backwards.
    """

    __tablename__ = "job_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_attempt_id: Mapped[str] = mapped_column(String(36), nullable=False)
    scheduled_job_fk: Mapped[int] = mapped_column(
        ForeignKey("scheduled_jobs.id", ondelete="RESTRICT"), nullable=False
    )
    #: 1-based, allocated per logical job.
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[JobAttemptStatus] = mapped_column(String(16), nullable=False)

    #: Threads this attempt's log lines and ``system_events`` together.
    correlation_id: Mapped[str] = mapped_column(String(36), nullable=False)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    #: The Phase 5 report this attempt produced, when it produced one.
    report_id: Mapped[str | None] = mapped_column(
        ForeignKey("analysis_reports.report_id", ondelete="RESTRICT"), nullable=True
    )
    #: A code from ``JobErrorClass``, never an exception string.
    error_class: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Structured metadata only. Never a credential, never a report payload,
    #: never a raw exception message - docs/phase-6.md section 16.
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)

    __table_args__ = (
        UniqueConstraint("job_attempt_id", name="job_attempt_identity"),
        # This, and not the job key, is what permits retries.
        UniqueConstraint("scheduled_job_fk", "attempt", name="job_attempt_sequence"),
        CheckConstraint("attempt >= 1", name="job_attempt_is_one_based"),
        CheckConstraint(
            _in_clause("status", JobAttemptStatus.values()),
            name="job_attempt_status_allowed_values",
        ),
        # A running attempt has not finished; a closed one has.
        CheckConstraint(
            "(status = 'RUNNING' AND finished_at IS NULL) "
            "OR (status <> 'RUNNING' AND finished_at IS NOT NULL)",
            name="job_attempt_finished_at_matches_status",
        ),
        CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="job_attempt_does_not_finish_before_it_starts",
        ),
        # Shape, not vocabulary: a failure carries a reason and a success does
        # not. The vocabulary itself is JobErrorClass - see its docstring.
        CheckConstraint(
            "(status IN ('FAILED', 'SKIPPED') AND error_class IS NOT NULL) "
            "OR (status IN ('RUNNING', 'SUCCEEDED') AND error_class IS NULL)",
            name="job_attempt_error_class_matches_status",
        ),
        # Boot reconciliation scans exactly this: attempts still RUNNING,
        # oldest first (docs/phase-6.md section 10.1).
        Index("ix_job_attempts_status_started_at", "status", "started_at"),
    )

    @validates("status")
    def _validate_status(self, _key: str, value: object) -> str:
        if isinstance(value, JobAttemptStatus):
            return value.value
        try:
            return JobAttemptStatus(value).value
        except ValueError:
            raise ValueError(
                f"invalid status {value!r}; allowed values are "
                f"{JobAttemptStatus.values()}"
            ) from None

    @validates("error_class")
    def _validate_error_class(self, _key: str, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, JobErrorClass):
            return value.value
        try:
            return JobErrorClass(value).value
        except ValueError:
            raise ValueError(
                f"invalid error_class {value!r}; allowed values are "
                f"{JobErrorClass.values()}"
            ) from None

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return f"<JobAttempt job={self.scheduled_job_fk} #{self.attempt} {self.status}>"


class Delivery(Base):
    """One intended delivery of one report to one audience. Exactly one row.

    ``(report_id, channel, recipient_key)`` is the duplicate guard, in the
    same shape as a logical job: the thing that identifies the *intent* is
    unique, and the attempts to satisfy it are not.

    ``recipient_key`` is a fingerprint, not an address. It is
    ``sha256(channel | reference)`` over the configured allowlist entry's
    stable identifier, so the row can say "this report has already gone to
    this audience" while the database stays out of the business of holding
    chat ids. The real destination is resolved at send time from the
    startup-validated allowlist (docs/phase-6.md section 11) and is never
    read back out of a row - which is also why no recipient can ever
    originate from a report payload or a research output.
    """

    __tablename__ = "deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_id: Mapped[str] = mapped_column(String(36), nullable=False)
    report_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_reports.report_id", ondelete="RESTRICT"), nullable=False
    )
    channel: Mapped[DeliveryChannel] = mapped_column(String(32), nullable=False)
    #: SHA-256 hex. Never a plaintext recipient - see the class docstring.
    recipient_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("delivery_id", name="delivery_external_identity"),
        UniqueConstraint(
            "report_id", "channel", "recipient_key", name="delivery_identity"
        ),
        CheckConstraint(
            _in_clause("channel", DeliveryChannel.values()),
            name="delivery_channel_allowed_values",
        ),
        CheckConstraint("length(recipient_key) = 64", name="recipient_key_is_a_sha256"),
    )

    @validates("channel")
    def _validate_channel(self, _key: str, value: object) -> str:
        if isinstance(value, DeliveryChannel):
            return value.value
        try:
            return DeliveryChannel(value).value
        except ValueError:
            raise ValueError(
                f"invalid channel {value!r}; allowed values are "
                f"{DeliveryChannel.values()}"
            ) from None

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return f"<Delivery {self.channel} report={self.report_id}>"


class DeliveryAttempt(Base):
    """One transport attempt for one logical delivery. Append-only history.

    A retry is a new row, never an edit of the one that failed - so the
    record of an ambiguous send survives the resend that followed it, which
    is the only way an ``UNKNOWN`` outcome can be reported honestly rather
    than overwritten into a decision.

    Same lifecycle as :class:`JobAttempt`: inserted ``RUNNING``, closed once
    into ``CONFIRMED_SUCCESS``, ``FAILED`` or ``UNKNOWN``.
    """

    __tablename__ = "delivery_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_attempt_id: Mapped[str] = mapped_column(String(36), nullable=False)
    delivery_fk: Mapped[int] = mapped_column(
        ForeignKey("deliveries.id", ondelete="RESTRICT"), nullable=False
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[DeliveryAttemptStatus] = mapped_column(String(24), nullable=False)

    error_class: Mapped[str | None] = mapped_column(String(64), nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(36), nullable=False)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: Structured and redacted. No token, no recipient, no report payload.
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "delivery_attempt_id", name="delivery_attempt_external_identity"
        ),
        UniqueConstraint("delivery_fk", "attempt", name="delivery_attempt_sequence"),
        CheckConstraint("attempt >= 1", name="delivery_attempt_is_one_based"),
        CheckConstraint(
            _in_clause("status", DeliveryAttemptStatus.values()),
            name="delivery_attempt_status_allowed_values",
        ),
        CheckConstraint(
            "(status = 'RUNNING' AND finished_at IS NULL) "
            "OR (status <> 'RUNNING' AND finished_at IS NOT NULL)",
            name="delivery_attempt_finished_at_matches_status",
        ),
        CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="delivery_attempt_does_not_finish_before_it_starts",
        ),
        # An UNKNOWN carries a reason too: the ambiguity has a cause, and "we
        # do not know" is not the same statement as "no error occurred".
        CheckConstraint(
            "(status IN ('FAILED', 'UNKNOWN') AND error_class IS NOT NULL) "
            "OR (status IN ('RUNNING', 'CONFIRMED_SUCCESS') AND error_class IS NULL)",
            name="delivery_attempt_error_class_matches_status",
        ),
        # The UNKNOWN reconciliation sweep (docs/phase-6.md section 14.3) and
        # the stale-RUNNING sweep both read this.
        Index("ix_delivery_attempts_status_started_at", "status", "started_at"),
    )

    @validates("status")
    def _validate_status(self, _key: str, value: object) -> str:
        if isinstance(value, DeliveryAttemptStatus):
            return value.value
        try:
            return DeliveryAttemptStatus(value).value
        except ValueError:
            raise ValueError(
                f"invalid status {value!r}; allowed values are "
                f"{DeliveryAttemptStatus.values()}"
            ) from None

    @validates("error_class")
    def _validate_error_class(self, _key: str, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, DeliveryErrorClass):
            return value.value
        try:
            return DeliveryErrorClass(value).value
        except ValueError:
            raise ValueError(
                f"invalid error_class {value!r}; allowed values are "
                f"{DeliveryErrorClass.values()}"
            ) from None

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (
            f"<DeliveryAttempt delivery={self.delivery_fk} #{self.attempt} "
            f"{self.status}>"
        )


#: The research roles a manual run may name (docs/phase-7.md Step 5B1a). The
#: held-out ``test`` role is never one of them, whatever a request says.
MANUAL_RESEARCH_ROLES: tuple[str, ...] = ("development", "validation")


class ResearchRunRequest(Base):
    """One accepted request for a manual simulation research run. Append-only.

    The row is the durable record that an operator asked for a run; it is
    never updated, so it carries no status, claim flag, outcome or error.
    Whether the run is queued, running or finished is derived from the job
    tables through ``logical_job_key`` - the key of the manual job this
    request will become - which is computed when the request is recorded
    (``app.database.identity.manual_research_identity``) and joins to
    ``scheduled_jobs.logical_job_key`` once the scheduler claims it.

    There is deliberately no foreign key to ``scheduled_jobs``: the job does
    not exist until it is claimed. The unique key is the relationship.

    ``id`` is internal. The public identity is ``run_request_id``; the
    idempotency key and the body fingerprint exist only so a repeated
    submission can be recognised, and never take part in what the run is.
    """

    __tablename__ = "research_run_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    #: SHA-256 hex of the canonical request body.
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    specification_id: Mapped[str] = mapped_column(String(36), nullable=False)
    specification_version: Mapped[int] = mapped_column(Integer, nullable=False)
    split_role: Mapped[str] = mapped_column(String(16), nullable=False)
    #: Server-recorded; the manual job's canonical ``scheduled_for``.
    requested_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    #: The manual job's ``scheduled_jobs.logical_job_key``, fixed at insert.
    logical_job_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("run_request_id", name="research_run_request_identity"),
        UniqueConstraint("idempotency_key", name="research_run_request_idempotency"),
        UniqueConstraint("logical_job_key", name="research_run_request_job"),
        CheckConstraint(
            "length(idempotency_key) BETWEEN 16 AND 64",
            name="idempotency_key_length",
        ),
        CheckConstraint(
            "length(request_fingerprint) = 64",
            name="fingerprint_is_a_sha256",
        ),
        CheckConstraint(
            "specification_version >= 1", name="version_positive"
        ),
        CheckConstraint(
            _in_clause("split_role", MANUAL_RESEARCH_ROLES),
            name="split_role_allowed_values",
        ),
        CheckConstraint(
            "length(logical_job_key) = 64",
            name="logical_job_key_is_a_sha256",
        ),
        # A request names a specification version that exists. Append-only on
        # both sides, so RESTRICT states that nothing cascades.
        ForeignKeyConstraint(
            ["specification_id", "specification_version"],
            ["strategy_specifications.specification_id", "strategy_specifications.version"],
            name="research_run_request_specification",
            ondelete="RESTRICT",
        ),
        # The duplicate check asks "is a run of this subject still active".
        Index(
            "ix_research_run_requests_subject",
            "specification_id", "specification_version", "split_role", "id",
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (
            f"<ResearchRunRequest {self.run_request_id} {self.specification_id}"
            f"/{self.specification_version} {self.split_role}>"
        )


class SettledAttemptError(RuntimeError):
    """An attempt that had already been closed was changed again.

    Not the same complaint as :class:`ImmutableExperimentError`. An attempt
    row *is* allowed one UPDATE - the close that records how it ended. What
    is refused is a second one: re-closing a ``FAILED`` attempt as
    ``SUCCEEDED`` would rewrite history rather than append to it, and the
    retry that was meant is a new row.
    """


#: The columns a close may write. Everything else - the identity, the parent,
#: the attempt number, the start - was decided when the row was inserted.
_CLOSEABLE_COLUMNS = frozenset(
    {"status", "finished_at", "error_class", "detail", "report_id"}
)

#: Which terminal states each attempt table may be closed into. The in-flight
#: state is spelled ``RUNNING`` on both, which is what lets one guard serve
#: both tables.
_TERMINAL_STATES: dict[str, tuple[str, ...]] = {
    "job_attempts": JobAttemptStatus.terminal(),
    "delivery_attempts": DeliveryAttemptStatus.terminal(),
}

RUNNING = JobAttemptStatus.RUNNING.value


def _reject_non_running_insert(_mapper: object, _connection: object, target: Any) -> None:
    """An attempt begins as work in progress, or it is not an attempt.

    Inserting a row that is already ``SUCCEEDED`` records an outcome with no
    execution behind it: nothing claimed the job, nothing ran, and the audit
    would show a result the system never produced. The only honest way to get
    a terminal attempt into the table is to start one and close it.
    """
    status = target.status
    if status is not None and str(status) != RUNNING:
        raise SettledAttemptError(
            f"{type(target).__name__} must be inserted as {RUNNING}, not {status}; "
            "start the attempt and then close it, so the record has an execution "
            "behind it"
        )
    if target.finished_at is not None:
        raise SettledAttemptError(
            f"{type(target).__name__} cannot be inserted with a finished_at: a "
            "new attempt has not finished"
        )
    if target.error_class is not None:
        raise SettledAttemptError(
            f"{type(target).__name__} cannot be inserted with an error_class: a "
            "new attempt has not failed yet"
        )


def _reject_invalid_close(mapper: Any, connection: Any, target: Any) -> None:
    """Permit exactly one close, decided from the **persisted row**.

    The first version of this guard read SQLAlchemy's attribute history and
    asked what ``status`` had been changed *from*. That is not the same
    question. History is empty whenever the caller did not touch ``status`` at
    all - a ``detail``-only edit, a ``report_id``-only edit - and it is empty
    again when the attribute was expired (after a commit) or when a fresh
    ``Session`` loaded the row and changed one other field. In every one of
    those cases the old guard saw "no previous status" and allowed the write,
    which is precisely how a settled attempt could be edited afterwards
    (P6S2-01).

    So the question is asked of the database instead. The flush connection is
    inside the same transaction and the row's UPDATE has not been emitted yet,
    so this SELECT returns the row *as stored*, whatever the identity map
    believes:

    1. the persisted row must currently be ``RUNNING`` - if it is already
       closed, nothing may touch it again, including a second identical close;
    2. the pending write must be a real close - a terminal status for this
       table, which rejects ``RUNNING`` -> ``RUNNING`` and every
       field-only edit that leaves the status alone;
    3. the identity must be untouched - a close may write an outcome, never
       move an attempt to another parent or renumber it.

    Nothing here consults attribute history to decide whether the row may be
    written. History is used only in step 3, to see which columns the caller
    actually set, and an unloaded column cannot have been set.
    """
    table = mapper.local_table
    state = sa_inspect(target)
    # From the identity key rather than ``target.id``: an expired instance
    # would answer that attribute with a refresh SELECT, and issuing one from
    # inside a flush is a good way to turn a guard into a new problem. The
    # identity key is already known and costs nothing.
    identifier = state.identity[0] if state.identity else target.id
    stored = (
        connection.execute(select(table).where(table.c.id == identifier))
        .mappings()
        .one_or_none()
    )
    if stored is None:  # pragma: no cover - a row being updated exists
        raise SettledAttemptError(
            f"{type(target).__name__} {identifier} is not in the database; "
            "there is nothing to close"
        )

    if stored["status"] != RUNNING:
        raise SettledAttemptError(
            f"{type(target).__name__} {identifier} was already closed as "
            f"{stored['status']}; it cannot be reopened, edited or closed again - "
            "record a new attempt instead"
        )

    # The values this flush will write. A column the caller never loaded is
    # absent from the object's dictionary and therefore cannot have changed,
    # so the stored value is what will survive.
    pending = state.dict
    status = str(pending.get("status", stored["status"]))
    if status not in _TERMINAL_STATES[table.name]:
        raise SettledAttemptError(
            f"{type(target).__name__} {identifier} may only be updated by the one "
            f"close that ends it; {status} is not a terminal state for "
            f"{table.name} (allowed: {list(_TERMINAL_STATES[table.name])})"
        )

    changed = sorted(
        name
        for name in pending
        if name not in _CLOSEABLE_COLUMNS
        and name in stored
        and pending[name] != stored[name]
    )
    if changed:
        raise SettledAttemptError(
            f"{type(target).__name__} {identifier}: {changed} cannot change after "
            f"the attempt was recorded; the close may write only "
            f"{sorted(_CLOSEABLE_COLUMNS)}"
        )


def _reject_attempt_delete(_mapper: object, _connection: object, target: object) -> None:
    raise SettledAttemptError(
        f"{type(target).__name__} rows are the execution audit and are never "
        "deleted; a superseded attempt is left in place and a new one is added"
    )


# The logical rows are never edited at all - their columns *are* the identity,
# and changing one would silently redirect every attempt that cites it.
# PostgreSQL enforces the same from ``atlas_reject_identity_mutation()``.
for _immutable_logical in (ScheduledJob, Delivery):
    event.listen(_immutable_logical, "before_update", _reject_mutation)
    event.listen(_immutable_logical, "before_delete", _reject_mutation)

# A manual research request is never edited or removed: its status is derived
# from the job tables, so there is nothing on the row to change. PostgreSQL
# enforces the same from ``atlas_reject_run_request_mutation()``.
event.listen(ResearchRunRequest, "before_update", _reject_mutation)
event.listen(ResearchRunRequest, "before_delete", _reject_mutation)

# The attempt rows get the weaker, and correct, guarantee: inserted RUNNING,
# closed once, never deleted. PostgreSQL enforces the same three rules from
# triggers in the Phase 6 migration, which also cover writers that never go
# through the ORM; SQLite has only these guards, and docs/phase-6.md §8.3
# says so.
for _settleable in (JobAttempt, DeliveryAttempt):
    event.listen(_settleable, "before_insert", _reject_non_running_insert)
    event.listen(_settleable, "before_update", _reject_invalid_close)
    event.listen(_settleable, "before_delete", _reject_attempt_delete)
