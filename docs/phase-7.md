# Phase 7 - Dashboard

Phase 7 adds a read-only dashboard over the research record. Atlas AI stays a
research and simulation system: nothing in this phase places an order, holds a
credential, or changes what the scheduler does.

## Step 1 - UI foundation

`frontend/` is a Vite + React + TypeScript single-page app. Only
`frontend/src/api/http.ts` touches the network, and only with same-origin GET
requests under the approved backend prefixes. See the frontend tests for the
enforced boundaries.

## Step 2B - operational read API

Four GET endpoints, all read-only, unauthenticated behind the loopback
binding like `/info` and `/research` (docs/phase-5.md S13). The query logic is
`app/database/operations_read.py`.

**Import boundary.** The approved application imports of
`operations_read` are exactly `app.database.models` and
`app.database.identity` - the latter for `canonical_utc`, the one canonical
UTC spelling, rather than a second copy of it. The read model and
`app/api/routes/operations.py` reach no `app.scheduler`, `app.reporting` or
`app.evaluation` module, transitively, counting deferred imports; the API as a
whole still reaches no Phase 6 module (docs/phase-6.md S1.4).
`tests/unit/test_operations_read_api.py` asserts both on the real import
graph.

| Endpoint | Order | Statements per request |
|---|---|---|
| `GET /operations/attempts` | `job_attempts.id` desc | 1 |
| `GET /operations/scheduled-groups` | `scheduled_for` desc | 3 |
| `GET /research/report-summaries` | `generated_at` desc, `id` desc | 3 |
| `GET /operations/deliveries` | `deliveries.id` desc | 2 |

On PostgreSQL each request also issues `SET TRANSACTION READ ONLY` and a
`statement_timeout` before its reads. The counts do not depend on page size.

### Pages and cursors

Every list returns `{items, next_cursor, limit}`. Pagination is keyset only;
there is no offset. A cursor is opaque URL-safe base64 of
`{"v": 1, "e": <endpoint>, "k": [...]}`. A cursor that is malformed, issued by
another endpoint, of another version, or whose key has the wrong shape or type
(including a non-canonical instant) is refused with
`422 {"reason": "invalid_cursor"}`. Unknown filter values give
`invalid_filter`.

Cursor parsing is strict and never lets a hostile value reach SQL:

* the token must be URL-safe Base64 exactly as issued - only `A-Z a-z 0-9 - _`,
  no padding, a possible length, and bytes that re-encode to the same token.
  Characters the standard decoder would silently discard (`!`, `+`, `/`,
  `=`, whitespace) are refused, not stripped;
* an instant must parse, be timezone-aware, convert to UTC without leaving
  `datetime`'s range (`0001-01-01T00:00:00+23:00` is refused, not a 500),
  and be spelt exactly as `canonical_utc` spells it;
* an id must be an integer in `1..2^31-1`. The keyset id columns are
  `sa.Integer()` - signed 32-bit on PostgreSQL, which binds the cursor value
  with that type - so a larger value could never have been issued and is
  refused before the driver sees it.

A `report_id` filter must be 1-36 characters with no control character; NUL
in particular cannot be bound to PostgreSQL text and is refused as
`invalid_filter` before any query.

A refusal body is exactly `{"reason": ..., "detail": ...}` at
the top level - the four routes return it as a 422 response rather than
raising `HTTPException` (which FastAPI would wrap as `{"detail": {...}}`), and
OpenAPI documents it as `OperationsErrorView`. Existing routes keep their own
shapes.

Every invalid `limit` gives `422 {"reason": "invalid_limit"}`: zero, negative,
above the endpoint's maximum, non-integer (`abc`, `1.5`, `1e2`, empty, signed
or padded, non-ASCII digits), or repeated. The four routes parse the raw
query values themselves; there is no global validation handler, so the
existing Phase 5 and Phase 6 routes keep FastAPI's own validation responses.

### Scheduled groups are a presentation grouping, not a run identity

Atlas persists no fire-level identity: no run id, no fire correlation id.
`/operations/scheduled-groups` groups `scheduled_jobs` by **exact**
`scheduled_for` equality, because the pipeline writes one canonical UTC fire
time for every stage of a fire. `scheduled_for_key` is that value in canonical
UTC spelling. It is a presentation key only - not a persisted run id, not a
fire id, not a pipeline identity - and no endpoint accepts it as input.

Each stage's `state` reads each job's latest attempt (highest attempt number);
the first rule that matches wins:

1. no jobs - `not_scheduled`
2. any `FAILED` - `failed`
3. any `RUNNING` - `running`
4. any job with no attempt - `no_attempt`
5. any `SKIPPED` - `skipped`
6. otherwise - `succeeded`

`counts` keeps every status, so a mixed stage stays inspectable.

A group's `report_ids` come only from `SUCCEEDED` `build_report` attempts of
that group's own jobs - each job's highest such attempt, the rule the pipeline
itself uses to choose what to deliver. It is never "the newest report".

### Report summaries

Bounded fields only: identity and hash, kind, versions, `as_of`,
`generated_at`, `simulated`, `market` (from the stored comparability key),
`scope` (allowlisted `filters`), `produced_by_fire_count`,
`latest_produced_for` and a delivery rollup. The query never selects
`analysis_reports.payload` or the citation columns, and there is no
`hash_verified`: full report data and verification remain with the unchanged
`GET /research/reports/{report_id}`. A report made outside the scheduler has
`produced_by_fire_count = 0` and `latest_produced_for = null`.

### Deliveries

`state` is `confirmed` if any attempt was `CONFIRMED_SUCCESS`; otherwise the
latest attempt decides (`UNKNOWN` stays `unknown`, `FAILED` is `failed`,
`RUNNING` is `in_progress`); with no attempts it is `no_attempt`.

### Never serialised

`config_identity` (a delivery job's config names its recipient),
`logical_job_key`, both `detail` columns, `recipient_key`, report `payload`
and `cited_*`, and every serial id. The two projections that read stored JSON
are typed, closed models whose fields are the allowlist:

* `JobSubjectView` - `specification_id`, `specification_version`,
  `specification_hash`, `split_role`, `report_kind`;
* `ReportScopeView` - `specification_hash`, `split_role`, `exchange`,
  `symbol`, `timeframe`.

### Performance follow-ups (not added)

Step 2B uses existing indexes only. These are candidates, to be added in an
index-only revision once query plans or timings show they are needed:

* `scheduled_jobs (scheduled_for)` - group paging;
* `job_attempts (report_id)` - report-summary production counts;
* `analysis_reports (generated_at, id)` - report-summary order and cursor;
* optional `job_attempts (status, id)` - status-filtered attempt paging.

## Step 3B - Assets and Market Data read API

Four more GET endpoints on the operations router, read through
`app/database/market_data_read.py`. That module imports only
`app.database.models` and the shared cursor/transaction helpers in
`app.database.operations_read`; it reaches no `app.collectors`,
`app.scheduler`, `app.reporting` or `app.evaluation` module and never
imports CCXT or reads settings.

| Endpoint | Order | SELECTs per request |
|---|---|---|
| `GET /operations/market-summary` | single object | 4 |
| `GET /operations/market-series` | `exchange, symbol, timeframe` ascending | 5 (1 for an empty page) |
| `GET /operations/collection-runs` | `collection_runs.id` desc | 1 |
| `GET /operations/quality-issues` | `data_quality_issues.id` desc | 1 |

Paging, limits and refusals follow Step 2B. The market-series cursor carries
a text key `(exchange, symbol, timeframe)`. Each value - in a cursor key and
in a series filter alike, through one predicate - must be 1-64 characters
(timeframe 1-16) containing no Unicode control character (general category
`Cc`: C0 including NUL, DEL, and C1 such as U+0085 and U+009F) and no lone
surrogate (`Cs`). Printable text of any script, including characters outside
the BMP, is accepted. Integer cursors keep the 1..2^31-1 bound.

Every cursor the server issues decodes again: the length bound for a
text-key endpoint is computed from the encoder's worst case - the widest
accepted key, with every character outside the BMP spelt by JSON as a
twelve-character surrogate pair - rather than estimated. Step 2B endpoints
keep their 512-character bound.

### Terminology - what the schema can and cannot say

| Term | Source |
|---|---|
| configured series | the API process's settings: one exact-string set (below) |
| series with stored candles | distinct series in `ohlcv_candles` |
| series with collection history | distinct series in `collection_runs` |
| persisted markets | rows in `markets` (exchange, symbol; no timeframe) |
| latest collection outcome | the series' highest-id collection run |
| latest recorded issue | the series' highest-id data-quality issue |

Atlas persists no "tracked" set, no health state, no open/resolved state for
an issue and no computed coverage or gap judgement, and the API claims none
of them. `markets.active` is exposed as `active_on_exchange`: the venue's own
flag when it was read, not a tracking flag. There is no candle-price
endpoint.

### Configured series

```
CONFIGURED = frozenset(
    (settings.exchange_id, symbol, timeframe)
    for symbol in settings.market_symbols
    for timeframe in settings.market_timeframes
)
```

Exact strings: no strip, no case folding (CCXT symbols and timeframes are
case-sensitive; `1m` is a minute and `1M` a month); repeated settings
collapse. The same set gives `configured_series`, each row's `configured`
flag and the configured part of the series universe. The collector persists
the CCXT client id, which equals the configured `exchange_id` for every
exchange in the installed CCXT build - a test pins that invariant.
`configuration_source = "api_settings"`: the API process's settings are not
proof of the scheduler process's configuration.

### Outcomes and "latest"

A collection run with no `finished_at` is `unfinished`, whatever its
provisional stored `status` (the collector inserts runs as `succeeded`
before it knows the result). Otherwise the outcome is the stored status.
"Latest" means highest insertion id, for runs and for issues:
`latest_recorded_issue` is the most recently recorded issue, not
necessarily the one with the latest `detected_at`.

### Never serialised

`markets.metadata_snapshot`, `data_quality_issues.detail` and `context`,
system-event text, candle prices and volumes, every serial id and every
`collection_run_id`, and any setting beyond the three that define the
configured series. `collection_runs.source` is exposed: its only writer
leaves the literal default `ccxt` (a test pins the writer).

### Performance follow-ups (not added)

Correct with existing indexes. Candidates only if measured:

* the distinct-series scan of `ohlcv_candles` grows with candle count - a
  recursive skip-scan over the existing index needs no migration;
* `collection_runs (exchange, symbol, timeframe, id)` for the latest-run
  lookup.

## Step 4B0 - `/info` publishes an allowlist

`/info.config` used to be `Settings.safe_dump()`: every setting, with a
denylist applied. That published the raw Telegram chat id, the database
user, host, port and name, the API bind address, the scheduler's research
and report job definitions, the delivery recipient names, the LLM provider
and model - and any setting added later. The dashboard layout requests
`/info` on every page, so all of it reached the browser.

`config` is now the closed model `InfoConfig` (`app/api/routes/health.py`),
filled field by field from `Settings`:

| Group | Fields |
|---|---|
| Market data | `exchange_id`, `market_symbols`, `market_timeframes`, `collection_interval_seconds` |
| Scheduler configuration | `scheduler_enabled`, `scheduler_timezone`, `scheduler_collection_enabled`, `scheduler_pipeline_interval_seconds`, `scheduler_reconciliation_interval_seconds`, `scheduler_misfire_grace_seconds` |
| Research policy | `max_test_consultations_per_specification`, `atlas_allow_new_test_consultation` |

Nothing else is published, and a setting added later is not published
unless it is added to `InfoConfig` by name. Both models forbid extra
fields, so the OpenAPI schema enumerates exactly these. The published text
values still have URL credentials stripped, as before. The top-level
fields (`app`, `version`, `environment`, `dry_run_only`,
`live_trading_supported`) are unchanged.

These are the **API process's** settings. They do not show how a
separately deployed scheduler process is configured, or whether one runs.

`Settings.safe_dump()` itself is unchanged; it is still used for logs and
the smoke scripts, never for an HTTP response.
