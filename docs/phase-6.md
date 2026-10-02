# Phase 6 — Scheduling, job execution and report delivery

**Status: scope APPROVED with policy decisions; contract revised for internal
consistency. Nothing is implemented.**

Written before any Phase 6 code, deliberately, so the acceptance criteria are
recorded by someone who cannot yet see whether they are convenient — the same
discipline as `docs/phase-5.md`.

| Field | Value |
|---|---|
| Accepted baseline | `7548e680aedad00c8217d3248af67af7f1f89be1` — Phase 5 independently **ACCEPTED** |
| Phase 6 status | scope approved, **not implemented**; no migration, no dependency added, nothing merged |
| Simulation invariant | `dry_run_only = True`, `live_trading_supported = False` — unchanged and unchangeable |
| Policy decisions | §2, §3, §11, §12, §13, §14 — full list at §20.1 |
| Consistency revisions | §8 (job identity vs attempts), §9 (lock lifecycle), §14 (delivery guarantee), §17 (`/health` boundary), §9.1 (canonical schedule identity) |

> **Column names in §8 and §14 are provisional.** They describe a model, not a
> migration. The names are settled in the implementation commit that writes the
> migration, once the shapes below have survived review.

---

## 1. Repository evidence

Every requirement below is traced to a line that already exists. Nothing is
invented; where this document proposes something the repository does not ask
for, it is labelled **inferred** and argued for separately.

### 1.1 Category A — explicitly documented requirements

| Evidence | What it commits Phase 6 to |
|---|---|
| `docs/architecture.md:213` — "Phase 6 owns Telegram, formatting, scheduling and notification, and cites a `report_id` rather than re-deriving numbers" | The four responsibilities, **and** the rule that delivery cites a report rather than recomputing it |
| `docs/phase-5.md` §17 — deferred to Phase 6: "Telegram delivery, message formatting, read-only bot commands"; "Scheduling, APScheduler, notification channels, deployment" | The same four, plus read-only bot commands named explicitly |
| `README.md:129` — "The collection scheduler is not wired up. `collect_all` is ready; APScheduler arrives in Phase 6." | Scheduled market-data collection; APScheduler named as the mechanism |
| `docs/phase-2.md:120` — "`collection_interval_seconds` exists and `collect_all` is ready, but nothing calls it periodically" | The same, with the configuration key that already exists |
| `app/config/settings.py:164` — "telegram (implemented in Phase 6; disabled mode must stay usable)" with `telegram_enabled`, `telegram_bot_token: SecretStr`, `telegram_chat_id`, `telegram_configured` | The Telegram configuration surface is already designed; **disabled must remain a working mode** |
| `app/errors.py:164` — `report_kind` and `report_hash` are log-allow-listed so "a later Telegram message (Phase 6) can be traced to the run that computed it" | Messages must carry traceable report handles |
| `app/database/models.py:75` — `SystemEvent` "Used by the scheduler, collectors and the research agent" | The audit spine Phase 6 writes to already exists |
| `app/database/models.py:1000` — a stable external identifier "so a decision (or Phase 6) can cite" it | Citation-by-handle is the intended coupling |
| `app/api/routes/health.py:80-82` — `components["telegram"]` already reports `ok` / `disabled` | Health already has a slot for the delivery channel |
| `app/redaction.py:39` — `TELEGRAM_BOT_TOKEN` named as covered by substring matching on `token` | Secret redaction already covers the credential Phase 6 introduces |
| `app/scheduler/__init__.py`, `app/reporting/__init__.py` — empty reserved packages | The module boundaries are already chosen |

### 1.2 Category B — inferred, argued for here

* persisted **logical jobs and execution attempts** (§8) — without them a
  restart cannot tell a finished job from an interrupted one;
* an **atomic claim** and a **session-level advisory lock** (§9);
* **retry classification** (§10) — without it an unavailable exchange and a
  refused report are treated alike, which the Phase 2/5 contracts forbid;
* a **delivery record separate from the job record** (§14);
* **correlation ids** threaded through logs (§18).

### 1.3 Category C — belongs to a later phase

Carried from `docs/phase-5.md` §17: LLM-written report prose; parameter
optimisation; automated hypothesis-generation loops; browser / news / web
ingestion; gap backfilling; multi-symbol portfolio optimisation; the Freqtrade
cross-check adapter; a mandatory human-approval gate; statistical correction
for multiple comparisons.

### 1.4 The Phase 5 boundary test transition (approved, decision 8)

`tests/unit/test_phase5_acceptance.py::test_criterion_16_the_reporting_and_scheduler_packages_stay_empty`
asserts that `app/reporting/` and `app/scheduler/` contain **only** an empty
`__init__.py`. Phase 6's first module makes that test fail by design.

**Amend, never delete.** Emptiness was always a *temporary proxy* for the real
invariant. The first Phase 6 implementation commit replaces it, alone, with:

1. **No Phase 1–5 module may import `app.scheduler`, `app.reporting`, or any
   Phase 6 delivery implementation.** The dependency arrow points one way.
   This includes `app/api/` — see §17 for how `/health` still reports
   scheduler status.
2. **Phase 6 may depend on accepted Phase 1–5 public service boundaries** —
   `collect_all`, `evaluate_specification`, `persist_report`, the tracking
   repository read surface, `Settings`, and the shared model module.
3. **No circular dependency**, proved by walking the import graph rather than
   by grepping for names.

`test_criterion_16_phase5_contains_no_delivery_channel` is **not** amended: its
file list excludes Phase 6 packages, and it keeps passing precisely because
invariant 1 holds.

---

## 2. Policy: the held-out TEST authorization boundary (decision 1)

**Unattended scheduled jobs must not initiate new held-out TEST consultations.**

```
allow_new_test_consultation = false      # default, configuration
```

Scheduled automation **may**: collect market data; run DEVELOPMENT and
VALIDATION research; build Phase 5 reports eligible **without** a new TEST
consultation; retrieve and deliver already-persisted reports, including reports
whose evidence already includes a consultation made earlier under human
authorization.

Scheduled automation **may not** initiate a *new* TEST consultation.

**An additional boundary, not a replacement:**

| Layer | Question it answers | Owner |
|---|---|---|
| Phase 4/5 derived budget (`authorise_test_consultation`, `enforce_held_out_budget`) | *May this specification's held-out window be consulted at all?* | unchanged, accepted |
| Phase 6 scheduling gate (`allow_new_test_consultation`) | *May an **unattended** job be the thing that asks?* | new |

Both must permit an action. The gate can only ever make the system more
conservative; it can never authorise a consultation the budget refuses. A job
that would require one ends `SKIPPED` with
`error_class=test_consultation_not_authorised` — visible, and not an error.

### 2.1 Step 6 implementation: the gate as data

`app.scheduler.policy.HeldOutPolicy` is an immutable permission snapshot,
defaulting to refusal of new TEST consultations. `from_settings(settings)`
reads `Settings.atlas_allow_new_test_consultation`, whose environment variable
is exactly `ATLAS_ALLOW_NEW_TEST_CONSULTATION` (§21). The policy accepts only
booleans; environment parsing and validation remain in `Settings`.

* `check(requires_new_test_consultation=...)` returns the §2 `JobResult.skipped`
  on refusal, or `None` when this gate has no objection.
* `guard(work, requires_new_test_consultation=...)` returns a `JobCallable` for
  `run_scheduled_job(work=...)`. The guard checks **before** invoking work. It
  neither catches callback exceptions nor changes the context or result.
  Refusal therefore uses the accepted runner's normal terminal SKIPPED path.

The required classification describes the operation, not merely the presence
of TEST evidence. Public collection, DEV/VALIDATION work, reports that need no
new TEST consultation and retrieval of persisted TEST reports use `False`.
An operation that requires a new consultation uses `True`. The concrete job
must derive this from its trusted operation/evidence, never a caller's report
payload or `JobContext.config`. Those concrete jobs are still step 8/12 work.
This wrapper is a composition boundary, not a sandbox for arbitrary Python.

Setting the additional permission to true does **not** grant a budget waiver:
allowed work must still use the accepted Phase 4/5 public services and their
derived-budget checks. Step 6 imports none of those budget implementations
and adds no TEST research job or new way to spend the budget.

The policy writes nothing and opens no transaction. The runner remains the
only owner of claim/allocation, terminal persistence and locks. On contention
even the guard is not invoked: `NOT_RUN`, zero writes. No trigger dispatcher,
timer, startup/shutdown hook, retry or reconciliation is introduced. Canonical
fire-time identity is unchanged; two explicit sequential runner calls still
allocate two attempts, as in step 5. Scheduler duplicate-trigger semantics
belong to the later scheduling layer, not to this policy object.

---

## 3. Policy: cadences are configuration (decision 2)

The contract defines scheduling **mechanics**; it does not choose a universal
production cadence. Every interval is configured, with no privileged default
beyond the existing `COLLECTION_INTERVAL_SECONDS`.

Fixed regardless of cadence: a tick is identified by its canonical fire time
(§9.1), so changing the cadence changes job identity rather than silently
re-running history; a cadence shorter than a job's duration must not queue work
— the overlapping tick is `SKIPPED`, not delayed; cadence values are validated
at startup.

---

## 4. Scope decisions

| # | Candidate | Verdict | Rationale |
|---|---|---|---|
| 1 | Scheduled market-data collection | **IN SCOPE** | `README.md:129`, `docs/phase-2.md:120` |
| 2 | Scheduled research runs | **IN SCOPE, DEV/VALIDATION only** | `docs/architecture.md:213`; bounded by §2 |
| 3 | Scheduled Phase 5 report creation | **IN SCOPE**, for reports eligible without a new TEST consultation | `persist_report` refuses rather than duplicates |
| 4 | Report delivery | **IN SCOPE** | `docs/architecture.md:213`, `docs/phase-5.md` §17 |
| 5 | Telegram **outbound** notifications | **IN SCOPE** | Settings, health slot, redaction already exist |
| 6 | Telegram **inbound** commands / listener | **DEFERRED** (decision 7) | No inbound ingress, no authorization design in Phase 6 — §13 |
| 7 | Retry policy | **IN SCOPE** | Inferred (§1.2) |
| 8 | Idempotent job execution | **IN SCOPE** | Inferred (§1.2) |
| 9 | Job history / audit trail | **IN SCOPE** | `SystemEvent` already names the scheduler as a writer |
| 10 | Operational health / status | **IN SCOPE (extension only)** | §17; no new route, no boundary violation |
| 11 | Deployment scheduler integration | **IN SCOPE** | `docs/phase-5.md` §17; one Compose service |
| 12 | New TEST consultations from a schedule | **OUT OF SCOPE by policy** | §2 |
| 13 | Recomputing metrics in the delivery layer | **OUT OF SCOPE — prohibited** | §6 |
| 14 | Any order / account / balance path | **OUT OF SCOPE — permanently** | `dry_run_only: Literal[True]` |

---

## 5. Architecture

```
Phase 1–2   collectors   →  candles, collection_runs, data_quality_issues
Phase 3     backtest     →  experiments
Phase 4     research     →  hypotheses, specifications, hypothesis_evaluations
Phase 5     evaluation   →  analysis_reports, selection_decisions   (canonical, hashed)
                                  │
                                  │  report_id, report_hash, as_of, citations
                                  ▼
Phase 6     scheduler → scheduled_jobs + job_attempts
                      → formatter → delivery adapter → Telegram
                                  └→ deliveries + delivery_attempts
```

Phase 6 is the only phase allowed to be *late*: a missed schedule or an
undelivered message must never corrupt anything upstream of it.

### 5.1 Proposed modules

| Module | Responsibility | Writes |
|---|---|---|
| `app/scheduler/jobs.py` | job definitions: identity, schedule, the callable | nothing |
| `app/scheduler/research_jobs.py` | step 12: the research and report jobs (§9.8), kept apart so `jobs.py` keeps its accepted step 8 import boundary | nothing directly |
| `app/scheduler/policy.py` | the §2 authorization gate, as data | nothing |
| `app/scheduler/claims.py` | atomic logical-job claim + attempt creation (§8) | `scheduled_jobs`, `job_attempts` |
| `app/scheduler/locks.py` | session-level advisory lock lifecycle (§9) | nothing |
| `app/scheduler/runner.py` | claim → execute → record outcome | `job_attempts`, `system_events` |
| `app/scheduler/service.py` | process entry point; builds APScheduler from `Settings` | nothing |
| `app/reporting/formatter.py` | persisted report row → deterministic payload | nothing |
| `app/reporting/delivery.py` | `DeliveryAdapter` Protocol, `TelegramAdapter`, `NullAdapter` | `deliveries`, `delivery_attempts` |
| **shared read model** (§17) | job/delivery status for `/health`, outside Phase 6 packages | nothing |
| `app/main.py` (existing) | **unchanged** — the API process does not schedule | — |

`formatter.py` takes no session, so it *cannot* query.

---

## 6. Phase 5 remains the reporting authority

**The formatter may read a persisted report. It may not produce one.**

Prohibited in `app/reporting/` and `app/scheduler/`: recomputing any metric,
aggregate, ranking or suitability verdict; re-ordering `ranking.ranked`;
inferring a missing value; calling an LLM to write or rewrite a numeric
conclusion; importing `app.evaluation.aggregate`, `app.evaluation.selection` or
`app.evaluation.trusted` except for type hints.

Every message carries `report_id`, `report_hash` and `as_of`.

### 6.1 Resolution: the public report-construction façade (step 12)

**The gap.** §4 #3 puts scheduled Phase 5 report creation in scope, and §1.4
lets Phase 6 use `persist_report`. But `persist_report` needs a finished
payload, and building one requires `aggregate_runs` - an import this section
forbids in `app/scheduler/`. Phase 5 had no single public "build a report"
service; its callers (the `/research` route, the evaluation smoke script)
assemble the pipeline themselves.

**The resolution (approved).** One thin public function in the existing
public module `app/evaluation/report.py`:
`build_evaluation_report(session, *, specification_hash, split_role, as_of,
exchange=None, symbol=None, timeframe=None, report_id=None,
reuse_identical=False, settings=None) -> ReportBuild`.

It is **orchestration over accepted Phase 5 functions only**, in the order the
accepted `/research` route and smoke script already use:
1. read the persisted evaluations (`tracking.evaluations`);
2. judge each window's suitability (`judge_suitability`);
3. aggregate (`aggregate_runs`);
4. build the canonical payload (`build_payload`);
5. write it through `persist_report`, which still rebuilds the whole report
   from persisted rows, verifies it and enforces the held-out budget.

**What a caller can pass.** Only the query - specification hash, research
role, the optional exchange, symbol and timeframe - and the `as_of` instant.
It cannot pass metrics, aggregates, rankings, citations or evidence.

**The result.** Every Phase 5 refusal becomes a `ReportBuild` with a safe
reason code and a category (`no_evidence`, `budget`, `evidence`, `other`).
No message text is included, so a scheduler never needs to import
`selection` or `trusted` exception types. No Phase 5 algorithm or semantic
changes.

**Reuse.** Only on request (`reuse_identical=True`), and only on Phase 5's
own identity rule: a report whose rebuilt, verified `report_hash` is
identical to an existing row's is the same report. The new row is rolled
back inside a savepoint and the existing row is returned. The default
remains Phase 5's: an identical report regenerated later is appended and
audited, not refused.

**Imports.** `app/scheduler/` may import from Phase 5 **only**
`app.evaluation.report` (this façade and `verify_report`), never
`aggregate`, `selection`, `suitability` or `trusted`. A test walks the
imports to prove it.

---

## 7. Scheduler architecture

| | **A. APScheduler in the API process** | **B. Separate scheduler process, same image** | **C. External cron** |
|---|---|---|---|
| Reliability | Dies with the API | Own `restart: unless-stopped` | Strongest against app bugs |
| Restart behaviour | In-memory triggers lost | Boot reconciliation (§10.1) | Fresh process per tick |
| Duplicate execution | **Guaranteed** if the API is scaled | Prevented by claim + lock | Prevented by the same |
| Observability | Interleaved with request logs | Own stream, own component | Outside the application |
| Docker deployment | No Compose change | One service, same image | New host dependency |
| Testability | Hard — timers in a web app | Runner is a plain function | Schedule untested |

**Approved: B.** `/health` and `/research` are read-only and safe to scale;
binding timers to them would make scaling the read surface duplicate work.

```yaml
scheduler:
  build: { context: ., dockerfile: Dockerfile }
  restart: unless-stopped
  command: ["python", "-m", "app.scheduler.service"]
  depends_on: { postgres: { condition: service_healthy } }
```

### 7.1 Windows development path (decision 6)

**Production is the Compose scheduler service. There is exactly one scheduling
authority.** The documented developer path runs the same entry point, the same
runner, the same job definitions, the same identities and the same locks. It is
a *host* for the one scheduler, not a second one.

Forbidden: a Windows-only trigger mechanism, a different tick calculation, a
"dev mode" bypassing `job_attempts`, or running against a database a Compose
scheduler is also serving.

**SQLite developer mode is single-process only** and must be declared so at
startup: SQLite has no advisory locks, so the lock helper is a no-op there and
duplicate-execution safety rests on the atomic claim alone (§9.4).

---

## 8. Job persistence model — logical jobs and attempts

### 8.1 The contradiction this replaces

The earlier draft made `idempotency_key` unique on the run table *and* said a
retry is a new row. Both cannot hold: the second insert collides. The fix is to
stop conflating two different things.

| Concept | Meaning | Cardinality |
|---|---|---|
| **logical job** | one scheduled unit of work — this job type, for this fire time, under this configuration | exactly one row, ever |
| **attempt** | one execution of that logical job | 1..N rows, append-only |

```
logical_job_key = sha256(job_type | scheduled_for | config_identity)
attempt         = 1..N
```

### 8.2 Two tables — as implemented (step 2, revision `dffa20836c26`)

**`scheduled_jobs`** — one row per logical job. Its unique constraint is the
duplicate guard, and creating the row *is* the atomic claim.

| Column | Type | Why |
|---|---|---|
| `id` | int PK | |
| `scheduled_job_id` | str(36) **UNIQUE** | stable external identifier, so an attempt or a log line can name this job before its serial id is known |
| `logical_job_key` | str(64) **UNIQUE** | the claim; a second creator loses the race deterministically. `CHECK length = 64` |
| `job_type` | str(64) | `CHECK IN` (`collect_market_data`, `run_research`, `build_report`, `deliver_report`) |
| `scheduled_for` | UtcDateTime | the canonical fire time (§9.1), never a truncated `now` |
| `config_identity` | **Text** | the canonical JSON **text** that was hashed, stored verbatim (§8.4) |
| `created_at` | UtcDateTime | |
| *index* | `(job_type, scheduled_for)` | the retry and reconciliation lookup |

**No execution status column.** The earlier draft carried `terminal_status`
and `attempts_made` here as a cache for lease and retry decisions. They are
withdrawn: both are derivable from `job_attempts`, and a stored copy is a
second truth able to disagree with the audit — which is precisely the
disagreement an audit exists to prevent. The lease scan reads
`ix_job_attempts_status_started_at` instead, which is what it was indexed
for. Should profiling later show a real cost, a cache column may be added
*with the justification recorded*, and never as the authority.

**`job_attempts`** — append-only execution history.

| Column | Type | Why |
|---|---|---|
| `id` | int PK | |
| `job_attempt_id` | str(36) **UNIQUE** | stable external identifier |
| `scheduled_job_fk` | int FK → `scheduled_jobs.id`, `RESTRICT` | the parent, by row rather than by key text |
| `attempt` | int | 1-based; `CHECK attempt >= 1` |
| **unique** | `(scheduled_job_fk, attempt)` | **this** is the uniqueness that permits retries |
| `status` | str(16) | `CHECK IN` (`RUNNING`, `SUCCEEDED`, `FAILED`, `SKIPPED`) |
| `correlation_id` | str(36) | threads logs and `system_events` |
| `started_at` / `finished_at` | UtcDateTime / nullable | `CHECK` a `RUNNING` row has no finish and a closed one does; `CHECK finished_at >= started_at` |
| `report_id` | str(36) nullable, FK → `analysis_reports.report_id`, `RESTRICT` | the Phase 5 report produced, when one was — a real reference, not a label |
| `error_class` | str(64) nullable | `CHECK` a failed or skipped attempt carries a code and a succeeded one does not |
| `detail` | JSON nullable | structured, redacted, never a credential or payload |
| *index* | `(status, started_at)` | the boot-reconciliation scan of §10.1 |

The parent reference is `scheduled_jobs.id`, not `logical_job_key`. The key
is a 64-character hash that appears in one place; repeating it on every
attempt row would store the identity twice and invite the two copies to
disagree.

**Vocabulary versus shape.** The `error_class` *vocabulary* (§10) is
validated in the ORM, not by a CHECK constraint: that list grows as Phase 6's
steps land, and a database constraint would make every new failure mode a
migration — which is how a system ends up recording the wrong code because
the right one was inconvenient. What the schema enforces is the *shape*, and
shape is the part a writer bypassing the ORM could get wrong.

### 8.3 The attempt lifecycle, stated completely

The **sequence of attempts** is append-only: a retry is always a new row,
never an edit of an earlier one. An individual attempt row has exactly one
permitted transition, and the contract is this and nothing more:

```
INSERT   RUNNING only.
         finished_at IS NULL, error_class IS NULL.

UPDATE   exactly one close, RUNNING -> a terminal state:
             job_attempts       SUCCEEDED | FAILED | SKIPPED
             delivery_attempts  CONFIRMED_SUCCESS | FAILED | UNKNOWN
         It may set every terminal field at once - status, finished_at,
         error_class, detail, and report_id where applicable.
         It may change nothing else.

DELETE   never.
```

Everything outside that is refused, and each of these is a case a test names:

| Refused | Why it is not a special case |
|---|---|
| `INSERT` of any terminal state | an outcome with no execution behind it is not a record of anything: nothing claimed the job, nothing ran |
| `RUNNING` → `RUNNING` | a running attempt records no progress; there is nothing to update |
| a `detail`-only edit while `RUNNING` | same rule — the only UPDATE is the close |
| a `report_id`-only or `finished_at`-only edit while `RUNNING` | same rule |
| any update after terminal | the row is history at that point |
| terminal → `RUNNING` (reopen) | the retry that was meant is a **new row** |
| a second close, **even to identical values** | idempotence is not the property here; the audit records one close |
| a change to an identity field during the close | a close writes an outcome, it does not move or renumber an attempt |

The immutable set is the complement of the closeable one: the primary key,
the external attempt id, the parent foreign key, the attempt number, the
correlation id and `started_at`.

The single guarded close, in SQL:

```sql
UPDATE job_attempts
   SET status = :terminal, finished_at = :now, error_class = :code,
       detail = :detail, report_id = :report_id
 WHERE id = :attempt AND status = 'RUNNING'
```

The `AND status = 'RUNNING'` guard makes the close safe to *attempt* twice
from one code path, but it is not the enforcement — a statement that forgot it
would simply succeed. This is a weaker guarantee than Phase 5's
`analysis_reports`, which are strictly immutable and trigger-protected, and
the two must not be conflated: a report is evidence, an attempt is a log entry
about work.

#### How it is enforced

Stating the rule in the runner's UPDATE alone would leave it true of exactly
one code path, so it is enforced at both layers, for both attempt tables.

**ORM** (`app/database/models.py`), on every engine:

* `_reject_non_running_insert` refuses an insert that is not `RUNNING`, or
  that arrives carrying a `finished_at` or an `error_class`.
* `_reject_invalid_close` decides from the **persisted row**, not from
  SQLAlchemy's attribute history. It reads the stored row through the flush
  connection — the same transaction, before this row's UPDATE is emitted —
  and requires that the stored status is `RUNNING`, that the pending status is
  a terminal state for that table, and that no immutable column changed.
* `_reject_attempt_delete` refuses every delete.

  *Why the persisted row.* The first version asked history what `status` had
  been changed **from**. That is a different question, and its answer is empty
  whenever the caller never touched `status` (a `detail`-only edit), whenever
  the attribute was expired after a commit, and whenever a fresh `Session`
  loaded the row and changed one other field. Each of those was a way to edit
  a settled attempt (**P6S2-01**). History is now used only to see which
  columns the caller actually set — an unloaded column cannot have been set —
  and never to decide whether the row may be written at all.

**PostgreSQL**, via revision `dffa20836c26`, for writers that never load the
ORM:

* `atlas_require_running_attempt()` — `BEFORE INSERT`, the same three
  conditions as the ORM insert guard (**P6S2-02**).
* `atlas_reject_settled_attempt()` — `BEFORE UPDATE OR DELETE`: the stored row
  must be `RUNNING`, the new status must not be `RUNNING`, the immutable
  columns must be unchanged (compared as `to_jsonb(NEW) - closeable` against
  `to_jsonb(OLD) - closeable`, so the two layers state one rule), and every
  DELETE is refused.

These are **new** functions rather than a reuse of Phase 3's
`atlas_reject_experiment_mutation()`, because the rules are genuinely
different and one name should mean one thing. They signal with the same
`restrict_violation` errcode, because a caller should not need several
exception classes to hear that the schema refused to rewrite history.

SQLite has only the ORM guards — it has no triggers here — and single-process
operation is declared at startup for the reason §9.4 already gives. The ORM
tests therefore do not depend on the trigger to pass: they run on SQLite,
where the guard is the only thing there is, *and* again on PostgreSQL, where
they assert the ORM's own exception so that a trigger answering first would be
visible rather than mistaken for success.

#### The logical parents are stricter (P6S2-03)

`scheduled_jobs` and `deliveries` admit **no** UPDATE and **no** DELETE. Every
column on them is part of the identity that attempts cite: a changed
`scheduled_for` or `config_identity` would make `logical_job_key` describe a
job that no longer exists while every attempt still pointed at it, and the
duplicate guard would be guarding nothing. Enforced by `_reject_mutation` in
the ORM and by `atlas_reject_identity_mutation()` on PostgreSQL — a separate
trigger from the lifecycle one, which does nothing else: it creates no
attempt, claims nothing, allocates no retry and never touches a child row.

The Phase 5 tables keep their stronger guarantee unchanged, and
`tests/integration/test_phase6_postgres.py` asserts that adding the newer
triggers did not relax the older rule.

`PENDING` is not persisted. A logical job that has not been claimed has no row;
"pending" is the absence of one, which removes a whole class of stuck state.

---

### 8.4 `config_identity` and `logical_job_key` — the exact persisted form

One algorithm, defined in `app/database/identity.py` and nowhere else.

```
config_identity  = json.dumps(config, sort_keys=True,
                              separators=(",", ":"), ensure_ascii=False)
logical_job_key  = sha256( job_type    + "\x1f"
                         + canonical_utc(scheduled_for) + "\x1f"
                         + config_identity )
```

* **The column holds the hashed text itself.** Not a JSON column whose byte
  form is the driver's business, and not a rendering of some other stored
  shape: a reader who distrusts `logical_job_key` recomputes it from the
  column beside it. The same arrangement, for the same reason, as
  `analysis_reports.payload` and its `report_hash`.
* **Deterministic across process, platform, ordering and restart.** Key order
  is removed by `sort_keys`; list order is preserved, because `["BTC","ETH"]`
  is a different instruction from its reverse. `True` and `1` stay
  distinguishable, since JSON spells them differently — which matters because
  Python does not.
* **Values with no fixed text form are rejected, never guessed.** `float`,
  because `repr(0.1)` describes the binary representation rather than the
  number the caller meant; `Decimal` and `datetime`, because both already
  have a canonical spelling in this project and inventing a second one here
  is exactly the competing algorithm this section exists to prevent.
* **The separator is `\x1f`, not `|`.** A `|` is legal inside a JSON string,
  so with it `("a|b", "c")` and `("a", "b|c")` would hash alike. Canonical
  JSON escapes every control character, so Unit Separator cannot occur inside
  a field and the concatenation is unambiguous by construction.
* **The attempt number is not in the key**, and there is nowhere in the
  signature to put one. Folding it in would make a retry a new logical job
  and destroy the duplicate guard.
* `canonical_utc` is a deliberate second copy of `canonical_utc_text`
  (`app.backtest.config`): the schema's bottom layer must not import Phase 3.
  `tests/unit/test_phase6_schema.py` asserts the two agree
  character-for-character, so the duplicate is proven equal rather than
  assumed to be.

## 9. Concurrency, locking and claim lifecycle

### 9.1 Canonical schedule identity (decision 5)

`scheduled_for` is **the scheduler's canonical fire time, normalised to UTC** —
the instant the trigger nominates, taken from APScheduler, not
`datetime.now()` truncated to a bucket. Truncating an arbitrary wall clock
makes identity depend on when the process happened to wake up.

* All internal scheduling identity is **canonical UTC**. A cron-style trigger
  expressed in a local timezone is resolved to a UTC instant *before*
  `logical_job_key` is computed.
* **DST:** because identity is UTC, a repeated local hour produces two distinct
  UTC instants and therefore two distinct logical jobs; a skipped local hour
  produces none. Neither collides with the other's key.
* `config_identity` **includes the cadence/schedule identity**, so changing a
  cadence cannot collide with an old logical job that happened to share a fire
  time.

### 9.2 The lock is session-level, never transaction-scoped — as implemented (step 3)

`pg_advisory_xact_lock` is withdrawn. It would hold a database transaction open
across network collection, research execution, report building and a Telegram
call — a long-running transaction that pins a connection, blocks vacuum, and
turns any slow external call into database pressure.

**Session-level advisory lock on a dedicated connection**, in
`app/scheduler/locks.py` — the first Phase 6 runtime module, and locking only:
it claims nothing, inserts nothing, allocates no attempt number and
reconciles nothing.

#### The lock key

```
lock_key(logical_job_key) =
    int.from_bytes(sha256(logical_job_key.encode("utf-8")).digest()[:8],
                   byteorder="big", signed=True)
```

SHA-256 of the UTF-8 bytes; the **first 8 bytes**; read **big-endian, two's
complement signed**. Every step is a property of the input alone — no
`hash()` (Python randomises the string hash per process, so a lock built on it
would protect a job from itself and nobody else), no locale, no process salt,
no clock, no machine identity. The sign comes from the digest's top bit, so
the value spans the whole signed range `pg_try_advisory_lock(bigint)` accepts;
reading the same bytes as *unsigned* would overflow a bigint for half of all
inputs. Fixed vectors are pinned in `tests/unit/test_scheduler_locks.py`, and
the key is recomputed in a fresh interpreter with a different `PYTHONHASHSEED`
and required to match.

**No value is reserved.** Zero is a possible output of this rule like any
other, so it must never be used as a sentinel for "not a real lock" — an
earlier draft did exactly that, and a test asserted no real key could be zero.
That assertion was unprovable: it held for the sample that was tried and said
nothing about the key that has not been tried yet, and if a real key ever were
zero, a genuine lock would have been read as "no exclusion". What distinguishes
a real lock from the SQLite declaration is the `backend` field (§9.2.1).

#### The API

| Call | Meaning |
|---|---|
| `lock_key(logical_job_key) -> int` | pure derivation, above |
| `try_acquire_job_lock(connection, logical_job_key) -> LockHandle \| None` | `SELECT pg_try_advisory_lock(:key)`. `None` means another session owns this job — a normal outcome, not an error |
| `release_job_lock(handle) -> bool` | `SELECT pg_advisory_unlock(:key)`; returns whether the server confirmed |
| `job_lock(engine, logical_job_key, *, single_process_fallback=False)` | context manager owning a dedicated connection |

`LockHandle` carries `logical_job_key`, `lock_key` **and the connection that
owns it**. That is what makes ownership explicit: releasing "someone else's"
lock is not an expressible call, because a handle names its own connection.

**Never blocking.** `pg_try_advisory_lock`, never `pg_advisory_lock`. A runner
that cannot get the lock does not queue and does not wait — the tick becomes a
`SKIPPED` attempt with `lock_not_acquired` (§10.6) and the next fire time
comes around on its own. Waiting would build a backlog of work whose moment
has already passed.

#### 9.2.1 The safety invariant

**A PostgreSQL session that may still own an advisory lock must never go back
into the connection pool.**

A session-level lock lives on the *session*, and returning a pooled connection
does not end the session — so a connection handed back while it might still
hold a lock takes the lock with it, invisibly, into some later unrelated piece
of work, where nothing will ever release it. `Connection.close()` is therefore
not a cleanup step here; it is a **hand-back**, and it is only safe once
ownership is known to be clean.

Two safe outcomes, and every path reaches one:

| Ownership | Action |
|---|---|
| **confirmed clean** — nothing was granted, or `pg_advisory_unlock` returned `true` | close normally; the connection returns to the pool |
| **uncertain** — anything else at all | `Connection.invalidate()`, which drops the DBAPI socket, ends the PostgreSQL session, and releases whatever it held |

"Uncertain" is deliberately broad because the cost is asymmetric: discarding a
healthy connection costs one reconnection; pooling a lock-owning one costs a
job that can never run again until the process restarts.

**Acquisition (P6S3-01, P6S3-R01).** There is a window between PostgreSQL
granting the lock and the caller having anything that records it. The first fix
settled the outcome inside `try_acquire_job_lock` and discarded the session on
any `BaseException` before it was settled. That closed the window *inside* the
helper and left the one that matters most: the helper can finish, having
decided all is well, and be interrupted **on its way out** — after its own
`finally` has run, before the caller's `handle` is bound. At that instant the
server owns a lock, the helper is gone, the caller has no handle and no cleanup
installed, and its `finally: connection.close()` pools the owner. No exception
handler inside either function can cover it, because the gap is *between the
two frames*.

So ownership is no longer inferred; it is **recorded, in the scope that owns
the connection**:

```python
class _Outcome(StrEnum):
    NOT_ATTEMPTED  # nothing sent - nothing can have been granted
    IN_FLIGHT      # sent, answer not yet recorded - unknowable
    REFUSED        # server said false - it granted nothing
    GRANTED        # server said true - this session owns it
    RELEASED       # pg_advisory_unlock said true - ownership is over
```

`job_lock` creates an `_Ownership` record **before** it opens the connection
and passes it down. The acquirer writes each transition into it *before* it
returns — `mark_in_flight` immediately before the statement goes out,
`mark_granted` the instant the server says true and **before** any bookkeeping
or object construction. Every transition is a single attribute assignment,
which the interpreter cannot be interrupted part-way through. There is
therefore no instant at which PostgreSQL owns a lock and the connection's owner
does not know.

Only three states may return to the pool — `NOT_ATTEMPTED`, `REFUSED`,
`RELEASED`. `IN_FLIGHT` and `GRANTED` end the session. A refused acquisition is
*not* uncertain, so a contended tick still pools its connection; invalidating
on every overlap would cost a reconnection in the normal case.

The acquisition call sits **outside** the body's `try`. If it is interrupted —
inside the helper or in the handoff after it — control goes straight to the
outer `finally`, which reads the record and ends the session. No release is
attempted: the body never ran, the caller never received the handle, and
issuing further statements on a connection whose control flow was just
interrupted is not a way to become more certain about it.

**A handle is never evidence.** Cleanup is driven by the record and releases by
`record.lock_key`, because PostgreSQL can own a lock before Python has a usable
handle for it — `if handle is None: close()` was exactly the inference that
produced the original defect. A test asserts that `job_lock` contains no
`handle is/is not None` comparison at all.

**Who cleans up (P6S3-F01).** The record also decides *which layer* acts, and
the two modes are exclusive so that no connection is torn down twice:

| Call | Responsibility |
|---|---|
| `try_acquire_job_lock(conn, key, record=...)` — from `job_lock` | the caller sees every outcome and acts on it; the helper never invalidates |
| `try_acquire_job_lock(conn, key)` — the plain public call | nobody else can see the outcome, so the helper is responsible until a handle is returned |

For the plain call, any **exceptional** exit while the record says `IN_FLIGHT`
or `GRANTED` destroys the session before the exception escapes. `GRANTED`
matters most and was the defect: the server has said yes, the caller will never
receive a handle, and nothing else will ever release it. `REFUSED` is
conclusively safe in both modes, so a contended call costs no reconnection.

**The decision is driven by the exception, not by a flag.** A boolean set
immediately before `return` has a window between the two statements, and an
interruption landing there reads as "all finished" while the server holds the
lock — the same shape as P6S3-R01. An `except BaseException:` clause has no
such window: it runs if and only if control left the block abnormally, on
whatever line, including the `return` itself. A test counts calls to
`_discard_session` and requires exactly one for a failure inside `job_lock`.

**One gap remains, and it belongs to the signature rather than the code.** A
value returned normally is the caller's from the instant the frame pops; an
interruption between that instant and the caller binding it would strand the
lock. Nothing inside the helper can cover a window outside it. `job_lock`
exists to close it by keeping the record in the scope that owns the
connection, and a caller needing that guarantee should use `job_lock` rather
than the bare helper.

**Cleanup (P6S3-02).** The old cleanup caught `Exception`, which does not
include `KeyboardInterrupt` or `SystemExit` — and those arrive precisely when a
process is being torn down, which is when an unreleased lock matters most. The
session is now discarded when the unlock returns `false`, raises an
`Exception`, **or** raises any other `BaseException`.

**Exception precedence.** Two exceptions can be in flight — one from the body,
one from cleanup — and only one can propagate:

* **body raised** → make the session safe, then re-raise the **body's**
  exception. The cleanup failure is attached to it with `add_note()` and
  logged; it does not replace the error the caller actually needs, merely
  because the tidying-up also failed.
* **body succeeded** → make the session safe, then re-raise the **cleanup**
  exception, including `KeyboardInterrupt` and `SystemExit`, as themselves.

"Safe first" is the invariant; which exception surfaces is a reporting decision
made after the lock is no longer at risk.

Proved on a real `QueuePool` with `pool_size=1, max_overflow=0` — not
`NullPool`, where every connection is closed for real and the bug cannot occur,
so a green run would mean nothing. A pool of one makes reuse observable, and
each case asserts three independent things: a contender on a separate engine
can acquire the key, the next checkout has a **different backend PID**, and
`pg_locks` holds nothing.

#### Connection lifecycle

```
engine.connect().execution_options(isolation_level="AUTOCOMMIT")
  -> SELECT pg_try_advisory_lock(key)
       any BaseException before the outcome is settled
                    -> invalidate, re-raise          (§9.2.1, P6S3-01)
       not acquired -> yield None; close normally
       acquired     -> yield handle; the protected work runs here,
                       with NO transaction open
  -> finally: SELECT pg_advisory_unlock(key)
       returned true     -> close normally, back to the pool
       returned false    -> invalidate               (ownership disputed)
       raised anything   -> invalidate, then apply the
                            precedence rule          (§9.2.1, P6S3-02)
  -> finally: close
```

**Autocommit is not a detail.** The lock must be held with no transaction
open, or the design has merely swapped one long-running transaction for
another. A test reads `pg_stat_activity.state` for the lock connection *from a
second connection* and requires `idle`, not `idle in transaction`.

The trap this avoids — that a pooled hand-back does not end the session, and
so does not release the lock — is §9.2.1, along with the two defects that came
from getting it only half right.

#### Reentrancy: refused, not counted

PostgreSQL advisory locks are session-reentrant — a second acquisition on the
same session succeeds and increments a counter, requiring a matching number of
unlocks. **The helper refuses the second acquisition** and raises
`LockReentrancyError`. That counter is a liability in application code: one
exception unwinding one level of it leaves the lock held for the life of the
connection, and nothing in the system would notice. Refusing turns a silent
leak into a loud error at the point where the mistake was made. The refusal is
per key — a different key on the same connection is fine.

Returning `None` here would have been worse than raising: `None` means
*someone else holds this*, and saying that when *you* hold it is a lie the
caller would act on.

#### Crash and process death

A session-level lock belongs to the connection. When the process dies the
connection drops and PostgreSQL releases the lock — Atlas performs no cleanup,
so Atlas cannot fail to perform it. This is why the *lock* needs no lease; the
attempt row is a different matter and is what §10.1's lease is for. Tested
with a real child process that is killed, not with a mock.

#### SQLite

SQLite has no advisory locks, so `job_lock` **raises**
`UnsupportedLockBackend` by default. A silent no-op would be the worst
available outcome: two processes would each believe they were serialised, both
would run the same job, and the duplicated work would surface far from its
cause.

`single_process_fallback=True` is the documented local developer path (§7.1) —
an explicit declaration that this deployment runs one process and needs no
cross-process exclusion. It is not an emulation, and the handle says so in
fields a caller can branch on rather than in a magic number:

| Field | PostgreSQL | SQLite fallback |
|---|---|---|
| `backend` | `"postgresql"` | `"sqlite_single_process_fallback"` |
| `exclusion_guaranteed` | `True` | `False` |
| `connection` | the owning connection | `None` |
| `lock_key` | the derived key | the derived key (carried for traceability only) |

`describe()` reports `backend` and `exclusion_guaranteed`, so a log line from
the fallback cannot read like one from a real acquisition. The bare `acquired:
True` field the first draft logged is gone: it was identical in both cases.

**What `single_process_fallback=True` actually means**, stated in full because
an understatement here is what produces duplicated work:

* **no PostgreSQL advisory lock exists** — nothing was sent to any server;
* **no cross-process exclusion exists** — a second process running the same
  job at the same time is not prevented, detected or recorded;
* **no cross-thread or cross-task exclusion exists either** — this is not an
  in-process mutex, and two threads or two asyncio tasks in *one* process are
  equally unserialised;
* therefore **later scheduler code must serialise local execution itself** —
  an in-process mutex, or a single-threaded scheduler — if concurrent
  execution on SQLite is possible at all.

That serialisation is not implemented in step 3. This flag records a property
of the deployment; it does not create one.

### 9.3 The lifecycle

```
1. acquire          pg_try_advisory_lock(hash(logical_job_key))
                    on a dedicated connection, non-blocking.
                    Not acquired → another runner owns this job → NOT_RUN,
                    and NOTHING is written (see below). Never queue, never wait.

2. claim            BEGIN
                      INSERT INTO scheduled_jobs (logical_job_key, …)
                        ON CONFLICT (logical_job_key) DO NOTHING
                      -- decide: new claim, or a retry of an existing job
                      INSERT INTO job_attempts (…, attempt = n+1, status='RUNNING')
                    COMMIT                      ← short, milliseconds

3. execute          No claim transaction is open.
                    Phase 1–5 calls manage their own short transactions.
                    Network, research, report building, delivery happen here.

4. record           BEGIN
                      UPDATE job_attempts SET status = <terminal>,
                             finished_at, error_class, detail, report_id
                       WHERE id = :attempt AND status = 'RUNNING'   (§8.3)
                    COMMIT                      ← short

5. release          finally: pg_advisory_unlock(key), always, on every path.
```

**One statement, not two.** An earlier draft also wrote `terminal_status` and
`attempts_made` back to `scheduled_jobs` here. Those columns do not exist
(§8.2): the logical row carries no execution state, so there is nothing on it
to update, and the outcome of a job is read from its attempts. The close is a
single UPDATE that sets every terminal field at once — which is also what the
lifecycle permits, since a second UPDATE of the same attempt is refused (§8.3).

The claim is committed *before* the work starts, so a crash leaves evidence
that the work began.

### 9.4 Crash and restart behaviour

* **Process death releases the lock automatically.** A session-level advisory
  lock is bound to the connection; when the process dies the connection drops
  and PostgreSQL releases it. No lease is needed for the *lock*.
* The **attempt row** is a different matter: it stays `RUNNING`, because nobody
  was alive to close it. That is what the configured lease is for (§10.1).
* On boot, reconciliation closes stale `RUNNING` attempts as
  `FAILED` / `interrupted` and **does not execute anything directly**. Work
  re-enters through the normal path: next fire time → claim → lock → retry
  classification.
* **SQLite:** no advisory locks. The claim (`INSERT … ON CONFLICT DO NOTHING`)
  still prevents duplicate *logical jobs*, but two concurrent processes could
  both create attempts for one job. Hence single-process only, declared at
  startup (§7.1).

---

### 9.5 Claiming a job and allocating its attempt — as implemented (step 4)

`app/scheduler/claims.py`. Two operations: the `scheduled_jobs` row that says
*this unit of work exists*, and the `job_attempts` row that says *an execution
of it has begun*. Nothing executes, classifies an error, decides a retry or
reconciles anything.

#### The claim is the INSERT

```sql
INSERT INTO scheduled_jobs (...) VALUES (...)
     ON CONFLICT (logical_job_key) DO NOTHING
  RETURNING id
```

A `SELECT` followed by an `INSERT` is not a claim — it is a guess with a race
in the middle, and under two concurrent runners it yields either a duplicate
row or an unexplained integrity error. The duplicate guard is the unique
constraint, and the operation that consults it is one statement.

**`RETURNING`, not `rowcount`.** The first implementation read
`rowcount == 1`, which is correct on SQLite and *always false* on PostgreSQL —
psycopg3 reports `-1` for this statement. Every claim would have said
`ALREADY_EXISTS`, including the one that created the row: the data correct, the
outcome a lie, and the unit suite green. `RETURNING` yields one row when the
insert happened and none when the conflict clause swallowed it.

| Outcome | Meaning |
|---|---|
| `CREATED` | this process inserted the row; it is first to reach this job |
| `ALREADY_EXISTS` | the row was already there — normal, and expected for a retry |
| `LOCK_NOT_ACQUIRED` | the lock was contended; nothing was read or written |

#### Identity is derived, never accepted

The caller supplies what the job *is* — type, fire time, configuration — and
this layer computes `config_identity` and `logical_job_key` with the §8.4
functions. There is no parameter for a key. Accepting one would let two callers
who disagree about canonicalisation claim "the same" job under different keys,
and the constraint would never notice.

A stored row bearing our key is checked against the identity it should
describe. A mismatch raises `ClaimIdentityMismatch` rather than being treated
as the same job: it means the row is corrupt or SHA-256 collided, and either
way attaching this execution to it would run our work against someone else's
record. This is distinct from the 64-bit *lock* key, which is a truncation and
may collide at the ordinary rate — a lock collision costs two unrelated jobs
some serialisation, and `logical_job_key` remains the authoritative identity.

#### Lock ownership: the caller holds it, and passes the handle

The helper never acquires the lock. It cannot: the lock must outlive the claim
transaction, because it protects the *execution* that follows the commit, and
Step 3's context manager releases on exit. Acquiring it internally would also
force the runner into a nested acquisition, which §9.2 refuses outright.

Passing the `LockHandle` makes the evidence checkable — the handle names the
job it was taken for, and the claim derives the key independently and compares.
Locking job A while claiming job B is therefore not expressible.

`lock=None` means contention: `LOCK_NOT_ACQUIRED`, and **nothing is written —
not even a `SKIPPED` attempt**, because no execution was attempted. A row
saying "we skipped" would be a claim about work that was never reached.

#### Attempt allocation

`MAX(attempt) + 1` under the caller's lock, with the unique constraint on
`(scheduled_job_fk, attempt)` as the backstop. The lock is the mechanism; the
constraint is what makes a broken lock discipline fail loudly instead of
silently duplicating. It is deliberately **not** caught and retried — a
concurrent allocation means the lock was not held, and papering over that would
hide the defect.

The caller cannot choose the number: an attempt number is a position in this
job's history, and a caller that could pick one could overwrite history or
leave a hole in it. Numbers are 1-based, increasing per parent, unique per
parent, not globally unique. A rolled-back allocation commits nothing and so
leaves no gap — but this contract does **not** promise a mathematically gapless
history, because nothing in the schema enforces one.

Allocating attempt 2 proves only that another execution *can* be recorded. It
is not a retry policy; backoff, retryable-error classification and attempt
limits are later steps.

#### Transaction boundary

```
acquire job lock (dedicated connection, held across all of this)
  └─ BEGIN
       claim scheduled job        ← ON CONFLICT DO NOTHING RETURNING
       allocate RUNNING attempt   ← MAX(attempt) + 1
     COMMIT                        ← short; milliseconds
  └─ execution would begin here (step 5), with no transaction open
release
```

Neither helper commits — asserted against their parse trees — so the caller
owns one transaction and the claim and its first attempt land together or not
at all. The lock rides a different connection from the session, so the
session's commit and close cannot end the session holding the lock.

#### What step 4 does not touch

`scheduled_jobs` stays immutable: no status, no counter, no last result. The
attempts remain the audit truth. Re-claiming an existing job is a pure read —
which the Step 2 immutability trigger would enforce anyway, since an update
would raise.

### 9.6 The runner lifecycle — as implemented (step 5)

`app/scheduler/runner.py`. One function that orders the accepted primitives,
plus a narrow `close_attempt` helper. It runs no real job: the work is a
callback, so the lifecycle is provable before any collection, research or
report job exists.

#### Public surface

| Name | Purpose |
|---|---|
| `run_scheduled_job(*, engine, session_factory, job_type, scheduled_for, config, work, correlation_id=None, now=utcnow) -> RunReport` | the whole §9.3 lifecycle, once |
| `close_attempt(session, attempt, *, status, finished_at, error_class, detail, report_id)` | the one permitted UPDATE |
| `JobResult.succeeded(...)` / `JobResult.skipped(error_class, ...)` | what a callback returns |
| `JobFailure(error_class, detail=...)` | what a callback raises to classify a failure |
| `JobContext` | identifiers plus the job's own configuration |
| `RunOutcome` | `SUCCEEDED` \| `SKIPPED` \| `FAILED` \| `NOT_RUN` |

`FAILED` is deliberately **not** constructible as a return value. It is what
happens when a callback raises; making it returnable would turn "it went
wrong" into an easy default and let the classification drift towards whatever
was convenient.

#### Correction to §10.6 — contention persists nothing

§9.3 and §10.6 originally said a contended lock produces a `SKIPPED` attempt
with `lock_not_acquired`. **That is not implementable, and it was wrong.** An
attempt needs a `scheduled_jobs` parent; a parent needs a claim; a claim needs
the lock that was just refused. Claiming without the lock would break the
Step 4 precondition and race exactly where the lock exists to prevent racing.

It is also the wrong record: a `SKIPPED` attempt asserts that an execution
started and declined to do its work. Under contention nothing started — another
runner is already doing it. So the runner returns `RunOutcome.NOT_RUN` and
writes nothing: no job row, no attempt, no `SKIPPED` row. Accepted Step 4
already behaved this way (§9.5); this aligns the text with it.

Contention remains observable through the return value and the log line; §12's
guarantee that a *job-level* skip is persisted and observable is untouched.

#### Lock lifetime and transaction boundaries

```
acquire lock (dedicated connection, held for the WHOLE lifecycle)
  ├─ BEGIN  claim + allocate RUNNING  COMMIT   ← short
  ├─ run the callback                          ← NO transaction open
  ├─ BEGIN  close the attempt once    COMMIT   ← short
  └─ release
```

The runner owns the lock here — unlike the claim layer, which requires the
caller to hold it — because the runner *is* that caller. It acquires once,
passes the handle down, and releases on every path.

Two separate sessions, not one reused: the claim session is committed **and
closed** before the callback, and a second is opened afterwards. Work can take
minutes, and a transaction held across it pins a connection and blocks vacuum —
the same objection §9.2 raised against transaction-scoped locks. Verified from
the server's side: while the callback runs, no backend on the database is
`idle in transaction`, and the advisory lock is still held.

#### Terminal semantics

| Outcome | Stored | Notes |
|---|---|---|
| callback returns `JobResult.succeeded()` | `SUCCEEDED`, `finished_at`, redacted `detail`, optional `report_id` | |
| callback returns `JobResult.skipped(cls)` | `SKIPPED`, `finished_at`, `error_class` | terminal; **no further attempt is created** |
| callback raises `JobFailure(cls)` | `FAILED`, `finished_at`, that class | |
| callback raises any other `Exception` | `FAILED`, `unhandled_error` | |
| callback raises `KeyboardInterrupt`/`SystemExit` | `FAILED`, `interrupted` | then re-raised |

`unhandled_error` is new to `JobErrorClass` in this step. It is the first step
that can *have* an unclassified failure: the CHECK constraint requires a code
on every `FAILED` attempt, and inventing a specific cause for an exception
nobody anticipated would be a worse lie than admitting the class is unknown.
No migration — §8.2 keeps this vocabulary in the ORM precisely so it can grow.

#### Exception precedence

1. A callback `Exception` is recorded as `FAILED` and **returned**. A failed
   job is an ordinary outcome for a scheduler; raising would force every
   caller to wrap the runner to learn what the return value already says.
2. A callback `BaseException` that is not an `Exception` is recorded and then
   **re-raised**. Recording first means the attempt is not silently lost;
   re-raising means a shutdown that was asked for still happens.
3. If *closing* fails, `AttemptNotClosed` propagates, chained from the callback
   error when there was one. Never swallowed: a caller told "FAILED was
   recorded" when nothing was written would trust a record that does not
   exist. The attempt is left `RUNNING` and durable.

Terminal-session cleanup catches `BaseException` as well: rollback/close
failures cannot replace `AttemptNotClosed` or its original work-error cause.
Only exception type names enter diagnostics. After rollback and close, the
runner verifies the retained connection is closed and the Session has no
transaction. Otherwise it invalidates the Session; a separately retained
Connection provides a discard fallback if Session invalidation fails.
Completed normal cleanup does not trigger invalidation. A cleanup failure
after a successful commit does not change the durably recorded outcome;
resources are made safe and any original work interruption still propagates.

#### Durable detail is allow-listed, not merely redacted

§16 says the schema cannot prove what is in a JSON column, so the writer must.
The first version was generic redaction plus a key cap, and **that was not
enough** (P6S5-01). Redaction asks *"does this key look sensitive?"* — a field
called `report_payload`, `response_body` or `config` passes that test
effortlessly, because it is not a credential; it is simply a thing that must
never reach an append-only table. A key cap does not help either: one key is
enough to carry a whole report body.

So the question is inverted. **Nothing is stored unless the schema names it.**

| Field | Type | What it is |
|---|---|---|
| `error_type` | `str` | an exception class name, written by the runner |
| `partial` | `bool` | §10.2 — a gap stays a gap, and says so |
| `attempted`, `rows`, `candles`, `markets`, `duration_ms` | `int` ≥ 0 | counts and durations |
| `collection_run_id`, `experiment_id`, `evaluation_id`, `report_id`, `report_hash`, `report_kind` | `str` | pointers at rows that hold the real data |
| `window_start`, `window_end`, `timeframe` | `str` | the window the work covered |
| `symbols` | `list[str]` | a market list, bounded |

Strings are capped at 128 characters, lists at 32 items, counts are
non-negative, and `bool` is checked before `int` because `bool` is a subclass
of it. **Nesting is never kept** — a schema that allowed it would have to
decide how deep is too deep, and every such limit is one a payload can be
shaped to fit.

The order is fixed: **allow-list → type and shape → redaction → persistence**.
Redaction still runs, as a second defence for a legitimate field handed
something it should not have been.

**Unapproved fields are dropped, not rejected.** Both were permitted; dropping
is the one that cannot make a mistake worse. Rejecting would fail — or worse,
strand — an attempt whose work genuinely succeeded and whose only fault was
its logging. The work's outcome is the important fact; the diagnostic gives
way. A dropped name may itself contain a payload. Only plain string names
matching `[A-Za-z_][A-Za-z0-9_]{0,63}` in full may enter `dropped_fields` in a
`runner.detail_fields_dropped` log line. Other names are replaced with fixed
placeholders during validation and counted as `unsafe_dropped_field_count`;
neither their raw names nor their values enter diagnostics. Non-string keys
are never stringified.

Not configurable. A caller that could opt out would, on the day it was
inconvenient.

A raised exception's **type name only** is stored. `str(exc)` is excluded: an
exception message is exactly how a connection string reaches durable storage,
and `job_attempts` is append-only.

#### What step 5 does not do

No retry policy, no backoff, no attempt limit; no reconciliation of a stale
`RUNNING` attempt (§10.1, step 7) — a crash mid-work deliberately leaves that
row visible; no scheduling, no APScheduler, no real jobs. A second run of the
same job allocates attempt *n+1*; nothing ever reopens an earlier attempt.

### 9.7 The collection job — as implemented (step 8)

`app/scheduler/jobs.py` (§5.1): the first concrete job. It composes the
accepted Phase 2 `collect_all` (§1.4) with the accepted runner and adds no
lifecycle of its own. It writes nothing directly; the runner writes the job
tables and Phase 2 writes its own.

| Name | Purpose |
|---|---|
| `CollectionJob.from_settings(settings)` | the job's identity: exchange id, symbols, timeframes and **cadence** (`COLLECTION_INTERVAL_SECONDS`) |
| `CollectionJob.config()` | the canonical configuration the runner hashes into `config_identity` (§8.4, §9.1) |
| `run_collection_job(*, engine, session_factory, scheduled_for, settings, exchange_factory=PublicExchange.create, policy=None, correlation_id=None, now=utcnow) -> RunReport` | one fire time, through `run_scheduled_job` |
| `collection_result(summary, *, started, finished)` | the §10.1/§10.2 classification of one pass |

**Identity.** Built from `Settings` by trusted code; there is no config
parameter. The cadence is inside `config_identity`, so a changed cadence is a
different logical job for the same instant (§9.1). `scheduled_for` must be
timezone-aware — the trigger's fire time, never a naive value that could mean
any zone. List order is preserved because it is the order `collect_all` walks.

**Lifecycle.** Unchanged: lock → claim + `RUNNING` commit → held-out gate →
collection → terminal close → release. Under contention the runner returns
`NOT_RUN` before the callback, so no exchange client is built and nothing is
fetched. The callback builds the client, runs one pass on a session of its
own, and closes both on every path. It does not read `JobContext.config`: what
to collect comes from the same `Settings` that produced the identity.

**Held-out gate.** Public collection never initiates a TEST consultation, so
its §2.1 classification is the module constant
`COLLECTION_REQUIRES_NEW_TEST_CONSULTATION = False`, applied through
`HeldOutPolicy.guard`. It cannot be overridden by configuration or context.
The job imports nothing from research or evaluation and reaches no budget.

**Classification.**

| Pass | Attempt |
|---|---|
| every series `succeeded` | `SUCCEEDED`, `partial=false` |
| any series `partial`, or some (not all) `failed` | `SUCCEEDED`, `partial=true` — a gap stays a gap (§10.2) |
| every series `failed` | `FAILED`, `upstream_unavailable` (§10.1) |
| client construction or the pass itself raises | `FAILED`, `unhandled_error` (runner) |

A successful attempt's `detail` holds `attempted` (series), `markets` (series
not failed), `rows` (candles fetched), `candles` (stored), `partial`,
`duration_ms`, and `window_start`/`window_end`, which bound the `started_at` of
every `collection_runs` row the pass wrote. Each series' own outcome and Phase 2
`error_code` live on its `collection_runs` row. The runner stores only the
exception type for a failure (§9.6), so a `FAILED` attempt carries
`{"error_type": "JobFailure"}` and its runs are found by series and time.

**Not in step 8.** No trigger, timer or service (step 13); no retry or backoff
— §10.1's retry column has no implementation step yet, and none is implied.
The next fire time is a new logical job, and Phase 2 resumes each series from
its newest stored candle, so a missed pass is caught up rather than re-run.
Re-running the *same* fire time follows the runner: attempt *n+1*, with
Phase 2's unique candle constraint keeping the data idempotent.

**Limitations, stated.** `collect_all` does not return `collection_runs` ids,
so the attempt cites the pass by time window, not by id. Phase 2 opens each
series' short transaction before that series' fetch, so one collector
transaction can be open during one bounded request — the runner's own sessions
are closed throughout. A process killed mid-pass leaves the attempt `RUNNING`
for §10.1. Series already committed stay committed; the in-flight series'
run row was only flushed, so it rolls back with the dead session and leaves
no record. The lease must exceed the longest collection pass.

### 9.8 The research and report jobs — as implemented (step 12)

`app/scheduler/research_jobs.py`. It composes Phase 4's
`evaluate_specification` and the Phase 5 façade of §6.1 with the accepted
runner, and adds no lifecycle of its own.
- **Imports:** from Phase 5 it imports only `app.evaluation.report`.
- **Module:** it is a separate file because the accepted step 8 test pins
  `jobs.py` to the collection job's narrower import boundary.

| Name | Purpose |
|---|---|
| `ResearchJob(specification_id, specification_version, split_role, cadence_seconds)` | one stored specification version, on `development` or `validation` only; `test` is refused at construction |
| `run_research_job(*, engine, session_factory, scheduled_for, job, settings, policy=None, correlation_id=None, now=utcnow) -> RunReport` | one fire time, through `run_scheduled_job` |
| `ReportJob(specification_hash, split_role, cadence_seconds)` | one walk-forward summary of one rule and research role |
| `run_report_job(*, engine, session_factory, scheduled_for, job, settings, policy=None, correlation_id=None, now=utcnow) -> RunReport` | one fire time; the report's `as_of` is the fire time |

**Identity.** A definition is built by trusted code and hashed into
`config_identity`, cadence included. Neither job reads `JobContext.config`.

**Research job.**
- **Where the inputs come from:** the stored rows.
  - The rules come from the specification record.
  - The hypothesis is its latest stored version. Its canonical document is
    re-validated by the Phase 4 model and must hash to the record.
  - The window is the one the hypothesis declared.
- **Held-out gate:** DEV/VALIDATION research never needs TEST, so
  `RESEARCH_REQUIRES_NEW_TEST_CONSULTATION = False` is applied through
  `HeldOutPolicy.guard`.
- **Outcomes:**

| Outcome | Attempt |
|---|---|
| evaluation recorded | `SUCCEEDED`, `detail` = `evaluation_id`, `experiment_id` |
| verdict `INVALID_DATA` | `SKIPPED`, `no_qualifying_evidence` (§10.3), with the same pointers |
| Phase 4 boundary refusal (unaccepted rule, unverifiable hypothesis, period guard) | `FAILED`, `research_refused` |
| anything else | `FAILED`, `unhandled_error` (runner) |

**Report job.**
1. Persisted reuse.
2. The §2 gate, through `HeldOutPolicy.check`. The report job does not use
   `guard`, because retrieval must come before the gate.
3. The Phase 5 façade, with `reuse_identical=True`.
4. The Step 10 formatter check: the row verifies and renders
   `integrity_verified`.
5. Commit.

A `test` role makes the report TEST-dependent. Rebuilding it is a new
consultation, so both the gate and Phase 5's own budget, which `persist_report`
enforces, must permit it. `ATLAS_ALLOW_NEW_TEST_CONSULTATION` never bypasses
that budget.

| Outcome | Attempt |
|---|---|
| report created or reused | `SUCCEEDED`, `report_id`, `detail` = `report_id`, `report_hash`, `report_kind` |
| TEST-dependent and the gate refuses | `SKIPPED`, `test_consultation_not_authorised` (§10.5) |
| Phase 5 budget refusal | `SKIPPED`, `test_budget_exhausted` (§10.4) |
| no evaluations, or aggregation refused | `SKIPPED`, `no_qualifying_evidence` |
| untrusted evidence, incomplete provenance, `as_of` before evidence | `SKIPPED`, `report_evidence_refused` (§10.4) |
| any other Phase 5 refusal, or a rendering that does not verify | `FAILED`, `report_refused` |
| formatter or persistence raises | `FAILED`, `unhandled_error`; nothing is written |

**Idempotency.**
- **Research:** an earlier terminal attempt of the same logical job that
  recorded an evaluation is that job's answer. Attempt *n+1* returns it,
  with no new experiment or evaluation.
- **Report:** an earlier successful attempt whose report still verifies is
  that job's answer. It is retrieved, not rebuilt, so a TEST-dependent report
  is not consulted again.
- **Across jobs:** a rebuild whose verified hash equals an existing row
  reuses that row (§6.1). Two logical jobs asking the same question at the
  same `as_of` therefore share one report.
- **Contention:** as in §9.6, `NOT_RUN` with zero writes.

**Delivery is a separate truth.** The jobs neither read nor write `deliveries`
or `delivery_attempts`. A confirmed or `UNKNOWN` delivery changes nothing, and
the delivery trigger is step 13 (§14.5).

**New error codes.** `research_refused`, `test_budget_exhausted` and
`report_evidence_refused` join `JobErrorClass`. The vocabulary lives in the
ORM, so this needs no migration (§8.2).

**Limitations, stated.**
- **Crash window:** a process that dies after its research commit but before
  the attempt closes leaves an evaluation that attempt *n+1* does not know
  about. Re-running then appends a second DEV/VALIDATION evaluation. That is
  append-only and budget-neutral, and no exactly-once claim is made. A report
  in the same window is deduplicated by the identity rule.
- **Report kind:** one walk-forward summary per definition. Selection-ranking
  reports stay a human/Phase 5 action.
- **No wiring:** definitions are built by trusted code. `Settings` binding,
  triggers and the service are step 13.

### 9.9 The scheduler service — as implemented (step 13)

`app/scheduler/service.py` and `app/scheduler/pipeline.py` add the process,
APScheduler and the per-fire pipeline. They contain no collection, research,
report, formatting, delivery, policy, lock, claim or reconciliation logic of
their own.
- **Dependency:** `APScheduler>=3.10,<4.0`, pinned to `APScheduler==3.11.3`
  and `tzlocal==5.4.4` in the lock.
- **Entry point:** `python -m app.scheduler.service`, run as the Compose
  `scheduler` service (§7).

**Configuration.** `SchedulerConfig.from_settings` validates everything
before an engine connects or a timer exists. A refusal exits with code 2,
logged by error type only.
- **One startup boundary (remediation P6S13-01).** `main()` builds
  `Settings` inside the same refusal boundary as `SchedulerService`.
  - A parsing or validation error therefore also exits 2. It logs
    `scheduler.refused_to_start` with `stage=settings` and an allow-listed
    `error_type` (`STARTUP_REFUSAL_TYPES`, otherwise `unexpected`).
  - The `ValidationError` is never rendered: no traceback, no `str`/`repr`,
    no `input_value`. That logging uses the unvalidated defaults
    (`Settings.model_construct()`).
  - Service-level refusals log `stage=service`.
  - A valid service that fails to start or run, for example with the
    database unreachable at the boot reconciliation, logs
    `scheduler.failed` by type, is stopped, and exits 1.
- **Refused:** a missing interval or lease, an unknown zone, a `test` research
  role, a malformed definition, and delivery recipients that are not allowlist
  names or are set without Telegram.
- **SQLite** is refused, because the advisory lock is the exclusion.
- **Disabled** (`SCHEDULER_ENABLED=false`): the service idles until it is
  stopped and schedules nothing. Exiting instead would loop under
  `restart: unless-stopped`.

**APScheduler.**
- **Scheduler:** a `BackgroundScheduler` with two interval jobs: the pipeline
  every `SCHEDULER_PIPELINE_INTERVAL_SECONDS`, and Step 7 reconciliation every
  `SCHEDULER_RECONCILIATION_INTERVAL_SECONDS`.
- **The grid:** both triggers start at the fixed anchor `2000-01-01T00:00:00Z`.
  A fire time is therefore the same on every host and after every restart.
- **Fire time:** `FireTimeExecutor` gives each job APScheduler's own scheduled
  run time. That instant, normalised to UTC, is every stage's `scheduled_for`
  (§9.1).
- **Overlap and misfires:** `max_instances=1` drops an overlapping fire rather
  than queueing it. `coalesce=True` collapses a backlog to its latest fire.
  `SCHEDULER_MISFIRE_GRACE_SECONDS` drops a fire that is too late.
- **Not the authority:** these are conveniences. The runner's advisory lock is
  the correctness authority, so a second process gets `NOT_RUN` (§9.6).
- **Missed fires:** fires missed while the service was down are not replayed.
- **Errors from scheduled work (remediation P6S13-02).**
  - Any `BaseException`, `KeyboardInterrupt` and `SystemExit` included,
    becomes an `EVENT_JOB_ERROR` event. This is APScheduler's own `run_job`
    rule. The event carries `ScheduledWorkError(<type name>)`, never the
    original exception, and `scheduler.fire_failed` logs the type only.
  - The exception is never re-raised into the thread pool, whose completion
    path would hand it to APScheduler's `exc_info` logging.
    `FireTimeExecutor._run_job_error` replaces that method: it releases the
    instance count and logs the type only.
  - Before the exception leaves the work, the runner has already closed the
    attempt `FAILED` and released the lock, and the pipeline runs no later
    stage. A `BaseException` also ends that batch of coalesced run times.
  - The scheduler keeps its schedule.

**Boot and shutdown.**
1. Validate the configuration.
2. Run Step 7 `reconcile_stale_attempts`, in bounded pages. It executes
   nothing.
3. Register the two jobs and start the scheduler.

SIGINT, SIGTERM or SIGBREAK stops the scheduler, waits for a running fire
and disposes the engine.

**The per-fire pipeline (`run_pipeline`).** For one fire time T, in order:
1. the Step 8 collection job;
2. each Step 12 research job;
3. each Step 12 report job;
4. a `deliver_report` job per report definition and allowlisted name, which
   calls only the Step 11 `deliver_report`.

How the stages relate:
- **Identity:** every stage is its own logical job (`job_type`, T,
  `config_identity`), with its own lock, claim and attempts.
- **Delivery reads persisted state:** it delivers the report recorded on the
  `SUCCEEDED` attempt of *this fire's* report job, read from `job_attempts`.
  With no such attempt it is `SKIPPED` / `no_qualifying_evidence`; it never
  assumes the report stage succeeded.
- **A stage that raises** is logged by error type, and the next stage still
  runs.
- **Delivery outcomes:**

| Step 11 outcome | Delivery job attempt |
|---|---|
| `confirmed_success`, `already_delivered` | `SUCCEEDED` |
| `unknown`, `unknown_not_resent` | `SKIPPED`, `delivery_unconfirmed` |
| `attempts_exhausted` | `SKIPPED`, `delivery_failed` |
| `failed` | `FAILED`, `delivery_failed` |
| `not_run` | `SKIPPED`, `lock_not_acquired` |
| `report_not_found` | `FAILED`, `report_refused` |

`delivery_failed` and `delivery_unconfirmed` are new `JobErrorClass` codes,
ORM vocabulary only, so no migration.

**Process boundary.** The API never imports `app.scheduler.service` or
APScheduler: a fresh-interpreter test serves `/health` and finds neither
loaded. `/health` keeps reading the Step 9 read model.

**Compose.** The `scheduler` service uses the same image and
`command: ["python", "-m", "app.scheduler.service"]`, with
`restart: unless-stopped`. It publishes no ports, disables the HTTP
healthcheck, and depends on a healthy `postgres`. The accepted
`test_deployment_config.py` service set was amended, not deleted, to include
it.

**Docker test.** `tests/docker/test_scheduler_compose.py` is marked `docker`
and runs only with `ATLAS_ALLOW_DOCKER_TESTS=1` and a running daemon.
- **What it proves:** the image builds, boots (reconciles, then starts),
  survives `compose restart` and stops cleanly.
- **Isolation:** it resets `env_file` and uses synthetic values only.
- **Fire duplication** across processes is proven by the PostgreSQL
  two-process test instead.

**Limitations, stated.**
- **Plan shape:** one pipeline cadence for every stage.
- **No catch-up:** fires missed while the service was down are not run.
- **Docker test:** not run where Docker is unavailable.
- **SQLite:** not supported by the service.
- **No exactly-once claim:** this rests on the Step 5, 11 and 12 guarantees.

## 10. Failure semantics

| Situation | Status | Retry | Notes |
|---|---|---|---|
| 10.1 Market-data source unavailable | `FAILED`, `upstream_unavailable` | yes, bounded backoff | Phase 2 records a failed `collection_run`; the attempt cites it |
| 10.2 Collection returns partial data | `SUCCEEDED`, `detail.partial=true` | no | Phase 2's rule is absolute: *a gap stays a gap* |
| 10.3 Research cannot produce a valid evaluation | `SKIPPED`, `no_qualifying_evidence` | no | A verdict, not a fault |
| 10.4 Phase 5 refuses report creation | `SKIPPED` (budget / as_of / trust refusal) or `FAILED` (`report_refused`) | **never blind-retry** | A refusal is a verdict about evidence |
| 10.5 A new TEST consultation would be required | `SKIPPED`, `test_consultation_not_authorised` | no | §2 |
| 10.6 Lock not acquired | **nothing persisted** — `RunOutcome.NOT_RUN` | no | Another runner has it; the tick is not queued. Corrected in step 5 — see §9.6 |
| 10.7 Scheduler restarts mid-job | boot reconciliation closes stale `RUNNING` attempts as `FAILED` / `interrupted` | next fire time, **through §9.3** | Never left permanently `RUNNING`; never re-executed directly |
| 10.8 Telegram unavailable | attempt stays `SUCCEEDED`; a `delivery_attempts` row is `FAILED` | yes, bounded | **The report exists. Only the message is missing** |
| 10.9 Delivery ambiguous (timeout after send) | `delivery_attempts` row `UNKNOWN` | **policy-gated** (§14.3) | Not automatically resent |

### 10.1 Lease and boot reconciliation (decision 5)

The lease is **configuration**, validated to exceed the longest expected job.
Age selects a candidate; it does not prove that its runner is dead. The future
boot hook invokes the Step 7 library; no boot hook or service is added in Step 7:

1. find `RUNNING` attempts with `started_at < as_of - lease` (strictly older);
2. acquire a **fresh**, nonblocking §9 advisory lock for the logical job. A
   refused acquisition leaves both parent and attempt unchanged. It can mean
   an active runner or another reconciler, so the library does not guess which;
3. while holding that lock, confirm ownership in PostgreSQL and re-read the
   attempt in a short transaction. If still eligible, close it exactly once
   as `FAILED` / `interrupted`, preserving its correlation id, then commit;
4. release ownership and **execute nothing**. Re-entry is through §9.3 only.

`scheduled_jobs` stays immutable. The earlier wording about updating parent
counters conflicted with the accepted §8.2/§9.3 model: counters are derived
from attempts, and no parent counter column exists. Reconciliation never
allocates an attempt, starts a callback, changes policy, or schedules a retry.

#### Step 7 library contract

`app.scheduler.reconciliation` exposes:

- `AttemptLease(seconds, longest_expected_job_seconds)`: both positive exact
  integers, with the first greater than the second. `from_settings` reads
  `SCHEDULER_ATTEMPT_LEASE_SECONDS` and
  `SCHEDULER_LONGEST_EXPECTED_JOB_SECONDS`. Both default to unset; construction
  of the lease refuses missing/invalid/inconsistent configuration. Environment
  values are ASCII integer seconds, without float or boolean coercion.
- `discover_candidates(engine=..., lease=..., as_of=..., after_id=0, limit=100)`:
  one read-only page in ascending attempt-id order. Advance after the last id
  to avoid an active old attempt starving later candidates. An empty page ends
  a sweep. Only identity, status and time fields are loaded, never config/detail.
- `reconcile_attempt(engine=..., attempt_id=..., lease=..., as_of=...)`: fresh
  ownership, current-state check, and one terminal transition. An optional
  trusted `session_factory(connection)` hook must bind to the supplied lock
  connection. A caller cannot supply a cached handle, work, payload or detail.
- `reconcile_stale_attempts(...)`: discover and reconcile **one bounded page**;
  no timer, automatic polling, retry loop, or all-history transaction.

Results contain an attempt id and one of `reconciled`, `lock_not_acquired`,
`already_terminal`, `not_eligible`, `not_found`, `row_busy`. `row_busy` comes
from `FOR UPDATE NOWAIT`; it is a refusal, not an unbounded wait or a retry.

Discovery closes its transaction **before** acquiring ownership. The closing
Session binds to the **same physical PostgreSQL connection** as the lock.
After acquisition in autocommit mode, it uses a short READ COMMITTED transaction:
verify `pg_locks`, lock/re-read the row, close via Step 5, commit, clean the
Session, restore autocommit, then let Step 3 release. If the owning backend
dies, the closing transaction dies too; a second persistence backend cannot
continue without ownership. The accepted Step 5 cleanup helper has an explicit
externally-owned-connection mode; its original runner default is unchanged.

Failed persistence raises `ReconciliationFailed`; shutdown exceptions propagate
after cleanup. An uncommitted close rolls back to durable `RUNNING`. A lost
commit acknowledgement is inherently ambiguous: do not claim rollback or retry
automatically; inspect durable state. Rollback/close failure triggers the same
hard invalidation fallback as Step 5, and Step 3 owns final lock release/discard.
Successful reconciliation writes no optional detail, report, or response body.

SQLite supports discovery, but its explicit lock fallback proves no exclusion
or liveness (§9.4). Automatic closure therefore refuses SQLite. PostgreSQL
ownership is the liveness contract, not an OS-process heartbeat: callers must
preserve the accepted runner's lock lifetime. Lease configuration must exceed
the real longest expected duration; reconciliation cannot infer that duration.

---

## 11. Recipients (decision 3)

Outbound recipients come from an **explicit configured allowlist**, validated
at startup. A recipient not on the list is refused at the adapter boundary and
recorded. **No recipient may originate from research output, a report payload,
a filter, or any runtime-derived value** — a report cannot name its own
audience. `TELEGRAM_CHAT_ID` is the degenerate one-entry case.

---

## 12. SKIPPED visibility (decision 4)

`SKIPPED` is **persisted** (`job_attempts`) and **observable** (`/health`,
logs, `system_events`). Notification default: **off** — a skip is the system
working correctly, and paging on correct behaviour is how alerting dies.
Configurable per channel.

---

## 13. Telegram boundary (decision 7)

**Phase 6 is outbound only.** Not in Phase 6: an inbound listener, webhook
endpoint, long-poll loop, command parser, or any authorization design for
inbound messages. No network ingress is added. `docs/phase-5.md` §17 names
read-only bot commands as Phase 6 work, so this is **sequencing**, deferred to
a later increment with its own security review.

Permanently prohibited on every channel, in either direction: buy, sell, order,
transfer, withdrawal, leverage, account execution, or any command mutating
anything outside the Phase 6 tables. Structurally enforced: the adapter
receives a formatter output and a recipient, and has no session, no exchange
client and no write access elsewhere.

---

## 14. Delivery: persistence model and guarantee

### 14.1 Two concepts, like jobs (decision 6) — as implemented (step 2)

```
delivery_identity = (report_id, channel, recipient_key)   → one logical delivery
attempt           = 1..N                                  → append-only records
```

**`deliveries`** — one row per logical delivery.

| Column | Type | Why |
|---|---|---|
| `id` | int PK | |
| `delivery_id` | str(36) **UNIQUE** | stable external identifier |
| `report_id` | str(36) FK → `analysis_reports.report_id`, `RESTRICT` | what is being delivered |
| `channel` | str(32) | `CHECK IN` (`telegram`) |
| `recipient_key` | str(64) | `sha256(channel \x1f reference)`; `CHECK length = 64` |
| `created_at` | UtcDateTime | |
| **unique** | `(report_id, channel, recipient_key)` | the duplicate guard |

**`recipient_key` is a fingerprint, not an address.** The approved helper,
`app.database.identity.recipient_key`, derives it deterministically as
`sha256(channel ␟ reference)` over a configured recipient reference, so a row
can say *this report has already gone to this audience* while the database
stays out of the business of holding chat ids. The channel is *inside* the
hash as well as beside it, so one reference on two channels cannot collapse
into one key.

**What step 2 proves, and what it does not.** The schema validates the
*structural shape* only: `CHECK length = 64`, which means a plaintext chat id
cannot be stored in the column even by accident. A database constraint cannot
prove that a given 64-character string was produced by the helper, still less
that the reference behind it came from the startup-validated allowlist — it
has no way to see either. **Authorisation of a recipient is not a schema
property.** It belongs to the delivery writer and the adapter, which resolve
the real destination from the allowlist at send time (§11), refuse anything
not on it, and are the only components that ever turn a key back into an
address. Until those exist, the guarantee in this table is "one logical
delivery per (report, channel, audience)", and no more.

**`delivery_attempts`** — append-only transport history.

| Column | Type | Why |
|---|---|---|
| `id` | int PK | |
| `delivery_attempt_id` | str(36) **UNIQUE** | stable external identifier |
| `delivery_fk` | int FK → `deliveries.id`, `RESTRICT` | |
| `attempt` | int | `CHECK attempt >= 1` |
| **unique** | `(delivery_fk, attempt)` | retries append; nothing is overwritten |
| `status` | str(24) | `CHECK IN` (`RUNNING`, `CONFIRMED_SUCCESS`, `FAILED`, `UNKNOWN`) |
| `error_class` | str(64) nullable | `CHECK` — required for `FAILED` *and* `UNKNOWN`, forbidden otherwise |
| `correlation_id` | str(36) | |
| `started_at` / `finished_at` | UtcDateTime / nullable | same shape checks as `job_attempts` |
| `detail` | JSON nullable | structured and redacted; no token, no recipient, no payload |
| *index* | `(status, started_at)` | the `UNKNOWN` reconciliation sweep of §14.3 |

An `UNKNOWN` carries an `error_class` because "we do not know" is a different
statement from "nothing went wrong", and the reconciliation policy of §14.3
needs to know *which* ambiguity it is looking at.

**Withdrawn from the earlier draft**, for the same reason as the job
counters: `state`, `attempts_made` and `settled_at` on `deliveries` are all
derivable from the attempts, and a logical row that also claims an outcome is
a second truth. `provider_message_ref` is deferred to the transport step —
until an adapter exists there is nothing that could write it, and `detail`
holds it without a speculative column.

No uniqueness is placed on any shape that would make a retry impossible.

### 14.2 The guarantee, stated honestly (decision 3 of this revision)

Telegram offers no transactional exactly-once delivery with our database, so
the contract does **not** claim it. What Atlas guarantees:

1. **Atlas never intentionally sends again after `CONFIRMED_SUCCESS`.**
2. **Duplicate concurrent sends for one `delivery_key` are prevented** — by the
   unique `deliveries` row plus the same session-level advisory lock discipline
   as §9.
3. **`UNKNOWN` is never automatically resent** unless the configured
   reconciliation policy explicitly allows it (§14.3).
4. **Every retry is an append-only attempt**, auditable in full.
5. **Known limitation, stated rather than hidden:** a transport timeout *after*
   the remote side accepted a message can leave an outcome Atlas cannot
   distinguish from failure. A later resend under an explicit policy may
   therefore produce a duplicate message at the recipient. Atlas prefers a
   missing duplicate to a duplicate message, and records the ambiguity.

### 14.3 Reconciliation policy for `UNKNOWN`

Configuration, not a default behaviour. The options a deployment may choose:
`never_resend` (default — the ambiguity is reported, a human decides);
`resend_after` a configured age; or `resend_if_provider_confirms_absent`, only
where the provider exposes a lookup. Whichever is chosen, the resend is a new
append-only attempt on the same `delivery_key`.

### 14.4 Delivery is independent of execution (decision 9)

* A successfully persisted Phase 5 report is **successful**, permanently.
* Delivery failure **never** re-runs research or report generation.
* Delivery failure **never** consumes held-out TEST budget — a resend reads a
  persisted row; it computes nothing and consults nothing.

### 14.5 As implemented (step 11)

`app/reporting/delivery.py` (lifecycle, allowlist, adapters) and
`app/reporting/outbound.py` (channel adaptation, outbound credential gate).

**Entry point.**
`deliver_report(*, engine, session_factory, report_id, recipient, config, correlation_id=None, now=utcnow) -> DeliveryReport`.
`recipient` names an allowlist entry. The call makes at most one attempt. The
lifecycle is:

1. Take the Step 3 advisory lock on the logical delivery.
2. In one short transaction: claim the `deliveries` row
   (`ON CONFLICT DO NOTHING`), read the attempts, decide, insert one `RUNNING`
   attempt, and format the report with the Step 10 formatter while the row is
   loaded.
3. Outside any transaction: run the gates, adapt the message to the channel,
   and send.
4. In one short transaction: close the attempt exactly once.
5. Release the lock.

| Outcome | Meaning |
|---|---|
| `confirmed_success` / `failed` / `unknown` | this call's attempt closed so |
| `already_delivered` | an earlier attempt is `CONFIRMED_SUCCESS`; nothing is sent (§14.2.1) |
| `unknown_not_resent` | the latest attempt is `UNKNOWN` and the §14.3 policy forbids a resend now |
| `attempts_exhausted` | the retry bound is reached; nothing is sent |
| `not_run` | another sender holds this delivery's lock; nothing is written (§14.2.2) |
| `report_not_found` | no such persisted report; nothing is written |

**Decisions, in order.**
- **Confirmed success is final.** It is never resent.
- **`UNKNOWN` is governed by `DELIVERY_UNKNOWN_POLICY`.** The default,
  `never_resend`, never resends. `resend_after` resends only once
  `DELIVERY_UNKNOWN_RESEND_AFTER_SECONDS` have passed since the `UNKNOWN`
  closed. `resend_if_provider_confirms_absent` is not offered, because
  Telegram's Bot API has no lookup of sent messages.
- **`FAILED` is retried only within `DELIVERY_MAX_ATTEMPTS`,** which defaults
  to 1, meaning no retry unless configured. There is no retry loop, backoff or
  timer; a retry is a later explicit call, and every retry is a new
  append-only attempt.
- **A stale `RUNNING` attempt,** found while holding the lock, means its sender
  died mid-send. It is closed `UNKNOWN`/`interrupted` and then follows the
  `UNKNOWN` policy, so it is never silently resent.

**Gates.** A refusal records `FAILED` with a reason code in `detail.reason` and
sends nothing.
- **Recipient not on the allowlist:** `recipient_not_allowed`. The logical
  delivery is still recorded. The adapter re-checks at its own boundary.
- **Unverified report:** `payload_rejected` with reason `unverified_report`,
  when the stored hash does not match.
- **Residual credential shape** (Step 10 advisory A-1), found in any raw row
  string (keys, values, identity fields) or in any final outbound part:
  `payload_rejected` with reasons `arrow_assignment`, `authorization_scheme`,
  `typographic_quote`, `unmatched_quote` or `url_password_slash`;
  `encoded_credential_unverified` when a decoded layer shows a credential the
  outgoing text is not proven to mask; and `encoding_budget_exhausted` when
  inspection cannot finish.
  - **Why refuse, not mask:** masking after the formatter cannot be done
    safely, because the formatter's own masking already consumed these
    shapes' delimiters.
  - **Before formatting, through every encoding:** each raw string is
    inspected as stored and through each escape layer (JSON backslash and
    `\uXXXX` escapes, HTML entities). Every quotation mark counts: ASCII,
    typographic, guillemets, low-9, fullwidth, primes. A sensitive name's
    assignment is refused when the formatter cannot mask the value whole: `=>`,
    a typographic quote closing the name or opening the value, or a quote
    closing a name it did not open.
  - **Fail closed on a finite budget.** Layers are decoded one at a time, and
    each is scanned. Inspection is complete only at a fixed point, when
    decoding changes nothing.
    - If another decode would still change the text when a budget runs out, the
      string was not fully inspected and is refused (`encoding_budget_exhausted`).
    - The budgets are 8 layers, 4,000,000 characters per string and 64,000,000
      per row. A layer seen before is also refused.
    - Benign text encoded more than 8 layers deep is refused too. That is the
      accepted operational limit: nothing uninspected is ever sent.
  - **Positive proof of masking.** A credential found only after decoding was
    never seen by the formatter. So the gate also takes the formatter's actual
    rendering of each raw string (`display_text`, unchanged) and decodes it,
    layer by layer, within the same budgets. In every layer:
    - every sensitive assignment must hold the mask `***`, or be empty;
    - no piece of any value found only in a decoded layer may survive.

    Otherwise the report is refused as `encoded_credential_unverified`.
    - **The whole value is judged.** A value is parsed with the formatter's
      own grammar. A quoted value runs to its matching closing quote: an ASCII
      quote closes only when unescaped at its own escape layer, and a
      typographic quote closes at the next typographic quote. `;`, `,`, `}`,
      `]`, spaces, `:` and `@` inside the quotes are content.
    - An unquoted value runs to whitespace, the formatter's bare-value
      delimiters (`" ' , ; & } ]`) or a JSON escape sequence.
    - Only a complete value of exactly `***`, or empty, is proof. A prefix
      (`***SECRET`, `" SECRET"`, `";SECRET"`) is not. An unclosed quote fails
      closed.
    Examples are an encoded name (`\u0070assword`, `&#112;assword`) and
    encoded quotes (`&quot;`, `\u0022`). A final outbound part gets the same
    proof on the text exactly as it would be sent.
  - **URLs are parsed:** `scheme://[userinfo@]host[:port]/path?query#fragment`.
    - A URL ends at whitespace, any quote, a backslash, a comma or a bracket,
      so it never crosses into an adjacent field.
    - Only userinfo before the authority's `@` is a credential, and the
      formatter masks it.
    - A `host:port` with a valid port is never read as `user:password`.
    - A password holding a raw `/` leaves a "port" that is not one. That is
      refused (`url_password_slash`).
- **Too many parts:** `payload_rejected` with reason `oversized`, for more than
  40 channel messages. The report is refused, never truncated.

**Channel adaptation.** The formatter's text is split at line boundaries, in
order, into Telegram messages of at most 4,096 UTF-16 code units.
- **Header on every part:** `Atlas AI report part i/n`, `report_id`,
  `report_hash` and `as_of`, so each message carries the §6 handles.
- **Over-long lines:** a line longer than a part is cut into slices marked `…`
  at each cut. One part ends with `…` and the next begins with `…`, so the
  joined bodies hold `…`, newline, `…` at the cut.
- **Lossless and injective:** `…`-newline-`…` is the one reserved sequence.
  - A literal copy in the report is escaped by writing the sequence again
    straight after its first `…`.
  - Joining the part bodies with newlines and removing every occurrence, left
    to right (`outbound.reassemble`), reproduces the formatter text exactly.
    That includes final newlines, blank lines and literal ellipses.
  - No two texts share a split.
- **Deterministic:** the same report always splits the same way.

**Transport.** `TelegramAdapter` makes outbound `sendMessage` calls only, as
plain text with web previews off. It never polls, sets a webhook or parses
commands. The token appears only in the request URL. Parts are sent in order,
and sending stops at the first part without a readable confirmation.

| Result | Attempt |
|---|---|
| every part `200 {"ok": true, "result": {"message_id": …}}` | `CONFIRMED_SUCCESS` |
| connection refused before reaching Telegram, on the first part | `FAILED` / `transport_unavailable` |
| 400 / 403 / 401, 404, 429 on the first part | `FAILED` / `payload_rejected` / `recipient_not_allowed` / `transport_unavailable` |
| read or write timeout; any 5xx; any other transport error | `UNKNOWN` / `transport_timeout` or `transport_unavailable` |
| 200 without a readable confirmation | `UNKNOWN` / `response_unconfirmed` (new code, no migration) |
| any failure after one or more parts were confirmed | `UNKNOWN`, never `FAILED`, so a resend cannot silently duplicate parts |

`NullAdapter` sends nothing and never claims success. It is the disabled or
development stand-in and is never selected when Telegram is enabled.

**Configuration and startup validation (§16).**
`delivery_config_from_settings` returns `None` when Telegram is disabled.
Enabled with a missing token, a missing destination, or an empty or malformed
allowlist raises at startup. `TELEGRAM_CHAT_ID` alone is the one-entry
allowlist named `default`. `TELEGRAM_RECIPIENTS` (`name=destination,…`) is a
`SecretStr`, so it is redacted from `/info` and logs. `Settings` itself stays
permissive, so the accepted Phase 1 behaviour is unchanged.

**Security.**
- **Stored data:** only `recipient_key` = `sha256(channel ␟ name)` is stored.
  `detail` holds counts, codes and provider message ids only.
- **Logs:** the log line `delivery.attempt_closed` carries channel,
  delivery id, attempt, outcome, recipient key, correlation id and error class.
- **Token redaction:** `app/redaction.py` now masks a Telegram bot token in a
  URL path (`/bot***/`) and in Telegram's bare token shape. `httpx` logs the
  request URL at INFO, and a test drives that line through the real log
  pipeline.

**Independence (§14.4).** Delivery writes only `deliveries` and
`delivery_attempts`. Reports and their hashes, job attempts, scheduled jobs and
TEST budgets are untouched, and a failed delivery re-runs nothing.

**Not in step 11.**
- **Inbound Telegram (§13):** not included.
- **Jobs, services and timers:** the research and report jobs are step 12; the
  service and any delivery trigger are step 13.
- **Notify-on-skip (§12):** a skip notice has no `report_id` to deliver, so it
  does not fit this schema; the default is off.
- **Retry backoff:** not included.
- **Multi-process on SQLite:** delivery requires PostgreSQL, as the runner
  does.

---

## 15. Deterministic formatting

`format_report(row) -> MessagePayload` — pure, total, golden-file tested. Same
row ⇒ byte-identical payload, any machine, any locale. Numbers render from the
stored canonical strings, never re-derived or re-rounded. `None` renders as an
explicit absence, never `0` or `—`. Always carries `report_id`, `report_hash`,
`as_of` in canonical UTC. Length limits truncate a list **and say so**, never
silently drop a citation.

An LLM summary, if ever wanted, is an optional presentation layer beside the
deterministic payload — never the source of a number. Not in Phase 6.

### 15.1 As implemented (step 10)

`app/reporting/formatter.py` exposes two functions and one result type:

- `format_report(row) -> MessagePayload`, a frozen type with `report_id`,
  `report_hash`, `report_kind`, `as_of`, `text`, `integrity_verified` and
  `truncated`;
- `payload_matches_hash(payload, stored_hash)`.

**Input.** One persisted `analysis_reports` row. The formatter takes no
session, and it reads only attributes the row already holds (`vars(row)`), so
an expired ORM instance cannot trigger a lazy `SELECT`. A missing attribute
renders as an absence. The caller loads the row, for example with
`report_by_id`.

**Output shape.** Plain text with `\n` line endings and a trailing newline.
- **Header:** title, `report_kind`, `report_id`, `report_hash`, `as_of`,
  `simulated`, `schema_version` and `integrity`. `as_of` is the row's instant in
  canonical UTC.
- **Sections, in fixed order:** Filters, Comparability key, Aggregates,
  Ranking, Suitability, Provenance, Citations, Versions.
- **Other:** any other payload key is rendered here, so nothing is dropped.
- **Disclaimer:** the stored disclaimer, verbatim.
- **Mismatched header:** if the payload's `report_kind` or `as_of` disagrees
  with the row, it is shown as `payload_…`, not hidden.

**Rules.**
- **No recomputation.** Every value is the stored value. Numbers are rendered
  from their stored canonical strings, as spelled (`0E-12` stays `0E-12`).
  Counts are the stored integers. Lists keep their stored order, so
  `ranking.ranked` is never re-ordered. Only mapping keys are sorted.
- **Absence.** `None` renders as `not available`, and an empty section or
  list as `none`. Neither is ever `0` or a dash.
- **Truncation.** A list over 20 entries shows its first 20 and then the line
  `... list truncated: further entries omitted`, and `truncated` is true.
  This rule holds at **every depth**; there is no second rendering path
  (P6S10-03). Labels contain no digits, so every number in the text comes
  from the row.
- **Bounded, never recursive to exhaustion (P6S10-04).** Rendering stops
  after 32 levels of nesting (`... nesting truncated: deeper levels omitted`)
  or 100,000 values (`... output truncated: further values omitted`). Either
  stop sets `truncated`.
- **One value budget (P6S10R-01).** The budget is spent in exactly one place.
  - **What costs one unit:** every rendered payload value, meaning each
    mapping entry and each list item, scalar or container, at any depth and
    under any section or "Other".
  - **What is free:** a container is paid for where it appears, never again
    when its body renders. Section roots, the header and the disclaimer are
    fixed in number and outside the budget.
  - **At the limit:** value 100,001 is never rendered. The marker is emitted
    once, and nothing from the payload follows it.
    All lines pass through one output sink, guarded by the same exhausted
    state. This also suppresses list markers on container unwind, later
    section headings, Other and the disclaimer. Only the final newline follows
    the global marker; being free of accounting does not bypass this stop.
  - **Checked from the text:** each budgeted value is exactly one line, so
    the boundaries 99,999, 100,000, 100,001 and 100,005 are tested for
    mappings, lists and nested mixtures. The integrity preflight is an iterative walk: a
  payload deeper than 256 levels or larger than 2,000,000 values is reported
  unverified rather than serialised. A 100,000-level row returns normally.
- **Determinism and totality.** The formatter reads no clock, locale,
  environment, randomness, network or model. Control characters in stored
  strings are escaped so they cannot break lines. Every input renders, and
  nothing raises.
- **Integrity is reported, never assumed.** The formatter computes SHA-256 over
  the payload's canonical JSON, spelled exactly as Phase 5 spells it, with
  floats refused. A mismatch renders
  `integrity: NOT VERIFIED - the stored report_hash does not match this payload`.
  This is a check on the row, not a Phase 5 number. It is computed locally
  because `app.evaluation.report` transitively imports the §6-prohibited
  modules. A test proves agreement with `verify_report`.
- **Display safety is the formatter's own (P6S10-01, P6S10-02).** The log
  redactor (`redact_value`) is not used: it parses strings, normalises JSON
  and collapses depth, which is right for logs and wrong for a report.
  - **What passes through it.** Every string rendered into the text goes
    through `display_text`: values, mapping keys, `report_id`, `report_kind`,
    `report_hash` and unknown-field names.
  - **Masking.** It masks, in place, only recognisable credential material:
    - URL userinfo passwords, up to the **last** `@` within that URL's
      authority. The authority is bounded first by whitespace, string quotes,
      backslashes, commas or path/query/fragment delimiters, so an
      adjacent public field or a query's `@` is never consumed (P6S10F-01);
      only the password span is replaced, and scanning resumes after userinfo
      so a subsequent URL's scheme cannot be swallowed with public suffixes;
    - `Bearer` and `Basic` tokens;
    - `name=value`, `name: value` or `"name": "value"` assignments whose name
      contains a part from the shared sensitive-key vocabulary
      (`app.redaction.SENSITIVE_KEY_PARTS`).
  - **Whole values, never a prefix (P6S10-01, final).** A quoted value is
    masked entirely:
    - `"…"` honouring `\"` escapes, `'…'` honouring `\'` escapes, and
      backslash-escaped `\"…\"` (JSON inside JSON), including any spaces,
      commas, semicolons and escaped quotes inside it;
    - a quote that is never closed masks to the end of the text;
    - only a bare, unquoted value ends at whitespace or punctuation.
    The scanner counts backslash runs instead of matching the first escaped
    quote. With an opening run of `B` backslashes, a closing quote's run is
    `B` modulo `2*(B+1)`: encoding through JSON string layers preserves the
    original odd/escaped versus even/closing distinction. It copies public
    text without decoding or re-serialising it, including trailing secret
    backslashes and repeated escaped quotes inside nested JSON strings.
  - **Escaping.** It then JSON-escapes the string if it contains any
    character that `str.splitlines` treats as a line boundary (including
    `\x85`, ` ` and ` `) or any other control character. Stored
    text can therefore never start a line of the message.
  - **Sensitive keys.** A mapping entry whose key is itself sensitive
    renders `***`.
  - **Fidelity.** Nothing is parsed. Non-secret text is kept byte-for-byte,
    including JSON-looking strings, decimal spellings, deep public metadata,
    identifiers, hashes and citations.

**Imports (DOC-01, corrected).** The formatter imports only `app.redaction`,
and only its pure key vocabulary, plus the standard library. It imports
nothing from `app.database`.
- **Why that matters:** the earlier import of `app.database.identity` loaded
  the `app.database` package initializer, and with it `app.database.session`.
- **The `as_of` spelling** is therefore written locally. A test pins it to
  `app.database.identity.canonical_utc`.
- **Checked at runtime:** a fresh interpreter that imports the formatter and
  runs it loads no `app.database`, `app.evaluation`, `app.scheduler`,
  `app.research`, `app.api` or `app.config` module.
- **Unchanged guarantees:** the formatter creates no engine or session and
  executes no SQL.

**Golden files.** `tests/golden/formatter/`:
- four real rows captured from the Phase 5 pipeline;
- four derived edge cases: absent values, truncation, a tampered hash, and
  hostile text.

`.gitattributes` marks `tests/golden/**` as `-text`, so line endings are never
converted and the byte comparison holds on every checkout.

**Not in step 10.** No delivery rows, adapter, Telegram, recipients, per-channel
message-length limit, job or schedule. A real report renders to several
kilobytes, and fitting a channel's limit is the adapter's job (step 11).

---

## 16. Security

| Concern | Design |
|---|---|
| Secrets required | `TELEGRAM_BOT_TOKEN` only. **No exchange credential, ever** |
| Loading | Already `SecretStr`; environment-based, `.env` for development |
| Startup validation | `telegram_enabled=true` with a missing token, chat id or empty allowlist fails **at startup**. Disabled remains fully supported |
| Redaction | `app/redaction.py` already matches `token`; Phase 6 adds a test proving a bot token cannot reach a log record |
| Logs | No token; recipient references hashed; no report payload |
| Test fixtures | Synthetic credentials only, in the existing `QA_…_DISPOSABLE` style |

**What the `detail` column is, precisely.** Step 2 provides **structured JSON
storage and nothing more**. A JSON column cannot prove that what a future
writer puts in it is redacted, or that it is free of secrets — it is a
container, and containers do not inspect their contents. The columns that
*can* be checked are checked: `error_class` is a validated code from a closed
vocabulary rather than an exception string, which is the usual way a
credential reaches a log, and no column on any of the four tables is named or
typed to hold a token, a credential or a recipient.

The rest is an obligation on later steps, recorded here so it is not mistaken
for something already done: the runner and the delivery writer must populate
`detail` from an **allow-listed set of structured fields**, never by dumping
an exception, a response body or a report payload into it, and must pass it
through the existing `app/redaction.py` rules. A test proving a bot token
cannot reach a log record belongs with the adapter that could leak one.

---

## 17. `/health` and the import boundary (decision 4 of this revision)

`/health` is a Phase 1 API module, and §1.4 forbids Phase 1–5 modules from
importing Phase 6. Exposing scheduler status must not create the cycle.

**Rule:**

> `/health` reads scheduler and delivery state **through the shared persistence
> layer** — the SQLAlchemy models and a read-only status helper that lives
> *outside* `app/scheduler/` and `app/reporting/` — or through the existing
> `SystemEvent` read model. It must **not** import
> `app.scheduler.service`, `app.scheduler.runner`, `app.scheduler.policy`,
> `app.scheduler.claims`, `app.scheduler.locks`, or any delivery
> implementation module.

Concretely: the Phase 6 **table definitions** live in the shared model module
alongside every other table, because a table definition is data, not behaviour;
the **behaviour** lives in `app/scheduler/` and `app/reporting/`, which nothing
in Phase 1–5 imports. The read model is a query, not a dependency on the
scheduler.

`/health` gains a `scheduler` component in the existing shape
(`ok` / `degraded` / `disabled`) plus the last attempt's status and age. No new
route, and no import that would reverse the arrow.

The import-boundary test asserts this **exact** condition, in addition to §1.4:
`app.api.*` imports no `app.scheduler.*` and no `app.reporting.*`, transitively.

### 17.1 As implemented (step 9)

**Read model:** `app/database/scheduler_status.py`, in the shared persistence
layer. `read_scheduler_status(engine, *, now) -> SchedulerStatus` issues one
`SELECT status, started_at FROM job_attempts ORDER BY id DESC LIMIT 1`. "Most
recent" is by insertion order, not by a runner's clock. It reads no `detail`,
`config_identity` or correlation id, so its result cannot carry a credential or
a payload.

- **On PostgreSQL** the read runs in a `SET TRANSACTION READ ONLY` transaction
  with `SET LOCAL statement_timeout = 2000`, then rolls back. The server would
  refuse a write, a probe cannot hang behind DDL, and nothing leaks into the
  pooled connection.
- It takes no advisory lock, claims nothing, starts nothing and imports nothing
  from `app.scheduler` or `app.reporting`.

| State | Meaning |
|---|---|
| `disabled` | no attempt has ever been recorded, the normal state until the step 13 service runs |
| `degraded` | the most recent attempt `FAILED`, or the database/read is unavailable |
| `ok` | the most recent attempt `SUCCEEDED`, was `SKIPPED` (correct behaviour, §12) or is `RUNNING` |

**Endpoint.** `/health/ready` gains `components.scheduler`:

```json
{"status": "ok|degraded|disabled", "detail": null,
 "last_attempt_status": "RUNNING|SUCCEEDED|FAILED|SKIPPED|null",
 "last_attempt_age_seconds": 0}
```

- **Reported, not gating.** Like `telegram`, the scheduler component never
  changes overall readiness or the status code. A failed job says nothing about
  whether the API can serve, and a 503 would get healthy API containers
  restarted.
- **Liveness is untouched.** `/health` and `/health/live` still never touch the
  database. There is no new route.
- **Database unavailable.** When the database check fails, the scheduler is not
  queried and is reported `degraded`. A failing read is logged by error code and
  type only, and answered with the fixed `dependency unavailable` detail.

**Import test.** `tests/unit/test_import_boundary.py` asserts the exact
condition on the real graph, counting deferred imports:
- no `app.api.*` module reaches `app.scheduler.*` or `app.reporting.*`;
- the read model is outside the Phase 6 packages and reaches neither;
- `app.api.routes.health` reaches the read model.

A fresh-interpreter test serves `/health/ready` and confirms no `app.scheduler`
or `app.reporting` module was loaded.

**Not in step 9.** No delivery status: §17 specifies only the scheduler
component, and no delivery writer exists until step 11. No stale-`RUNNING`
judgement: that is the §10.1 lease, owned by step 7's library, which `/health`
may not import. The age is reported so an operator can judge it.

---

## 18. Observability

Per attempt: `component="scheduler"`, `event_type`, `job_type`,
`logical_job_key`, `job_attempt_id`, `attempt`, `correlation_id`, `status`,
`duration_ms`, `report_id` where one was produced. Per delivery: `channel`,
`delivery_id`, `attempt`, `outcome`, hashed recipient reference.

`report_kind` and `report_hash` are already on the `app/errors.py` allow-list.
New fields must be added there explicitly — that file is the one place that
decides what may be logged.

---

## 19. Testing plan

| Area | Test |
|---|---|
| Scheduling logic | Deterministic: a fake clock produces an expected fire-time sequence; no `sleep` |
| **Canonical identity** | `scheduled_for` is the trigger's canonical UTC fire time; identical across processes and timezones; a DST-repeated local hour yields two distinct keys |
| **Cadence identity** | Changing a cadence changes `config_identity`, so no collision with an old logical job |
| **Concurrent claim** | Two schedulers, one fire time ⇒ **one** `scheduled_jobs` row; the loser is `SKIPPED` / `lock_not_acquired` |
| **Retry shape** | A retry creates attempt *n+1* under the same `logical_job_key`; no unique-constraint violation |
| **No long transaction** | Instrument the session: no transaction remains open across the execute phase; assert on `pg_stat_activity` state or an explicit connection probe |
| **Lock release on death** | Kill a runner mid-execute; the advisory lock is gone and another runner may claim after the lease |
| Restart reconciliation | Stale `RUNNING` attempts close as `interrupted`; re-entry is via the normal path only |
| **Held-out gate** | A job needing a new TEST consultation ends `SKIPPED`, writes no evaluation, leaves the derived budget unchanged |
| **Budget independence** | The gate cannot authorise what the budget refuses, and refusing the gate does not alter the budget |
| **Confirmed delivery is not resent** | After `CONFIRMED_SUCCESS`, no further attempt is created |
| **UNKNOWN policy** | With `never_resend`, an `UNKNOWN` is not resent; with a resend policy, it produces a new append-only attempt |
| **Delivery audit** | Multiple attempts for one `delivery_key` are all retained and readable |
| **Delivery independence** | A failing adapter leaves the attempt `SUCCEEDED`, triggers no re-computation, consumes no budget |
| Recipient allowlist | A recipient absent from the allowlist is refused and recorded; no runtime value can introduce one |
| Phase 5 immutability | After any Phase 6 run, every `analysis_reports` row still verifies its hash |
| **Import boundary** | Walk the import graph: no Phase 1–5 module reaches a Phase 6 module, **including `app.api.*`**; no cycle |
| Formatting | Golden files, plus a property test that no number in the output is absent from the row |
| PostgreSQL integration | Advisory locks, claim races, restart recovery — none provable on SQLite |
| Docker | The service starts, survives `compose restart`, does not duplicate a fire time |
| Secret redaction | A bot token never appears in any log record or health payload |
| External Telegram | **Optional**, marked `network`, disabled by default |

---

## 20. Acceptance criteria

1. Two concurrent schedulers produce **one** logical job per fire time.
2. A retry produces an additional **attempt**, never a duplicate logical job,
   and never a unique-constraint failure.
3. **No database transaction remains open across job execution.**
4. Process death releases the advisory lock without operator action.
5. Boot reconciliation closes stale `RUNNING` attempts and executes nothing
   directly.
6. `scheduled_for` is the canonical UTC fire time and is deterministic across
   processes, hosts and timezones.
7. A produced report is delivered to each allowlisted recipient, and **Atlas
   never intentionally sends again after `CONFIRMED_SUCCESS`**.
8. An `UNKNOWN` delivery follows the configured reconciliation policy and is
   never silently resent under the default.
9. Every delivery attempt is retained and auditable.
10. Delivery failure consumes no TEST budget and re-runs no research.
11. No scheduled job initiates a new held-out TEST consultation while
    `allow_new_test_consultation` is false; Phase 4/5 enforcement is unchanged.
12. **`app.api.*` imports no Phase 6 implementation module**, and `/health`
    still reports scheduler status.
13. No Phase 6 module recomputes a Phase 5 number.
14. `telegram_enabled=false` is fully working; no inbound network ingress.
15. No credential reaches a log, a health payload or a report payload.
16. `/info` still reports `dry_run_only=true`, `live_trading_supported=false`.
17. Phase 1–5 tests all still pass, with the single documented amendment of
    §1.4.

---

## 21. Open decisions

### 21.1 Resolved before implementation

| # | Decision | Resolution |
|---|---|---|
| 1 | May a schedule spend the held-out budget? | **No.** `allow_new_test_consultation = false`; an additional boundary, not a replacement (§2) |
| 2 | Default cadences | **Configuration, not contract** (§3) |
| 3 | Recipients | **Explicit configured allowlist**; no runtime-derived recipient (§11) |
| 4 | Are `SKIPPED` jobs notified? | **Persisted and observable; not notified by default; configurable** (§12) |
| 5 | Lease for interrupted runs | **Configuration**; boot reconciliation re-enters through the normal path (§10.1) |
| 6 | Windows development | **One scheduling authority**; same entry point, identical semantics (§7.1) |
| 7 | Inbound Telegram commands | **Deferred**; no ingress, no authorization design (§13) |
| 8 | Phase 5 emptiness test | **Amended, not deleted**, to the import-boundary invariant (§1.4) |
| 9 | Delivery vs execution status | **Distinct facts, distinct tables**; no re-run, no budget (§14.4) |
| 10 | Scheduler architecture | **Separate Compose service, same image, APScheduler in-process** (§7) |
| 11 | **Job identity vs attempts** | **Split:** `logical_job_key` unique on `scheduled_jobs` (the claim); `(logical_job_key, attempt)` unique on `job_attempts` (§8) |
| 12 | **Lock scope** | **Session-level advisory lock on a dedicated connection**, never `xact`; no transaction spans execution (§9.2, §9.3) |
| 13 | **Delivery guarantee** | **Not exactly-once.** Four guarantees plus a stated limitation (§14.2) |
| 14 | **`/health` boundary** | Reads through the shared persistence / `SystemEvent` read model; imports no Phase 6 implementation module; asserted by the import test (§17) |
| 15 | **Schedule identity** | Canonical UTC fire time from the trigger; cadence identity inside `config_identity`; DST behaviour specified (§9.1) |

### 21.2 Remaining — configurable parameters only

No architectural question remains open.

| Setting | Meaning | Constraint |
|---|---|---|
| `ATLAS_ALLOW_NEW_TEST_CONSULTATION` | the §2 gate | boolean, defaults **false** |
| `COLLECTION_INTERVAL_SECONDS` | existing (Phase 2) | positive, bounded |
| research cadence | how often DEV/VALIDATION research runs | positive, bounded |
| report cadence | how often eligible reports are built | positive, bounded |
| attempt lease | silence before a `RUNNING` attempt is interrupted (§10.1) | positive, > longest expected job |
| retry bound + backoff base | per retryable `error_class` | positive, bounded |
| delivery recipient allowlist | who may receive (§11) | non-empty when Telegram is enabled |
| `UNKNOWN` reconciliation policy | §14.3 | one of three, defaults `never_resend` |
| notify-on-skip | per channel (§12) | boolean, defaults **false** |

---

## 22. Implementation order

1. **Amend the Phase 5 boundary test** (§1.4) — alone, in its own commit,
   including the `app.api.*` condition (§17). No implementation.
2. Shared **table definitions** for `scheduled_jobs`, `job_attempts`,
   `deliveries`, `delivery_attempts`, and the migration — names settled here.
   **Done:** revision `dffa20836c26` (amended in place during remediation),
   parent `0afe4998f42d`; schema as built is §8.2/§8.4 and §14.1, the full
   attempt lifecycle and its enforcement are §8.3.
3. **`app/scheduler/locks.py`**: session-level acquire/release on a dedicated
   connection, with the crash-release test (§9.4).
   **Done:** API, key derivation, lifecycle, reentrancy policy and SQLite
   behaviour are §9.2; the pool-safety invariant, the ownership record that
   makes the acquisition handoff interruptible, and the exception precedence
   are §9.2.1.
4. **`app/scheduler/claims.py`**: atomic claim + attempt creation, with the
   concurrent-claim and retry-shape tests (§8).
   **Done:** the claim and allocation contract, the lock-ownership model and
   the transaction boundary are §9.5.
5. **`app/scheduler/runner.py`**: the §9.3 lifecycle, including the
   "no transaction spans execution" test — still with no real jobs.
6. **`app/scheduler/policy.py`**: the §2 held-out gate, **before** any job can
   reach research.
   **Done:** the pure policy and runner composition API are §2.1. No concrete
   job or scheduler service is included in this step.
7. Boot reconciliation and the lease (§10.1).
8. The collection job (existing, ready callable).
   **Done:** identity, composition, classification and limitations are §9.7.
   No trigger, service, retry or new network surface is included.
9. The shared **read model** and the `/health` extension (§17), with the import
   test extended.
   **Done:** read model, component semantics and the extended import test are
   §17.1. No new route; readiness is not gated on the scheduler.
10. The formatter, with golden files.
    **Done:** contract, rules and golden files are §15.1. No delivery,
    adapter or network access is included.
11. Delivery: `deliveries`/`delivery_attempts` writes, `NullAdapter`, allowlist
    enforcement, then `TelegramAdapter` and the §14.2 guarantees.
    **Done:** lifecycle, guarantees, gates, channel adaptation and transport
    classification are §14.5. No inbound path, job, service or backoff.
12. The research job (DEV/VALIDATION only) and the report job.
    **Done:** the §6.1 public report façade, and the jobs in §9.8. No
    trigger, service, delivery or retry is included.
13. The Compose scheduler service and the Docker tests.
    **Done:** the service, the APScheduler configuration, the boot hook and
    the per-fire pipeline are §9.9. The Docker test is gated and runs only
    where Docker is available.

Steps 1–10 add no network access. Steps 3–5 build the concurrency core before
any real work can run through it; step 6 precedes step 12 so the gate exists
before anything can reach the evidence it protects.

---

## 23. Explicitly out of scope

Real trading; portfolio execution; exchange authentication; balances,
positions, transfers, withdrawals, leverage; autonomous capital allocation;
strategy optimisation; new research methodology; external LLM research;
browser / news ingestion; **inbound Telegram commands and any inbound network
ingress** (deferred, §13); **scheduler-initiated held-out TEST consultations**
(§2); gap backfilling; multi-symbol portfolio optimisation.
