# QA Handoff — Atlas AI Phase 2 remediation

Contract for the independent review: what changed, how to verify it, and
what it does **not** claim.

---

## 1. Scope

| Field | Value |
|---|---|
| Reviewed commit | `179476fb7bff99bd964dba917aa90118281f3b06` — **FAIL**, 9 defects |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §8 |
| Purpose | Resolve P2-01…P2-09. No new functionality. |
| Out of scope | Phase 3, live trading (permanently), authenticated exchange access |

21 independent test cases reproduced the nine findings before any code
changed. All 21 now pass, with the reviewer's test file unmodified.

## 2. Four shared root causes

The nine findings were not nine separate mistakes. Reading them together,
they reduce to four:

**A. The fetch layer was doing validation's job** (P2-03, P2-04, P2-06).
`fetch_closed_candles` deduplicated by open time, sorted the result, treated
a short page as end-of-data, and raised on the first unparseable row. Every
one of those is a *judgement*, and making them inside the fetch erased the
evidence validation needed: duplicates vanished, order was normalised, a
capped page looked like the end of history, and a bad row killed the run
before anything could be recorded. The module now fetches and reports; it
decides nothing.

**B. Assuming instead of verifying at the database boundary** (P2-01, P2-08).
`store_candles` trusted `cursor.rowcount`, which psycopg reports as `-1` for
`ON CONFLICT DO NOTHING`; that `-1` flowed into `candles_stored` and violated
a CHECK constraint, failing collections whose data was perfectly good.
`upsert_market` read and then wrote, which is not atomic. Both now let the
database be the authority — `RETURNING` for the count, `ON CONFLICT DO
UPDATE` for the write.

**C. Policy stated in prose but not enforced in one place** (P2-05, P2-07).
The status rule said "any WARNING or REJECTED makes a run PARTIAL", but the
code checked only rejections, freshness and truncation, so a recorded gap
reported a clean success. The decimal domain was enforced per dialect, so
SQLite and PostgreSQL accepted and rounded different values. Both policies
are now single functions that every path goes through.

**D. A boundary documented but not enforced** (P2-09). The wrapper claimed a
market-data-only surface while handing out the full CCXT client.

## 3. Root cause and fix, defect by defect

### P2-01 — negative PostgreSQL count failed the whole collection (High)

**Cause.** `ON CONFLICT DO NOTHING` makes psycopg report
`cursor.rowcount == -1` — "not available", not a row count. That value
became `candles_stored`, which then violated
`ck_collection_runs_stored_not_negative` on commit, so a collection failed
even when every candle was valid. Concurrency made it worse: two workers
summed to `-2` while the table correctly held two rows.

**Fix.** `_insert_ignoring_conflicts` uses `.returning(OhlcvCandle.id)` and
counts the rows the database actually returned. A driver artefact can no
longer become a business number. Verified on PostgreSQL by
`test_repeated_storage_counts_match_actual_rows`,
`test_repeated_collection_reports_database_outcomes` and
`test_concurrent_overlapping_storage_counts_match_database`, plus my own
`test_p2_01_*` cases in the integration suite.

### P2-02 — the image would not build (High)

**Cause.** `pip freeze` records what *this* machine installed and adds no
environment markers. The lock therefore told a `python:3.12-slim` image to
build `winloop`, a Windows-only package, which needs a C compiler the slim
image does not have.

**Fix.** `requirements.lock.txt` now carries markers:
`winloop ; sys_platform == "win32"`, `colorama ; sys_platform == "win32"`,
and `uvloop ; sys_platform != "win32" and sys_platform != "cygwin"` for the
Linux event loop. The file header says not to regenerate it with a bare
`pip freeze`. **Verified by building**: exit 0, `pip check` clean inside the
image, Python 3.12.14, non-root `atlas`, `uvloop` present and `winloop`
absent on Linux.

### P2-03 — a short page silently truncated history (High)

**Cause.** `len(rows) < limit` was treated as proof the present had been
reached. A venue that caps page size, or returns a partial batch, therefore
had its remaining history dropped with `truncated` still `False`.

**Fix.** Termination is now: empty page, `since` not advancing, a candle at
or past the cutoff, or the page limit (which *is* reported as `truncated`).
A short page is no longer a signal. My own test that asserted the old
behaviour has been **inverted, not deleted** — see §5.

### P2-04 — duplicate and order information was lost (High)

**Cause.** The fetch collected into a `dict` keyed by open time, so a
conflicting duplicate was silently overwritten by whichever row came last,
and then sorted the result, so an out-of-order source looked tidy.
Validation never saw either.

**Fix.** `FetchResult.candles` is the source sequence, duplicates intact.
`validate_series` judges order **before** sorting, and a conflicting
duplicate now drops *every* copy of that interval rather than picking a
winner — choosing would fabricate a fact the source did not supply.
Identical repeats remain a warning and store once.

### P2-05 — a series with a gap reported a clean success (Medium)

**Cause.** The status condition looked at rejections, freshness and
truncation, and ignored every other warning. A `MISSING_INTERVAL` was
recorded in the issue log while the run said `SUCCEEDED` — the hole was
invisible exactly where a later phase would look.

**Fix.** `_status_for` implements the documented policy in one place: any
issue at all, or truncation, means `PARTIAL`. A genuinely clean series still
reports `SUCCEEDED`, which `test_p2_05_a_clean_series_is_still_reported_clean`
pins so the policy cannot collapse into "everything is PARTIAL".

### P2-06 — an unreadable row escaped the run record (High)

**Cause.** `Candle.from_ccxt` raised `ValueError`, the handler caught only
`OhlcvFetchError` and `ExchangeNotUsableError`, so the exception escaped
`collect_series` before `finish_run` — leaving a run row that said "started"
forever and, after the caller's rollback, no record of the attempt at all.

**Fix.** Three parts. A dedicated `RowParseError`; unparseable rows are
collected into `FetchResult.malformed` and recorded as `MALFORMED_ROW`
issues rather than raised, so the rest of the page survives. `collect_series`
has a terminal-status guarantee: every exit, including an unexpected
exception, rolls back and then writes a `FAILED` run in a clean transaction,
so the failure is durable rather than discarded with the rollback. And
`collect_all` isolates each series so one failure cannot abort the pass. The
recorded detail never quotes the source row.

### P2-07 — the decimal domain differed between engines (Medium)

**Cause.** Validation happened inside the dialect branch, so each engine
decided for itself. `1.0000000000000000005` truncated on SQLite and rounded
on PostgreSQL; `NaN` raised on one and was stored on the other.

**Fix.** `ExactDecimal.validate` is a shared, dialect-independent check that
runs before any encoding, with the policy stated explicitly:

* non-finite (NaN, sNaN, ±Infinity) — **rejected**;
* more than 18 fractional digits — **rejected, not rounded**, because
  quietly discarding a caller's precision makes the stored value disagree
  with its source;
* more than 20 integer digits — **rejected**;
* negative — **rejected** (every column using this type holds a price or a
  volume, and the SQLite encoding only orders non-negative values).

Values inside the domain are preserved exactly, on both engines.

### P2-08 — market upsert was not atomic (High)

**Cause.** `SELECT` then `INSERT`. Two collectors starting together both saw
the market missing, both inserted, and one lost with a unique violation that
aborted its whole transaction.

**Fix.** `INSERT ... ON CONFLICT DO UPDATE ... RETURNING Market`, so the
database resolves the race. Two further details matter and are commented in
the code: the read is kept as a fast path *and* so that the upsert's first
action is not a row lock — locking before reading lets two collectors block
each other before either has finished reading. And the insert returns the
whole entity, so no `SELECT` is issued while holding the row's write lock.
Both were necessary to make the reviewer's barrier-synchronised concurrency
tests pass rather than deadlock.

### P2-09 — the public wrapper exposed order placement (Medium)

**Cause.** `PublicExchange.client` returned the raw CCXT object, so
`create_order` was reachable and callable. Nothing was ever called and no
credential existed, but the documented boundary was not enforced by the
interface.

**Fix.** `PublicMarketDataClient` is an allow-list proxy: attribute access
outside `PUBLIC_CLIENT_ATTRIBUTES` raises `AttributeError`, so
`getattr(client, "create_order", None)` is `None`. The proxy is read-only.
OHLCV retrieval moved to `PublicExchange.fetch_ohlcv_page`, which also
translates venue errors by retryability — so the fetch loop no longer
imports `ccxt` at all.

### Also fixed: weekly alignment in a non-UTC zone

Not numbered in the report but failing in the same suite
(`test_weekly_alignment_uses_utc_for_offset_aware_input`). `is_aligned` and
`floor_to_timeframe` read the weekday and clock fields off the value as
given, so Monday 00:00 UTC presented as `+03:00` — Monday 03:00 locally —
was judged unaligned while being exactly on a weekly boundary. Both now
normalise to UTC first.

## 4. Files changed

| File | Change |
|---|---|
| `app/collectors/ohlcv.py` | Fetch reports instead of judging: source order and duplicates preserved, `RowParseError`, `MalformedRow`, corrected pagination termination |
| `app/collectors/exchange.py` | `PublicMarketDataClient` allow-list proxy; `fetch_ohlcv_page`; `TransientExchangeError` / `RejectedExchangeError` |
| `app/collectors/validation.py` | Order judged before sorting; conflicting duplicates drop the interval |
| `app/collectors/service.py` | `_status_for` policy; malformed rows recorded; terminal-status guarantee; `collect_all` isolates a series |
| `app/collectors/repository.py` | `RETURNING`-based counts; atomic market upsert |
| `app/collectors/timeframes.py` | Alignment normalised to UTC |
| `app/database/base.py` | `ExactDecimal.validate` — one shared domain policy |
| `app/database/models.py` | `DataQualityKind.MALFORMED_ROW` (no migration: `kind` is an unconstrained `String(32)`) |
| `requirements.lock.txt` | Platform markers; header warning against bare `pip freeze` |
| `tests/unit/test_phase2_regressions.py` | **New** — 37 cases, one group per defect, plus end-to-end |
| `tests/unit/test_ohlcv_fetch.py` | Updated to the corrected contract — see §5 |
| `tests/integration/conftest.py` | `_reset` makes the PostgreSQL fixture order-independent |
| `docs/QA_HANDOFF.md` | This document |

## 5. Test expectations I changed, and why

Stated plainly because changing a test is how a fix gets faked.

`test_pagination_stops_on_a_short_page` **asserted the defect**. It encoded
`len(page) < limit` ending the fetch, which is exactly what P2-03 proved
wrong. It is renamed `test_a_short_page_does_not_end_pagination` and its
expectation inverted, with the reason recorded in the test body. Two tests
were added alongside it so the new behaviour is pinned from both sides:
pagination must still end on an empty page, and real truncation must still
report `truncated`.

`test_repeated_rows_across_pages_are_collapsed_by_open_time` and
`test_candles_come_back_sorted_even_when_the_venue_does_not_sort` asserted
that fetching deduplicates and sorts — the behaviour P2-04 identified as the
cause. Both were inverted to assert the opposite: duplicates and source
order must survive to validation. The properties they protected (one row per
interval, chronological storage) are now asserted at the layer that actually
owns them, in `test_p2_04_*`.

The remaining changes are mechanical: the fake exchange implements
`fetch_ohlcv_page`, and retry tests raise the translated error types rather
than `ccxt` exceptions.

**No independent QA test was modified.** `git status --porcelain reports/`
is clean for the reviewer's files.

## 6. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`.
Evidence: `reports/evidence/phase2_fix/` (`.log`, `.xml`, `.exit` each).

```powershell
.venv/Scripts/python.exe -m pytest                                    # default
$env:ATLAS_TEST_DATABASE_URL = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/atlas_test"
.venv/Scripts/python.exe -m pytest -m integration -rs                 # PostgreSQL 16.10
.venv/Scripts/python.exe -m pytest reports/evidence/phase2_independent/test_phase2_review.py -c pyproject.toml
$env:ATLAS_ALLOW_NETWORK_TESTS = "1"
.venv/Scripts/python.exe -m pytest -m network                         # live public exchange
.venv/Scripts/python.exe -m pytest reports/qa_tests/test_independent.py `
  reports/evidence/final/test_release_edges.py `
  reports/evidence/release/test_additional_edges.py `
  reports/evidence/release_final/test_security_review.py `
  reports/evidence/acceptance/test_logging_contract.py `
  reports/evidence/round6/test_binary_boundaries.py `
  reports/evidence/round6/test_exception_contract.py
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check
docker build -t atlas-ai:p2fix . ; docker compose up -d --build
```

| Suite | Result | exit |
|---|---|---:|
| Default project suite | **483 passed**, 41 deselected | 0 |
| PostgreSQL 16.10 integration | **33 passed, 1 skipped** (opt-in restart) | 0 |
| **Independent Phase 2 review suite, unmodified** | **42 passed, 3 skipped** (its own SQLite guards) — was 21 failing | 0 |
| Live public exchange | **7 passed** | 0 |
| Phase 1 security regression, all seven suites | **74 passed** | 0 |
| `ruff check .` | All checks passed! | 0 |
| `pip check` | No broken requirements found. | 0 |

**PASS 639. FAIL 0. BLOCKED 0.** SKIPPED 4, none counted as passing: one
opt-in PostgreSQL restart test and three SQLite guards inside the
reviewer's own suite. Coverage of `app/`: 92%.

### Docker and PostgreSQL

| Gate | Result | Evidence |
|---|---|---|
| `docker build` | **PASS**, exit 0 | `docker-build.log` |
| `pip check` inside the image | **PASS** | `pip-check-image.log` |
| Image Python / user | 3.12.14 / `atlas` (non-root) | `image-identity.log` |
| `uvloop` present, `winloop` absent on Linux | **PASS** | same |
| `docker compose up -d --build` | **PASS** | `compose-up.log` |
| Container healthcheck | **healthy** | `healthcheck.log` |
| Migrations inside the container | **3 revisions applied** | `migrations-in-container.log` |
| Readiness against containerised PostgreSQL | `status: ok` | `ready.json` |
| Compose password in container logs | **0 occurrences** | `stack.log` |
| Teardown | `docker compose down -v`, exit 0 | `compose-down.log` |

All infrastructure was disposable: the PostgreSQL cluster is
`scripts/local_postgres.py` on port 55432, and the Compose stack was removed
with its volumes. The throwaway `.env` was deleted; its password was created
for this run and is used nowhere else.

## 7. Remaining limitations

1. **The scheduler is still not wired up.** `collect_all` is ready;
   APScheduler is Phase 6.
2. **No HTTP endpoint exposes market data.** `series_health` is tested but
   not mounted.
3. **Detected gaps are not re-requested.** Recorded and left alone.
4. **One exchange per run.**
5. **`ExactDecimal` rejects negative values** — a guard for the SQLite
   encoding, not a general-purpose numeric type.
6. **Excess decimal scale is rejected, not rounded.** A caller sending 19
   decimal places gets an error, which is a deliberate policy choice and a
   behaviour change for anyone who expected silent rounding.
7. **A conflicting duplicate drops the whole interval.** Correct — neither
   value can be trusted — but it means a venue that regularly sends
   conflicting rows would produce a series full of holes. The holes are
   recorded, never filled.
8. **`PublicMarketDataClient` is an allow-list, not a sandbox.** It stops
   application code reaching order methods through the supported interface;
   it is not a defence against code that deliberately reaches for private
   attributes.
9. **CI has still never run.** Unchanged; cause undetermined,
   `.github/workflows/probe.yml` waits to discriminate it.
10. **`uvloop==0.22.1` is pinned but never installed here.** The marker
    keeps it off Windows, and the image build proves it resolves on Linux —
    but no local run exercises it.
11. Carried over from Phase 1: `/info` is unauthenticated, readiness proves
    connectivity rather than schema version, the lock file has no hashes,
    and free-text credential detection remains heuristic.

## 8. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `179476fb7bff99bd964dba917aa90118281f3b06` |
| Review SHA | `git log -1 --format=%H`; stated in the accompanying reply |

## 9. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/QA_REPORT*.md` / `.json` | All prior reviews | No |
| `reports/qa_tests/`, `reports/evidence/{final,release,release_final,acceptance,round6,round7_independent,phase2_independent}/` | Reviewer tests and evidence | No |
| `reports/evidence/{postgres-verified,docker-verified,phase2}/` | Earlier verification | No |
| `reports/evidence/phase2_fix/` | **This round's evidence** | New |

**Not merged. Phase 3 not started.** Independent verification comes first.
