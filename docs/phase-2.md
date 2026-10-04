# Phase 2 — Market Data Foundation

Status: **implemented and verified** against SQLite, real PostgreSQL 16.10,
and a live public exchange.

## 1. What was delivered

| Capability (from the brief) | Where | Verified by |
|---|---|---|
| OHLCV collection | `app/collectors/ohlcv.py` | `test_ohlcv_fetch.py`, live test |
| Historical retrieval | `fetch_closed_candles` pagination | `test_pagination_*` |
| Configurable intervals | `market_timeframes`, `collection_interval_seconds` | `test_config.py` |
| Exchange and symbol metadata | `markets` table, `PublicExchange.describe_market` | `test_market_metadata_*` |
| UTC timestamps | `UtcDateTime`, `app/timeframes.py` (re-exported by `app/collectors/timeframes.py` since Phase 7 step 5B1b) | `test_timeframes.py` (39 tests) |
| Retry and timeout | `fetch_page`, `exchange_request_timeout_seconds` | `test_a_network_error_is_retried_*` |
| Rate-limit handling | `enableRateLimit=True`, never disabled | `test_the_rate_limiter_is_enabled` (live) |
| Duplicate detection | `candle_identity` unique constraint + `ON CONFLICT DO NOTHING` | `test_duplicate_candles_are_skipped_by_the_database` |
| Missing candle detection | `find_missing_intervals` | `test_a_gap_is_reported_and_never_filled` |
| Freshness checks | `check_freshness`, `series_health` | `test_a_series_beyond_tolerance_is_stale` |
| PostgreSQL persistence | `app/collectors/repository.py` | `test_market_data_postgres.py` (17 tests) |

Data-quality detection, all recorded and none repaired: duplicates, missing
intervals, invalid timestamps, unaligned timestamps, inconsistent OHLC,
negative volume, non-positive price, stale series, incomplete (forming)
candles, out-of-order rows.

## 2. Architecture decisions

### Public data only, by construction

There is no configuration field for an exchange API key, secret or
passphrase — not a disabled one, none at all. `PublicExchange` wraps a CCXT
client rather than subclassing it, so the only surface the rest of the
application can reach is market data: there is no `create_order` to call by
mistake. A live test asserts the client carries no credentials and that
`verbose` is off (it would log request headers).

### Four separated stages: fetch → validate → store → record

Fetching touches the network, validation is pure, storage is the only writer,
and every attempt is recorded in `collection_runs` with the candles pointing
back at the run that produced them. The separation is what makes validation
deterministic to test without a venue, and what will make a suspicious
number in a Phase 5 report traceable to the request that fetched it.

### Defects are recorded, never repaired

No code path fabricates a candle. A gap stays a gap and becomes a
`MISSING_INTERVAL` row; an inconsistent candle is rejected rather than
"corrected". Two severities keep the distinction usable: `REJECTED` never
reaches the store, `WARNING` is stored with the series marked imperfect. A
run that had either is `PARTIAL` — not a success and not a failure, because a
later phase must be able to tell the difference.

### The forming candle is dropped once, at the boundary

The interval containing "now" is still moving, so storing it would write a
value that is wrong immediately and make a backtest disagree with a live run.
`last_closed_open_time` defines the cutoff and `fetch_closed_candles` applies
it, rather than every later call site having to remember.

### Exact decimals, including on SQLite

Prices are `Decimal` from the CCXT boundary inwards, converted via `str` so
the value is the one the exchange printed rather than the nearest binary
float. `ExactDecimal` (in `app/database/base.py`) keeps every digit on both
engines: PostgreSQL has `NUMERIC(38,18)`, while SQLite has no
arbitrary-precision numeric type at all and silently round-trips through a C
double — `12345.6789` came back as `12345.678900000000794535`. On SQLite the
value is stored zero-padded fixed-point, which keeps lexicographic order
equal to numeric order so the `CHECK (high >= low)` constraints still mean
what they say. Without this, decimal bugs would have been invisible in the
*test* database only, which is the worst possible place for them to hide.

### Duplicate detection belongs to the database

A Python-side check cannot guarantee one row per interval: two collector
processes, a retry, and an overlapping backfill page all race. The unique
constraint does, and `ON CONFLICT DO NOTHING` reports how many rows were
actually written — which is how duplicates are *counted* rather than guessed.

### Exchange-agnostic

The exchange id is configuration. Capabilities (`fetchOHLCV`, the timeframe
list) are checked at runtime and reported clearly, because a regional venue
does not necessarily implement what its global sibling does.

## 3. Defects found while building this

Both were found by tests, not by inspection:

1. **The early-stop condition lost the newest closed candle.** The pagination
   loop compared `last_timestamp >= cutoff - interval`, which stops one page
   early, so every run would have silently missed the most recent closed
   candle. Caught by `test_pagination_stops_on_a_short_page`.
2. **A generated migration would not have run.** Autogenerate emitted an
   unqualified `Text()` inside the JSONB variant — a `NameError` the moment
   the revision executed. The same class of defect as Phase 1's, caught the
   same way: by reading the generated file rather than trusting it.

## 4. Test results (actual)

```
$ pytest                                     443 passed, 41 deselected
$ pytest -m integration                      33 passed, 1 skipped   (PostgreSQL 16.10)
$ ATLAS_ALLOW_NETWORK_TESTS=1 pytest -m network    7 passed          (live Binance public API)
$ pytest <all seven independent QA suites>   74 passed
$ ruff check .                               All checks passed!
$ pip check                                  No broken requirements found.
$ alembic upgrade head && alembic check      clean, reversible
```

**557 passing checks, 0 failures.** Coverage of `app/`: 91%.

The default suite excludes both `integration` and `network`: a suite whose
result depends on a remote venue being reachable cannot tell you whether your
code is correct.

## 5. Limitations

1. **The scheduler is not wired up.** `collection_interval_seconds` exists and
   `collect_all` is ready, but nothing calls it periodically — APScheduler
   arrives in Phase 6. Collection is currently invoked programmatically.
2. **No API endpoint exposes market data yet.** `series_health` is written and
   tested but not mounted on a route.
3. **One exchange at a time.** The schema is keyed by exchange so several can
   coexist, but `collect_all` reads a single `exchange_id`.
4. **Calendar timeframes (`1M`, `1y`) are unsupported** and rejected at
   configuration time: a month is not a fixed number of milliseconds, so the
   alignment and gap arithmetic would be quietly wrong for them.
5. **`ExactDecimal` refuses negative values on SQLite.** The padded encoding
   only orders non-negative numbers correctly. Every value stored in such a
   column here is a price or a volume, so this is a guard rather than a
   restriction — but it would need revisiting for a signed quantity.
6. **The live test uses Binance's public API by default.** It is deselected
   unless `ATLAS_ALLOW_NETWORK_TESTS=1`, and `ATLAS_TEST_EXCHANGE` overrides
   the venue.
7. **Backfill depth is bounded** by `ohlcv_max_pages` (500 pages). A deeper
   history needs that raised deliberately.
8. **No gap backfilling yet.** A detected `MISSING_INTERVAL` is recorded but
   nothing re-requests it; whether a hole is an outage or a delisting is a
   judgement for Phase 5's evaluation work.

## 6. Next step

Phase 3 — Freqtrade integration, a baseline strategy and a historical
backtest. The infrastructure it needs is now in place: Docker builds and runs
here, and a real PostgreSQL server is available for its own separate
database.
