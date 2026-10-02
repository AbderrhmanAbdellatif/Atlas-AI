"""Builders shared by the Phase 3 suites.

Kept in one module rather than copied into eight, because the *price series*
is part of what the tests assert: a helper that quietly changed shape would
change several expected numbers at once and make the failure unreadable.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.backtest.bars import Bar
from app.backtest.dataset import Dataset
from app.collectors.ohlcv import Candle
from app.collectors.repository import store_candles

EXCHANGE = "testex"
SYMBOL = "BTC/USDT"
TIMEFRAME = "1h"
START = datetime(2026, 1, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)

#: A deliberately simple path: rises, falls back, then rises further. Long
#: enough for a slow moving average and short enough to reason about by hand.
PRICES: tuple[str, ...] = (
    "100", "101", "102", "103", "104", "103", "102", "101",
    "100", "105", "110", "108", "106", "112", "115", "113",
    "111", "118", "120", "119",
)

#: Just after the last bar of PRICES closes: late enough that every bar is
#: closed, early enough that an open-ended range is not yet stale.
NOW = START + (len(PRICES) + 1) * HOUR


def bar(index: int, close: str, *, start: datetime = START) -> Bar:
    """One flat-ish bar whose open and close are the given price."""
    price = Decimal(close)
    return Bar(
        open_time=start + index * HOUR,
        close_time=start + (index + 1) * HOUR,
        open=price,
        high=price + Decimal("1"),
        low=price - Decimal("1"),
        close=price,
        volume=Decimal("1"),
    )


def bars(prices: Sequence[str] = PRICES, *, start: datetime = START) -> tuple[Bar, ...]:
    return tuple(bar(index, price, start=start) for index, price in enumerate(prices))


def dataset(
    prices: Sequence[str] = PRICES,
    *,
    exchange: str = EXCHANGE,
    symbol: str = SYMBOL,
    timeframe: str = TIMEFRAME,
    start: datetime = START,
) -> Dataset:
    return Dataset(
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        bars=bars(prices, start=start),
    )


def candle(index: int, close: str, *, start: datetime = START) -> Candle:
    """The Phase 2 storage shape of :func:`bar`."""
    source = bar(index, close, start=start)
    return Candle(
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        open_time=source.open_time,
        open=source.open,
        high=source.high,
        low=source.low,
        close=source.close,
        volume=source.volume,
    )


def seed_candles(
    session: Session,
    prices: Sequence[str] = PRICES,
    *,
    exchange: str = EXCHANGE,
    start: datetime = START,
    skip: Sequence[int] = (),
) -> int:
    """Store a price series as Phase 2 candles.

    ``skip`` leaves those indices out, which is how a gap is produced - by
    *not storing* a candle, exactly as a real collector would leave one
    missing. No test fabricates a filler row.
    """
    candles = [
        candle(index, price, start=start)
        for index, price in enumerate(prices)
        if index not in set(skip)
    ]
    result = store_candles(session, exchange, candles)
    session.flush()
    return result.stored
