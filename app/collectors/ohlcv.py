"""OHLCV retrieval: pagination, retries, and the forming-candle boundary.

This module fetches. It does **not** judge. Everything it learns about the
source — duplicate open times, rows out of order, rows it could not parse —
is carried forward in :class:`FetchResult` for the validation layer to rule
on. That separation was the root cause behind three Phase 2 findings: when
fetching deduplicated, sorted and strictly parsed, the source's own defects
were erased before anything could record them.

Four CCXT behaviours this module exists to handle:

1. **The last candle is unclosed.** It keeps changing until its interval
   ends, so storing it would write a value that is wrong immediately and
   would make a backtest disagree with a live run.
2. **Pagination is not automatic**, and a short page is *not* proof the
   present has been reached - a venue may cap page size or return a partial
   batch. The loop therefore continues until the cutoff is covered, the venue
   returns nothing, or it stops advancing.
3. **Not every error should be retried.** ``NetworkError`` is transient;
   ``ExchangeError`` means the request itself is wrong.
4. **Rows can be malformed.** One unreadable row must not abort a whole
   collection attempt or escape as an untracked exception.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from app.collectors.exchange import (
    PublicExchange,
    RejectedExchangeError,
    TransientExchangeError,
)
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
    so the conversion happens here - via ``str`` so the decimal value is the
    one the exchange printed, not the nearest binary float to it.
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
        """Parse one CCXT row, or raise :class:`RowParseError`.

        The error carries the *reason* and the row's position, never the raw
        row: an external payload has no place in an exception message that
        may be logged.
        """
        if len(row) < 6:
            raise RowParseError(f"row has {len(row)} fields, expected at least 6")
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
        except (TypeError, ValueError, InvalidOperation, OverflowError) as error:
            raise RowParseError(f"unreadable field: {type(error).__name__}") from None


class RowParseError(ValueError):
    """A single source row could not be read.

    A subclass of ValueError so existing callers that expect one still work,
    but distinct so the collector can record it as a data-quality issue
    rather than letting it escape as a generic failure.
    """


def _to_decimal(value: object) -> Decimal:
    """Exact decimal from whatever CCXT provided.

    ``Decimal(str(float))`` rather than ``Decimal(float)``: the latter keeps
    the binary approximation, so 0.1 becomes
    0.1000000000000000055511151231257827.
    """
    if isinstance(value, Decimal):
        return value
    if value is None:
        raise ValueError("missing numeric field")
    if isinstance(value, bool):
        # bool is an int subclass; a boolean price is nonsense, not 0 or 1.
        raise ValueError("boolean is not a price")
    return Decimal(str(value))


class OhlcvFetchError(RuntimeError):
    """Collection failed for a reason worth reporting with a code."""

    def __init__(self, code: ErrorCode, exchange_error: str) -> None:
        # The exception *type* name, never the exchange's message: a venue
        # error string is third-party text and has no place in a payload.
        super().__init__(f"{code}: {exchange_error}")
        self.code = code
        self.error_type = exchange_error


@dataclass(frozen=True)
class MalformedRow:
    """A row the venue sent that could not be parsed."""

    page: int
    index: int
    reason: str


@dataclass
class FetchResult:
    """Everything one series fetch learned, including the inconvenient parts.

    ``candles`` is in **source order with duplicates intact**. Ordering and
    deduplication are validation's decisions, and it cannot make them on data
    that has already been tidied.
    """

    candles: list[Candle]
    pages: int
    dropped_forming: int
    truncated: bool
    malformed: list[MalformedRow] = field(default_factory=list)

    @property
    def reached_cutoff(self) -> bool:
        return not self.truncated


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
    waiting.
    """
    settings = settings or get_settings()
    attempts = settings.exchange_max_retries + 1
    backoff = settings.exchange_retry_backoff_seconds

    for attempt in range(1, attempts + 1):
        try:
            return exchange.fetch_ohlcv_page(symbol, timeframe, since_ms, limit)
        except TransientExchangeError as error:
            if attempt >= attempts:
                logger.warning(
                    "ohlcv_fetch_exhausted_retries",
                    component="collector",
                    event_type="fetch_failed",
                    error_type=error.error_type,
                )
                raise OhlcvFetchError(
                    ErrorCode.MARKET_DATA_UNAVAILABLE, error.error_type
                ) from None
            delay = backoff * (2 ** (attempt - 1))
            logger.warning(
                "ohlcv_fetch_retrying",
                component="collector",
                event_type="fetch_retry",
                error_type=error.error_type,
            )
            sleep(delay)
        except RejectedExchangeError as error:
            # The request is wrong - a bad symbol, an unsupported timeframe.
            # Retrying it unchanged would only repeat the failure.
            logger.error(
                "ohlcv_fetch_rejected",
                component="collector",
                event_type="fetch_rejected",
                error_type=error.error_type,
            )
            raise OhlcvFetchError(
                ErrorCode.MARKET_DATA_REJECTED, error.error_type
            ) from None

    raise OhlcvFetchError(ErrorCode.MARKET_DATA_UNAVAILABLE, "RetriesExhausted")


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
    """Page through history and return the **closed** candles, untidied.

    Termination, in order of precedence:

    * the venue returned an empty page - there is no more data;
    * ``since`` stopped advancing - the venue is not paginating, so looping
      again would repeat the same page forever;
    * a candle at or past the cutoff was seen - the present is covered;
    * the page limit was reached - reported as ``truncated``.

    A **short page is not** a termination condition. A venue may cap page
    size below the requested limit or return a partial batch, and treating
    that as "the present has been reached" silently truncated available
    history (P2-03).
    """
    settings = settings or get_settings()
    now = now or datetime.now(tz=UTC)
    cutoff = last_closed_open_time(now, timeframe)
    cutoff_ms = to_milliseconds(cutoff)

    since_ms = to_milliseconds(since) if since is not None else None
    limit = settings.ohlcv_page_limit

    collected: list[Candle] = []
    malformed: list[MalformedRow] = []
    pages = 0
    dropped_forming = 0
    truncated = False
    reached_present = False

    while pages < settings.ohlcv_max_pages:
        rows = fetch_page(
            exchange, symbol, timeframe, since_ms, limit, settings=settings, sleep=sleep
        )
        pages += 1
        if not rows:
            break

        last_timestamp: int | None = None
        for index, row in enumerate(rows):
            try:
                candle = Candle.from_ccxt(row, symbol, timeframe)
            except RowParseError as error:
                # Recorded, not raised: one bad row must not lose the rest of
                # the page or escape as an untracked exception (P2-06).
                malformed.append(MalformedRow(page=pages, index=index, reason=str(error)))
                logger.warning(
                    "ohlcv_row_unreadable",
                    component="collector",
                    event_type="row_unreadable",
                )
                continue

            timestamp = to_milliseconds(candle.open_time)
            last_timestamp = timestamp if last_timestamp is None else max(last_timestamp, timestamp)

            if candle.open_time > cutoff:
                # Still forming, or ahead of our clock. Never stored.
                dropped_forming += 1
                reached_present = True
                continue
            if timestamp >= cutoff_ms:
                reached_present = True
            # Appended as received: duplicates and order are validation's to
            # judge, and it cannot judge what fetching has already tidied.
            collected.append(candle)

        if reached_present:
            break
        if last_timestamp is None:
            # Every row on this page was unreadable; without a timestamp
            # there is no way to advance, so stop rather than loop.
            break

        next_since = last_timestamp + 1
        if since_ms is not None and next_since <= since_ms:
            logger.warning(
                "ohlcv_pagination_stalled",
                component="collector",
                event_type="pagination_stalled",
            )
            break
        since_ms = next_since
    else:
        truncated = True
        logger.warning(
            "ohlcv_page_limit_reached",
            component="collector",
            event_type="page_limit_reached",
        )

    return FetchResult(
        candles=collected,
        pages=pages,
        dropped_forming=dropped_forming,
        truncated=truncated,
        malformed=malformed,
    )
