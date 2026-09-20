"""Fetching: pagination, retries, decimals, and the forming-candle cutoff.

External API *behaviour* is exercised here through a scripted fake rather
than a live venue. That is the point of the split: these tests assert how the
collector reacts to what an exchange does — short pages, repeated rows,
timeouts, rejections — deterministically, with no dependency on a venue
being up. A separate `network`-marked test talks to a real exchange.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import ccxt
import pytest

from app.collectors.ohlcv import Candle, OhlcvFetchError, fetch_closed_candles, fetch_page
from app.collectors.timeframes import to_milliseconds
from app.config import Settings
from app.errors import ErrorCode

TIMEFRAME = "1h"
NOW = datetime(2026, 1, 2, 0, 30, tzinfo=UTC)
LAST_CLOSED = datetime(2026, 1, 1, 23, 0, tzinfo=UTC)


def row(open_time: datetime, close: float = 105.0, volume: float = 10.0) -> list[object]:
    """One CCXT OHLCV row: [ms, open, high, low, close, volume]."""
    return [to_milliseconds(open_time), 100.0, 110.0, 90.0, close, volume]


class FakeClient:
    """A scripted stand-in for a CCXT exchange client."""

    def __init__(self, pages: list[list[list[object]]] | None = None) -> None:
        self.pages = pages or []
        self.calls: list[tuple[str, str, int | None, int | None]] = []
        self.raise_on_call: list[Exception | None] = []
        self.id = "fake"
        self.has = {"fetchOHLCV": True}
        self.markets: dict[str, object] = {}
        self.timeframes = {TIMEFRAME: TIMEFRAME}

    def fetch_ohlcv(self, symbol, timeframe, since=None, limit=None):  # noqa: ANN001
        self.calls.append((symbol, timeframe, since, limit))
        if self.raise_on_call:
            error = self.raise_on_call.pop(0)
            if error is not None:
                raise error
        if not self.pages:
            return []
        return self.pages.pop(0)


class FakeExchange:
    """Minimal PublicExchange surface used by the fetch functions."""

    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.id = client.id


def settings_for(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "_env_file": None,
        "ohlcv_page_limit": 3,
        "ohlcv_max_pages": 10,
        "exchange_max_retries": 2,
        "exchange_retry_backoff_seconds": 0.0,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


# --- decimals at the boundary --------------------------------------------


def test_prices_become_exact_decimals_not_floats() -> None:
    """Decimal(str(x)), not Decimal(x): the latter keeps the binary error."""
    candle = Candle.from_ccxt(
        [to_milliseconds(LAST_CLOSED), 0.1, 0.3, 0.1, 0.2, 1.5], "BTC/USDT", TIMEFRAME
    )
    assert candle.open == Decimal("0.1")
    assert candle.close == Decimal("0.2")
    assert candle.open != Decimal(0.1)  # the float-derived value differs


def test_close_time_is_derived_from_the_timeframe() -> None:
    candle = Candle.from_ccxt(row(LAST_CLOSED), "BTC/USDT", TIMEFRAME)
    assert candle.close_time == LAST_CLOSED + timedelta(hours=1)


@pytest.mark.parametrize("bad_row", [[], [1, 2, 3], [1, 2, 3, 4, 5]])
def test_a_malformed_row_is_rejected_with_a_clear_error(bad_row: list[object]) -> None:
    with pytest.raises(ValueError, match="malformed|unreadable"):
        Candle.from_ccxt(bad_row, "BTC/USDT", TIMEFRAME)


def test_a_row_with_a_missing_price_is_rejected() -> None:
    with pytest.raises(ValueError, match="unreadable"):
        Candle.from_ccxt(
            [to_milliseconds(LAST_CLOSED), None, 1, 1, 1, 1], "BTC/USDT", TIMEFRAME
        )


# --- retries: what to retry and what not to ------------------------------


def test_a_network_error_is_retried_with_exponential_backoff() -> None:
    client = FakeClient(pages=[[row(LAST_CLOSED)]])
    client.raise_on_call = [ccxt.RequestTimeout("t"), ccxt.NetworkError("n"), None]
    delays: list[float] = []

    rows = fetch_page(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, None, 3,
        settings=settings_for(exchange_retry_backoff_seconds=1.0),
        sleep=delays.append,
    )

    assert len(rows) == 1
    assert delays == [1.0, 2.0], "backoff must double, not repeat"


def test_retries_are_bounded_and_report_a_transient_code() -> None:
    client = FakeClient()
    client.raise_on_call = [ccxt.RequestTimeout("t")] * 5

    with pytest.raises(OhlcvFetchError) as excinfo:
        fetch_page(
            FakeExchange(client), "BTC/USDT", TIMEFRAME, None, 3,
            settings=settings_for(exchange_max_retries=2), sleep=lambda _: None,
        )

    assert excinfo.value.code is ErrorCode.MARKET_DATA_UNAVAILABLE
    assert len(client.calls) == 3, "max_retries=2 means three attempts in total"


def test_an_exchange_error_is_not_retried() -> None:
    """The request itself is wrong; repeating it just repeats the failure."""
    client = FakeClient()
    client.raise_on_call = [ccxt.BadSymbol("nope")]

    with pytest.raises(OhlcvFetchError) as excinfo:
        fetch_page(
            FakeExchange(client), "BTC/USDT", TIMEFRAME, None, 3,
            settings=settings_for(), sleep=lambda _: None,
        )

    assert excinfo.value.code is ErrorCode.MARKET_DATA_REJECTED
    assert len(client.calls) == 1


def test_the_exchange_message_is_not_carried_into_the_error() -> None:
    """A venue's error string is third-party text; only the type is kept."""
    client = FakeClient()
    client.raise_on_card = None
    client.raise_on_call = [ccxt.BadSymbol("secret-ish venue detail")]

    with pytest.raises(OhlcvFetchError) as excinfo:
        fetch_page(
            FakeExchange(client), "BTC/USDT", TIMEFRAME, None, 3,
            settings=settings_for(), sleep=lambda _: None,
        )

    assert "secret-ish venue detail" not in str(excinfo.value)
    assert excinfo.value.error_type == "BadSymbol"


# --- pagination -----------------------------------------------------------


def test_pagination_stops_on_a_short_page() -> None:
    base = LAST_CLOSED - timedelta(hours=4)
    client = FakeClient(
        pages=[
            [row(base), row(base + timedelta(hours=1)), row(base + timedelta(hours=2))],
            [row(base + timedelta(hours=3))],  # short: the present is reached
        ]
    )

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW, settings=settings_for()
    )

    assert result.pages == 2
    assert len(result.candles) == 4


def test_since_advances_past_the_last_row() -> None:
    """Without the +1ms the loop re-fetches the same page forever."""
    base = LAST_CLOSED - timedelta(hours=4)
    client = FakeClient(
        pages=[
            [row(base), row(base + timedelta(hours=1)), row(base + timedelta(hours=2))],
            [row(base + timedelta(hours=3))],
        ]
    )

    fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW, settings=settings_for()
    )

    first_since = client.calls[0][2]
    second_since = client.calls[1][2]
    assert first_since == to_milliseconds(base)
    assert second_since == to_milliseconds(base + timedelta(hours=2)) + 1


def test_a_stalled_venue_does_not_loop_forever() -> None:
    """A venue that keeps returning the same full page must not hang us."""
    base = LAST_CLOSED - timedelta(hours=2)
    same_page = [row(base), row(base), row(base)]
    client = FakeClient(pages=[list(same_page) for _ in range(20)])

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW, settings=settings_for()
    )

    assert result.pages < 20


def test_the_page_limit_bounds_a_runaway_backfill() -> None:
    base = LAST_CLOSED - timedelta(hours=100)
    pages = [
        [row(base + timedelta(hours=i * 3 + j)) for j in range(3)]
        for i in range(50)
    ]
    client = FakeClient(pages=pages)

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW,
        settings=settings_for(ohlcv_max_pages=4),
    )

    assert result.pages == 4
    assert result.truncated is True


def test_an_empty_first_page_ends_the_fetch() -> None:
    client = FakeClient(pages=[[]])
    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, LAST_CLOSED, now=NOW,
        settings=settings_for(),
    )
    assert result.candles == []
    assert result.pages == 1


# --- the forming candle ---------------------------------------------------


def test_the_forming_candle_is_dropped_and_counted() -> None:
    forming = datetime(2026, 1, 2, 0, 0, tzinfo=UTC)  # contains NOW
    client = FakeClient(pages=[[row(LAST_CLOSED), row(forming)]])

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, LAST_CLOSED, now=NOW,
        settings=settings_for(),
    )

    assert [c.open_time for c in result.candles] == [LAST_CLOSED]
    assert result.dropped_forming == 1


def test_a_candle_ahead_of_the_clock_is_dropped() -> None:
    """A venue clock ahead of ours must not inject a future candle."""
    future = LAST_CLOSED + timedelta(hours=5)
    client = FakeClient(pages=[[row(future)]])

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, LAST_CLOSED, now=NOW,
        settings=settings_for(),
    )

    assert result.candles == []
    assert result.dropped_forming == 1


def test_repeated_rows_across_pages_are_collapsed_by_open_time() -> None:
    """Overlapping pages are normal; they must not duplicate candles."""
    base = LAST_CLOSED - timedelta(hours=3)
    client = FakeClient(
        pages=[
            [row(base), row(base + timedelta(hours=1)), row(base + timedelta(hours=2))],
            [row(base + timedelta(hours=2)), row(base + timedelta(hours=3))],
        ]
    )

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW, settings=settings_for()
    )

    times = [c.open_time for c in result.candles]
    assert times == sorted(times)
    assert len(times) == len(set(times)) == 4


def test_candles_come_back_sorted_even_when_the_venue_does_not_sort() -> None:
    base = LAST_CLOSED - timedelta(hours=2)
    client = FakeClient(
        pages=[[row(base + timedelta(hours=2)), row(base), row(base + timedelta(hours=1))]]
    )

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW, settings=settings_for()
    )

    times = [c.open_time for c in result.candles]
    assert times == sorted(times)
