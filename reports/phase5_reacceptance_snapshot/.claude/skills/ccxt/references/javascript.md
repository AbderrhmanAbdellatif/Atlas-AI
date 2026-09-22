# CCXT in JavaScript / TypeScript

Read this when the project is Node. Assumes the core rules in `SKILL.md`.

## Contents

- [Install and import](#install-and-import)
- [Credentials and config](#credentials-and-config)
- [Market data](#market-data)
- [Orders](#orders)
- [Errors](#errors)
- [WebSockets](#websockets)
- [TypeScript notes](#typescript-notes)

## Install and import

```bash
npm install ccxt dotenv
```

CCXT ships as ESM with bundled type definitions. In `package.json` set
`"type": "module"`, then:

```javascript
import ccxt from 'ccxt';
```

For CommonJS, `const ccxt = require('ccxt');` still works, but new code should
use ESM — the examples in CCXT's own docs assume it.

`ccxt.pro` is part of the same package: `new ccxt.pro.binance({...})`.

Method names are `camelCase` here and `snake_case` in Python; they are the
same unified methods (`fetchOHLCV`, `createOrder`, `loadMarkets`,
`amountToPrecision`, `setSandboxMode`).

## Credentials and config

```javascript
import 'dotenv/config';
import ccxt from 'ccxt';

const exchange = new ccxt.binance({
    apiKey: process.env.BINANCE_API_KEY,
    secret: process.env.BINANCE_SECRET,
    // password: process.env.OKX_PASSPHRASE,  // OKX, KuCoin, Coinbase
    enableRateLimit: true,
    timeout: 30000,
    options: { defaultType: 'spot' },
});

exchange.setSandboxMode(true);
await exchange.loadMarkets();
```

Validate the env vars exist at startup rather than letting `undefined` reach
the exchange — an unauthenticated request fails later with a message that
points at the exchange instead of at the missing variable.

Instantiating by id from config:

```javascript
const exchange = new ccxt[exchangeId](config);
```

## Market data

```javascript
const ticker    = await exchange.fetchTicker('BTC/USDT');
const orderbook = await exchange.fetchOrderBook('BTC/USDT', 20);
const candles   = await exchange.fetchOHLCV('BTC/USDT', '1h', undefined, 500);
```

`fetchOHLCV(symbol, timeframe, since, limit, params)` — `since` comes before
`limit`, so pass `undefined` when you only want the most recent candles.

Paginating backwards through history:

```javascript
async function fetchAllOHLCV (exchange, symbol, timeframe, since, limit = 1000) {
    const all = [];
    while (true) {
        const batch = await exchange.fetchOHLCV (symbol, timeframe, since, limit);
        if (!batch.length) break;
        all.push (...batch);
        if (batch.length < limit) break;      // caught up to the present
        since = batch[batch.length - 1][0] + 1;  // +1ms, don't refetch the last row
    }
    return all;
}
```

Rows are `[timestamp, open, high, low, close, volume]` with millisecond UTC
timestamps. The final row is the still-forming candle — use
`candles[candles.length - 2]` for signals on closed bars.

## Orders

```javascript
const symbol = 'BTC/USDT';
const order = await exchange.createOrder (
    symbol,
    'limit',
    'buy',
    exchange.amountToPrecision (symbol, 0.0123456),
    exchange.priceToPrecision (symbol, 42000.5),
    { clientOrderId: myId },   // makes a retry recoverable
);
```

`loadMarkets()` must have run for the precision helpers to know the rules.
Check `exchange.markets[symbol].limits.amount.min` and `.cost.min` before
sending — percentage-of-balance sizing produces sub-minimum orders regularly.

```javascript
await exchange.fetchOrder (order.id, symbol);
await exchange.fetchOpenOrders (symbol);
await exchange.cancelOrder (order.id, symbol);
const balance = await exchange.fetchBalance ();  // .free, .used, .total
```

## Errors

```javascript
try {
    await exchange.createOrder (symbol, 'limit', 'buy', amount, price);
} catch (e) {
    if (e instanceof ccxt.InsufficientFunds) {
        console.warn ('skipping, not enough balance');
    } else if (e instanceof ccxt.NetworkError) {
        // transient — back off and retry, but see the idempotency note below
    } else if (e instanceof ccxt.ExchangeError) {
        console.error ('exchange rejected the request:', e.message);
        throw e;   // retrying unchanged just repeats it
    } else {
        throw e;
    }
}
```

A `NetworkError` from `createOrder` does **not** mean the order was not
placed — the response was lost, not necessarily the request. Reconcile with
`fetchOpenOrders` or look the `clientOrderId` up before retrying, or you will
double the position.

## WebSockets

```javascript
import ccxt from 'ccxt';

const exchange = new ccxt.pro.binance ({ newUpdates: true });
try {
    while (true) {
        const candles = await exchange.watchOHLCV ('BTC/USDT', '1m');
        console.log (candles[candles.length - 1]);
    }
} finally {
    await exchange.close ();
}
```

Running several streams: start each loop *without* awaiting it, then await
something that keeps the process alive. Awaiting the first loop blocks the
rest from ever starting — a common mistake:

```javascript
async function watchLoop (exchange, symbol) {
    while (!stop) {
        try {
            const trades = await exchange.watchTrades (symbol);
            console.log (symbol, trades[trades.length - 1].price);
        } catch (e) {
            console.error (symbol, e.message);
            break;
        }
    }
}

await Promise.all (symbols.map ((s) => watchLoop (exchange, s)));
await exchange.close ();
```

`newUpdates: true` returns only deltas since the last call; the default
accumulates a cache that grows without bound in a long-running process.

Always `await exchange.close()` — Node will not exit with open sockets.

## TypeScript notes

Types ship with the package; no `@types/ccxt` needed.

```typescript
import ccxt, { Exchange, Order, Ticker, OHLCV } from 'ccxt';

const exchange: Exchange = new ccxt.binance ({ enableRateLimit: true });
const candles: OHLCV[] = await exchange.fetchOHLCV ('BTC/USDT', '1h');
```

`Exchange` is the base type, so code written against it stays portable across
venues. Note that many fields on unified structures are optional (`number |
undefined`) because not every exchange reports them — with `strictNullChecks`
you will be forced to handle that, which is the library being honest rather
than the types being wrong.
