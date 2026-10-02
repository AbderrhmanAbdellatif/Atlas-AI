"""Data-quality validation for candle series.

Pure functions over a list of candles: no database, no network, no clock
except the one passed in. That is what makes these checks deterministic to
test, and it is why validation lives apart from fetching rather than inside
it.

The governing rule, stated in the brief and worth repeating here because it
shapes every function below: **a defect is recorded, never repaired**. No
gap is filled with an interpolated price, no inconsistent candle is
"corrected" into consistency. An analysis that knows it has a hole is
recoverable; one built on invented prices is not, and the invention is
invisible by the time it reaches a report.

Two severities:

* ``REJECTED`` - the candle is unusable and must not be stored.
* ``WARNING``  - the candle is stored, but the series is known imperfect.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.collectors.ohlcv import Candle
from app.collectors.timeframes import (
    expected_open_times,
    is_aligned,
    last_closed_open_time,
    timeframe_delta,
)
from app.database.models import DataQualityKind, DataQualitySeverity


@dataclass(frozen=True)
class QualityIssue:
    """One detected defect, with the context needed to act on it."""

    kind: DataQualityKind
    severity: DataQualitySeverity
    detail: str
    open_time: datetime | None = None
    context: dict[str, Any] = field(default_factory=dict)

    @property
    def rejects(self) -> bool:
        return self.severity is DataQualitySeverity.REJECTED


@dataclass
class ValidationReport:
    """The outcome of validating one series."""

    accepted: list[Candle]
    issues: list[QualityIssue]

    @property
    def rejected_count(self) -> int:
        return sum(1 for issue in self.issues if issue.rejects)

    def issues_of(self, kind: DataQualityKind) -> list[QualityIssue]:
        return [issue for issue in self.issues if issue.kind is kind]

    @property
    def is_clean(self) -> bool:
        return not self.issues


# --- per-candle checks ----------------------------------------------------


def check_candle(
    candle: Candle,
    timeframe: str,
    *,
    cutoff: datetime | None = None,
) -> list[QualityIssue]:
    """Validate one candle in isolation.

    ``cutoff`` is the open time of the newest closed interval. A candle after
    it is still forming, so its values can still change.
    """
    issues: list[QualityIssue] = []
    context = {"symbol": candle.symbol, "timeframe": timeframe}

    if candle.open_time.tzinfo is None:
        issues.append(
            QualityIssue(
                DataQualityKind.INVALID_TIMESTAMP,
                DataQualitySeverity.REJECTED,
                "open_time is naive; the instant is ambiguous",
                context=context,
            )
        )
        # Every later check reads open_time, so stop here.
        return issues

    if not is_aligned(candle.open_time, timeframe):
        issues.append(
            QualityIssue(
                DataQualityKind.UNALIGNED_TIMESTAMP,
                DataQualitySeverity.REJECTED,
                f"open_time {candle.open_time.isoformat()} is not on a "
                f"{timeframe} boundary",
                candle.open_time,
                context,
            )
        )

    if cutoff is not None and candle.open_time > cutoff:
        issues.append(
            QualityIssue(
                DataQualityKind.INCOMPLETE_CANDLE,
                DataQualitySeverity.REJECTED,
                "candle interval has not closed yet; its values can still change",
                candle.open_time,
                context,
            )
        )

    prices = {"open": candle.open, "high": candle.high, "low": candle.low, "close": candle.close}
    non_positive = [name for name, value in prices.items() if value <= 0]
    if non_positive:
        issues.append(
            QualityIssue(
                DataQualityKind.NON_POSITIVE_PRICE,
                DataQualitySeverity.REJECTED,
                f"non-positive price in: {', '.join(sorted(non_positive))}",
                candle.open_time,
                context,
            )
        )

    if candle.volume < 0:
        issues.append(
            QualityIssue(
                DataQualityKind.NEGATIVE_VOLUME,
                DataQualitySeverity.REJECTED,
                f"negative volume {candle.volume}",
                candle.open_time,
                context,
            )
        )

    inconsistencies = _ohlc_inconsistencies(candle)
    if inconsistencies:
        issues.append(
            QualityIssue(
                DataQualityKind.INCONSISTENT_OHLC,
                DataQualitySeverity.REJECTED,
                "; ".join(inconsistencies),
                candle.open_time,
                context,
            )
        )

    return issues


def _ohlc_inconsistencies(candle: Candle) -> list[str]:
    """Relationships that must hold for any real candle."""
    problems: list[str] = []
    if candle.high < candle.low:
        problems.append(f"high {candle.high} below low {candle.low}")
    if candle.high < candle.open:
        problems.append(f"high {candle.high} below open {candle.open}")
    if candle.high < candle.close:
        problems.append(f"high {candle.high} below close {candle.close}")
    if candle.low > candle.open:
        problems.append(f"low {candle.low} above open {candle.open}")
    if candle.low > candle.close:
        problems.append(f"low {candle.low} above close {candle.close}")
    return problems


# --- series checks --------------------------------------------------------


def find_duplicates(candles: Sequence[Candle]) -> list[QualityIssue]:
    """Repeated open times within one fetched series.

    The database rejects these too, but catching them here distinguishes
    "the venue sent the same interval twice with different values" - which is
    a data problem worth recording - from "we simply already had this row".
    """
    issues: list[QualityIssue] = []
    seen: dict[datetime, Candle] = {}
    for candle in candles:
        previous = seen.get(candle.open_time)
        if previous is None:
            seen[candle.open_time] = candle
            continue
        conflicting = (
            previous.open != candle.open
            or previous.high != candle.high
            or previous.low != candle.low
            or previous.close != candle.close
            or previous.volume != candle.volume
        )
        issues.append(
            QualityIssue(
                DataQualityKind.DUPLICATE_CANDLE,
                # A repeat with identical values is harmless noise; a repeat
                # with different values means one of them is wrong, and we
                # cannot tell which.
                DataQualitySeverity.REJECTED if conflicting else DataQualitySeverity.WARNING,
                (
                    "duplicate open_time with conflicting values"
                    if conflicting
                    else "duplicate open_time with identical values"
                ),
                candle.open_time,
                {"symbol": candle.symbol, "timeframe": candle.timeframe},
            )
        )
    return issues


def find_out_of_order(candles: Sequence[Candle]) -> list[QualityIssue]:
    """Candles that arrive before their predecessor.

    Recorded as a warning: the collector sorts by open time anyway, but a
    venue returning unordered rows is a sign worth keeping.
    """
    issues: list[QualityIssue] = []
    for previous, current in zip(candles, candles[1:], strict=False):
        if current.open_time < previous.open_time:
            issues.append(
                QualityIssue(
                    DataQualityKind.OUT_OF_ORDER,
                    DataQualitySeverity.WARNING,
                    f"{current.open_time.isoformat()} follows "
                    f"{previous.open_time.isoformat()}",
                    current.open_time,
                    {"symbol": current.symbol, "timeframe": current.timeframe},
                )
            )
    return issues


def find_missing_intervals(
    candles: Sequence[Candle], timeframe: str, *, max_reported: int = 50
) -> list[QualityIssue]:
    """Boundaries absent between the first and last candle present.

    Only the interior is checked: history before the first candle is not a
    gap, it is simply history we have not fetched.

    Gaps are **reported, never filled**. A missing hour on an exchange is a
    real event - an outage, a halt, a delisting - and inventing a price for
    it would turn an observable fact into a fabricated one.
    """
    if len(candles) < 2:
        return []

    present = {candle.open_time for candle in candles}
    ordered = sorted(present)
    expected = expected_open_times(ordered[0], ordered[-1], timeframe)
    missing = [moment for moment in expected if moment not in present]
    if not missing:
        return []

    symbol = candles[0].symbol
    issues = [
        QualityIssue(
            DataQualityKind.MISSING_INTERVAL,
            DataQualitySeverity.WARNING,
            f"no candle for {moment.isoformat()}",
            moment,
            {"symbol": symbol, "timeframe": timeframe},
        )
        for moment in missing[:max_reported]
    ]
    if len(missing) > max_reported:
        issues.append(
            QualityIssue(
                DataQualityKind.MISSING_INTERVAL,
                DataQualitySeverity.WARNING,
                f"{len(missing)} intervals missing in total; "
                f"{max_reported} reported individually",
                None,
                {"symbol": symbol, "timeframe": timeframe, "missing_total": len(missing)},
            )
        )
    return issues


def check_freshness(
    newest_open_time: datetime | None,
    timeframe: str,
    *,
    now: datetime,
    tolerance_intervals: int,
    symbol: str = "",
) -> QualityIssue | None:
    """Is the newest stored candle recent enough to analyse?

    Returns an issue when the series has fallen behind, so that a stale
    series is reported rather than silently feeding an analysis that looks
    current. An empty series is not stale - it is empty, which is a
    different state and is reported by the caller.
    """
    if newest_open_time is None:
        return None

    cutoff = last_closed_open_time(now, timeframe)
    delta = timeframe_delta(timeframe)
    allowed_lag: timedelta = delta * tolerance_intervals
    lag = cutoff - newest_open_time

    if lag <= allowed_lag:
        return None

    return QualityIssue(
        DataQualityKind.STALE_SERIES,
        DataQualitySeverity.WARNING,
        (
            f"newest candle {newest_open_time.isoformat()} is "
            f"{lag // delta} intervals behind the last closed interval "
            f"{cutoff.isoformat()}"
        ),
        newest_open_time,
        {
            "symbol": symbol,
            "timeframe": timeframe,
            "lag_intervals": int(lag // delta),
            "tolerance_intervals": tolerance_intervals,
        },
    )


def validate_series(
    candles: Iterable[Candle],
    timeframe: str,
    *,
    now: datetime,
) -> ValidationReport:
    """Run every check and separate the storable candles from the rest.

    Ordering matters: per-candle checks run first so that a candle rejected
    for being unusable does not then also generate gap noise around itself.
    """
    all_candles = list(candles)
    cutoff = last_closed_open_time(now, timeframe)

    issues: list[QualityIssue] = []
    accepted: list[Candle] = []

    for candle in all_candles:
        candle_issues = check_candle(candle, timeframe, cutoff=cutoff)
        issues.extend(candle_issues)
        if not any(issue.rejects for issue in candle_issues):
            accepted.append(candle)

    # Ordering is judged on the source sequence, before anything is sorted:
    # a venue returning unordered rows is a fact about the source that
    # sorting would erase.
    issues.extend(find_out_of_order(all_candles))

    duplicate_issues = find_duplicates(accepted)
    issues.extend(duplicate_issues)

    # A conflicting duplicate means two different values claim the same
    # interval and there is no way to tell which is real. Every copy of that
    # interval is dropped rather than one being picked arbitrarily - choosing
    # would be fabricating a fact the source did not provide.
    conflicting_times = {
        issue.open_time for issue in duplicate_issues if issue.rejects and issue.open_time
    }
    if conflicting_times:
        accepted = [c for c in accepted if c.open_time not in conflicting_times]

    # Harmless repeats collapse to one row, keeping the first occurrence.
    unique: dict[datetime, Candle] = {}
    for candle in accepted:
        unique.setdefault(candle.open_time, candle)
    accepted = [unique[key] for key in sorted(unique)]

    issues.extend(find_missing_intervals(accepted, timeframe))

    return ValidationReport(accepted=accepted, issues=issues)


def summarise(report: ValidationReport) -> dict[str, int]:
    """Counts per kind, for a log line or a report."""
    counts: dict[str, int] = {}
    for issue in report.issues:
        counts[str(issue.kind)] = counts.get(str(issue.kind), 0) + 1
    return counts
