---
name: ccxt
description: How to use CCXT (the unified cryptocurrency exchange trading library) correctly — connecting to exchanges, loading markets, fetching tickers/OHLCV/order books, placing and managing orders, WebSocket streams, rate limits, sandbox/testnet, and the exception hierarchy. Use this skill whenever the work touches crypto exchange APIs, trading bots, market data collection, backtesting feeds, order execution, portfolio/balance queries, or any of these names — ccxt, ccxt.pro, Binance, Bybit, OKX, Kraken, Coinbase, KuCoin, Bitget, MEXC — even when the user does not say "ccxt" explicitly. Also use it when reviewing or debugging existing exchange-integration code, since most bugs in that code are the specific mistakes this skill names.
---

# CCXT

CCXT gives you one API across 100+ crypto exchanges. The value is the *unified*
layer: `fetch_ohlcv`, `create_order`, `fetch_balance` mean the same thing
everywhere, so bot logic written once runs against any venue. The cost is that
the abstraction leaks in predictable places — precision rules, pagination
limits, symbol naming, which methods an exchange actually implements. Almost
every real CCXT bug lives in one of those leaks, so this skill is organised
around them.

**Language references** — read the one matching the project:

- `references/python.md` — sync, `ccxt.async_support`, `ccxt.pro`, pandas.
- `references/javascript.md` — Node/TypeScript, ESM imports, `ccxt.pro`.

Python examples appear inline below because they read clearly in either
language; the method names are just `snake_case` in Python and `camelCase` in
JS/TS, referring to the same unified method.

## The non-negotiables

These four cause the majority of production incidents. Apply them without
being asked.

**1. Never hardcode API keys.** Read them from the environment (`.env` +
`python-dotenv`, or `process.env`). Even in a throwaway script — throwaway
scripts get committed. If you are writing an example that needs keys, write
`os.environ['BINANCE_API_KEY']`, not a placeholder string that invites
pasting a real key inline.

**2. Default to sandbox/testnet for anything that can spend money.** Call
`exchange.set_sandbox_mode(True)` (`setSandboxMode(true)`) before
`load_markets()`. When you write code that places real orders, say so plainly
in your message to the user rather than letting it slip by in a diff. Assume
live trading is *not* wanted unless the user said it is.

**3. Create API keys with the narrowest permissions and never enable
withdrawals.** A bot needs read + spot/futures trade. Withdrawal permission on
a bot key turns any key leak into a total loss. Say this once when helping
someone set up keys.

**4. `load_markets()` before anything else.** Precision rules, minimum order
sizes, and symbol mappings all live in the market metadata. Without it,
precision and limit helpers silently have nothing to work with, and the
exchange rejects orders with opaque errors.

## Getting connected

```python
import os
import ccxt

exchange = ccxt.binance({
    'apiKey': os.environ['BINANCE_API_KEY'],
    'secret': os.environ['BINANCE_SECRET'],
    'enableRateLimit': True,   # on by default; never turn it off
    'options': {'defaultType': 'spot'},  # or 'future', 'swap', 'margin'
})
exchange.set_sandbox_mode(True)
exchange.load_markets()
```

`enableRateLimit` makes CCXT sleep between calls to stay under the exchange's
published limit. Disabling it does not make you faster — it makes you banned.
If you need more throughput, batch (`fetch_tickers()` for all symbols at once)
or move to WebSockets, don't remove the limiter.

`defaultType` matters more than it looks: the same exchange ID serves spot,
margin, futures and swap markets with different symbols and different balance
structures. Set it explicitly so the code says which market it means.

**Symbols.** Unified format is `BASE/QUOTE` for spot (`BTC/USDT`) and
`BASE/QUOTE:SETTLE` for contracts (`BTC/USDT:USDT` is a USDT-margined
perpetual). Never pass an exchange-native symbol like `BTCUSDT` to a unified
method. To check something exists: `symbol in exchange.markets`.

**Capability checks.** Not every exchange implements every method. Check
`exchange.has['fetchOHLCV']` before relying on it, and prefer failing early
with a clear message over a `NotSupported` traceback deep in a loop. This is
what makes multi-exchange code portable.

## Market data

```python
ticker    = exchange.fetch_ticker('BTC/USDT')       # last, bid, ask, volume
tickers   = exchange.fetch_tickers()                # all symbols, one call
orderbook = exchange.fetch_order_book('BTC/USDT', limit=20)
trades    = exchange.fetch_trades('BTC/USDT', limit=100)
candles   = exchange.fetch_ohlcv('BTC/USDT', timeframe='1h', limit=500)
```

OHLCV rows are `[timestamp_ms, open, high, low, close, volume]`, oldest first.

**The last candle is unclosed.** It updates until its period ends. A strategy
that reads `candles[-1]` is reacting to a price that can still move, which
makes backtests and live behaviour disagree in a way that is very hard to
debug. Use `candles[-2]` for signals on closed bars, and only use `[-1]` when
you deliberately want the forming bar.

**Pagination is not automatic.** `fetch_ohlcv`, `fetch_trades` and
`fetch_my_trades` return one page — typically 500–1000 rows — no matter what
history you asked for. To backfill, loop on `since`:

```python
def fetch_all_ohlcv(exchange, symbol, timeframe, since, limit=1000):
    all_candles = []
    while True:
        batch = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
        if not batch:
            break
        all_candles += batch
        if len(batch) < limit:
            break                      # reached the present
        since = batch[-1][0] + 1       # +1ms so the last row isn't repeated
    return all_candles
```

Two details that bite: advance `since` past the last timestamp (otherwise the
loop re-fetches the same page forever), and stop on a short page rather than
spinning at the head of the data. With `enableRateLimit` on, this loop paces
itself — resist adding manual sleeps on top.

All CCXT timestamps are **milliseconds since epoch, UTC**. Convert with
`exchange.parse8601('2024-01-01T00:00:00Z')` and
`exchange.iso8601(ms)` rather than hand-rolling datetime math, so the
timezone handling matches the exchange's.

## Placing orders

```python
order = exchange.create_order(
    symbol='BTC/USDT',
    type='limit',              # or 'market'
    side='buy',
    amount=exchange.amount_to_precision('BTC/USDT', 0.0123456),
    price=exchange.price_to_precision('BTC/USDT', 42000.5),
)
```

**Always route amount and price through the precision helpers.** Exchanges
reject orders whose decimals exceed the market's precision, and the error
messages are rarely clear about why. `amount_to_precision` /
`price_to_precision` read the rules `load_markets()` fetched, which is why
that call is mandatory.

**Check the minimums too.** `exchange.markets[symbol]['limits']` gives
`amount.min` and `cost.min`. An order below the minimum notional is rejected;
computing position size from a percentage of balance produces such orders
routinely on low-balance accounts, so validate before sending.

**Market buy orders are the odd one out.** Some exchanges interpret `amount`
for a market buy as the *quote* amount (how much USDT to spend) rather than
base units. `exchange.options['createMarketBuyOrderRequiresPrice']` signals
this. When in doubt, use a limit order priced through the book — it is
predictable everywhere.

Managing what you placed:

```python
exchange.fetch_order(order_id, symbol)      # status of one
exchange.fetch_open_orders(symbol)          # everything live
exchange.cancel_order(order_id, symbol)
exchange.fetch_balance()                    # ['free'], ['used'], ['total']
```

**Order placement is not idempotent.** If `create_order` raises a
`NetworkError`, the order may well have been accepted — the response just
didn't get back to you. Blindly retrying doubles the position. Instead, pass a
`clientOrderId` in `params` so you can look the order up, or reconcile with
`fetch_open_orders` before retrying. This is the single most expensive CCXT
mistake.

## Errors: what to retry and what not to

Everything descends from `ccxt.BaseError`, splitting into two families that
call for opposite responses:

- **`NetworkError`** — `RequestTimeout`, `ExchangeNotAvailable`,
  `RateLimitExceeded`, `DDoSProtection`. Transient. Retry with exponential
  backoff (subject to the idempotency caveat above).
- **`ExchangeError`** — `AuthenticationError`, `InsufficientFunds`,
  `InvalidOrder`, `BadSymbol`, `NotSupported`. The request itself is wrong.
  Retrying unchanged just repeats the failure; fix the input or surface it.

```python
try:
    order = exchange.create_order(symbol, 'limit', 'buy', amount, price)
except ccxt.InsufficientFunds:
    logger.warning('Skipping %s: not enough balance', symbol)
except ccxt.NetworkError as e:
    logger.warning('Transient failure, will retry: %s', e)
except ccxt.ExchangeError as e:
    logger.error('Exchange rejected the order: %s', e)
```

Catch the specific subclasses you can act on differently, and let the two base
classes handle the rest. A bare `except Exception` around trading code hides
`AuthenticationError` behind a retry loop, which looks like "the bot is quiet"
rather than "the bot is broken".

## Real-time data (ccxt.pro)

Polling REST endpoints in a tight loop is the wrong shape for live trading —
it is slower, burns the rate limit, and still lags. `ccxt.pro` ships in the
same package and gives WebSocket `watch*` methods that block until new data
arrives:

```python
import asyncio
import ccxt.pro as ccxt

async def main():
    exchange = ccxt.binance()
    try:
        while True:
            candles = await exchange.watch_ohlcv('BTC/USDT', '1m')
            print(candles[-1])
    finally:
        await exchange.close()

asyncio.run(main())
```

The `watch*` methods mirror the `fetch*` ones (`watch_ticker`,
`watch_order_book`, `watch_trades`, `watch_ohlcv`) plus authenticated streams
(`watch_balance`, `watch_orders`, `watch_my_trades`, `watch_positions`).
CCXT handles reconnection internally.

**Always `await exchange.close()`** in a `finally` block, for `ccxt.pro` and
`ccxt.async_support` alike. Skipping it leaves the socket and the aiohttp
session dangling, and the process won't exit cleanly.

To run several streams at once, give each its own loop and gather them — see
`references/python.md`.

## Reviewing or debugging CCXT code

When something isn't working, check these in order before going deeper. They
account for most of it:

1. Is `load_markets()` called before the first order or precision call?
2. Is the symbol in unified format, and does it exist in `exchange.markets`?
3. Is `defaultType` right for the market being traded (spot vs swap)?
4. Are amount and price passed through the precision helpers, and above the
   minimums?
5. Is the strategy reading an unclosed final candle?
6. Does a paginating loop advance `since` and terminate on a short page?
7. Is retry logic distinguishing `NetworkError` from `ExchangeError`, and is
   order retry idempotent?
8. Is sandbox mode on when it should be — and off when the user intends live?

`exchange.verbose = True` prints the raw request and response, which resolves
"the exchange rejected it and I don't know why" faster than any amount of
reading. Turn it off before the code ships; it logs credentials in headers.
