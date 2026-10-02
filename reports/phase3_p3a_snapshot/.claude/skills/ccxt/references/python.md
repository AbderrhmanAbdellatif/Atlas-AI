# CCXT in Python

Read this when the project is Python. Assumes the core rules in `SKILL.md`.

## Contents

- [Install](#install)
- [Three flavours: sync, async, pro](#three-flavours-sync-async-pro)
- [Credentials and config](#credentials-and-config)
- [OHLCV into pandas](#ohlcv-into-pandas)
- [Running multiple streams](#running-multiple-streams)
- [Retry with backoff](#retry-with-backoff)
- [Windows notes](#windows-notes)

## Install

```bash
pip install ccxt python-dotenv
```

`ccxt.pro` (WebSockets) is bundled — there is no separate package to install
and no license key needed; it was merged into the free library.

Pin the version in `requirements.txt`. CCXT releases frequently and exchange
integrations do change between releases.

## Three flavours: sync, async, pro

| Import | Use for |
|---|---|
| `import ccxt` | Scripts, backfills, anything sequential. Blocking. |
| `import ccxt.async_support as ccxt` | REST calls you want concurrent (many symbols, many exchanges). |
| `import ccxt.pro as ccxt` | Live streaming via WebSocket. Superset of async_support. |

The method names are identical across all three; only `await` and the import
change. `ccxt.pro` also exposes every `fetch*` method, so a live bot can use
one object for both streaming and REST.

Async and pro exchanges hold an aiohttp session, so they must be closed:

```python
exchange = ccxt.binance()
try:
    ...
finally:
    await exchange.close()
```

## Credentials and config

```python
# .env  (add to .gitignore)
# BINANCE_API_KEY=...
# BINANCE_SECRET=...

import os
import ccxt
from dotenv import load_dotenv

load_dotenv()

exchange = ccxt.binance({
    'apiKey': os.environ['BINANCE_API_KEY'],
    'secret': os.environ['BINANCE_SECRET'],
    # 'password': os.environ['OKX_PASSPHRASE'],  # OKX, KuCoin, Coinbase need this
    'enableRateLimit': True,
    'timeout': 30000,
    'options': {'defaultType': 'spot'},
})
```

`os.environ[...]` rather than `os.getenv(...)` fails loudly at startup when a
key is missing, instead of sending an unauthenticated request and producing a
confusing `AuthenticationError` later.

Instantiating by exchange id from config:

```python
exchange = getattr(ccxt, exchange_id)(config)
```

## OHLCV into pandas

```python
import pandas as pd

def ohlcv_to_df(rows):
    df = pd.DataFrame(rows, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)
    return df.set_index('timestamp')
```

Keep the index timezone-aware and in UTC. Exchange data is UTC; a naive index
silently becomes local time on the next machine that runs the code, and every
resample and session filter shifts with it.

Drop the forming bar before computing signals:

```python
df = ohlcv_to_df(exchange.fetch_ohlcv('BTC/USDT', '1h', limit=500)).iloc[:-1]
```

## Running multiple streams

Each `watch_*` call is a loop of its own; run them concurrently with
`asyncio.gather` rather than interleaving them by hand.

```python
import asyncio
import ccxt.pro as ccxt

async def stream_symbol(exchange, symbol):
    while True:
        try:
            trades = await exchange.watch_trades(symbol)
            print(exchange.iso8601(exchange.milliseconds()), symbol, trades[-1]['price'])
        except Exception as e:
            print(f'{symbol} stream error: {e}')
            break

async def main():
    exchange = ccxt.binance({'newUpdates': True})
    try:
        await asyncio.gather(*(stream_symbol(exchange, s)
                               for s in ['BTC/USDT', 'ETH/USDT']))
    finally:
        await exchange.close()

asyncio.run(main())
```

`newUpdates: True` makes each `watch_trades` return only what arrived since
the last call. The default returns a growing cache, which quietly leaks memory
in a long-running bot and makes "how many new trades" hard to answer.

Deciding what an error should do to the process matters: `break` stops one
symbol's loop; `raise` inside the task propagates through `gather` and stops
everything. For a trading bot, a stream dying silently while the rest keep
running is usually the worse failure — prefer propagating and restarting the
whole supervisor.

## Retry with backoff

```python
import asyncio
import ccxt

async def with_retry(fn, attempts=5, base_delay=1.0):
    for attempt in range(attempts):
        try:
            return await fn()
        except ccxt.NetworkError as e:
            if attempt == attempts - 1:
                raise
            delay = base_delay * (2 ** attempt)
            print(f'network error ({e}), retrying in {delay:.1f}s')
            await asyncio.sleep(delay)
        except ccxt.ExchangeError:
            raise   # the request is wrong; retrying repeats the failure
```

Only wrap read calls in this freely. For `create_order`, see the idempotency
warning in `SKILL.md` — pass a `clientOrderId` and reconcile before retrying.

## Windows notes

- `asyncio.run()` on Windows uses the Proactor loop; if you see
  `RuntimeError: Event loop is closed` noise from aiohttp at shutdown, it is
  usually a missing `await exchange.close()`.
- `uvloop` is not available on Windows. `winloop` is the equivalent if you
  want the speedup; plain `asyncio` is fine for most bots.
