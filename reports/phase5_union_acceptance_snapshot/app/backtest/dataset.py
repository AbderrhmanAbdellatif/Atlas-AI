"""Canonical datasets for backtesting, and the policy that guards them.

Phase 2 stores candles and *records* the defects it finds rather than
repairing them. Phase 3 has to decide what to do with those defects, and the
decision here is the same one the brief makes for collection: never invent
data. A backtest whose input has a hole is either rejected outright or
marked invalid with the reason attached - it is never run on a filled-in
series, because a fabricated candle produces a fabricated profit.

Two other jobs live here, both about reproducibility:

* **Canonical ordering.** A dataset is loaded ordered by ``open_time`` and
  then asserted to be strictly increasing. Whatever order the rows come back
  in - a different plan, a different engine, a parallel insert - the bars the
  simulation sees are identical.
* **Identity.** Every dataset carries a SHA-256 fingerprint over the exact
  decimal text of every bar it contains. That is what makes "reproducible
  from the stored configuration" checkable rather than aspirational.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtest.bars import Bar
from app.backtest.config import deterministic
from app.collectors.timeframes import (
    expected_open_times,
    is_aligned,
    timeframe_delta,
    to_milliseconds,
)
from app.database.models import (
    DataQualityIssue,
    DataQualitySeverity,
    OhlcvCandle,
)

# A dataset with fewer bars than this cannot produce a single decision plus
# the next-bar fill it needs, let alone a meaningful metric.
MIN_BARS = 2


class InvalidDatasetError(ValueError):
    """The requested data does not meet the policy for a backtest.

    Carries the machine-readable ``reason`` that is stored on the experiment,
    so an INVALID result can be explained without parsing a message.
    """

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


class InsufficientDataError(InvalidDatasetError):
    """Not enough history to evaluate anything - warm-up included."""


@dataclass(frozen=True, slots=True)
class DataQualityPolicy:
    """What a backtest will tolerate in its input. Documented in docs/phase-3.md."""

    # Fraction of expected intervals that may be missing. Zero by default:
    # a gap is a hole in the price path, and a strategy stepping across it
    # is being simulated on a market that did not exist.
    max_missing_fraction: Decimal = Decimal(0)
    # A recorded REJECTED-severity issue means the collector threw a candle
    # away for this series; the stored series is therefore known-incomplete
    # in a way a gap check may not see.
    allow_rejected_issues: bool = False
    # Minimum bars, before the strategy's own warm-up requirement.
    min_bars: int = MIN_BARS
    # Staleness only applies when the caller did not fix the upper bound:
    # asking for a historical window that ends in 2024 is not stale.
    freshness_tolerance_intervals: int = 2

    def __post_init__(self) -> None:
        if not Decimal(0) <= self.max_missing_fraction <= Decimal(1):
            raise ValueError("max_missing_fraction must be within [0, 1]")
        if self.min_bars < MIN_BARS:
            raise ValueError(f"min_bars must be at least {MIN_BARS}")


@dataclass(frozen=True, slots=True)
class DatasetWarning:
    """A defect that does not invalidate the dataset but must be reported."""

    kind: str
    detail: str


@dataclass(frozen=True, slots=True)
class DatasetIdentity:
    """Everything needed to say "the same data" without re-reading it."""

    fingerprint: str
    rows: int
    first_open_time: datetime | None
    last_open_time: datetime | None

    def as_dict(self) -> dict[str, object]:
        return {
            "fingerprint": self.fingerprint,
            "rows": self.rows,
            "first_open_time": self.first_open_time.isoformat() if self.first_open_time else None,
            "last_open_time": self.last_open_time.isoformat() if self.last_open_time else None,
        }


#: The scale every price is written at inside a fingerprint. It matches the
#: stored NUMERIC(38, 18) scale, which is what makes the fingerprint a
#: property of the *number* rather than of how it happened to be spelled.
_FINGERPRINT_SCALE = 18
_FINGERPRINT_QUANTUM = Decimal(1).scaleb(-_FINGERPRINT_SCALE)


def _canonical_decimal(value: Decimal) -> str:
    """One price as fixed-point text at the stored scale.

    ``str(Decimal)`` was the obvious choice and the wrong one:
    ``Decimal("100")`` and the same number read back from
    ``NUMERIC(38, 18)`` - ``Decimal("100.000000000000000000")`` - are equal
    but spell differently, so an in-memory dataset and the identical stored
    one produced two fingerprints. Quantising first makes the identity
    depend on the value, not on the round trip, which also means SQLite and
    PostgreSQL agree on it.

    Float is never involved: it cannot hold 0.1, so a float rendering would
    make a dataset's identity platform-dependent.
    """
    # The declared context, not a partial copy of the caller's. Raising
    # ``prec`` through ``localcontext()`` still inherits Emin, Emax, traps
    # and flags, so a caller running under ``Emax=9`` made ``quantize``
    # raise InvalidOperation on a perfectly valid stored price of 1e10 -
    # valid data became unloadable because of a Python setting nobody
    # recorded (P3R-02).
    with deterministic():
        return format(value.quantize(_FINGERPRINT_QUANTUM), f".{_FINGERPRINT_SCALE}f")


def _canonical_row(exchange: str, symbol: str, timeframe: str, bar: Bar) -> str:
    """One bar as the exact text the fingerprint is taken over."""
    return "|".join(
        (
            exchange,
            symbol,
            timeframe,
            str(to_milliseconds(bar.open_time)),
            _canonical_decimal(bar.open),
            _canonical_decimal(bar.high),
            _canonical_decimal(bar.low),
            _canonical_decimal(bar.close),
            _canonical_decimal(bar.volume),
        )
    )


def fingerprint_bars(
    exchange: str, symbol: str, timeframe: str, bars: Sequence[Bar]
) -> str:
    digest = hashlib.sha256()
    for bar in bars:
        digest.update(_canonical_row(exchange, symbol, timeframe, bar).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


@dataclass(frozen=True)
class Dataset:
    """An immutable, canonically ordered series of closed bars.

    The bars are a tuple and every accessor returns tuples, so no consumer -
    engine, strategy or report - can reorder or extend the market data it was
    given.
    """

    exchange: str
    symbol: str
    timeframe: str
    bars: tuple[Bar, ...]
    warnings: tuple[DatasetWarning, ...] = ()
    # Where this dataset came from, for a walk-forward slice.
    parent_fingerprint: str | None = None
    split_role: str | None = None
    split_index: int | None = None
    identity: DatasetIdentity = field(init=False)

    def __post_init__(self) -> None:
        if len(self.bars) < MIN_BARS:
            raise InvalidDatasetError(
                "insufficient_bars",
                f"{len(self.bars)} bars is fewer than the {MIN_BARS} a simulation needs",
            )
        previous: datetime | None = None
        for bar in self.bars:
            if previous is not None and bar.open_time <= previous:
                raise InvalidDatasetError(
                    "unordered_bars",
                    f"bar at {bar.open_time.isoformat()} does not follow {previous.isoformat()}",
                )
            previous = bar.open_time
        object.__setattr__(
            self,
            "identity",
            DatasetIdentity(
                fingerprint=fingerprint_bars(
                    self.exchange, self.symbol, self.timeframe, self.bars
                ),
                rows=len(self.bars),
                first_open_time=self.bars[0].open_time,
                last_open_time=self.bars[-1].open_time,
            ),
        )

    def __len__(self) -> int:
        return len(self.bars)

    def __iter__(self) -> Iterator[Bar]:
        return iter(self.bars)

    @property
    def period_start(self) -> datetime:
        return self.bars[0].open_time

    @property
    def period_end(self) -> datetime:
        return self.bars[-1].close_time

    def slice(
        self, start: int, stop: int, *, role: str | None = None, index: int | None = None
    ) -> Dataset:
        """A contiguous sub-dataset, with its own fingerprint and its parent's.

        Used by the walk-forward helpers. The slice is a real ``Dataset``, so
        it goes through the same ordering and minimum-length checks, and an
        experiment run on it records both fingerprints - the window it used
        and the series it came from.
        """
        return Dataset(
            exchange=self.exchange,
            symbol=self.symbol,
            timeframe=self.timeframe,
            bars=self.bars[start:stop],
            warnings=self.warnings,
            parent_fingerprint=self.identity.fingerprint,
            split_role=role,
            split_index=index,
        )

    def describe(self) -> dict[str, object]:
        return {
            "exchange": self.exchange,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "parent_fingerprint": self.parent_fingerprint,
            "split_role": self.split_role,
            "split_index": self.split_index,
            "warnings": [{"kind": w.kind, "detail": w.detail} for w in self.warnings],
            **self.identity.as_dict(),
        }


def _load_rows(
    session: Session,
    exchange: str,
    symbol: str,
    timeframe: str,
    *,
    start: datetime | None,
    end: datetime | None,
) -> list[OhlcvCandle]:
    statement = (
        select(OhlcvCandle)
        .where(
            OhlcvCandle.exchange == exchange,
            OhlcvCandle.symbol == symbol,
            OhlcvCandle.timeframe == timeframe,
        )
        # Canonical order, asked of the database rather than assumed: the
        # dataset must not depend on the plan the engine happened to pick.
        .order_by(OhlcvCandle.open_time)
    )
    if start is not None:
        statement = statement.where(OhlcvCandle.open_time >= start)
    if end is not None:
        statement = statement.where(OhlcvCandle.open_time <= end)
    return list(session.execute(statement).scalars())


def _rejected_issue_exists(
    session: Session,
    exchange: str,
    symbol: str,
    timeframe: str,
    *,
    start: datetime,
    end: datetime,
) -> DataQualityIssue | None:
    return session.execute(
        select(DataQualityIssue)
        .where(
            DataQualityIssue.exchange == exchange,
            DataQualityIssue.symbol == symbol,
            DataQualityIssue.timeframe == timeframe,
            DataQualityIssue.severity == DataQualitySeverity.REJECTED,
            DataQualityIssue.open_time >= start,
            DataQualityIssue.open_time <= end,
        )
        .order_by(DataQualityIssue.detected_at)
        .limit(1)
    ).scalar_one_or_none()


def _warning_issue_kinds(
    session: Session,
    exchange: str,
    symbol: str,
    timeframe: str,
    *,
    start: datetime,
    end: datetime,
) -> list[str]:
    rows = session.execute(
        select(DataQualityIssue.kind)
        .where(
            DataQualityIssue.exchange == exchange,
            DataQualityIssue.symbol == symbol,
            DataQualityIssue.timeframe == timeframe,
            DataQualityIssue.severity == DataQualitySeverity.WARNING,
            DataQualityIssue.open_time >= start,
            DataQualityIssue.open_time <= end,
        )
        .order_by(DataQualityIssue.kind)
    ).scalars()
    return sorted({str(kind) for kind in rows})


def exceeds_missing_tolerance(missing: int, expected: int, tolerance: Decimal) -> bool:
    """Is ``missing / expected`` greater than ``tolerance``? Exactly.

    Computed in **integer** arithmetic, with no division at all. The obvious
    form - ``Decimal(missing) / Decimal(expected) > tolerance`` - divides in
    whatever context the caller set, so one missing interval in three came
    out as ``0.333333`` under ``prec=6`` and slipped past a tolerance of
    ``0.3333333``: the same data and the same policy accepted under one
    ambient precision and refused under another (P3R-01).

    ``Decimal.as_integer_ratio()`` gives the tolerance's exact numerator and
    denominator, so the comparison becomes ``missing * den > num * expected``
    between Python ints - unbounded, exact, and unaffected by any decimal
    context. A tolerance of 0 (the default) short-circuits: any gap at all
    exceeds it.
    """
    if expected <= 0:  # pragma: no cover - callers pass a non-empty range
        return False
    if not tolerance.is_finite():
        raise ValueError(f"max_missing_fraction {tolerance} is not a finite ratio")
    numerator, denominator = tolerance.as_integer_ratio()
    return missing * denominator > numerator * expected


def _format_fraction(missing: int, expected: int) -> str:
    """The missing fraction, for the error message only.

    Deliberately separate from the verdict above: this rounds for a human,
    and a number that rounds must never be the thing a policy compares.
    """
    with deterministic():
        return f"{Decimal(missing) / Decimal(expected):.6f}"


def require_simulation_window(
    bars: int, *, warmup_bars: int, policy: DataQualityPolicy | None = None
) -> None:
    """Refuse a series too short for this strategy to decide anything.

    Called for **every** dataset that will actually be simulated, not only
    for the one this module loaded. A walk-forward window is a real dataset
    in its own right: the parent series passing the check says nothing about
    a six-bar window handed to a strategy needing eight bars of warm-up, and
    running it anyway produced COMPLETED experiments in which the strategy
    had never reached a decision (P3-02). Reporting "we could not evaluate
    this window" is a result; reporting a flat line as if it were one is not.
    """
    policy = policy or DataQualityPolicy()
    if bars < warmup_bars + policy.min_bars:
        raise InsufficientDataError(
            "insufficient_warmup",
            f"{bars} bars cannot satisfy a warm-up of {warmup_bars} plus "
            f"{policy.min_bars} evaluation bars",
        )


def load_dataset(
    session: Session,
    exchange: str,
    symbol: str,
    timeframe: str,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    policy: DataQualityPolicy | None = None,
    warmup_bars: int = 0,
    now: datetime | None = None,
) -> Dataset:
    """Build a canonical dataset from stored candles, or refuse to.

    Raises :class:`InvalidDatasetError` - carrying a stable ``reason`` - for
    every policy violation. The caller records that reason on the experiment
    instead of running a backtest on data it does not trust.
    """
    policy = policy or DataQualityPolicy()
    now = now or datetime.now(tz=UTC)
    if now.tzinfo is None:
        raise ValueError("naive datetime rejected: the evaluation instant must be UTC-aware")
    for bound, label in ((start, "start"), (end, "end")):
        if bound is not None and bound.tzinfo is None:
            raise ValueError(f"naive {label} rejected: the bound is ambiguous")

    rows = _load_rows(session, exchange, symbol, timeframe, start=start, end=end)
    if len(rows) < policy.min_bars:
        raise InsufficientDataError(
            "insufficient_data",
            f"{len(rows)} stored candles for {exchange}:{symbol} {timeframe} "
            f"is fewer than the {policy.min_bars} required",
        )

    bars: list[Bar] = []
    seen: set[datetime] = set()
    interval = timeframe_delta(timeframe)
    for row in rows:
        # The interval a candle claims must be the interval its timeframe
        # defines. Every timeframe this project supports is a fixed duration
        # (calendar months and years are excluded precisely because they are
        # not), so close_time - open_time has exactly one correct value.
        #
        # The stored CHECK constraint only says close_time > open_time, which
        # a candle claiming a two-hour span on a 1h series passes. Such a
        # candle then produced a signal that filled at the *next* bar's open -
        # an instant before the signal candle had actually closed (P3-03).
        # A row like that is not a candle this system can simulate, so the
        # dataset is refused rather than repaired.
        if row.close_time - row.open_time != interval:
            raise InvalidDatasetError(
                "inconsistent_candle_duration",
                f"candle at {row.open_time.isoformat()} spans "
                f"{row.close_time - row.open_time}, but {timeframe} candles span "
                f"{interval}; a candle whose close does not match its timeframe "
                "cannot be placed on the execution timeline",
            )
        # An unclosed candle must never be simulated. Phase 2 does not store
        # one, so this is a second, independent check rather than the only
        # one - a hand-inserted or back-dated row would still be caught here.
        if row.close_time > now:
            raise InvalidDatasetError(
                "unclosed_candle",
                f"candle at {row.open_time.isoformat()} closes at "
                f"{row.close_time.isoformat()}, after the evaluation instant "
                f"{now.isoformat()}",
            )
        if row.open_time in seen:
            raise InvalidDatasetError(
                "duplicate_interval",
                f"two candles share open time {row.open_time.isoformat()}",
            )
        seen.add(row.open_time)
        bars.append(
            Bar(
                open_time=row.open_time,
                close_time=row.close_time,
                open=row.open,
                high=row.high,
                low=row.low,
                close=row.close,
                volume=row.volume,
            )
        )

    bars.sort(key=lambda bar: bar.open_time)

    require_simulation_window(len(bars), warmup_bars=warmup_bars, policy=policy)

    first, last = bars[0].open_time, bars[-1].open_time

    # --- gaps ---------------------------------------------------------
    if not is_aligned(first, timeframe) or not is_aligned(last, timeframe):
        raise InvalidDatasetError(
            "unaligned_interval",
            f"stored candles are not aligned to {timeframe} boundaries "
            f"({first.isoformat()} .. {last.isoformat()})",
        )
    expected = expected_open_times(first, last, timeframe)
    missing = [moment for moment in expected if moment not in seen]
    if missing and exceeds_missing_tolerance(
        len(missing), len(expected), policy.max_missing_fraction
    ):
        raise InvalidDatasetError(
            "missing_intervals",
            f"{len(missing)} of {len(expected)} intervals are missing "
            f"({_format_fraction(len(missing), len(expected))} > "
            f"{policy.max_missing_fraction}); "
            f"first gap at {missing[0].isoformat()}. Gaps are never filled.",
        )

    # --- recorded defects --------------------------------------------
    #
    # Asked over the **requested** range, not over the surviving rows.
    #
    # Those two differ exactly where it matters. When Phase 2 rejects a
    # conflicting candle at the first or last interval the caller asked for,
    # that interval simply has no stored row - so a range derived from the
    # surviving rows starts after, or ends before, the very interval the
    # defect was recorded against, and the issue drops out of the query. The
    # collector reported PARTIAL and recorded a REJECTED issue; the backtest
    # reported COMPLETED (P3-04).
    #
    # Boundary semantics, stated because a half-open guess here re-creates
    # the same defect: the interval is **closed on both ends**, [lower,
    # upper], matched against the issue's ``open_time``. An issue recorded
    # for the first or the last requested interval is inside the range.
    # Where the caller left a bound open, the corresponding actual bound is
    # used, because "everything we have" cannot be narrower than what we
    # have. ``requested_start``/``requested_end`` stay separate from
    # ``first``/``last`` throughout - the gap and staleness checks continue
    # to use the actual span, so asking for a window wider than the stored
    # history is still not an error.
    issue_lower = min(start, first) if start is not None else first
    issue_upper = max(end, last) if end is not None else last

    if not policy.allow_rejected_issues:
        rejected = _rejected_issue_exists(
            session, exchange, symbol, timeframe, start=issue_lower, end=issue_upper
        )
        if rejected is not None:
            raise InvalidDatasetError(
                "rejected_quality_issue",
                f"a {rejected.kind} issue was recorded for "
                f"{rejected.open_time.isoformat() if rejected.open_time else 'the series'}, "
                f"inside the requested range "
                f"[{issue_lower.isoformat()}, {issue_upper.isoformat()}]; "
                "the stored series is known to be incomplete",
            )

    warnings = [
        DatasetWarning(kind=kind, detail="recorded by the collector for this range")
        for kind in _warning_issue_kinds(
            session, exchange, symbol, timeframe, start=issue_lower, end=issue_upper
        )
    ]
    if missing:
        warnings.append(
            DatasetWarning(
                kind="missing_interval",
                detail=f"{len(missing)} interval(s) missing, tolerated by policy, never filled",
            )
        )

    # --- staleness ----------------------------------------------------
    if end is None:
        tolerance = timeframe_delta(timeframe) * policy.freshness_tolerance_intervals
        age = now - bars[-1].close_time
        if age > tolerance:
            raise InvalidDatasetError(
                "stale_series",
                f"newest candle closed at {bars[-1].close_time.isoformat()}, "
                f"{age} ago, beyond the {tolerance} tolerance for an open-ended range",
            )

    return Dataset(
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        bars=tuple(bars),
        warnings=tuple(warnings),
    )

