"""The look-ahead boundary, tested as a boundary.

These are the cheapest and most important tests in Phase 3: if BarHistory
leaks one future bar, every backtest above it is describing hindsight.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.backtest.bars import Bar, BarHistory, LookAheadError, PositionView
from tests.phase3_helpers import PRICES, bars

SERIES = bars(PRICES)


def test_a_bar_rejects_a_naive_instant() -> None:
    """A naive timestamp would silently shift the whole series."""
    with pytest.raises(ValueError, match="UTC-aware"):
        Bar(
            open_time=datetime(2026, 1, 1),  # noqa: DTZ001 - the point of the test
            close_time=datetime(2026, 1, 1, 1, tzinfo=UTC),
            open=Decimal(1),
            high=Decimal(1),
            low=Decimal(1),
            close=Decimal(1),
            volume=Decimal(1),
        )


def test_a_bar_must_close_after_it_opens() -> None:
    moment = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="closes before it opens"):
        Bar(
            open_time=moment,
            close_time=moment,
            open=Decimal(1),
            high=Decimal(1),
            low=Decimal(1),
            close=Decimal(1),
            volume=Decimal(1),
        )


def test_a_bar_is_immutable() -> None:
    with pytest.raises(AttributeError):
        SERIES[0].close = Decimal(1)  # type: ignore[misc]


def test_length_counts_visible_bars_only() -> None:
    history = BarHistory(SERIES, 4)
    assert len(history) == 5
    assert history.current is SERIES[4]


def test_the_next_bar_is_not_readable() -> None:
    history = BarHistory(SERIES, 4)
    with pytest.raises(LookAheadError):
        history[5]


def test_look_ahead_error_is_an_index_error() -> None:
    """Defensive callers that catch IndexError still behave."""
    history = BarHistory(SERIES, 0)
    assert issubclass(LookAheadError, IndexError)
    with pytest.raises(IndexError):
        history[1]


def test_a_negative_index_cannot_reach_around_into_the_future() -> None:
    history = BarHistory(SERIES, 3)
    assert history[-1] is SERIES[3]
    with pytest.raises(LookAheadError):
        history[-5]


def test_a_slice_is_clamped_to_the_visible_window() -> None:
    history = BarHistory(SERIES, 2)
    assert history[:] == SERIES[:3]
    assert history[0:10_000] == SERIES[:3]
    assert history[-1:] == SERIES[2:3]


def test_iteration_stops_at_the_current_bar() -> None:
    history = BarHistory(SERIES, 6)
    assert [candle.open_time for candle in history] == [
        candle.open_time for candle in SERIES[:7]
    ]


def test_closes_returns_only_visible_prices() -> None:
    history = BarHistory(SERIES, 5)
    assert history.closes() == tuple(candle.close for candle in SERIES[:6])
    assert history.closes(2) == (SERIES[4].close, SERIES[5].close)
    assert history.closes(0) == ()


def test_bars_helper_matches_closes() -> None:
    history = BarHistory(SERIES, 8)
    assert history.bars(3) == SERIES[6:9]
    assert len(history.bars()) == 9


def test_a_count_cannot_be_negative() -> None:
    history = BarHistory(SERIES, 3)
    with pytest.raises(ValueError, match="negative"):
        history.closes(-1)


def test_the_view_copies_the_series_so_a_later_append_changes_nothing() -> None:
    """The future must not be redefined while the simulation reads it."""
    mutable = list(SERIES[:4])
    history = BarHistory(mutable, 3)
    mutable.append(SERIES[4])
    assert len(history) == 4
    with pytest.raises(LookAheadError):
        history[4]


def test_a_cursor_outside_the_series_is_rejected() -> None:
    with pytest.raises(ValueError, match="outside"):
        BarHistory(SERIES, len(SERIES))


def test_a_flat_position_view_is_flat() -> None:
    flat = PositionView.flat()
    assert flat.is_open is False
    assert (flat.quantity, flat.average_entry_price, flat.bars_held) == (
        Decimal(0),
        Decimal(0),
        0,
    )


def test_a_position_view_is_read_only() -> None:
    view = PositionView(quantity=Decimal(1), average_entry_price=Decimal(100), bars_held=2)
    assert view.is_open is True
    with pytest.raises(AttributeError):
        view.quantity = Decimal(2)  # type: ignore[misc]


def test_bars_are_one_timeframe_apart_in_the_helper() -> None:
    """Guards the helper itself: several suites assert prices by index."""
    gaps = {
        SERIES[index + 1].open_time - SERIES[index].open_time
        for index in range(len(SERIES) - 1)
    }
    assert gaps == {timedelta(hours=1)}
