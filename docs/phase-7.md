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
