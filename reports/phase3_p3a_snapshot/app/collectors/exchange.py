"""Public exchange access.

One rule governs this module: **public market data only**. No API key,
secret or passphrase is accepted, because none exists in the configuration
schema. That is not a policy to remember, it is the absence of a code path.

The wrapper also limits *which operations exist*. Returning the raw CCXT
client made `create_order` reachable from application code — the object was
unauthenticated and no order was ever placed, but the documented boundary
said "market data only" and the interface did not enforce it (P2-09). So the
client is exposed through an allow-list proxy, and OHLCV retrieval goes
through a method on the wrapper rather than through the client at all.

CCXT's unified layer also leaks at capability boundaries: a regional venue
need not implement what its global sibling does. Capabilities are therefore
checked at runtime and reported clearly, not discovered as a `NotSupported`
traceback inside a collection loop.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import ccxt

from app.config import Settings, get_settings
from app.observability import get_logger

logger = get_logger(__name__)

# Capabilities this project depends on. Checked once, at load time.
REQUIRED_CAPABILITIES = ("fetchOHLCV",)

# The only client attributes reachable through the wrapper. Everything about
# placing, amending or cancelling an order is absent by construction, as is
# anything to do with balances, deposits or withdrawals.
PUBLIC_CLIENT_ATTRIBUTES = frozenset(
    {
        # identity and configuration, for assertions and diagnostics
        "id",
        "has",
        "markets",
        "symbols",
        "timeframes",
        "enableRateLimit",
        "rateLimit",
        "timeout",
        "verbose",
        # credential fields, so callers can *verify* they are unset
        "apiKey",
        "secret",
        "password",
        "uid",
        # the public market-data surface this project actually uses
        "load_markets",
        "fetch_ohlcv",
        "fetch_ticker",
        "fetch_time",
        "close",
    }
)


class ExchangeNotUsableError(RuntimeError):
    """The configured exchange cannot serve this project's needs."""


class TransientExchangeError(RuntimeError):
    """A venue failure worth retrying: timeout, unavailable, rate limited."""

    def __init__(self, error_type: str) -> None:
        super().__init__(error_type)
        self.error_type = error_type


class RejectedExchangeError(RuntimeError):
    """The request itself is wrong; retrying it unchanged repeats the failure."""

    def __init__(self, error_type: str) -> None:
        super().__init__(error_type)
        self.error_type = error_type


class PublicMarketDataClient:
    """An allow-list view of a CCXT client.

    Attribute access outside :data:`PUBLIC_CLIENT_ATTRIBUTES` raises
    ``AttributeError``, so ``create_order`` and every other trading or
    account method is not reachable — ``getattr(client, "create_order", None)``
    returns ``None`` rather than a callable. The underlying client is kept
    private; this proxy is the only handle the application gets.
    """

    __slots__ = ("_client",)

    def __init__(self, client: ccxt.Exchange) -> None:
        object.__setattr__(self, "_client", client)

    def __getattr__(self, name: str) -> Any:
        if name in PUBLIC_CLIENT_ATTRIBUTES:
            return getattr(object.__getattribute__(self, "_client"), name)
        raise AttributeError(
            f"{name!r} is not part of the public market-data surface; "
            "this project reads public data only"
        )

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("the public market-data client is read-only")

    def __dir__(self) -> list[str]:
        return sorted(PUBLIC_CLIENT_ATTRIBUTES)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<PublicMarketDataClient {object.__getattribute__(self, '_client').id}>"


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
    """A read-only wrapper over a CCXT exchange."""

    def __init__(self, client: ccxt.Exchange, settings: Settings) -> None:
        self._client = client
        self._public_view = PublicMarketDataClient(client)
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
                # venue's default: one id serves spot, margin and swap with
                # different symbols.
                "options": {"defaultType": "spot"},
                # Never enabled: verbose mode prints request headers.
                "verbose": False,
            }
        )
        return cls(client, settings)

    # --- properties ------------------------------------------------------

    @property
    def id(self) -> str:
        return str(self._client.id)

    @property
    def client(self) -> PublicMarketDataClient:
        """The allow-listed market-data view. Not the raw CCXT client."""
        return self._public_view

    def supports(self, capability: str) -> bool:
        return bool(self._client.has.get(capability))

    # --- lifecycle -------------------------------------------------------

    def load_markets(self, *, reload: bool = False) -> dict[str, Any]:
        """Load market metadata and verify the venue can serve us."""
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

    # --- the public market-data operations -------------------------------

    def fetch_ohlcv_page(
        self, symbol: str, timeframe: str, since_ms: int | None, limit: int
    ) -> list[Sequence[object]]:
        """One page of OHLCV, with venue errors translated by retryability.

        The translation happens here so the fetch loop never imports ``ccxt``
        and never sees a venue's error string: it gets an exception type that
        says whether retrying could possibly help.
        """
        try:
            rows = self._client.fetch_ohlcv(symbol, timeframe, since_ms, limit)
        except ccxt.NetworkError as error:
            raise TransientExchangeError(type(error).__name__) from None
        except ccxt.ExchangeError as error:
            raise RejectedExchangeError(type(error).__name__) from None
        return list(rows or [])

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
    use for. An allow-listed subset keeps the audit trail meaningful and
    bounded.
    """
    keys = ("id", "symbol", "base", "quote", "type", "spot", "active", "precision", "limits")
    return {key: market[key] for key in keys if key in market}
