"""Data-quality validation, on synthetic series.

No network and no database: these are pure functions over candle lists, so
every case here is deterministic and names exactly one defect. That
separation is deliberate — external API behaviour is tested apart from local
validation, because a test that needs an exchange to be up tests two things
at once and fails for the wrong reason.

The rule under test throughout: a defect is **recorded, never repaired**. No
assertion here expects a fabricated price to appear anywhere.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.collectors.ohlcv import Candle
from app.collectors.validation import (
    check_candle,
    check_freshness,
    find_duplicates,
    find_missing_intervals,
    find_out_of_order,
    summarise,
    validate_series,
)
from app.database.models import DataQualityKind, DataQualitySeverity

TIMEFRAME = "1h"
NOW = datetime(2026, 1, 2, 0, 30, tzinfo=UTC)
# With now = 00:30, the 23:00 candle is the newest closed one.
LAST_CLOSED = datetime(2026, 1, 1, 23, 0, tzinfo=UTC)


def candle(
    open_time: datetime,
    *,
    open_: str = "100",
    high: str = "110",
    low: str = "90",
    close: str = "105",
    volume: str = "10",
    symbol: str = "BTC/USDT",
    timeframe: str = TIMEFRAME,
) -> Candle:
    """A synthetic, internally consistent candle."""
    return Candle(
        symbol=symbol,
        timeframe=timeframe,
        open_time=open_time,
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal(volume),
    )


def series(count: int, *, start: datetime | None = None, step_hours: int = 1) -> list[Candle]:
    """A contiguous, clean series ending at the last closed interval."""
    first = start or (LAST_CLOSED - timedelta(hours=step_hours * (count - 1)))
    return [candle(first + timedelta(hours=step_hours * i)) for i in range(count)]


# --- a clean series is clean ----------------------------------------------


def test_a_clean_series_produces_no_issues() -> None:
    report = validate_series(series(24), TIMEFRAME, now=NOW)
    assert report.is_clean
    assert len(report.accepted) == 24
    assert summarise(report) == {}


def test_an_empty_series_is_not_an_error() -> None:
    report = validate_series([], TIMEFRAME, now=NOW)
    assert report.accepted == []
    assert report.is_clean


# --- inconsistent OHLC ----------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"high": "80", "low": "90"}, "high below low"),
        ({"high": "95", "open_": "100"}, "high below open"),
        ({"high": "100", "close": "105"}, "high below close"),
        ({"low": "101", "open_": "100"}, "low above open"),
        ({"low": "106", "close": "105", "high": "110"}, "low above close"),
    ],
)
def test_inconsistent_ohlc_is_rejected(kwargs: dict[str, str], reason: str) -> None:
    issues = check_candle(candle(LAST_CLOSED, **kwargs), TIMEFRAME, cutoff=LAST_CLOSED)
    kinds = {issue.kind for issue in issues}
    assert DataQualityKind.INCONSISTENT_OHLC in kinds, reason
    assert all(issue.rejects for issue in issues if issue.kind is DataQualityKind.INCONSISTENT_OHLC)


def test_an_inconsistent_candle_is_never_accepted() -> None:
    report = validate_series([candle(LAST_CLOSED, high="80", low="90")], TIMEFRAME, now=NOW)
    assert report.accepted == []
    assert report.rejected_count >= 1


# --- volume and price -----------------------------------------------------


def test_negative_volume_is_rejected() -> None:
    issues = check_candle(candle(LAST_CLOSED, volume="-1"), TIMEFRAME, cutoff=LAST_CLOSED)
    assert any(issue.kind is DataQualityKind.NEGATIVE_VOLUME and issue.rejects for issue in issues)


def test_zero_volume_is_allowed() -> None:
    """An interval with no trades is a real, reportable fact - not a defect."""
    issues = check_candle(candle(LAST_CLOSED, volume="0"), TIMEFRAME, cutoff=LAST_CLOSED)
    assert not issues


@pytest.mark.parametrize("field", ["open_", "high", "low", "close"])
def test_non_positive_prices_are_rejected(field: str) -> None:
    issues = check_candle(
        candle(LAST_CLOSED, **{field: "0"}), TIMEFRAME, cutoff=LAST_CLOSED
    )
    kinds = {issue.kind for issue in issues}
    assert DataQualityKind.NON_POSITIVE_PRICE in kinds


# --- timestamps -----------------------------------------------------------


def test_naive_timestamp_is_rejected() -> None:
    naive = candle(datetime(2026, 1, 1, 23, 0))
    issues = check_candle(naive, TIMEFRAME, cutoff=LAST_CLOSED)
    assert [issue.kind for issue in issues] == [DataQualityKind.INVALID_TIMESTAMP]
    assert issues[0].rejects


def test_unaligned_timestamp_is_rejected() -> None:
    issues = check_candle(
        candle(datetime(2026, 1, 1, 23, 17, tzinfo=UTC)), TIMEFRAME, cutoff=LAST_CLOSED
    )
    assert any(issue.kind is DataQualityKind.UNALIGNED_TIMESTAMP for issue in issues)


def test_a_forming_candle_is_rejected_as_incomplete() -> None:
    """Its values can still change; a stored copy would be wrong at once."""
    forming = candle(datetime(2026, 1, 2, 0, 0, tzinfo=UTC))
    issues = check_candle(forming, TIMEFRAME, cutoff=LAST_CLOSED)
    assert any(
        issue.kind is DataQualityKind.INCOMPLETE_CANDLE and issue.rejects for issue in issues
    )


def test_validate_series_excludes_the_forming_candle() -> None:
    candles = [*series(3), candle(datetime(2026, 1, 2, 0, 0, tzinfo=UTC))]
    report = validate_series(candles, TIMEFRAME, now=NOW)
    assert len(report.accepted) == 3
    assert all(c.open_time <= LAST_CLOSED for c in report.accepted)


# --- duplicates -----------------------------------------------------------


def test_identical_duplicate_is_a_warning_and_stored_once() -> None:
    repeated = candle(LAST_CLOSED)
    report = validate_series([repeated, repeated], TIMEFRAME, now=NOW)
    duplicates = report.issues_of(DataQualityKind.DUPLICATE_CANDLE)
    assert len(duplicates) == 1
    assert duplicates[0].severity is DataQualitySeverity.WARNING
    assert len(report.accepted) == 1


def test_conflicting_duplicate_is_rejected_because_one_of_them_is_wrong() -> None:
    first = candle(LAST_CLOSED, close="105")
    second = candle(LAST_CLOSED, close="106")
    report = validate_series([first, second], TIMEFRAME, now=NOW)
    duplicates = report.issues_of(DataQualityKind.DUPLICATE_CANDLE)
    assert len(duplicates) == 1
    assert duplicates[0].severity is DataQualitySeverity.REJECTED
    # Neither is kept: we cannot tell which value is the real one.
    assert report.accepted == []


def test_find_duplicates_on_a_clean_series() -> None:
    assert find_duplicates(series(5)) == []


# --- missing intervals ----------------------------------------------------


def test_a_gap_is_reported_and_never_filled() -> None:
    candles = series(5)
    del candles[2]  # remove one interior interval
    report = validate_series(candles, TIMEFRAME, now=NOW)

    missing = report.issues_of(DataQualityKind.MISSING_INTERVAL)
    assert len(missing) == 1
    assert missing[0].severity is DataQualitySeverity.WARNING
    # The hole stays a hole: four candles in, four candles out.
    assert len(report.accepted) == 4


def test_history_before_the_first_candle_is_not_a_gap() -> None:
    """Not-yet-fetched history is absence, not a defect."""
    report = validate_series(series(3), TIMEFRAME, now=NOW)
    assert report.issues_of(DataQualityKind.MISSING_INTERVAL) == []


def test_a_single_candle_cannot_have_interior_gaps() -> None:
    assert find_missing_intervals([candle(LAST_CLOSED)], TIMEFRAME) == []


def test_many_missing_intervals_are_summarised_not_enumerated_forever() -> None:
    first = candle(LAST_CLOSED - timedelta(hours=200))
    last = candle(LAST_CLOSED)
    issues = find_missing_intervals([first, last], TIMEFRAME, max_reported=5)
    assert len(issues) == 6  # five individual + one summary
    assert issues[-1].context["missing_total"] == 199


# --- ordering -------------------------------------------------------------


def test_out_of_order_candles_are_reported_as_a_warning() -> None:
    ordered = series(3)
    reversed_pair = [ordered[1], ordered[0], ordered[2]]
    issues = find_out_of_order(reversed_pair)
    assert len(issues) == 1
    assert issues[0].kind is DataQualityKind.OUT_OF_ORDER
    assert issues[0].severity is DataQualitySeverity.WARNING


def test_accepted_candles_come_back_in_chronological_order() -> None:
    ordered = series(4)
    report = validate_series([ordered[2], ordered[0], ordered[3], ordered[1]], TIMEFRAME, now=NOW)
    times = [c.open_time for c in report.accepted]
    assert times == sorted(times)


# --- freshness ------------------------------------------------------------


def test_a_current_series_is_not_stale() -> None:
    assert check_freshness(LAST_CLOSED, TIMEFRAME, now=NOW, tolerance_intervals=2) is None


def test_a_series_within_tolerance_is_not_stale() -> None:
    within = LAST_CLOSED - timedelta(hours=2)
    assert check_freshness(within, TIMEFRAME, now=NOW, tolerance_intervals=2) is None


def test_a_series_beyond_tolerance_is_stale() -> None:
    behind = LAST_CLOSED - timedelta(hours=5)
    issue = check_freshness(behind, TIMEFRAME, now=NOW, tolerance_intervals=2)
    assert issue is not None
    assert issue.kind is DataQualityKind.STALE_SERIES
    assert issue.context["lag_intervals"] == 5


def test_an_empty_series_is_not_reported_as_stale() -> None:
    """Empty and stale are different states; conflating them would hide one."""
    assert check_freshness(None, TIMEFRAME, now=NOW, tolerance_intervals=2) is None


# --- reporting ------------------------------------------------------------


def test_summarise_counts_by_kind() -> None:
    candles = series(5)
    del candles[2]
    candles.append(candle(LAST_CLOSED, volume="-5"))
    report = validate_series(candles, TIMEFRAME, now=NOW)
    counts = summarise(report)
    assert counts.get(str(DataQualityKind.MISSING_INTERVAL)) == 1
    assert counts.get(str(DataQualityKind.NEGATIVE_VOLUME)) == 1
