# Phase 7 - Dashboard

Phase 7 adds a dashboard over the research record. Almost every surface is a
read-only operational view. Phase 7 adds exactly one controlled mutation,
`POST /actions/research-runs`, which only persists a request for a simulation
research run; the separate scheduler process executes accepted requests
(Step 5B2 adds that consumer to it). Atlas AI stays a research and simulation
system: nothing in this phase places an order, holds a credential, or adds a
live trading capability.

## Step 1 - UI foundation

`frontend/` is a Vite + React + TypeScript single-page app. Only
`frontend/src/api/http.ts` touches the network, with same-origin requests under
the approved backend prefixes. Its GET reader is the one centralised read path.
Since Step 5C it also holds exactly one POST primitive, hard-bound to
`/actions/research-runs`; there is no generic write primitive and no PUT, PATCH
or DELETE. See the frontend tests for the enforced boundaries.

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

## Step 5B1a - manual research: persistence and reads (no mutation)

The foundation for a manual simulation research run (design: Step 5A.1). The
API is still entirely GET: nothing in this step creates a request, and
nothing executes one. The submission route is step 5B1b; the scheduler-side
consumer is step 5B2.

### `research_run_requests` (revision `a523b4d673a9`)

| Column | Type | Rule |
|---|---|---|
| `id` | integer PK | internal, never served |
| `run_request_id` | varchar(36) | unique (`research_run_request_identity`); the public identity |
| `idempotency_key` | varchar(64) | unique (`research_run_request_idempotency`); CHECK length 16-64 |
| `request_fingerprint` | varchar(64) | CHECK length 64 (SHA-256 of the canonical body) |
| `specification_id`, `specification_version` | varchar(36), integer | CHECK version >= 1; composite FK to `strategy_specifications (specification_id, version)`, `RESTRICT` |
| `split_role` | varchar(16) | CHECK `development` / `validation` |
| `requested_at` | timestamptz | server-recorded; the manual job's `scheduled_for` |
| `logical_job_key` | varchar(64) | unique (`research_run_request_job`); CHECK length 64 |
| `created_at` | timestamptz | |

Index `ix_research_run_requests_subject (specification_id,
specification_version, split_role, id)` serves the later duplicate check.
There is no status, claim flag, outcome, error or payload column, and no
foreign key to `scheduled_jobs` (the job does not exist until it is claimed).

**Append-only**: the ORM guard (`_reject_mutation`) and, on PostgreSQL, the
trigger `research_run_requests_immutable` calling
`atlas_reject_run_request_mutation()` refuse every UPDATE and DELETE with
`restrict_violation`. The downgrade removes the trigger, the function, the
index and the table.

### Manual identity

`app.database.identity.manual_research_identity` computes, from server-owned
values only, the manual job's identity:

* config `{"run_request_id", "specification_id", "specification_version",
  "split_role", "trigger": "manual"}` - canonical JSON as for every job;
* `scheduled_for` = `requested_at` in UTC;
* `logical_job_key` = the existing `logical_job_key(job_type="run_research", ...)`.

`run_request_id` makes the identity unique by construction. Scheduled
configurations never carry `trigger`, so no historical identity changes.

### Reads

| Route | Order and cursor | Queries |
|---|---|---|
| `GET /research/specifications` | `created_at DESC, id DESC`; cursor `("instant","int")` | 1 |
| `GET /operations/research-requests` | `requested_at DESC, id DESC`; cursor `("instant","int")` | 2 |

Specifications: accepted rows only, serving `specification_id`,
`specification_version`, `timeframe`, `symbols`, `created_at`. Never the
document, name, declared version, validation issues, provenance, hash or ids.

Requests serve `run_request_id`, `requested_at`, the subject, `status` and
`job_attempt_id` (the attempt's public UUID string; the serial id is never
served). No idempotency key, fingerprint, job key, correlation id, detail or
evaluation id - there is no typed path from an attempt to its evaluation.

**Status is derived** from the job the request became (joined by
`logical_job_key`): no `scheduled_jobs` row - `queued`; a job without an
attempt - `running` (unreachable: claim and attempt commit together; reported
active on purpose); otherwise the latest attempt by highest `attempt`:
RUNNING - `running`, SUCCEEDED / SKIPPED / FAILED - `succeeded` / `skipped` /
`failed`.

### Changes to the Step 2B reads

* `GET /operations/attempts` adds `trigger` (`scheduled` / `manual`) and
  `run_request_id`, from a LEFT JOIN on `research_run_requests.logical_job_key`.
  Still one query; historical jobs read `scheduled`.
* `GET /operations/scheduled-groups` excludes manual jobs with `NOT EXISTS
  (SELECT 1 FROM research_run_requests r WHERE r.logical_job_key =
  scheduled_jobs.logical_job_key)` in the keys query and in the page's job and
  report queries. A manual-only instant is never a group; still three queries.

Neither change parses or matches `config_identity`.

### Settings

`RESEARCH_RUN_MAX_ACTIVE` (default 5, 1-100): queued plus running manual
requests. Declared now, read by the step 5B1b submission route. Not published
by `/info`.

## Step 5B1b - submitting a manual research run (the one mutation)

`POST /actions/research-runs` records one `research_run_requests` row and
returns. It executes nothing - no job, attempt, evaluation, report or delivery
is created. The scheduler process will execute recorded requests (step 5B2).
This is the only non-GET operation in the application; `/research` and
`/operations` stay GET-only, and a test fails if a second mutation appears
anywhere.

### Import boundary

* **The action** (`app/api/routes/actions.py`, `app/database/manual_research_write.py`)
  reaches only API plumbing, configuration, persistence, error and logging
  helpers and the neutral `app.timeframes` - no `app.collectors`,
  `app.scheduler`, `app.reporting`, `app.research`, `app.evaluation`,
  `app.backtest`, `app.tracking` or `app.strategies` module.
* **The whole API process** (`import app.api.app`, `create_app`) loads no
  `app.collectors` module, no `ccxt`, and nothing from `app.scheduler`,
  `app.reporting` or `app.research`. It does load `app.evaluation`,
  `app.backtest`, `app.strategies` and `app.tracking`, as it has since Phase 5,
  for the read-only `/research` routes.

Both are pinned twice in `tests/unit/test_import_boundary.py`: statically, and
at runtime in a fresh interpreter that reads `sys.modules` - the second one
performs a real accepted submission. The runtime check exists because the
static graph does not see package `__init__` side effects (P7S5B1B-01).

**Timeframes are neutral.** The pure timeframe vocabulary and arithmetic live
in `app/timeframes.py` (standard library only). `Settings` validates
`MARKET_TIMEFRAMES` with it, and so do the research, evaluation, backtest and
strategy modules. Previously they imported `app.collectors.timeframes`, and
executing `app/collectors/__init__.py` loaded the exchange client and `ccxt`
into every API process. `app.collectors.timeframes` remains as a re-export of
the same objects for the collectors' own code.

### Request

* Body, closed and strict: `{specification_id: 1-36 printable chars,
  specification_version: integer 1-2147483647, split_role: "development" |
  "validation"}`. Anything else - including `scheduled_for`, `dry_run`,
  `live_trading`, a callable, recipient, TEST authorisation, budget, any job,
  request, report or evaluation identity, or `trigger` - is `422 invalid_request`.
  No validation message is returned, so nothing sent is echoed.
* `Content-Type: application/json`, optionally `; charset=utf-8` (case and
  quoting tolerant). Any other media type, parameter or charset, or none:
  `415 unsupported_media_type`.
* At most 4096 bytes, refused while reading: `413 request_too_large`.
* Strict JSON: UTF-8, no duplicate keys, no `NaN`/`Infinity`, an object.
* `Idempotency-Key`: exactly one header matching `^[A-Za-z0-9_-]{16,64}$`
  (a `crypto.randomUUID()` is valid), else `422 invalid_idempotency_key`.

### Local trust boundary (not authentication)

* `Host` must be `localhost`, `127.0.0.1` or `[::1]`, optionally with a port
  1-65535 without a leading zero; anything else is `403 host_not_allowed`.
* A present `Origin` must be exactly `http://` + that same host and port; a
  foreign host, port or scheme, `null` or a malformed value is
  `403 origin_not_allowed`, as is `Sec-Fetch-Site: cross-site`. An absent
  `Origin` (a local non-browser client) is allowed.
* These checks come first, so a foreign caller learns nothing else.

The request-logging middleware now reads the path from the ASGI scope rather
than `request.url`, which parsed `Host` and raised on a malformed one (`[::1`)
before any route could refuse it.

### Transaction (`app/database/manual_research_write.py`)

One short transaction. On PostgreSQL: `SET LOCAL lock_timeout` and
`statement_timeout` (5 s each), then the global
`pg_advisory_xact_lock(SUBMIT_LOCK_KEY)` - global because the active cap spans
every subject. Then:

1. look up the `Idempotency-Key`: same body fingerprint - replay (`200`, current
   derived status); different - `409 idempotency_key_reused`;
2. for a new key only, `RESEARCH_RUN_REQUESTS_ENABLED` (default `false`) -
   `403 actions_disabled`;
3. the specification: absent - `422 unknown_specification`; not accepted -
   `422 specification_not_runnable`;
4. an active (queued or running) request for the same subject -
   `409 run_already_pending` with that request's `run_request_id`;
5. active requests >= `RESEARCH_RUN_MAX_ACTIVE` - `409 queue_full`;
6. server-generated `run_request_id` (UUID4) and `requested_at`, the trusted
   manual identity, one INSERT, COMMIT - `202` with status `queued`.

The fingerprint is SHA-256 of the canonical `{specification_id,
specification_version, split_role}`; the idempotency key is in neither the
fingerprint, the manual config nor the job key. "Active" is one SQL predicate,
`active_request_condition()`, the twin of the read model's
`run_request_status` (a test holds them equal).

A database failure before commit rolls back and returns
`503 {"detail": "dependency unavailable", "request_id"}` for an unavailable
database or an expired lock wait; any other error is the existing sanitised
500. Neither carries driver text.

### Statement budget (PostgreSQL, measured by test)

| Path | SELECT (incl. lock) | INSERT | SET LOCAL | Commit | Rollback |
|---|---|---|---|---|---|
| new, accepted | 5 | 1 | 2 | 1 | 0 |
| replay | 3 | 0 | 2 | 0 | 1 |
| duplicate subject | 4 | 0 | 2 | 0 | 1 |
| queue full | 5 | 0 | 2 | 0 | 1 |
| new while disabled | 2 | 0 | 2 | 0 | 1 |

The active count scans `research_run_requests` with two correlated
existence checks on unique keys; it grows with the number of requests ever
recorded. No index can follow a status that lives in another table; if it is
ever measured to matter, the scan can be bounded by `requested_at` once
step 5B2 defines how long a request may stay active.

### Settings

`RESEARCH_RUN_REQUESTS_ENABLED` (default `false`) gates new submissions only;
replays and the future consumer are unaffected. Not published by `/info`.

## Step 5B2 - the manual research consumer (scheduler process)

```
POST /actions/research-runs -> research_run_requests -> scheduler consumer
  -> run_research_job (accepted runner) -> scheduled_jobs / job_attempts -> evaluation
```

The API still executes nothing. Only the scheduler process
(`python -m app.scheduler.service`) consumes requests, through
`app/scheduler/manual_research.py`; no `app.api` or `app.database` module
imports it. No migration, no new column: a request's status stays derived
(Step 5B1a), and `research_run_requests` is never written by the consumer.

### One tick

Registered in the existing service as `atlas.manual-research`:
`IntervalTrigger(seconds=SCHEDULER_MANUAL_RESEARCH_POLL_SECONDS)` (default
30, 5-3600, scheduler-only, not in `/info`), on the same executor and job
defaults as the pipeline (`max_instances=1`, `coalesce=True`). It exists only
when the scheduler service runs: with `SCHEDULER_ENABLED=false` the service
idles and nothing drains.

Each invocation:

1. takes the **consumer lock** - `job_lock(engine, "atlas.scheduler.manual-research-consumer.v1")`,
   a dedicated session-level advisory lock; if another consumer holds it the
   tick is a no-op;
2. selects the oldest unclaimed request, in a short read:
   `NOT EXISTS (scheduled_jobs with the same logical_job_key)`,
   `ORDER BY requested_at, id LIMIT 1`; none - a no-op;
3. builds a `ManualResearchJob` from that row only, recomputing
   `manual_research_identity` and requiring the stored `logical_job_key`; a
   mismatch runs nothing and is logged by `run_request_id`;
4. calls the accepted `run_research_job` with `scheduled_for` = the request's
   recorded `requested_at` - the runner takes its per-job lock, claims, records
   the RUNNING attempt, evaluates, closes;
5. releases the consumer lock.

Lock order is always consumer lock, then the runner's per-job lock. The
consumer lock is held from before selection until the runner returns, so two
scheduler processes can never both select a request: without it, a consumer
arriving after the winner closed its attempt would find the per-job lock free
and the claim made, and the runner would record **attempt 2**. The three lock
key spaces cannot coincide: `job_lock` hashes its argument, logical job keys
are 64-hex strings and the consumer name is not, and the API's submission lock
hashes a different literal.

`ManualResearchJob` is a trusted type beside the scheduled `ResearchJob`
(`run_research_job` accepts exactly these two). It has no cadence; it refuses
`test` by its own role rule; its configuration is the Step 5B1a manual config.
`ResearchJob` and every scheduled identity are unchanged (pinned by test).

### Policy

Development and validation only, with `requires_new_test_consultation=False`:
no TEST budget is spent and `ATLAS_ALLOW_NEW_TEST_CONSULTATION` has no effect.
The consumer never reads `RESEARCH_RUN_REQUESTS_ENABLED`: an accepted request is
drained even if new submissions are later turned off. No report, no delivery.

### Failure and no retry

| When | Effect |
|---|---|
| before the runner's claim (e.g. the process dies) | no scheduled job; the request stays `queued`; a later tick runs it |
| after the claim | `scheduled_jobs` + `RUNNING` exist; the request is never selected again; a dead process's attempt is closed `FAILED`/`interrupted` by the accepted reconciliation |
| after the close | never selected again - `failed` stays `failed` |
| identity mismatch | nothing is created; the row stays queued and is refused (and logged) on every tick - fail closed, operator attention required |

**Operational limitation.** A database-tampered request whose stored key does
not match its recomputed identity stays first in FIFO order, so it blocks every
later queued manual request until an operator intervenes. There is deliberately
no skip flag, dead-letter status, mutable request state or automatic repair.

A new run is a new request.

### Database connections

The service engine is built by `scheduler_engine()` with `pool_size=6,
max_overflow=0` (`SCHEDULER_POOL_SIZE`). Tests build their service engines
through the same function, so a test cannot run with a larger pool than
production.

The executor (`EXECUTOR_WORKERS = 2`, unchanged) runs at most two jobs at once;
the boot reconciliation runs before the scheduler starts and cannot overlap
them. Peak checked-out connections per job, measured on PostgreSQL by
`tests/integration/test_scheduler_capacity_postgres.py`:

| Job | Peak | Held at the peak |
|---|---|---|
| manual research | 3 | consumer lock, runner per-job lock, work session |
| pipeline delivery stage | 3 | runner per-job lock, delivery lock, session |
| pipeline collection / research / report stage | 2 | runner per-job lock, session |
| reconciliation | 1 | its lock connection (the close runs on it) |

The supported worst pair is a manual run beside a delivery stage: **six**. Six
is the pool, with no headroom; it is the proven bound for the current executor
configuration, not a margin. With five - the size this step first shipped
with - the delivery stage could not obtain its third connection, timed out and
failed while the manual run held its three (reproduced by the same test file).
More executor workers, or a job holding more connections, would need this
bound re-derived.

## Step 5C - Run Research (the dashboard's one mutation)

`/run-research` submits a manual simulation research run. It records a request
and nothing else; the scheduler process runs it later (Step 5B2).

* **Discovery.** Specifications come from `GET /research/specifications`
  (accepted rows only), paged with the backend's opaque cursor. A choice is
  identified by its exact `specification_id` and `specification_version`.
* **Role.** `development` or `validation` only. The held-out TEST role is not
  offered, and the backend and scheduler refuse it independently.
* **Review before submit.** "Review simulation run" shows the exact
  specification, version, timeframe, symbols and role; only "Submit simulation
  research run" sends. Nothing is sent while choosing or reviewing.
* **The one POST.** `postResearchRun` in `frontend/src/api/http.ts` is bound to
  `/actions/research-runs` and sends exactly the three body fields with
  `Accept`, `Content-Type` and `Idempotency-Key`. It is the dashboard's only
  non-GET request.
* **Idempotency.** A key (`crypto.randomUUID()`) is made once, when a reviewed
  request is first submitted. A retry after an uncertain answer (no answer, a
  5xx, an unreadable body) sends the same key and body, so the backend answers with the
  request it may already hold (`200` replay). A new request gets a new key. A
  refusal is never re-sent automatically.
* **Status.** `202` means accepted and queued, never succeeded. The page shows
  the backend's derived status (`queued`, `running`, `succeeded`, `skipped`,
  `failed`) and the backend's refusal reason in words, never its detail text.
* **Recovery.** "Recent research runs" reads `GET /operations/research-requests`
  on load, after a submission and on Refresh (no timer), so history survives a
  reload from stored state alone.
* **Jobs linkage.** A request with an attempt shows the attempt's public UUID
  and links to `/jobs`. The Jobs page shows each attempt's `trigger`
  (Scheduled / Manual) and `run_request_id` exactly as `GET /operations/attempts`
  returns them; nothing is inferred from a job's configuration.
* **No report, no delivery.** A manual run produces an evaluation only; the
  page never claims a report, a delivery or a message.
* **Simulation only.** Specifications, requests and action answers are projected
  to their declared fields; no undeclared field is held or rendered. There is no
  trading, order, recipient or credential control anywhere in the UI.

## Logs - deliberately deferred

`/logs` remains a placeholder in Phase 7, intentionally. The `system_events`
table exists (Phase 1), but no production code writes to it, and process logs
go to stdout as structured JSON. A Logs page over an empty, non-authoritative
store would show nothing true, so it was deferred until a real writer exists.
Logs is not a Phase 7 acceptance blocker.
