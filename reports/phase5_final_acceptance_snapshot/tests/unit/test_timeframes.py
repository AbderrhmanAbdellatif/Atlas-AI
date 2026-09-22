"""Timeframe arithmetic: the boundary logic every later phase depends on."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.collectors.timeframes import (
    SUPPORTED_TIMEFRAMES,
    UnsupportedTimeframeError,
    expected_open_times,
    floor_to_timeframe,
    is_aligned,
    is_supported_timeframe,
    last_closed_open_time,
    timeframe_delta,
    timeframe_milliseconds,
    to_milliseconds,
    to_utc,
)


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)  # type: ignore[arg-type]


# --- the supported set ----------------------------------------------------


def test_calendar_timeframes_are_deliberately_unsupported() -> None:
    """A month is not a fixed number of milliseconds, so the alignment and
    gap arithmetic here cannot be correct for it."""
    assert not is_supported_timeframe("1M")
    assert not is_supported_timeframe("1y")
    with pytest.raises(UnsupportedTimeframeError):
        timeframe_delta("1M")


@pytest.mark.parametrize("timeframe", sorted(SUPPORTED_TIMEFRAMES))
def test_every_supported_timeframe_has_consistent_arithmetic(timeframe: str) -> None:
    delta = timeframe_delta(timeframe)
    assert delta > timedelta(0)
    assert timeframe_milliseconds(timeframe) == int(delta.total_seconds() * 1000)


# --- conversions ----------------------------------------------------------


def test_millisecond_round_trip() -> None:
    moment = utc(2026, 1, 1, 12, 30)
    assert to_utc(to_milliseconds(moment)) == moment


def test_to_utc_returns_aware_datetimes() -> None:
    assert to_utc(0) == utc(1970, 1, 1)
    assert to_utc(0).tzinfo is not None


def test_naive_input_is_rejected_rather_than_assumed_utc() -> None:
    """Assuming UTC would shift every candle by the local offset."""
    with pytest.raises(ValueError, match="naive"):
        to_milliseconds(datetime(2026, 1, 1, 12, 0))


# --- alignment ------------------------------------------------------------


@pytest.mark.parametrize(
    ("moment", "timeframe", "aligned"),
    [
        (utc(2026, 1, 1, 12, 0), "1h", True),
        (utc(2026, 1, 1, 12, 30), "1h", False),
        (utc(2026, 1, 1, 12, 30), "30m", True),
        (utc(2026, 1, 1, 12, 15), "15m", True),
        (utc(2026, 1, 1, 12, 20), "15m", False),
        (utc(2026, 1, 1, 0, 0), "1d", True),
        (utc(2026, 1, 1, 1, 0), "1d", False),
        (utc(2026, 1, 1, 4, 0), "4h", True),
        (utc(2026, 1, 1, 5, 0), "4h", False),
    ],
)
def test_alignment(moment: datetime, timeframe: str, aligned: bool) -> None:
    assert is_aligned(moment, timeframe) is aligned


def test_weekly_candles_align_to_monday_not_the_epoch() -> None:
    """The epoch was a Thursday; exchanges align weekly candles to Monday."""
    monday = utc(2026, 1, 5)  # a Monday
    assert monday.weekday() == 0
    assert is_aligned(monday, "1w") is True
    assert is_aligned(utc(2026, 1, 8), "1w") is False  # Thursday


def test_alignment_rejects_naive_input() -> None:
    with pytest.raises(ValueError, match="naive"):
        is_aligned(datetime(2026, 1, 1), "1h")


# --- flooring and the forming candle -------------------------------------


@pytest.mark.parametrize(
    ("moment", "timeframe", "expected"),
    [
        (utc(2026, 1, 1, 12, 34, 56), "1h", utc(2026, 1, 1, 12, 0)),
        (utc(2026, 1, 1, 12, 34, 56), "15m", utc(2026, 1, 1, 12, 30)),
        (utc(2026, 1, 1, 12, 34, 56), "1d", utc(2026, 1, 1)),
        (utc(2026, 1, 1, 12, 0), "1h", utc(2026, 1, 1, 12, 0)),
    ],
)
def test_floor_to_timeframe(moment: datetime, timeframe: str, expected: datetime) -> None:
    assert floor_to_timeframe(moment, timeframe) == expected


def test_floor_to_week_lands_on_monday() -> None:
    # 2026-01-08 is a Thursday; its week began Monday the 5th.
    assert floor_to_timeframe(utc(2026, 1, 8, 15, 0), "1w") == utc(2026, 1, 5)


def test_last_closed_is_the_interval_before_the_forming_one() -> None:
    """The heart of it: the interval containing 'now' is still moving."""
    now = utc(2026, 1, 1, 12, 34)
    assert last_closed_open_time(now, "1h") == utc(2026, 1, 1, 11, 0)


def test_last_closed_on_an_exact_boundary() -> None:
    """At 12:00:00 the 12:00 candle has only just opened."""
    assert last_closed_open_time(utc(2026, 1, 1, 12, 0), "1h") == utc(2026, 1, 1, 11, 0)


# --- gap enumeration ------------------------------------------------------


def test_expected_open_times_is_inclusive() -> None:
    moments = expected_open_times(utc(2026, 1, 1, 0), utc(2026, 1, 1, 3), "1h")
    assert moments == [
        utc(2026, 1, 1, 0),
        utc(2026, 1, 1, 1),
        utc(2026, 1, 1, 2),
        utc(2026, 1, 1, 3),
    ]


def test_expected_open_times_single_point() -> None:
    assert expected_open_times(utc(2026, 1, 1), utc(2026, 1, 1), "1h") == [utc(2026, 1, 1)]


def test_expected_open_times_requires_aligned_bounds() -> None:
    """An unaligned bound would otherwise surface as a phantom gap."""
    with pytest.raises(ValueError, match="aligned"):
        expected_open_times(utc(2026, 1, 1, 0, 30), utc(2026, 1, 1, 3), "1h")
