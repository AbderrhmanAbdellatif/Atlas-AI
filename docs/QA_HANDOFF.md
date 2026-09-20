# QA Handoff — Atlas AI Phase 2 (Market Data Foundation)

This document is the contract for the independent review: what is handed
over, how to verify each claim, and — just as explicitly — what it does
**not** claim.

---

## 1. Repository verification (asked for first, done first)

| Check | Result |
|---|---|
| HEAD when this work started | `31f36b9bfa8a0441bf4569df87cb2879911a6c5a` |
| Independently tested Phase 1 commit | `29eecc3c8b8e9116c2e0c0d56caf7d9cb0f52492` |
| Commits between them | **one** — `31f36b9` |
| What `31f36b9` touched | `reports/` (198 evidence files) and `docs/QA_HANDOFF.md` |
| Implementation / test / config changes after the tested commit | **none** |
| `git rev-parse 29eecc3:app` vs `HEAD:app` | identical — `b9de9df168223021928833b4ca9fe3bdae70b316` |
| `git rev-parse 29eecc3:tests` vs `HEAD:tests` | identical — `b4c53a4e1789dc8f0df2e428d7051a1d277e7f83` |

The Phase 1 implementation this builds on **is** the code that passed
independent acceptance, byte for byte. I did not assume the latest commit had
passed QA; I checked, and the one commit after it carried no code.

Phase 1 behaviour is preserved: `git diff 29eecc3..HEAD` over `app/api`,
`app/observability.py`, `app/redaction.py` and every Phase 1 test module is
empty. Phase 2 touched Phase 1 files only additively — `settings.py` (new
fields), `models.py` (new tables), `base.py` (new `ExactDecimal`),
`errors.py` (three new codes), `migrations/env.py` (one more render rule).

Nothing merged, nothing deployed.

## 2. Files changed

**New — collectors**

| File | Responsibility |
|---|---|
| `app/collectors/timeframes.py` | Interval arithmetic: alignment, flooring, last-closed boundary, gap enumeration |
| `app/collectors/exchange.py` | `PublicExchange` — read-only CCXT wrapper, runtime capability checks |
| `app/collectors/ohlcv.py` | `Candle`, paginated fetch, retry policy, forming-candle cutoff |
| `app/collectors/validation.py` | Pure data-quality checks over candle lists |
| `app/collectors/repository.py` | Persistence, duplicate counting, run and issue recording |
| `app/collectors/service.py` | Orchestration: fetch → validate → store → record; `series_health` |

**New — schema**: `app/database/migrations/versions/446507b390b4_*.py` adds
`markets`, `ohlcv_candles`, `collection_runs`, `data_quality_issues`.

**Modified**

| File | Change |
|---|---|
| `app/config/settings.py` | Exchange, symbols, timeframes, history, retry, freshness settings — and deliberately **no** credential field |
| `app/database/models.py` | The four new tables, with CHECK and unique constraints |
| `app/database/base.py` | `ExactDecimal` — exact decimals on PostgreSQL *and* SQLite |
| `app/database/migrations/env.py` | Renders `ExactDecimal` to match its dialect behaviour |
| `app/errors.py` | `MARKET_DATA_UNAVAILABLE` / `_REJECTED` / `_INVALID` |
| `pyproject.toml` | `ccxt>=4.4,<5.0`; `network` marker; both markers off by default |
| `.env.example` | The new settings, with the no-credentials note |

**New — tests**

| File | Cases |
|---|---|
| `tests/unit/test_timeframes.py` | 39 |
| `tests/unit/test_market_data_validation.py` | 32 |
| `tests/unit/test_ohlcv_fetch.py` | 19 |
| `tests/unit/test_market_data_storage.py` | 21 |
| `tests/integration/test_market_data_postgres.py` | 17 (PostgreSQL) |
| `tests/integration/test_live_exchange.py` | 7 (live venue, opt-in) |
| `tests/integration/conftest.py` | Shared PostgreSQL fixtures, moved out of a test module |

**Docs**: `docs/phase-2.md`, this file.

## 3. Architecture decisions

Full reasoning in `docs/phase-2.md` §2. In brief:

1. **Public data only, by construction.** No credential field exists in the
   settings schema — not a disabled one, none at all. `PublicExchange` wraps
   rather than subclasses the CCXT client, so no order-placing method is
   reachable from application code.
2. **Four separated stages.** Fetch (network) → validate (pure) → store (the
   only writer) → record (auditable). That separation is what lets validation
   be tested deterministically without a venue, and what will make a
   suspicious number in a Phase 5 report traceable to the request behind it.
3. **Defects recorded, never repaired.** No code path fabricates a candle.
   `REJECTED` never reaches the store; `WARNING` is stored with the series
   marked imperfect; a run with either is `PARTIAL` — not a success and not a
   failure, because a later phase must be able to tell the difference.
4. **The forming candle is dropped once**, at the fetch boundary, rather than
   guarded at every later call site.
5. **Exact decimals everywhere** — see §5; the decision most worth reviewing.
6. **Duplicate detection is the database's job**: a unique constraint plus
   `ON CONFLICT DO NOTHING`, whose row count *is* the duplicate count. A
   Python-side check cannot guarantee it — two processes, a retry and an
   overlapping page all race.
7. **Exchange-agnostic**: the id is configuration, capabilities are checked
   at runtime, because a regional venue need not implement what its global
   sibling does.

## 4. Test commands and actual results

Environment: Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`.
Evidence: `reports/evidence/phase2/` (`.log`, `.xml`, `.exit` per suite).

```powershell
# 1. default suite - Phase 1 regression + Phase 2 unit tests
.venv/Scripts/python.exe -m pytest

# 2. PostgreSQL integration (disposable cluster)
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/atlas_test"
.venv/Scripts/python.exe -m pytest -m integration -rs

# 3. live public exchange (opt-in; needs the internet)
$env:ATLAS_ALLOW_NETWORK_TESTS = "1"
.venv/Scripts/python.exe -m pytest -m network

# 4. every independent QA suite from Phase 1, unmodified
.venv/Scripts/python.exe -m pytest reports/qa_tests/test_independent.py `
  reports/evidence/final/test_release_edges.py `
  reports/evidence/release/test_additional_edges.py `
  reports/evidence/release_final/test_security_review.py `
  reports/evidence/acceptance/test_logging_contract.py `
  reports/evidence/round6/test_binary_boundaries.py `
  reports/evidence/round6/test_exception_contract.py

# 5. lint, dependencies, migrations
.venv/Scripts/python.exe -m ruff check .
.venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m alembic check
```

| Suite | Result | exit |
|---|---|---:|
| Default (Phase 1 regression + Phase 2 unit) | **443 passed, 41 deselected** | 0 |
| PostgreSQL integration (16.10) | **33 passed, 1 skipped** (opt-in restart) | 0 |
| Live public exchange | **7 passed** | 0 |
| All seven independent QA suites, unmodified | **74 passed** | 0 |
| `ruff check .` | All checks passed! | 0 |
| `pip check` | No broken requirements found. | 0 |
| `alembic upgrade head` → `check` → `downgrade base` | clean, reversible, no drift | 0 |

**557 passing checks, 0 failures, 1 opt-in skip.** Coverage of `app/`: 91%.

Both markers are **off by default**: a suite whose result depends on a remote
venue being reachable cannot tell you whether your code is correct.

## 5. The decision most worth reviewing: `ExactDecimal`

Prices were first stored as plain `Numeric(38,18)`. On PostgreSQL that is
exact. On SQLite — which the default suite runs on — SQLAlchemy round-trips
`Numeric` through a C double, and `12345.6789` came back as
`12345.678900000000794535`.

That is not a rounding nuisance. It would mean the *test* database silently
corrupts every price while PostgreSQL stores it correctly, so any future
decimal bug would be invisible locally and appear only in production. Given
how much of this project's QA history is "SQLite hid it", that was the wrong
trade.

`ExactDecimal` stores the value as a **zero-padded fixed-point string** on
SQLite and as native `NUMERIC(38,18)` on PostgreSQL. The padding is
load-bearing: at constant width, lexicographic order equals numeric order for
non-negative values, so `CHECK (high >= low)` still means what it says on
SQLite. `test_the_database_check_constraints_still_order_correctly` pins
that, and `render_item` in `migrations/env.py` makes the migration emit the
same dialect variant — otherwise a migrated SQLite database would get NUMERIC
affinity and coerce the strings back into floats.

Reviewer note: this is the one place where the test engine differs from
production by design. The PostgreSQL suite asserts the native guarantee
independently (`test_eighteen_decimal_places_survive_the_round_trip`).

## 6. Defects found and fixed during Phase 2

Both found by tests, not inspection; each now has a regression test.

1. **Pagination lost the newest closed candle.** The early-stop compared
   `last_timestamp >= cutoff - interval`, which stops one page early — every
   run would have silently missed the most recent closed candle.
2. **The generated migration would not have run.** Autogenerate emitted an
   unqualified `Text()` inside the JSONB variant, a `NameError` on execution.
   Same class as Phase 1's, caught the same way: by reading the generated
   file instead of trusting it.

## 7. Independent QA instructions

1. **Confirm the baseline.** `git log --oneline 29eecc3..<review SHA>` and
   `git diff --stat 29eecc3..<review SHA> -- app tests`; Phase 1 modules
   should show only the additive changes in §2.
2. **Run the five command groups in §4.** Each should match the table.
3. **Check the safety invariants.**
   - `grep -rin "api_key\|apikey\|secret\|passphrase" app/config/settings.py app/collectors/`
     should find no exchange-credential field.
   - `grep -rn "create_order\|createOrder\|withdraw" app/` should find
     nothing.
   - `/info` should still report `dry_run_only: true` and
     `live_trading_supported: false`.
4. **Probe "never fabricate".** Feed a series with a hole to
   `validate_series`; the accepted list must be shorter, not padded.
   `grep -rn "interpolat\|fillna\|ffill\|fabricat" app/collectors/` should
   find only comments forbidding it.
5. **Probe the decimals.** Store `Decimal("0.1")` ten times and sum the
   stored values; it must be exactly `Decimal("1.0")` on both engines.
6. **Probe the forming candle.** Call `fetch_closed_candles` with a `now`
   mid-interval; nothing newer than `last_closed_open_time` may come back.
7. **Attack the retry policy.** `ccxt.NetworkError` must retry with doubling
   backoff; `ccxt.ExchangeError` must not retry at all.
8. **Attack duplicate detection at the database.** Insert the same
   `(exchange, symbol, timeframe, open_time)` twice by raw SQL; the second
   must fail on the constraint, not on application logic.

## 8. Remaining limitations

Full list in `docs/phase-2.md` §5. The load-bearing ones:

1. **The scheduler is not wired up.** `collect_all` is ready and
   `collection_interval_seconds` exists, but nothing calls it periodically —
   APScheduler is Phase 6. Collection is invoked programmatically today.
2. **No HTTP endpoint exposes market data.** `series_health` is written and
   tested but not mounted on a route.
3. **One exchange per run.** The schema supports several; `collect_all` reads
   a single `exchange_id`.
4. **Calendar timeframes (`1M`, `1y`) are rejected** at configuration time,
   because a month is not a fixed number of milliseconds and the alignment
   arithmetic would be quietly wrong.
5. **`ExactDecimal` refuses negative values on SQLite** — a guard, since
   every column using it holds a price or volume, but it would need
   revisiting for a signed quantity.
6. **Detected gaps are not re-requested.** A `MISSING_INTERVAL` is recorded
   and left alone; whether a hole is an outage or a delisting is Phase 5 work.
7. **Backfill depth is bounded** by `ohlcv_max_pages` (500 pages).
8. **The live test targets Binance's public API** by default, opt-in only,
   overridable with `ATLAS_TEST_EXCHANGE`. It is the one test whose result
   depends on a third party.
9. **CI has still never run** — unchanged from Phase 1, cause undetermined;
   `.github/workflows/probe.yml` is waiting to discriminate it.
10. Carried over from Phase 1: `/info` is unauthenticated, readiness proves
    connectivity rather than schema version, the lock file has no hashes, and
    free-text credential detection remains heuristic.

## 9. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `31f36b9bfa8a0441bf4569df87cb2879911a6c5a` |
| Phase 1 baseline | `29eecc3c8b8e9116c2e0c0d56caf7d9cb0f52492` |
| Review SHA | `git log -1 --format=%H`; stated in the accompanying reply |

## 10. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/QA_REPORT*.md` / `.json` | Phase 1 reviews, rounds 1–6 | No |
| `reports/qa_tests/`, `evidence/final/`, `release/`, `release_final/`, `acceptance/`, `round6/`, `round7_independent/` | Reviewer tests and evidence | No |
| `reports/evidence/postgres-verified/`, `docker-verified/` | Phase 1 infrastructure verification | No |
| `reports/evidence/phase2/` | **This phase's evidence** | New |

**Not merged. Phase 3 not started.** Independent verification comes first.
