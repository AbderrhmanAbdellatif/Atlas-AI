"""OHLCV retrieval: pagination, retries, and the forming-candle boundary.

Three things this module exists to get right, each of which is a documented
CCXT trap:

1. **The last candle is unclosed.** It keeps changing until its interval
   ends. Storing it would write a value that is wrong the moment it lands,
   and would make a backtest disagree with a live run. It is dropped here,
   once, rather than guarded at every later call site.
2. **Pagination is not automatic.** ``fetch_ohlcv`` returns one page however
   much history was asked for. The loop advances ``since`` past the last row
   and stops on a short page; getting either wrong means an infinite loop or
   silently truncated history.
3. **Not every error should be retried.** ``NetworkError`` is transient and
   worth a backoff; ``ExchangeError`` means the request itself is wrong and
   retrying it unchanged just repeats the failure.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import ccxt

from app.collectors.exchange import PublicExchange
from app.collectors.timeframes import (
    last_closed_open_time,
    timeframe_delta,
    to_milliseconds,
    to_utc,
)
from app.config import Settings, get_settings
from app.errors import ErrorCode
from app.observability import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class Candle:
    """One OHLCV row, as exact decimals.

    Prices are ``Decimal`` from the boundary inwards. CCXT hands back floats,
    so the conversion happens here - via ``str`` so that the decimal value is
    the one the exchange actually printed, not the nearest binary float to it.
    """

    symbol: str
    timeframe: str
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    @property
    def close_time(self) -> datetime:
        return self.open_time + timeframe_delta(self.timeframe)

    @classmethod
    def from_ccxt(cls, row: Sequence[object], symbol: str, timeframe: str) -> Candle:
        if len(row) < 6:
            raise ValueError(f"malformed OHLCV row with {len(row)} fields: {row!r}")
        timestamp, open_, high, low, close, volume = row[:6]
        try:
            return cls(
                symbol=symbol,
                timeframe=timeframe,
                open_time=to_utc(int(timestamp)),  # type: ignore[arg-type]
                open=_to_decimal(open_),
                high=_to_decimal(high),
                low=_to_decimal(low),
                close=_to_decimal(close),
                volume=_to_decimal(volume),
            )
        except (TypeError, ValueError, InvalidOperation) as error:
            raise ValueError(f"unreadable OHLCV row: {type(error).__name__}") from None


def _to_decimal(value: object) -> Decimal:
    """Exact decimal from whatever CCXT provided.

    ``Decimal(str(float))`` rather than ``Decimal(float)``: the latter
    preserves the binary approximation, so 0.1 becomes
    0.1000000000000000055511151231257827.
    """
    if isinstance(value, Decimal):
        return value
    if value is None:
        raise ValueError("missing numeric field")
    return Decimal(str(value))


class OhlcvFetchError(RuntimeError):
    """Collection failed for a reason worth reporting with a code."""

    def __init__(self, code: ErrorCode, exchange_error: str) -> None:
        # The exception *type* name, never the exchange's message: a venue
        # error string is third-party text and has no place in a payload.
        super().__init__(f"{code}: {exchange_error}")
        self.code = code
        self.error_type = exchange_error


def fetch_page(
    exchange: PublicExchange,
    symbol: str,
    timeframe: str,
    since_ms: int | None,
    limit: int,
    *,
    settings: Settings | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Sequence[object]]:
    """Fetch one page, retrying only what is worth retrying.

    ``sleep`` is injected so tests can assert the backoff schedule without
    actually waiting.
    """
    settings = settings or get_settings()
    attempts = settings.exchange_max_retries + 1
    backoff = settings.exchange_retry_backoff_seconds

    for attempt in range(1, attempts + 1):
        try:
            rows = exchange.client.fetch_ohlcv(symbol, timeframe, since_ms, limit)
            return list(rows or [])
        except ccxt.NetworkError as error:
            # Transient: timeout, venue unavailable, rate limit, DDoS guard.
            if attempt >= attempts:
                logger.warning(
                    "ohlcv_fetch_exhausted_retries",
                    component="collector",
                    event_type="fetch_failed",
                    error_type=type(error).__name__,
                )
                raise OhlcvFetchError(
                    ErrorCode.MARKET_DATA_UNAVAILABLE, type(error).__name__
                ) from None
            delay = backoff * (2 ** (attempt - 1))
            logger.warning(
                "ohlcv_fetch_retrying",
                component="collector",
                event_type="fetch_retry",
                error_type=type(error).__name__,
            )
            sleep(delay)
        except ccxt.ExchangeError as error:
            # The request is wrong - a bad symbol, an unsupported timeframe.
            # Retrying it unchanged would just repeat the failure.
            logger.error(
                "ohlcv_fetch_rejected",
                component="collector",
                event_type="fetch_rejected",
                error_type=type(error).__name__,
            )
            raise OhlcvFetchError(
                ErrorCode.MARKET_DATA_REJECTED, type(error).__name__
            ) from None

    raise OhlcvFetchError(ErrorCode.MARKET_DATA_UNAVAILABLE, "RetriesExhausted")


@dataclass
class FetchResult:
    """What one series fetch produced, including what it deliberately dropped."""

    candles: list[Candle]
    pages: int
    dropped_forming: int
    truncated: bool


def fetch_closed_candles(
    exchange: PublicExchange,
    symbol: str,
    timeframe: str,
    since: datetime | None,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> FetchResult:
    """Page through history and return only **closed** candles.

    Stops when a page comes back shorter than the limit (the present has been
    reached), when the page limit is exhausted, or when rows stop advancing.
    """
    settings = settings or get_settings()
    now = now or datetime.now(tz=UTC)
    cutoff = last_closed_open_time(now, timeframe)

    since_ms = to_milliseconds(since) if since is not None else None
    limit = settings.ohlcv_page_limit

    collected: dict[datetime, Candle] = {}
    pages = 0
    dropped_forming = 0
    truncated = False

    while pages < settings.ohlcv_max_pages:
        rows = fetch_page(
            exchange, symbol, timeframe, since_ms, limit, settings=settings, sleep=sleep
        )
        pages += 1
        if not rows:
            break

        for row in rows:
            candle = Candle.from_ccxt(row, symbol, timeframe)
            if candle.open_time > cutoff:
                # Still forming, or ahead of the clock. Never stored.
                dropped_forming += 1
                continue
            collected[candle.open_time] = candle

        last_timestamp = int(rows[-1][0])  # type: ignore[arg-type]
        if len(rows) < limit:
            break

        next_since = last_timestamp + 1
        if since_ms is not None and next_since <= since_ms:
            # The venue is not advancing; stop rather than loop forever.
            logger.warning(
                "ohlcv_pagination_stalled",
                component="collector",
                event_type="pagination_stalled",
            )
            break
        since_ms = next_since

        # Stop once the newest closed candle has actually been seen. The
        # comparison must not subtract an interval: doing so stops one page
        # early and loses the most recent closed candle on every run, which
        # is exactly the kind of silent, systematic shortfall that would
        # make a later analysis quietly wrong.
        if last_timestamp >= to_milliseconds(cutoff):
            break
    else:
        truncated = True
        logger.warning(
            "ohlcv_page_limit_reached",
            component="collector",
            event_type="page_limit_reached",
        )

    ordered = [collected[key] for key in sorted(collected)]
    return FetchResult(
        candles=ordered,
        pages=pages,
        dropped_forming=dropped_forming,
        truncated=truncated,
    )
