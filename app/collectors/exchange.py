"""Public exchange access.

One rule governs this module: **public market data only**. No API key,
secret or passphrase is accepted, because none exists in the configuration
schema. That is not a policy to be remembered, it is the absence of a code
path - there is nothing here that could authenticate even if asked to.

Two consequences of CCXT's design shape the rest:

* The unified layer leaks at capability boundaries. A regional venue does
  not necessarily implement what its global sibling does, so capabilities
  are checked at runtime and reported clearly, rather than discovered as a
  ``NotSupported`` traceback inside a collection loop.
* ``load_markets()`` must run before anything reads market metadata.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import ccxt

from app.config import Settings, get_settings
from app.observability import get_logger

logger = get_logger(__name__)

# Capabilities this project depends on. Checked once, at construction.
REQUIRED_CAPABILITIES = ("fetchOHLCV",)


class ExchangeNotUsableError(RuntimeError):
    """The configured exchange cannot serve this project's needs."""


@dataclass(frozen=True)
class MarketInfo:
    """The subset of a venue's market metadata this project stores."""

    exchange: str
    symbol: str
    base: str
    quote: str
    market_type: str
    active: bool
    raw: dict[str, Any]


class PublicExchange:
    """A read-only wrapper over a CCXT exchange.

    Wrapping rather than subclassing keeps the surface deliberately small:
    the rest of the application can reach market data and nothing else. There
    is no ``create_order`` to call by accident, and no credential to pass.
    """

    def __init__(self, client: ccxt.Exchange, settings: Settings) -> None:
        self._client = client
        self._settings = settings
        self._markets_loaded = False

    # --- construction ----------------------------------------------------

    @classmethod
    def create(cls, settings: Settings | None = None) -> PublicExchange:
        settings = settings or get_settings()
        exchange_id = settings.exchange_id

        try:
            factory = getattr(ccxt, exchange_id)
        except AttributeError:
            raise ExchangeNotUsableError(
                f"unknown exchange id {exchange_id!r}; it is not in this CCXT build"
            ) from None

        client = factory(
            {
                # Never disabled. Turning the limiter off does not make the
                # collector faster, it makes it banned.
                "enableRateLimit": True,
                "timeout": settings.exchange_request_timeout_seconds * 1000,
                # Say which market family we mean rather than relying on the
                # venue's default: the same id serves spot, margin and swap
                # markets with different symbols.
                "options": {"defaultType": "spot"},
                # Never enabled: verbose mode prints request headers, and on
                # an authenticated client that would include credentials.
                # This client has none, but the habit is the point.
                "verbose": False,
            }
        )
        return cls(client, settings)

    # --- properties ------------------------------------------------------

    @property
    def id(self) -> str:
        return str(self._client.id)

    @property
    def client(self) -> ccxt.Exchange:
        """Escape hatch for the collector. Read-only use only."""
        return self._client

    def supports(self, capability: str) -> bool:
        return bool(self._client.has.get(capability))

    # --- lifecycle -------------------------------------------------------

    def load_markets(self, *, reload: bool = False) -> dict[str, Any]:
        """Load market metadata and verify the venue can serve us.

        Capability checks happen here, immediately after loading, so a
        misconfigured exchange fails at startup with a clear message instead
        of part-way through a backfill.
        """
        if self._markets_loaded and not reload:
            return dict(self._client.markets)

        markets = self._client.load_markets(reload)
        self._markets_loaded = True

        missing = [c for c in REQUIRED_CAPABILITIES if not self.supports(c)]
        if missing:
            raise ExchangeNotUsableError(
                f"exchange {self.id!r} does not implement {', '.join(missing)}; "
                "this project cannot collect OHLCV from it"
            )

        logger.info(
            "exchange_markets_loaded",
            component="collector",
            event_type="markets_loaded",
        )
        return dict(markets)

    def close(self) -> None:
        """Release the underlying HTTP session, if the build has one."""
        closer = getattr(self._client, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001 - shutdown must not raise
                logger.warning(
                    "exchange_close_failed", component="collector", event_type="close_failed"
                )

    def __enter__(self) -> PublicExchange:
        self.load_markets()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # --- metadata --------------------------------------------------------

    def describe_market(self, symbol: str) -> MarketInfo:
        """Metadata for one symbol, or a clear error naming the problem."""
        self.load_markets()
        market = self._client.markets.get(symbol)
        if market is None:
            raise ExchangeNotUsableError(
                f"symbol {symbol!r} is not listed on {self.id!r}; "
                "check the unified BASE/QUOTE spelling"
            )
        return MarketInfo(
            exchange=self.id,
            symbol=symbol,
            base=str(market.get("base") or ""),
            quote=str(market.get("quote") or ""),
            market_type=str(market.get("type") or "spot"),
            active=bool(market.get("active", True)),
            raw=_public_market_fields(market),
        )

    def supported_timeframes(self) -> tuple[str, ...]:
        timeframes = getattr(self._client, "timeframes", None) or {}
        return tuple(timeframes)

    def validate_series(self, symbol: str, timeframe: str) -> None:
        """Fail early when the venue cannot serve this series at all."""
        self.describe_market(symbol)
        available = self.supported_timeframes()
        if available and timeframe not in available:
            raise ExchangeNotUsableError(
                f"{self.id!r} does not offer timeframe {timeframe!r} "
                f"(offers: {', '.join(sorted(available))})"
            )


def _public_market_fields(market: dict[str, Any]) -> dict[str, Any]:
    """Keep the metadata worth auditing, drop the rest.

    The venue's raw payload can be large and carries keys this project has no
    use for. Storing an allow-listed subset keeps the audit trail meaningful
    and bounded.
    """
    keys = ("id", "symbol", "base", "quote", "type", "spot", "active", "precision", "limits")
    return {key: market[key] for key in keys if key in market}
