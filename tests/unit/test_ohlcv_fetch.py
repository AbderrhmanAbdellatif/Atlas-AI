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

import pytest

from app.collectors.exchange import RejectedExchangeError, TransientExchangeError
from app.collectors.ohlcv import (
    Candle,
    OhlcvFetchError,
    RowParseError,
    fetch_closed_candles,
    fetch_page,
)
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
    """Minimal PublicExchange surface used by the fetch functions.

    Implements ``fetch_ohlcv_page`` because that is the boundary now: the
    wrapper translates venue errors by retryability, so the fetch loop never
    sees a ccxt exception and never imports ccxt.
    """

    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.id = client.id

    def fetch_ohlcv_page(self, symbol, timeframe, since_ms, limit):  # noqa: ANN001
        return self.client.fetch_ohlcv(symbol, timeframe, since_ms, limit)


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
def test_a_short_row_is_rejected_with_a_clear_reason(bad_row: list[object]) -> None:
    with pytest.raises(RowParseError, match="fields"):
        Candle.from_ccxt(bad_row, "BTC/USDT", TIMEFRAME)


def test_a_row_with_a_missing_price_is_rejected() -> None:
    with pytest.raises(RowParseError, match="unreadable field"):
        Candle.from_ccxt(
            [to_milliseconds(LAST_CLOSED), None, 1, 1, 1, 1], "BTC/USDT", TIMEFRAME
        )


def test_the_parse_error_does_not_quote_the_source_row() -> None:
    """An external payload has no place in an exception that may be logged."""
    with pytest.raises(RowParseError) as excinfo:
        Candle.from_ccxt(
            [to_milliseconds(LAST_CLOSED), "sentinel-value", 1, 1, 1, 1],
            "BTC/USDT",
            TIMEFRAME,
        )
    assert "sentinel-value" not in str(excinfo.value)


def test_a_malformed_row_is_collected_not_raised_out_of_the_fetch() -> None:
    """One unreadable row must not lose the rest of the page (P2-06)."""
    good = row(LAST_CLOSED)
    bad = [to_milliseconds(LAST_CLOSED - timedelta(hours=1)), "nope", 1, 1, 1, 1]
    client = FakeClient(pages=[[bad, good]])

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, LAST_CLOSED - timedelta(hours=2),
        now=NOW, settings=settings_for(),
    )

    assert [c.open_time for c in result.candles] == [LAST_CLOSED]
    assert len(result.malformed) == 1
    assert result.malformed[0].index == 0
    assert "nope" not in result.malformed[0].reason


# --- retries: what to retry and what not to ------------------------------


def test_a_network_error_is_retried_with_exponential_backoff() -> None:
    client = FakeClient(pages=[[row(LAST_CLOSED)]])
    client.raise_on_call = [
        TransientExchangeError("RequestTimeout"),
        TransientExchangeError("NetworkError"),
        None,
    ]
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
    client.raise_on_call = [TransientExchangeError("RequestTimeout")] * 5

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
    client.raise_on_call = [RejectedExchangeError("BadSymbol")]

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
    client.raise_on_call = [RejectedExchangeError("BadSymbol")]

    with pytest.raises(OhlcvFetchError) as excinfo:
        fetch_page(
            FakeExchange(client), "BTC/USDT", TIMEFRAME, None, 3,
            settings=settings_for(), sleep=lambda _: None,
        )

    assert "secret-ish venue detail" not in str(excinfo.value)
    assert excinfo.value.error_type == "BadSymbol"


# --- pagination -----------------------------------------------------------


def test_a_short_page_does_not_end_pagination() -> None:
    """A short page is not proof the present has been reached.

    This test previously asserted the opposite - that `len(page) < limit`
    ends the fetch - and that assertion encoded the defect P2-03 reported: a
    venue that caps page size, or returns a partial batch, had its remaining
    history silently dropped with `truncated` still False. The expectation is
    inverted here deliberately, not relaxed: the loop must keep asking until
    the cutoff is covered, the venue returns nothing, or it stops advancing.
    """
    base = LAST_CLOSED - timedelta(hours=4)
    client = FakeClient(
        pages=[
            # Two rows against a limit of three: short, but more remains.
            [row(base), row(base + timedelta(hours=1))],
            [row(base + timedelta(hours=2)), row(base + timedelta(hours=3))],
            [row(base + timedelta(hours=4))],
        ]
    )

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW, settings=settings_for()
    )

    assert [c.open_time for c in result.candles] == [
        base + timedelta(hours=h) for h in range(5)
    ]
    assert result.truncated is False


def test_pagination_ends_when_the_venue_returns_nothing() -> None:
    """The honest end-of-data signal, as opposed to a short page."""
    base = LAST_CLOSED - timedelta(hours=3)
    client = FakeClient(pages=[[row(base), row(base + timedelta(hours=1))], []])

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW, settings=settings_for()
    )

    assert len(result.candles) == 2
    assert result.pages == 2


def test_since_advances_past_the_last_row() -> None:
    """Without the +1ms the loop re-fetches the same page forever."""
    base = LAST_CLOSED - timedelta(hours=4)
    client = FakeClient(
        pages=[
            [row(base), row(base + timedelta(hours=1)), row(base + timedelta(hours=2))],
            [row(base + timedelta(hours=3)), row(base + timedelta(hours=4))],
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
    base = LAST_CLOSED - timedelta(hours=1000)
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


def test_repeated_rows_across_pages_are_preserved_for_validation() -> None:
    """Overlapping pages are normal, and the overlap is *not* hidden here.

    Fetching used to deduplicate, which erased the source's own duplicates
    before validation could rule on them (P2-04). The rows now arrive as
    sent; collapsing them is validation's decision.
    """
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
    assert times.count(base + timedelta(hours=2)) == 2, "the duplicate must survive"
    assert len(times) == 5


def test_candles_come_back_in_source_order_not_sorted() -> None:
    """Order is reported, not repaired.

    Sorting inside the fetch hid a venue returning unordered rows, so the
    OUT_OF_ORDER warning could never fire (P2-04). Validation sorts after it
    has recorded what it saw.
    """
    base = LAST_CLOSED - timedelta(hours=2)
    client = FakeClient(
        pages=[[row(base + timedelta(hours=2)), row(base), row(base + timedelta(hours=1))]]
    )

    result = fetch_closed_candles(
        FakeExchange(client), "BTC/USDT", TIMEFRAME, base, now=NOW, settings=settings_for()
    )

    times = [c.open_time for c in result.candles]
    assert times != sorted(times), "the source order must reach validation"
    assert set(times) == {base + timedelta(hours=h) for h in range(3)}
