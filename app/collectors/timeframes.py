"""Compatibility re-export of :mod:`app.timeframes` for the collectors package.

The timeframe arithmetic moved to the neutral module ``app.timeframes`` so
that code outside the collectors - ``app.config`` above all - can use it
without executing ``app/collectors/__init__.py``, which loads the exchange
client and ``ccxt`` (Phase 7 step 5B1b, P7S5B1B-01). These are the same
objects, not copies: ``UnsupportedTimeframeError`` raised by one is caught as
the other. New code outside ``app.collectors`` imports ``app.timeframes``.
"""

from __future__ import annotations

from app.timeframes import (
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

__all__ = [
    "SUPPORTED_TIMEFRAMES",
    "UnsupportedTimeframeError",
    "expected_open_times",
    "floor_to_timeframe",
    "is_aligned",
    "is_supported_timeframe",
    "last_closed_open_time",
    "timeframe_delta",
    "timeframe_milliseconds",
    "to_milliseconds",
    "to_utc",
]
