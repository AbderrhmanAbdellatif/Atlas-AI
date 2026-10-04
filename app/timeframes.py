"""Timeframe arithmetic.

Candle boundaries are the backbone of every later phase: a gap check, a
freshness check and a chronological train/test split all reduce to "which
interval does this instant belong to". Getting that wrong produces analysis
that looks fine and is wrong, so the arithmetic lives in one place with its
own tests rather than being re-derived at each call site.

All instants are UTC. CCXT reports milliseconds since the epoch, so the
conversions are here too.

**A neutral module, on purpose.** It imports only the standard library, and
it sits outside ``app.collectors`` so that ``app.config`` (which validates
``MARKET_TIMEFRAMES`` with it), the research layers and the API can use it
without executing ``app/collectors/__init__.py`` - which loads the exchange
client and ``ccxt``. ``app.collectors.timeframes`` re-exports these exact
objects for the collectors' own code (Phase 7 step 5B1b, P7S5B1B-01).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

# The unified CCXT timeframe strings this project supports. Deliberately not
# every string an exchange might accept: a timeframe we cannot align to a
# boundary is a timeframe we cannot validate.
#
# Calendar-based timeframes (1M, 1y) are excluded on purpose - a month is not
# a fixed number of milliseconds, so the alignment and gap arithmetic below
# would silently produce wrong answers for them.
SUPPORTED_TIMEFRAMES: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "3m": timedelta(minutes=3),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1),
    "2h": timedelta(hours=2),
    "4h": timedelta(hours=4),
    "6h": timedelta(hours=6),
    "8h": timedelta(hours=8),
    "12h": timedelta(hours=12),
    "1d": timedelta(days=1),
    "3d": timedelta(days=3),
    "1w": timedelta(weeks=1),
}


class UnsupportedTimeframeError(ValueError):
    """Raised for a timeframe this project cannot align or validate."""


def is_supported_timeframe(timeframe: str) -> bool:
    return timeframe in SUPPORTED_TIMEFRAMES


def timeframe_delta(timeframe: str) -> timedelta:
    try:
        return SUPPORTED_TIMEFRAMES[timeframe]
    except KeyError:
        raise UnsupportedTimeframeError(
            f"unsupported timeframe {timeframe!r}; supported: "
            f"{', '.join(sorted(SUPPORTED_TIMEFRAMES))}"
        ) from None


def timeframe_milliseconds(timeframe: str) -> int:
    return int(timeframe_delta(timeframe).total_seconds() * 1000)


def to_utc(milliseconds: int) -> datetime:
    """Convert CCXT's epoch milliseconds to an aware UTC datetime."""
    return datetime.fromtimestamp(milliseconds / 1000, tz=UTC)


def to_milliseconds(moment: datetime) -> int:
    """Convert an aware datetime to epoch milliseconds.

    Naive input is rejected rather than assumed to be UTC: guessing here
    would shift every candle by the local offset.
    """
    if moment.tzinfo is None:
        raise ValueError("naive datetime rejected: the instant is ambiguous")
    return int(moment.timestamp() * 1000)


def is_aligned(open_time: datetime, timeframe: str) -> bool:
    """True when the instant sits exactly on a timeframe boundary.

    Boundaries are measured from the Unix epoch, which is what exchanges
    use for every timeframe here except ``1w``: the epoch was a Thursday, so
    weekly candles align to Monday instead and are checked accordingly.
    """
    if open_time.tzinfo is None:
        raise ValueError("naive datetime rejected: alignment would be ambiguous")

    # Normalised to UTC first. Boundaries are defined in UTC, so reading the
    # weekday and clock fields off an offset-aware value in another zone
    # asked the wrong question: Monday 00:00 UTC presented as +03:00 is
    # Monday 03:00 locally, which failed the check while being exactly on a
    # weekly boundary.
    moment = open_time.astimezone(UTC)

    delta = timeframe_delta(timeframe)
    if timeframe == "1w":
        # Monday 00:00 UTC. The epoch was a Thursday, so weekly candles
        # cannot be checked by modulo against it.
        return (
            moment.weekday() == 0
            and (moment.hour, moment.minute, moment.second, moment.microsecond)
            == (0, 0, 0, 0)
        )
    return to_milliseconds(moment) % int(delta.total_seconds() * 1000) == 0


def floor_to_timeframe(moment: datetime, timeframe: str) -> datetime:
    """The open time of the interval containing ``moment``."""
    if moment.tzinfo is None:
        raise ValueError("naive datetime rejected")
    # UTC first, for the same reason as is_aligned: the week boundary is a
    # UTC Monday, not a Monday in the caller's zone.
    moment = moment.astimezone(UTC)
    delta_ms = timeframe_milliseconds(timeframe)
    if timeframe == "1w":
        monday = moment - timedelta(days=moment.weekday())
        return monday.replace(hour=0, minute=0, second=0, microsecond=0)
    return to_utc((to_milliseconds(moment) // delta_ms) * delta_ms)


def last_closed_open_time(now: datetime, timeframe: str) -> datetime:
    """Open time of the most recent **closed** candle.

    The interval containing ``now`` is still forming, so the last closed one
    is the interval before it. Everything downstream depends on this: a
    signal computed from a forming candle reacts to a price that can still
    move, which is the classic reason a backtest and a live run disagree.
    """
    return floor_to_timeframe(now, timeframe) - timeframe_delta(timeframe)


def expected_open_times(
    start: datetime, end: datetime, timeframe: str
) -> list[datetime]:
    """Every boundary in ``[start, end]`` inclusive, for gap detection.

    Both ends must already be aligned; an unaligned bound means the caller
    has a bug that would otherwise surface as a phantom gap.
    """
    if not is_aligned(start, timeframe) or not is_aligned(end, timeframe):
        raise ValueError("expected_open_times requires aligned bounds")
    delta = timeframe_delta(timeframe)
    moments: list[datetime] = []
    current = start
    while current <= end:
        moments.append(current)
        current += delta
    return moments
