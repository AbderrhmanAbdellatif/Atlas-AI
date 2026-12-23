# Atlas AI — Phase 6 Step 13
## Scheduler Service and Automated Pipeline

| | |
|---|---|
| Final accepted Step 13 commit | `b46a36e92cd4516ad0cecf05ade61c70cbe7aa2c` |
| Final accepted tree | `223106f4b903ee9706c7a6eeefe7c08ce8372361` (commit tree = tested tree, verified with `git rev-parse HEAD^{tree}`) |
| Step 13 history | `636124e` implementation (independently rejected: P6S13-01, P6S13-02) → `b46a36e` remediation (accepted) |
| Accepted Step 12 | `36fd75f38bd200d707354d0330f4b0f73f4f56f6` |
| Branch | `fix/phase1-qa-remediation` — **not merged** |
| Status | **independently accepted — Phase 6 PASS** (Steps 1–13 independently accepted) |
| Acceptance report | `reports/QA_REPORT_PHASE6_STEP13_REMEDIATION_FINAL_ACCEPTANCE.md` |
| Design contract | `docs/phase-6.md` §7, §9.9, §22 item 13 |
| Evidence | `reports/evidence/phase6_step13_remediation_independent_20261002/` (independent), `reports/evidence/phase6_step13_remediation_20261002/` (developer regression) |

This document describes the final accepted implementation; it is not a
design proposal. Anything that was not executed is labelled. Above all,
**the Docker runtime gate was NOT RUN because the Docker Desktop / Linux
daemon was unavailable locally, and no Docker runtime PASS is claimed.** The
static Compose audit passed.

**Final acceptance in one line:** Phase 6 PASS. Both Step 13 defects found in
the first independent review, P6S13-01 and P6S13-02, are closed. Category A
= 0 and category E = 0.

Every credential, chat id and password below is a placeholder:
`<BOT_TOKEN>`, `<CHAT_ID>`, `<POSTGRES_PASSWORD>`.

---

### 1. Purpose

**The gap.** Steps 1–12 delivered every part of unattended operation as
libraries:
- advisory locks, claims and the runner lifecycle;
- the held-out TEST gate and reconciliation;
- the collection, research and report jobs;
- the deterministic formatter and Telegram delivery.

Nothing ran them on a schedule.

**What Step 13 adds:**
- **One separate scheduler process**, `python -m app.scheduler.service`, the
  only scheduling authority in the system.
- **APScheduler 3.x** (`APScheduler==3.11.3`, `tzlocal==5.4.4`). It provides
  a host- and restart-independent fire-time grid and hands each fire its
  scheduled time.
- **A boot hook** that runs Step 7 reconciliation before any timer starts.
- **A per-fire pipeline**: collection → research → report → delivery, with
  each stage an independent logical job through the accepted runner.
- **Validation of trusted configuration** before anything starts.
- **A Compose `scheduler` service** in the same image as the API.

**What it solves:**
- automated operation without a human trigger;
- no double execution across processes;
- recovery after a crash without re-executing work;
- no automation path around the TEST budget.

Step 13 adds **no collection, research, report, formatting, delivery,
policy, lock, claim or reconciliation logic**. It composes the accepted code
unchanged.

### 2. Final architecture

```
APScheduler (BackgroundScheduler, anchored IntervalTrigger grid)
    ↓  FireTimeExecutor hands over the scheduled run time T
Scheduler Service            app/scheduler/service.py            (Step 13)
    ↓
Per-fire Pipeline            app/scheduler/pipeline.py           (Step 13)
    ↓  each stage → Step 5 runner → Step 3 lock → Step 4 claim → PostgreSQL
Collection                   app/scheduler/jobs.py               (Step 8)
    ↓
Research (DEV/VALIDATION)    app/scheduler/research_jobs.py      (Step 12, Phase 4 evaluate_specification)
    ↓
Report                       app/scheduler/research_jobs.py      (Step 12, Phase 5 façade app/evaluation/report.py)
    ↓
Formatter                    app/reporting/formatter.py          (Step 10)
    ↓
Delivery                     app/reporting/delivery.py, outbound.py (Step 11)
    ↓
Telegram                     Bot API, allowlisted recipients only
```

| Responsibility | Owner |
|---|---|
| Fire times, overlap and misfire handling | Step 13 service (APScheduler) |
| Stage order for one fire | Step 13 pipeline |
| Execute one logical job: lock, claim, `RUNNING`, callback, close | Step 5 runner |
| Cross-process exclusion | Step 3 PostgreSQL session advisory locks |
| Atomic claim and attempt allocation | Step 4 claims |
| Unattended TEST gate | Step 6 `HeldOutPolicy` |
| Stale-attempt reconciliation | Step 7 `reconcile_stale_attempts` |
| Market-data collection | Step 8 `run_collection_job` |
| Health read model | Step 9 `app/database/scheduler_status.py` |
| Rendering of a persisted report | Step 10 formatter |
| Delivery lifecycle and guarantees | Step 11 `deliver_report` |
| Research and report jobs | Step 12 |
| Research and reporting authority | Phase 4 / Phase 5 (unchanged) |
| System of record | PostgreSQL |

In this diagram the formatter is part of delivery: Step 11 formats the
persisted report with the Step 10 formatter while the delivery row is
loaded. The Step 12 report job also checks that the stored report renders
and verifies before it commits.

### 3. Process architecture

| Process | Entry point | Role |
|---|---|---|
| API | `python -m app.main` (Compose `api`) | serves `/health`, `/health/live`, `/health/ready`, `/info`; **never schedules** |
| Scheduler | `python -m app.scheduler.service` (Compose `scheduler`) | the only process that runs APScheduler and fires jobs |
| PostgreSQL 16 | Compose `postgres` | system of record for every job, attempt, report and delivery |

**Why the API does not run APScheduler:**
- An API is scaled, restarted and health-checked as a web server. A
  scheduler inside it would multiply with every worker or replica.
- A scheduler inside the API would also tie job execution to HTTP
  readiness.
- The API is therefore kept import-free of the scheduler:
  - `test_starting_the_api_loads_no_scheduler_or_apscheduler` serves the API
    in a fresh interpreter and finds neither module loaded;
  - `test_no_api_module_names_the_scheduler_service` checks the source.

**Why the scheduler is a separate process:**
- It has its own lifecycle: boot reconciliation, signal handling, clean
  shutdown.
- It has its own restart policy.
- It has no network listener.
- Running more than one is safe. The runner's advisory lock turns a
  duplicate fire into `NOT_RUN`
  (`test_two_service_processes_firing_together_execute_each_job_once`).

**Docker/Compose relationship:**
- Both `api` and `scheduler` are built from the same `Dockerfile`; only the
  command differs.
- Both depend on a healthy `postgres`.
- The scheduler publishes no port.

### 4. APScheduler design

| Item | Implementation |
|---|---|
| Version | `APScheduler==3.11.3` (constraint `>=3.10,<4.0`), dependency `tzlocal==5.4.4` |
| Scheduler type | `BackgroundScheduler`, executor `FireTimeExecutor` (thread pool, 2 workers) |
| Jobs | `atlas.pipeline` (every `SCHEDULER_PIPELINE_INTERVAL_SECONDS`), `atlas.reconciliation` (every `SCHEDULER_RECONCILIATION_INTERVAL_SECONDS`) |
| Interval grid | `IntervalTrigger(seconds=…, start_date=SCHEDULE_ANCHOR, timezone=UTC)`, `SCHEDULE_ANCHOR = 2000-01-01T00:00:00Z` |
| Time zone | `SCHEDULER_TIMEZONE` (default `UTC`) names the scheduler's zone and must be a known IANA zone; the grid itself is UTC |
| `scheduled_for` authority | `FireTimeExecutor` passes APScheduler's scheduled run time to the job; `canonical_fire` normalises it to UTC (naive values refused) |
| `max_instances` | `1` — an overlapping fire is dropped, not queued |
| `coalesce` | `True` — a backlog collapses to its latest fire |
| `misfire_grace_time` | `SCHEDULER_MISFIRE_GRACE_SECONDS` (default 60) — a later fire is logged `scheduler.fire_missed` and not run |

**Restart semantics:**
- Because the grid is anchored, every host and every restart computes the
  same fire times.
- Fires missed while the process was down are not replayed. After a restart
  the next grid fire runs
  (`test_a_restart_across_a_boundary_moves_to_the_next_fire_not_a_new_grid`).
- There is no persistent APScheduler job store. Jobs are re-registered from
  trusted settings on every boot.

**Why APScheduler is not the correctness or idempotency authority:**
- APScheduler's guarantees are per process and in memory.
- Correctness comes from PostgreSQL:
  - the advisory lock gives cross-process exclusion;
  - the claim and append-only attempts give the durable record;
  - the logical job identity is `(job_type, scheduled_for, config_identity)`.
- `max_instances`, `coalesce` and the misfire grace are conveniences that
  avoid pointless work. Removing them would not create a double execution.

**Errors from scheduled work:**
- **Errors from a fire** are logged by exception type only
  (`scheduler.fire_failed`, `error_type`), never by message or traceback.
- **`BaseException` from scheduled work** (remediation P6S13-02).
  - `KeyboardInterrupt`, `SystemExit` or any other `BaseException` becomes an
    `EVENT_JOB_ERROR`, as in APScheduler's own `run_job`. The event carries
    `ScheduledWorkError(<type name>)`, never the original exception.
  - It is never re-raised into the thread pool, whose completion path would
    hand the exception to APScheduler's `exc_info` logging.
  - `FireTimeExecutor._run_job_error` replaces APScheduler's version: it
    releases the instance count and logs the type only.
  - The runner has already closed the attempt `FAILED` and released its lock
    before the exception left the work. The pipeline runs no later stage for
    that fire, the remaining coalesced run times of that batch are not run,
    and the schedule keeps firing.

### 5. Boot lifecycle

```
scheduler process starts            (python -m app.scheduler.service)
→ validate configuration            (Settings → SchedulerConfig.from_settings,
                                     delivery_config_from_settings, HeldOutPolicy.from_settings)
→ connect to PostgreSQL             (create_engine; non-PostgreSQL is refused)
→ run Step 7 reconciliation         (reconcile_stale_attempts, ≤100 pages × 100; log scheduler.reconciled)
→ register approved jobs            (atlas.pipeline, atlas.reconciliation)
→ start scheduler                   (log scheduler.started, jobs=2)
→ execute fires                     (run_pipeline(T) / reconcile())
→ graceful shutdown                 (SIGINT / SIGTERM / SIGBREAK → scheduler.shutdown(wait=True),
                                     engine.dispose(), log scheduler.stopped)
```

**Disabled versus invalid configuration:**
- **Disabled** (`SCHEDULER_ENABLED=false`, the default) is a valid state.
  - The process logs `scheduler.disabled` and idles until it is signalled,
    scheduling nothing and connecting to nothing.
  - It idles rather than exiting, because an exit would restart-loop under
    `restart: unless-stopped`.
- **Invalid configuration** is a refusal: a `Settings` parsing or
  validation error, or a value the service refuses.
  - **One boundary.** `main()` builds `Settings` (`_load_settings`) inside
    the same refusal boundary as `SchedulerService` (remediation P6S13-01).
  - **What is logged.** One line, `scheduler.refused_to_start`, with
    `stage=settings` or `stage=service` and an allow-listed `error_type`
    (`STARTUP_REFUSAL_TYPES`, otherwise `unexpected`).
  - **What is never rendered.** The `ValidationError` itself: no traceback,
    no `str`/`repr`, no `input_value`. A credential typed into the wrong
    variable is therefore never echoed. Logging for this line uses the
    unvalidated defaults (`Settings.model_construct()`).
  - **Exit code 2,** before any engine, APScheduler object or timer exists.
    Nothing partial runs.
- **Runtime start failure** (valid configuration, but e.g. the database is
  unreachable at boot reconciliation).
  - The service logs `scheduler.failed` by type, is stopped, and exits **1**.
  - `start()` publishes the scheduler only after `scheduler.start()`
    succeeds. If APScheduler started partially it is shut down
    (`shutdown(wait=False)`), and a cleanup failure is logged by type
    (`scheduler.stop_failed`).

### 6. Per-fire pipeline

For one trusted fire time T:

```
collection(T) → research(T) → report(T) → delivery(T)
```

**Each stage is an independent logical scheduled job:**

| Stage | `job_type` | Config identity built from |
|---|---|---|
| `collection` | `collect_market_data` | Step 8 collection configuration |
| `research:<role>` | `run_research` | `ResearchJob(specification_id, version, role, cadence)` |
| `report:<role>` | `build_report` | `ReportJob(specification_hash, role, cadence)` |
| `delivery` | `deliver_report` | `DeliveryJob(report config, recipient name, cadence)` |

**Stage identity.**
- Each stage's identity is
  `logical_job_key(job_type, scheduled_for=T, config_identity=canonical_config_identity(config))`.
- Each stage gets its own `scheduled_jobs` row, lock, claim and append-only
  `job_attempts`.

**Persisted outcomes.** Every stage ends with one closed attempt —
`SUCCEEDED`, `SKIPPED` (with `error_class`) or `FAILED` (with
`error_class`) — or with `NOT_RUN` (nothing written) when another process
holds the lock.

**When a prior stage fails or skips, the next stage still runs:**
- **A stage that raises** (an infrastructure fault such as a lost database)
  is caught by the pipeline and logged as `pipeline.stage_failed`
  (`stage`, `error_type`).
- **A stage that ends `FAILED` or `SKIPPED`** is a normal persisted outcome.
- **`KeyboardInterrupt` and `SystemExit`** propagate out of the pipeline:
  no later stage runs. The executor then contains them type-only (§4).

**Later stages inspect persisted truth.**
- The delivery stage looks up the `report_id` on the `SUCCEEDED`
  `build_report` attempt for the *same* fire T (`_fired_report_id`, reading
  `job_attempts` joined to `scheduled_jobs`).
- With no such attempt, delivery ends `SKIPPED` / `no_qualifying_evidence`.
- The report job itself works from persisted evaluations, not from the
  research stage's in-memory result.

**No assumption of success from time or order.** No stage treats "the
previous stage ran" or "it is now later than T" as evidence. This is proven
end to end by `test_one_fire_runs_collection_research_report_delivery_once`.

### 7. Collection integration

The collection stage calls the accepted Step 8 `run_collection_job` with:
- the canonical fire time;
- the settings;
- the exchange factory (`PublicExchange.create`; tests inject a fake);
- the held-out policy.

It does not reimplement collection.
- **Data:** public market data only. The project has no exchange
  credentials.
- **Disabling:** `SCHEDULER_COLLECTION_ENABLED=false` removes the stage.
- **Outcomes and idempotency:** both are Step 8's, unchanged.

### 8. Research integration

Each `SCHEDULER_RESEARCH_JOBS` entry `specification_id:version:role` becomes
a Step 12 `ResearchJob`, run through `run_research_job`.
- **Roles:** DEVELOPMENT or VALIDATION only.
- **TEST cannot be introduced through configuration.** `ResearchJob` refuses
  the `test` role at construction, so the service refuses to start
  (unit-tested). Research applies `HeldOutPolicy.guard` with
  `requires_new_test_consultation=False`.
- **Specification identity and integrity** come from the stored rows,
  through Phase 4 `evaluate_specification`:
  - the rules come from the specification record;
  - the hypothesis is its latest stored version, re-validated, and must hash
    to the record.

  A malformed entry (missing field, non-decimal version) is refused at
  startup.

### 9. Report integration

Each `SCHEDULER_REPORT_JOBS` entry `specification_hash:role` becomes a
Step 12 `ReportJob`, run through `run_report_job`.
- **Trusted `as_of`:** the report's `as_of` is the scheduler's fire time T,
  not a caller value.
- **Phase 5 remains the reporting authority.** The job calls only the
  Phase 5 public façade `build_evaluation_report` (`app/evaluation/report.py`).
  Phase 5 builds, verifies and persists the report under its own rules and
  budget.
- **Order:**
  1. persisted reuse;
  2. the held-out gate;
  3. the façade, with `reuse_identical=True`;
  4. the Step 10 render-and-verify check;
  5. commit.
- **Persisted report reuse:** an identical verified report is reused, not
  rebuilt (`test_repeating_a_report_job_reuses_its_report`).
- **Success record:** a `SUCCEEDED` attempt records `report_id`, which is
  the delivery stage's input.

### 10. TEST policy

Two independent authorities must **both** permit a new held-out TEST
consultation:

```
Phase 6 unattended TEST gate        ATLAS_ALLOW_NEW_TEST_CONSULTATION (default false), Step 6 HeldOutPolicy
+
Phase 4/5 held-out budget           derived budget, enforced by Phase 5 persist_report (unchanged)
```

| Case | Configuration | Result |
|---|---|---|
| Default deny | gate `false`, report role `test` | report `SKIPPED` / `test_consultation_not_authorised`; delivery `SKIPPED`; no report, no TEST evaluation, no Telegram request |
| Explicit allow + budget exhausted | gate `true`, budget used up | report `SKIPPED` / `test_budget_exhausted`; same zero-write result |
| Explicit allow + budget available | gate `true`, budget remaining | Phase 5 builds the report (the consultation is counted by Phase 5); a repeat reuses it without consulting again |
| Persisted TEST report reuse | identical verified report already stored | reused before the gate; delivering it is never a new consultation (`DELIVERY_REQUIRES_NEW_TEST_CONSULTATION = False`) |

**Proof:**
- The first two rows are proven through the scheduler on PostgreSQL by
  `test_the_scheduler_cannot_bypass_the_held_out_gate_or_budget`. It asserts
  zero `analysis_reports`, unchanged TEST evaluations and zero Telegram
  requests.
- The last two rows are proven by the Step 12 tests
  `test_allowed_with_budget_available_builds_then_reuses_without_consulting`
  and `test_repeating_a_report_job_reuses_its_report`. Both passed in this
  regression.

**Scheduler configuration cannot bypass the Phase 4/5 budget.**
- `ATLAS_ALLOW_NEW_TEST_CONSULTATION=true` only removes the Phase 6 objection.
- The budget is enforced inside Phase 5, which the scheduler cannot skip.
- TEST research cannot be configured at all.

### 11. Delivery integration

- **Delivery jobs:** one `deliver_report` job per pair of report definition
  and name in `SCHEDULER_DELIVERY_RECIPIENTS`. The callback calls only
  Step 11 `deliver_report`
  (`test_the_service_reaches_telegram_only_through_step11`).
- **Allowlisted recipients only:**
  - Names must exist in the Step 11 allowlist (`TELEGRAM_RECIPIENTS`, or
    `TELEGRAM_CHAT_ID` as `default`).
  - An unknown or duplicated name, or names set while Telegram is disabled,
    refuses startup.
  - Step 11 re-checks the allowlist at its own boundary.
- **Confirmed success is never resent.** A later call returns
  `already_delivered`, which is mapped to `SUCCEEDED`.
- **`UNKNOWN` is not resent by default.** Under
  `DELIVERY_UNKNOWN_POLICY=never_resend` it becomes `unknown_not_resent`
  (`SKIPPED` / `delivery_unconfirmed`). Firing twice sends exactly one
  request (`test_an_unknown_delivery_is_not_resent_by_the_scheduler`).
- **Separate state.** Delivery attempts live in `deliveries` /
  `delivery_attempts`. The delivery *job's* attempt in `job_attempts` only
  mirrors the outcome; delivery never changes report or research rows
  (Step 12 `test_delivery_state_never_changes_the_report_job`).
- **No exactly-once claim.** Telegram cannot confirm absence after a
  timeout, so an ambiguous send is recorded `UNKNOWN`. It is neither
  assumed delivered nor silently resent.

| Step 11 `DeliveryOutcome` | Delivery job attempt |
|---|---|
| `confirmed_success`, `already_delivered` | `SUCCEEDED` |
| `unknown`, `unknown_not_resent` | `SKIPPED`, `delivery_unconfirmed` |
| `attempts_exhausted` | `SKIPPED`, `delivery_failed` |
| `not_run` | `SKIPPED`, `lock_not_acquired` |
| `failed` | `FAILED`, `delivery_failed` |
| `report_not_found` | `FAILED`, `report_refused` |

`delivery_failed` and `delivery_unconfirmed` are the only new
`JobErrorClass` values in Step 13. They are ORM vocabulary only, so no
migration was needed.

### 12. Idempotency and locking

- **Logical job identity:** `(job_type, scheduled_for, config_identity)`,
  hashed to `scheduled_jobs.logical_job_key`.
- **`scheduled_for`:** the canonical UTC fire time from APScheduler, never
  the wall clock at execution.
- **Config identity:** the canonical hash of the trusted job definition,
  cadence included. Jobs never read caller-supplied config.
- **PostgreSQL advisory locks** (Step 3): a session-level lock on a
  dedicated connection, per logical job. A competing process gets
  `NOT_RUN` and writes nothing.
- **Claim semantics** (Step 4): the `scheduled_jobs` row and a new
  `RUNNING` attempt are created atomically in one short transaction. No
  transaction spans the job's work (Step 5).
- **Attempts:** append-only and numbered. The terminal status is written
  exactly once.
- **Same fire:** the same T and config give the same identity
  (`test_same_fire_same_identity_next_fire_different_identity`).
  - Firing the same T again runs under the same logical job, as a new
    attempt.
  - The accepted jobs then reuse persisted results (collection by candle
    identity, research by its evaluation, reports by identical verified
    hash, delivery by `already_delivered` / the `UNKNOWN` policy).
- **Next fire:** a new T is a new logical job.
- **Concurrency:** two scheduler processes firing together execute each job
  once (`test_two_service_processes_firing_together_execute_each_job_once`).
  A live owner is never displaced
  (`test_contention_with_a_live_owner_is_not_run`).

### 13. Crash and restart recovery

| Process death during | What remains | Recovery (proven) |
|---|---|---|
| collection | `RUNNING` `collect_market_data` attempt | next boot reconciles it; next fire collects again from the newest candle |
| research | `RUNNING` `run_research` attempt | next boot reconciles it; nothing is re-executed by reconciliation |
| report | `RUNNING` `build_report` attempt (no report committed) | next boot reconciles it; the next fire rebuilds or reuses |
| delivery | `RUNNING` `deliver_report` job attempt; possibly a `RUNNING` delivery attempt | job attempt reconciled at boot; Step 11 closes a stale delivery attempt `UNKNOWN`/`interrupted`, so it is not silently resent |

All four rows are proven by
`test_process_death_mid_stage_is_reconciled_by_the_next_boot`, parametrized
for `collection`, `research`, `report` and `delivery`. Each case runs in an
independent process that is killed mid-stage, followed by a new boot.

- **Boot reconciliation:** before any timer starts, Step 7 closes stale
  `RUNNING` attempts whose lease (`SCHEDULER_ATTEMPT_LEASE_SECONDS`) has
  expired.
- **Live owner protection:** an attempt whose owner still holds the advisory
  lock is refused (`lock_not_acquired`), however old it is.
- **Interrupted attempt handling:** a reconciled attempt is closed, never
  resumed. A stale delivery attempt becomes `UNKNOWN`.
- **Re-entry:** reconciliation executes nothing. Work re-enters only through
  the next scheduled fire, as a normal attempt.
- **Restart:** `docker compose restart scheduler` or a SIGTERM stops the
  service cleanly. A clean boot, job registration and stop are proven
  in-process by
  `test_a_service_process_boots_registers_its_jobs_and_stops_cleanly`.
  - The Compose restart test was **not run** (§16).

**Accepted limitations:**
- Missed fires are not replayed.
- A stale attempt is not reconciled until its lease expires.
- An `UNKNOWN` delivery needs a human check.

### 14. Reconciliation

- **Reuse:** the scheduler reuses Step 7 `reconcile_stale_attempts`
  unchanged, through `SchedulerService.reconcile()`.
- **When it runs:**
  1. at boot, before the timers start;
  2. every `SCHEDULER_RECONCILIATION_INTERVAL_SECONDS`, as the
     `atlas.reconciliation` job.
- **Paging:** each pass reads bounded pages (100 attempts per page, at most
  100 pages) and logs `scheduler.reconciled` with the `reconciled` and
  `refused` counts.
- **Lease clock:** the lease is judged against the clock, not the grid time.
- **Lease rule:** `AttemptLease.from_settings` requires
  `SCHEDULER_ATTEMPT_LEASE_SECONDS` > `SCHEDULER_LONGEST_EXPECTED_JOB_SECONDS`;
  otherwise the service refuses to start.

### 15. Configuration

All values come from trusted `Settings` (environment / `.env`). They are
validated at service startup. With the scheduler disabled, `Settings` stays
constructible.

| Name | Type | Required / default | Meaning | Validation | Safe example |
|---|---|---|---|---|---|
| `SCHEDULER_ENABLED` | bool | `false` | run the scheduler | `false` → idle | `true` |
| `SCHEDULER_TIMEZONE` | str | `UTC` | APScheduler zone (identity is always UTC) | known IANA zone | `UTC` |
| `SCHEDULER_PIPELINE_INTERVAL_SECONDS` | int | required when enabled | pipeline cadence | > 0 | `3600` |
| `SCHEDULER_RECONCILIATION_INTERVAL_SECONDS` | int | required when enabled | reconciliation cadence | > 0 | `600` |
| `SCHEDULER_MISFIRE_GRACE_SECONDS` | int | `60` | latest acceptable lateness of a fire | 1 … 86400 | `60` |
| `SCHEDULER_COLLECTION_ENABLED` | bool | `true` | include the collection stage | — | `true` |
| `SCHEDULER_RESEARCH_JOBS` | str | empty | research definitions | `id:version:role`, version decimal, role `development`/`validation` | `<specification_id>:1:development` |
| `SCHEDULER_REPORT_JOBS` | str | empty | report definitions | `hash:role`, valid role | `<specification_hash>:validation` |
| `SCHEDULER_DELIVERY_RECIPIENTS` | str | empty | allowlist **names** to deliver to | unique, on the allowlist, Telegram enabled | `ops` |
| `SCHEDULER_ATTEMPT_LEASE_SECONDS` | int | required when enabled | stale-attempt lease (Step 7) | > longest expected job | `3600` |
| `SCHEDULER_LONGEST_EXPECTED_JOB_SECONDS` | int | required when enabled | longest expected job (Step 7) | positive | `1800` |
| `ATLAS_ALLOW_NEW_TEST_CONSULTATION` | bool | `false` | Step 6 unattended TEST gate | never bypasses the budget | `false` |
| `TELEGRAM_ENABLED` | bool | `false` | enable Step 11 delivery | — | `true` |
| `TELEGRAM_BOT_TOKEN` | secret | required if Telegram enabled | bot token | non-empty | `<BOT_TOKEN>` |
| `TELEGRAM_CHAT_ID` | str (private) | one of this or `TELEGRAM_RECIPIENTS` | single destination, name `default` | — | `<CHAT_ID>` |
| `TELEGRAM_RECIPIENTS` | secret | optional | `name=destination,...` allowlist | valid allowlist | `ops=<CHAT_ID>` |
| `DELIVERY_MAX_ATTEMPTS` | int | `1` | attempts per logical delivery | 1 … 10 | `1` |
| `DELIVERY_UNKNOWN_POLICY` | str | `never_resend` | `UNKNOWN` handling | `never_resend` / `resend_after` | `never_resend` |
| `DELIVERY_UNKNOWN_RESEND_AFTER_SECONDS` | int | needed for `resend_after` | minimum age before resend | positive | — |
| `DATABASE_URL` | str | required | database | PostgreSQL for the service | `postgresql+psycopg://atlas:<POSTGRES_PASSWORD>@postgres:5432/atlas` |

- **New in Step 13:** the first nine rows.
- **Existing settings the service now requires:** the two Step 7 lease
  values.
- **Placeholders:** `.env.example` carries placeholders for all of them.

**Refused at startup (unit-tested):**
- the scheduler disabled (when the service is built directly);
- a missing pipeline interval, reconciliation interval or lease;
- a lease that does not exceed the longest expected job;
- an unknown time zone;
- a `test` research role, a non-decimal version or a malformed research
  entry;
- an invalid report role or a malformed report entry;
- an unknown or duplicated recipient, or recipients set without Telegram;
- SQLite.

A refusal never names a destination (`test_a_refusal_names_no_destination`).

### 16. Docker / service deployment

`docker-compose.yml`, service `scheduler`:

| Property | Value |
|---|---|
| Image | same `build` (context `.`, `Dockerfile`) as `api` |
| Command | `["python", "-m", "app.scheduler.service"]` |
| Restart policy | `unless-stopped` |
| Ports | **none** |
| Healthcheck | `disable: true` (no HTTP server; the image's HTTP check does not apply) |
| Depends on | `postgres` with `condition: service_healthy` |
| Environment | `env_file: .env`; `DATABASE_URL` pointing at `postgres` |
| Volume | `atlas_data:/app/data` |

- **The API remains a separate service** with its own command
  (`python -m app.main`) and its loopback port.
- **Deployment test:** `tests/unit/test_deployment_config.py` (amended)
  expects exactly `{postgres, api, scheduler}` and adds
  `test_the_scheduler_is_its_own_process_in_the_same_image`. It passed.

**Docker testing was NOT RUN locally.**
- **The test:** `tests/docker/test_scheduler_compose.py`, marker `docker`,
  gated by `ATLAS_ALLOW_DOCKER_TESTS=1` and a reachable daemon.
  - It builds the image, starts `postgres` and `scheduler`, and waits for
    `scheduler.reconciled` and `scheduler.started`.
  - It runs `compose restart`, confirms a second start, and checks that the
    synthetic password never appears in the logs.
  - It stops the service and expects `scheduler.stopped`.
  - It resets `env_file`, so `.env` is never read, and uses synthetic
    values only.
- **Status:** NOT RUN, because Docker Desktop was unavailable on the
  development host. It is also deselected by default
  (`-m 'not … and not docker'`). Its result is **unknown**.

### 17. Health/readiness

- **What `/health/ready` reports:** `components.scheduler` from the Step 9
  read model (`read_scheduler_status`). It reads the most recent
  `job_attempts` row in a `READ ONLY` transaction with a 2-second statement
  timeout, then rolls back.

| `status` | Meaning |
|---|---|
| `disabled` | no attempt has ever been recorded |
| `degraded` | latest attempt `FAILED`, or the database/read is unavailable |
| `ok` | latest attempt `SUCCEEDED`, `SKIPPED` or `RUNNING` |

- **Other fields:** `last_attempt_status` and `last_attempt_age_seconds`.
- **Reported, not gating:** the scheduler component never changes overall
  readiness or the status code.
- **Why API health stays a read-only view:**
  - The API must not import the scheduler. It takes no lock, claims
    nothing and starts nothing.
  - A failed job says nothing about whether the API can serve, and a 503
    would get healthy API containers restarted.
- **Scheduler liveness** is the container state plus the `scheduler.*` log
  events. The service has no HTTP endpoint.

### 18. Security

- **Simulation only:** research and simulation over public market data.
- **No live trading and no order execution.** No module places orders.
- **No exchange credentials:** there is no setting for an exchange API key,
  secret or passphrase.
- **Telegram secret handling:**
  - The bot token and `TELEGRAM_RECIPIENTS` are `SecretStr` in `Settings`,
    read only from the environment and validated at startup.
    `TELEGRAM_CHAT_ID` is private configuration.
  - The token and destinations are never placed in configuration identity,
    rows or logs. Delivery rows store a hashed `recipient_key`.
- **Log redaction:**
  - The service and pipeline log errors by exception **type** only, never
    the message or traceback.
  - Step 13 adds only six safe diagnostic fields: `stage`, `stages`,
    `scheduled_for`, `jobs`, `reconciled` and `refused`.
- **Trusted scheduler configuration:**
  - Jobs are built by trusted code from `Settings`, never from requests or
    payloads.
  - There is no arbitrary job registration: exactly two jobs, with fixed
    callables.
- **Network behaviour:**
  - **Outbound:** the public exchange API (collection) and the Telegram Bot
    API (delivery, through Step 11 only).
  - **Inbound:** none. No published port, no webhook, no inbound Telegram.
  - **Automated QA:** netguard recorded zero network attempts in every
    gate.

### 19. Database/audit model

| Table | Owner | Content | Relationships |
|---|---|---|---|
| `scheduled_jobs` | Steps 2/4 | one row per logical job: `logical_job_key`, `job_type`, `scheduled_for` | parent of `job_attempts` |
| `job_attempts` | Steps 2/4/5 | append-only attempts: `attempt`, `status`, `error_class`, `started_at`, `finished_at`, `correlation_id`, `report_id` | FK `scheduled_job_fk` → `scheduled_jobs.id`; `report_id` → `analysis_reports.report_id` |
| `deliveries` | Step 11 | one row per (report, channel, recipient key) | FK `report_id` → `analysis_reports.report_id` |
| `delivery_attempts` | Step 11 | append-only send attempts: `status` (incl. `UNKNOWN`), `error_class`, `detail` | FK `delivery_fk` → `deliveries.id` |
| `analysis_reports` | Phase 5 | persisted, hash-verified reports | referenced by attempts and deliveries (`RESTRICT`) |
| `hypothesis_evaluations`, `experiments`, `strategy_specifications`, `research_hypotheses` | Phases 4/5 | research and evaluation records, including TEST consultations | written only through Phase 4/5 services |
| `ohlcv_candles`, `collection_runs` | Phase 2 | collected public market data | written by the Step 8 job via the Phase 2 collector |

**Ownership boundaries:**
- The scheduler writes only through the runner (`scheduled_jobs` /
  `job_attempts`) and through the accepted job APIs.
- Delivery state never changes report or research rows.
- Step 13 adds no table, column, migration or trigger. The schema check shows
  0 autogenerate diffs, and triggers, checks and foreign keys identical to
  the accepted baseline.

### 20. Observability

| Event | Fields |
|---|---|
| `scheduler.disabled` | — |
| `scheduler.refused_to_start` | `stage` (`settings` / `service`), `error_type` (allow-listed) |
| `scheduler.failed` | `error_type` |
| `scheduler.stop_failed` | `error_type` |
| `scheduler.reconciled` | `reconciled`, `refused` |
| `scheduler.started` | `jobs` |
| `scheduler.fire_missed` | `scheduled_for` |
| `scheduler.fire_failed` | `error_type` |
| `pipeline.stage_failed` | `stage`, `error_type` |
| `pipeline.fire_completed` | `scheduled_for`, `stages` |
| `scheduler.stopped` | — |

- **Component tag:** every event carries `component="scheduler"`.
- **Correlation IDs:** each attempt row persists a `correlation_id`,
  and runner events about an attempt log it. The delivery job passes the attempt's
  correlation id to `deliver_report`, so a job attempt and its delivery
  attempt share it.
- **Safe error classes:** status is a closed vocabulary (`JobErrorClass`),
  including:
  - `lock_not_acquired`, `no_qualifying_evidence`;
  - `test_consultation_not_authorised`, `test_budget_exhausted`;
  - `report_evidence_refused`, `report_refused`, `research_refused`;
  - `delivery_failed`, `delivery_unconfirmed`, `unhandled_error`.
- **Status inspection:** `/health/ready` → `components.scheduler`, or a
  read-only SQL query over `job_attempts` (§22).
- **Never in logs:**
  - bot token, chat id / recipient destination;
  - database password, credentials of any kind;
  - raw exception messages or tracebacks;
  - report payloads, configuration payloads.

### 21. Testing

These are the **final independent acceptance** results for commit
`b46a36e92cd4516ad0cecf05ade61c70cbe7aa2c`, tree
`223106f4b903ee9706c7a6eeefe7c08ce8372361`.
- **Who ran them:** the independent reviewer, on fresh disposable
  PostgreSQL 16.10 clusters.
- **Source:** `reports/QA_REPORT_PHASE6_STEP13_REMEDIATION_FINAL_ACCEPTANCE.md`.
- **Evidence:** `reports/evidence/phase6_step13_remediation_independent_20261002/`.

| Gate | Result |
|---|---|
| Step 13 unit (`tests/unit/test_scheduler_service.py`) | **62 PASS**, 0 fail |
| Step 13 PostgreSQL (`tests/integration/test_scheduler_service_postgres.py`) | **12 PASS**, 0 fail |
| Complete project suite | **2411 PASS**, 0 fail |
| Full PostgreSQL integration | **577 PASS**, 0 fail |
| Ruff | **PASS** (exit 0) |
| pip check | **PASS** (exit 0); 62 applicable locked packages, 0 drift |
| ORM / Alembic schema diff | **0** (111 constraints, 15 triggers unchanged) |
| Unexpected external network attempts | **0** (deliberate negative control blocked) |
| Static Compose audit | **PASS** |
| **Docker runtime** | **NOT RUN** — Docker Desktop / Linux daemon unavailable locally; the opt-in gate ran and SKIPPED |

**P6S13-01 — CLOSED.**
- The 8 previously failing cases now pass, unchanged.
- The reviewer added 20 runs of the real `python -m app.scheduler.service`
  entry point, covering: an invalid boolean; an empty or fractional
  interval; a negative reconciliation interval; zero lease; zero misfire
  grace; malformed jobs; an invalid zone; an invalid recipient; and a
  synthetic DSN in a numeric field.
- Every run exited 2, with no traceback, `input_value` or synthetic secret,
  and no engine or APScheduler object created.
- `ValidationError.__str__`/`__repr__` were patched to detect any call, and
  were never called.

**P6S13-02 — CLOSED.**
- The 4 previously failing cases now pass, unchanged:
  `KeyboardInterrupt` and `SystemExit` through a real `BackgroundScheduler`,
  then through a real `SchedulerService` running the collection pipeline on
  PostgreSQL.
- Additional cases confirm:
  - no private text in any log, event or exception context;
  - later fires still run;
  - the instance count is empty, `pool.checkedout() = 0` and advisory locks
    = 0;
  - attempts end `FAILED`/`interrupted`, and none stays `RUNNING`.
- A secret scan of 63 synthetic markers found 0 in application output.

**Overall classification of the independent run.**
- **Raw totals:** 7706 test executions — 7575 pass, 62 fail, 39 error, 30
  skip, 0 blocked. These are executions, with suites overlapping the full
  project suite, not unique tests.
- **Classes:** **A = 0, B = 89, C = 18, D = 24, E = 0.**
- **What the non-passes are:**
  - **B:** the carried-over historical archive, e.g. legacy fixtures that
    `DELETE` from append-only tables, raw-Decimal parameters outside the
    JSON contract, and stale file-count oracles.
  - **C:** reviewer oracles that over-specify accepted internals, e.g. the
    Step 13 transaction-boundary oracle.
  - **D:** reviewer tooling/fixture issues, e.g. the same-fire
    `SKIPPED`/`FAILED` fixtures without the required `error_class`, the
    nonexistent `LockHandle.acquired`, and two subprocess-timeout cases with
    a passing bounded diagnostic. The Docker runtime NOT RUN is also D.
- **Not all green.** These non-passes are kept raw and are documented in the
  reviewer's `NONPASS-CLASSIFICATION.md`.

**Developer regression before acceptance.** Run on the same tree, it
completed 131/131 commands with 0 category-A failures. Its only Step 13
non-passes were the four known reviewer C/D cases, and its 58 historical
failures were identical to the Step 13 baseline.

**Determinism and isolation:**
- fixed fire times and injected clocks (`tests/step13_support.py`);
- fake exchange clients and a fake/Mock Telegram transport.

No real Telegram or exchange request was made during Step 13 acceptance. The
real Telegram smoke test was completed earlier, for Step 11, and was not
repeated.

**History.** The first independent review of `636124e` failed. P6S13-01 and
P6S13-02 were remediated in `b46a36e`. During remediation, one regression
introduced by the remediation (a `.running` check in `stop()`) was caught by the reviewer's unchanged
probe and fixed before the final tree was frozen.

### 22. Operational runbook

Placeholders only. Never commit `.env`.

```bash
# PostgreSQL (Compose)
docker compose up -d postgres
docker compose stop postgres

# PostgreSQL (disposable local test cluster, no Docker)
python scripts/local_postgres.py init
python scripts/local_postgres.py start
python scripts/local_postgres.py url        # prints the test DSN
python scripts/local_postgres.py stop

# Schema
docker compose exec api alembic upgrade head          # or: alembic upgrade head (host)

# API
docker compose up -d --build api                      # or: python -m app.main

# Scheduler
docker compose up -d scheduler                        # or: python -m app.scheduler.service
docker compose logs -f scheduler
docker compose restart scheduler
docker compose stop scheduler

# Health / readiness and scheduler status
curl -s http://127.0.0.1:8000/health/ready            # components.scheduler

# Step 13 tests
pytest tests/unit/test_scheduler_service.py
ATLAS_TEST_DATABASE_URL=<test DSN from local_postgres.py url> \
  pytest -m integration tests/integration/test_scheduler_service_postgres.py
ATLAS_ALLOW_DOCKER_TESTS=1 pytest -m docker tests/docker   # needs a Docker daemon

# Full regression (fresh PostgreSQL, run outside Claude Code / IDE)
python reports/evidence/phase6_step13_remediation_20261002/run_regression.py
```

Scheduler status, read-only:

```sql
SELECT j.job_type, j.scheduled_for, a.attempt, a.status, a.error_class,
       a.started_at, a.finished_at
FROM job_attempts a JOIN scheduled_jobs j ON j.id = a.scheduled_job_fk
ORDER BY a.id DESC LIMIT 20;
```

### 23. Troubleshooting

| Symptom | Cause / action |
|---|---|
| Scheduler does not start: only `scheduler.disabled` | `SCHEDULER_ENABLED` is not `true` |
| Invalid configuration: `scheduler.refused_to_start`, exit 2, restart loop under Compose | read `stage` and `error_type` (`ValidationError` at `stage=settings` = a value failed to parse); check intervals, lease > longest job, zone, entry formats, research role not `test`, recipients on the allowlist with Telegram enabled |
| `scheduler.failed`, exit 1 | valid configuration, but startup failed (e.g. PostgreSQL unreachable at boot reconciliation); `error_type` names the class only |
| PostgreSQL unavailable | `depends_on` waits for a healthy `postgres`; mid-run losses appear as `pipeline.stage_failed` (`error_type`) and `/health/ready` scheduler `degraded`; restore the database — later fires recover, stale attempts are reconciled |
| Refused on a SQLite URL | the service requires PostgreSQL |
| No report produced | inspect the `build_report` attempt: `no_qualifying_evidence` (no evaluations), `test_consultation_not_authorised` / `test_budget_exhausted` (TEST policy), `report_evidence_refused`, or `FAILED` / `report_refused` |
| Delivery skipped | `no_qualifying_evidence`: the same fire's report did not succeed; `lock_not_acquired`: another sender holds it |
| Delivery UNKNOWN (`delivery_unconfirmed`) | ambiguous send (e.g. timeout); not resent under `never_resend`; check the Telegram chat manually; only `resend_after` permits a resend |
| Stale `RUNNING` attempt | closed by reconciliation once `SCHEDULER_ATTEMPT_LEASE_SECONDS` has passed, at boot or on the cadence; a live owner is never reconciled |
| `scheduler.fire_missed` | the host slept or was overloaded beyond the grace; the next fire runs |
| Memory pressure during QA | run the long PostgreSQL and full regression externally (a plain PowerShell window), not inside an IDE or agent session whose memory reaper kills background processes; the harness waits on a memory preflight before heavy gates |
| Scheduler process restart | `docker compose restart scheduler`; boot reconciles, then resumes on the grid; missed fires are not replayed |

### 24. Known limitations

These limitations were accepted with the final independent acceptance:

- **PostgreSQL only:** the scheduler service requires PostgreSQL. SQLite is
  not supported for scheduler execution; the service refuses it.
- **No catch-up:** fires missed while the service is down are not replayed.
  The next grid fire runs.
- **No exactly-once external delivery:** `UNKNOWN` is possible and needs a
  human check, because Telegram offers no sent-message lookup.
- **Research crash window:** a process that dies after its research commit
  but before the attempt closes causes a second DEV/VALIDATION evaluation on
  re-run (§9.8). That is append-only and budget-neutral, not exactly-once.
- **Docker runtime NOT RUN:** the Docker Desktop / Linux daemon was
  unavailable locally. The Compose start, restart and stop behaviour is
  unverified in a container; only the static Compose audit passed.
- **Telegram tested with a fake only:** a real Telegram smoke test was
  completed for Step 11. The automated Step 13 acceptance used the fake/Mock
  transport only.
- **One cadence:** a single pipeline cadence applies to all stages of a fire.
- **Lease delay:** stale attempts are reconciled only after the lease, so a
  crash delays visibility by up to one lease.
- **No process health endpoint:** `/health/ready` reports job attempts, not
  scheduler process liveness.
- **No catalogue of job definitions:** they are environment strings.

### 25. What Step 13 does NOT do

- **No live trading** and no order execution.
- **No inbound Telegram**, and no inbound network ingress of any kind.
- **No arbitrary job execution.** Exactly two fixed jobs are registered,
  from trusted settings.
- **No exchange authentication.** There are no exchange credentials.
- **No exactly-once external delivery guarantee.**
- **No arbitrary latest-report fallback.** Delivery sends only the report
  persisted by the same fire's `SUCCEEDED` report attempt.
- **No scheduler-initiated new TEST consultation** outside both the gate and
  the Phase 4/5 budget.
- **No change to Phase 1–12 semantics,** and no migration or trigger. No
  retry loop, no backoff, and no replay of missed fires.
