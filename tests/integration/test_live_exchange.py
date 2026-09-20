"""A real, public exchange — deselected by default.

Marked ``network`` and off unless ``ATLAS_ALLOW_NETWORK_TESTS=1``. Keeping it
separate is the point: a test that needs a venue to be reachable fails for
reasons that have nothing to do with this code, and mixing that into the
default suite makes every run's result ambiguous.

Public endpoints only. No credential is configured, passed, or possible —
there is no field for one in the settings schema.

    ATLAS_ALLOW_NETWORK_TESTS=1 pytest -m network
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.collectors.exchange import PublicExchange
from app.collectors.ohlcv import fetch_closed_candles
from app.collectors.timeframes import last_closed_open_time
from app.collectors.validation import validate_series
from app.config import Settings

pytestmark = pytest.mark.network

TIMEFRAME = "1h"


@pytest.fixture(scope="module")
def live_settings() -> Settings:
    if os.getenv("ATLAS_ALLOW_NETWORK_TESTS") != "1":
        pytest.skip("set ATLAS_ALLOW_NETWORK_TESTS=1 to reach a real exchange")
    return Settings(
        _env_file=None,
        exchange_id=os.getenv("ATLAS_TEST_EXCHANGE", "binance"),
        market_symbols=("BTC/USDT",),
        market_timeframes=(TIMEFRAME,),
        ohlcv_page_limit=100,
        ohlcv_max_pages=3,
    )


@pytest.fixture(scope="module")
def live_exchange(live_settings: Settings):  # noqa: ANN201
    exchange = PublicExchange.create(live_settings)
    try:
        exchange.load_markets()
    except Exception as error:  # noqa: BLE001 - the venue may simply be unreachable
        exchange.close()
        pytest.skip(f"exchange unreachable: {type(error).__name__}")
    yield exchange
    exchange.close()


def test_the_client_carries_no_credentials(live_exchange: PublicExchange) -> None:
    """The safety property, asserted against a live client."""
    client = live_exchange.client
    assert not getattr(client, "apiKey", None)
    assert not getattr(client, "secret", None)
    assert not getattr(client, "password", None)
    assert client.verbose is False, "verbose logs request headers"


def test_the_rate_limiter_is_enabled(live_exchange: PublicExchange) -> None:
    """Disabling it does not make the collector faster, only banned."""
    assert live_exchange.client.enableRateLimit is True


def test_the_venue_supports_what_this_project_needs(live_exchange: PublicExchange) -> None:
    assert live_exchange.supports("fetchOHLCV")
    assert TIMEFRAME in live_exchange.supported_timeframes()


def test_market_metadata_is_readable(live_exchange: PublicExchange) -> None:
    info = live_exchange.describe_market("BTC/USDT")
    assert info.base == "BTC"
    assert info.quote == "USDT"
    assert "precision" in info.raw


def test_an_unlisted_symbol_fails_with_a_clear_message(
    live_exchange: PublicExchange,
) -> None:
    from app.collectors.exchange import ExchangeNotUsableError

    with pytest.raises(ExchangeNotUsableError, match="not listed"):
        live_exchange.describe_market("NOTACOIN/USDT")


def test_real_candles_pass_the_same_validation_as_synthetic_ones(
    live_exchange: PublicExchange, live_settings: Settings
) -> None:
    """The end-to-end check: real venue data must satisfy our own rules."""
    now = datetime.now(tz=UTC)
    since = now - timedelta(hours=48)

    result = fetch_closed_candles(
        live_exchange, "BTC/USDT", TIMEFRAME, since, now=now, settings=live_settings
    )

    assert result.candles, "the venue returned no candles for the last 48 hours"

    report = validate_series(result.candles, TIMEFRAME, now=now)
    assert report.rejected_count == 0, [i.detail for i in report.issues if i.rejects]

    for stored in report.accepted:
        assert stored.open > 0 and stored.close > 0
        assert stored.high >= stored.low
        assert stored.volume >= 0
        assert isinstance(stored.open, Decimal)
        assert stored.open_time.tzinfo is not None


def test_no_forming_candle_comes_back(
    live_exchange: PublicExchange, live_settings: Settings
) -> None:
    """The live boundary check: nothing newer than the last closed interval."""
    now = datetime.now(tz=UTC)
    result = fetch_closed_candles(
        live_exchange, "BTC/USDT", TIMEFRAME, now - timedelta(hours=6),
        now=now, settings=live_settings,
    )
    cutoff = last_closed_open_time(now, TIMEFRAME)
    assert result.candles
    assert max(c.open_time for c in result.candles) <= cutoff
