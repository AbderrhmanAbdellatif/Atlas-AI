# Atlas AI — Phase 6 final architecture (Steps 1–13)

| | |
|---|---|
| Final accepted Step 13 commit | `b46a36e92cd4516ad0cecf05ade61c70cbe7aa2c` |
| Final accepted tree | `223106f4b903ee9706c7a6eeefe7c08ce8372361` (commit tree = independently tested tree) |
| Branch | `fix/phase1-qa-remediation` — **not merged** |
| Phase 6 status | **PASS** — Steps 1–13 independently accepted |
| Acceptance report | `reports/QA_REPORT_PHASE6_STEP13_REMEDIATION_FINAL_ACCEPTANCE.md` |
| Design contract | `docs/phase-6.md` |
| Step 13 detail | `docs/PHASE6_STEP13_DOCUMENTATION.md` |

Phase 6 turns the Phase 1–5 research system into an unattended pipeline. On a
trusted cadence it collects public market data, re-runs DEVELOPMENT and
VALIDATION research, builds Phase 5 reports, and delivers them to allowlisted
Telegram recipients. It does this without trading, without exchange
credentials, without inbound commands, and without letting automation
initiate a new held-out TEST consultation.

## 1. Steps 1–13

| Step | Responsibility | Main modules | Status |
|------|----------------|--------------|--------|
| 1 | Phase 5 boundary test replaced by the import boundary | `tests/unit/test_import_boundary.py` | Accepted (`7ffee08`) |
| 2 | Persistence schema `scheduled_jobs`, `job_attempts`, `deliveries`, `delivery_attempts`; enforced attempt lifecycle | migration `dffa20836c26`, `app/database/models.py` | Accepted (`24dd614`) |
| 3 | PostgreSQL session advisory lock per logical job | `app/scheduler/locks.py` | Accepted (`a219d36`) |
| 4 | Atomic claim and attempt allocation | `app/scheduler/claims.py` | Accepted (`59c5c52`) |
| 5 | Runner lifecycle: lock → claim + `RUNNING` → callback → close | `app/scheduler/runner.py` | Accepted (`9e7c26e`) |
| 6 | Unattended held-out TEST gate | `app/scheduler/policy.py` | Accepted (`04ed230`) |
| 7 | Reconciliation of abandoned attempts under a lease | `app/scheduler/reconciliation.py` | Accepted (`650be3b`) |
| 8 | Market-data collection job | `app/scheduler/jobs.py` | Accepted (`40302ec`) |
| 9 | Scheduler read model + `/health/ready` component | `app/database/scheduler_status.py`, `app/api/routes/health.py` | Accepted (`972b10f`) |
| 10 | Deterministic, display-safe report formatter | `app/reporting/formatter.py` | Accepted (`17bc6c2`) |
| 11 | Allowlisted Telegram delivery, persisted attempts, outbound credential gate | `app/reporting/delivery.py`, `app/reporting/outbound.py` | Accepted (`1ecb877`) |
| 12 | Research job, report job, Phase 5 public report façade | `app/scheduler/research_jobs.py`, `app/evaluation/report.py` | Accepted (`36fd75f`) |
| 13 | Scheduler service, APScheduler, boot reconciliation, per-fire pipeline, Compose service | `app/scheduler/service.py`, `app/scheduler/pipeline.py`, `docker-compose.yml` | Accepted (`b46a36e`; `636124e` rejected, P6S13-01/02 closed); Docker runtime NOT RUN, static Compose audit PASS |

## 2. Data flow

```mermaid
flowchart LR
    X[("External public<br/>market data")] --> C["Collection<br/>Step 8"]
    C --> R["Research<br/>Step 12 · Phase 4<br/>DEV / VALIDATION only"]
    R --> A["Phase 5 authority<br/>build_evaluation_report<br/>(budget, verification)"]
    A --> P["Report<br/>Step 12 ReportJob<br/>persisted analysis_reports"]
    P --> F["Formatter<br/>Step 10"]
    F --> D["Delivery<br/>Step 11 deliver_report"]
    D --> TG["Telegram<br/>allowlisted recipients"]
    C -.-> PG[(PostgreSQL)]
    R -.-> PG
    P -.-> PG
    D -.-> PG
    PG -. "report_id of the same fire's<br/>SUCCEEDED build_report attempt" .-> D
```

Delivery does not trust the order of stages. It reads the persisted report
id from the same fire's `SUCCEEDED` report attempt.

## 2a. Control path

```mermaid
flowchart LR
    AP["APScheduler<br/>BackgroundScheduler<br/>anchored grid, FireTimeExecutor"] --> SS["Scheduler Service<br/>app/scheduler/service.py<br/>+ per-fire pipeline"]
    SS --> RU["Runner<br/>Step 5"]
    RU --> LC["Locks / Claims<br/>Steps 3–4"]
    LC --> AU[("PostgreSQL audit state<br/>scheduled_jobs · job_attempts<br/>deliveries · delivery_attempts")]
    SS -- "boot + cadence:<br/>Step 7 reconciliation" --> AU
```

## 3. Scheduler → runner → locks/claims → PostgreSQL

```mermaid
sequenceDiagram
    participant S as SchedulerService (separate process)
    participant A as APScheduler + FireTimeExecutor
    participant P as run_pipeline
    participant R as Step 5 runner
    participant L as Step 3 advisory lock
    participant K as Step 4 claim
    participant DB as PostgreSQL
    S->>DB: boot: Step 7 reconcile_stale_attempts (bounded pages)
    S->>A: register atlas.pipeline + atlas.reconciliation
    A->>P: fire(scheduled_for = T, canonical UTC)
    loop each stage
        P->>R: run_scheduled_job(job_type, T, config)
        R->>L: try lock(logical job)
        alt lock held by another process
            R-->>P: NOT_RUN (nothing written)
        else acquired
            R->>K: claim + insert RUNNING attempt (short txn)
            K->>DB: scheduled_jobs / job_attempts
            R->>R: callback (no transaction spans work)
            R->>DB: close attempt SUCCEEDED / SKIPPED / FAILED
            R->>L: release
        end
    end
```

## 4. TEST-policy boundary

```mermaid
flowchart TB
    J["Scheduled job"] --> Q{"Requires a NEW<br/>held-out TEST consultation?"}
    Q -- "no (collection, DEV/VAL research,<br/>reuse, delivery of persisted reports)" --> OK["runs"]
    Q -- yes --> G{"Phase 6 gate<br/>ATLAS_ALLOW_NEW_TEST_CONSULTATION"}
    G -- "false (default)" --> S1["SKIPPED<br/>test_consultation_not_authorised"]
    G -- true --> B{"Phase 4/5 derived budget"}
    B -- refuses --> S2["SKIPPED<br/>test_budget_exhausted"]
    B -- permits --> OK2["Phase 5 builds the report"]
    RT["research role = test"] --> X["refused at configuration:<br/>service does not start"]
```

- **Both layers must permit.** The gate can only make the system more
  conservative; it never overrides the budget.
- **Research:** a TEST research job cannot be configured.
- **Delivery:** delivering a persisted report is never a new consultation.

## 5. Processes and deployment

```mermaid
flowchart LR
    subgraph Compose
        API["api<br/>python -m app.main<br/>127.0.0.1:8000"]
        SCH["scheduler<br/>python -m app.scheduler.service<br/>no ports, no HTTP"]
        PGS[("postgres:16<br/>loopback port")]
    end
    API -- "/health/ready reads<br/>Step 9 read model" --> PGS
    SCH -- "runner, locks, claims" --> PGS
```

- **The API remains non-scheduling.** It never imports the scheduler or
  APScheduler; this is tested in a fresh interpreter.
- **PostgreSQL is the system of record** for all job and delivery state.
- **Several schedulers are safe:** the advisory lock makes a second one
  `NOT_RUN`.
- **One image:** the scheduler uses the same image as the API; only the
  command differs.

## 6. Guarantees and their owners

| Guarantee | Owner |
|---|---|
| One execution per logical job per fire across processes | Step 3 lock + Step 5 runner |
| Append-only attempt history, lifecycle enforced | Step 2 schema, Step 4 claims |
| No transaction spans job work | Step 5 runner |
| Abandoned `RUNNING` attempts closed, never re-executed | Step 7 reconciliation, run at boot and on cadence (Step 13) |
| No unattended new TEST consultation | Step 6 gate + Phase 4/5 budget |
| Reports only from persisted, verified evidence | Phase 5 via the Step 12 façade |
| Confirmed delivery never resent; `UNKNOWN` not resent by default | Step 11 |
| No credential or destination in logs or rows | Steps 10–11; type-only error logging in Step 13 |
| Fire time authoritative and host-independent | Step 13 `FireTimeExecutor` + anchored grid |

## 7. Final acceptance status (commit `b46a36e`, tree `223106f4…`)

These are the results of the final independent acceptance.

| Check | Result |
|---|---|
| Phase 6 | **PASS** — Steps 1–13 independently accepted |
| P6S13-01 (Settings startup boundary) | **CLOSED** |
| P6S13-02 (BaseException executor logging) | **CLOSED** |
| Category A / E | **0 / 0** |
| Step 13 unit | **62 PASS** |
| Step 13 PostgreSQL | **12 PASS** |
| Project suite | **2411 PASS** |
| Full PostgreSQL integration | **577 PASS** |
| Ruff / pip check | **PASS / PASS** |
| ORM / Alembic schema diff | **0** |
| Unexpected external network attempts | **0** |
| Static Compose audit | **PASS** |
| Docker runtime | **NOT RUN** — Docker Desktop / Linux daemon unavailable locally |

**Not everything is green.** The independent run's 7706 test executions
include non-passes classified B = 89, C = 18 and D = 24. They come from the
carried-over historical archive, reviewer oracles and reviewer tooling. They
are kept raw, are not counted as passes, and contain no category-A defect.

## 7a. Final scheduler architecture

```
APScheduler 3.11.3
        ↓
Dedicated Scheduler Service   (python -m app.scheduler.service)
        ↓
Per-Fire Pipeline             (run_pipeline(T))
        ↓
Collection → Research → Report → Delivery
        ↓
Telegram                      (Step 11, allowlisted, outbound only)
```

- **Two separate authorities.** APScheduler orchestrates fires. Correctness
  and idempotency come from PostgreSQL advisory locks and logical job
  identity `(job_type, scheduled_for, config_identity)`.
- **The API remains non-scheduling.**
- **PostgreSQL remains the system of record.**
- **Delivery needs same-fire report truth.** It requires the persisted
  report of the same fire's `SUCCEEDED` report attempt; there is no
  latest-report fallback.
- **Boot reconciliation** is Step 7.
- **TEST policy** is the Step 6 gate plus the Phase 4/5 budget authority.
- **Step 11 delivery semantics** remain authoritative.
- **Scope exclusions:** no live trading, no exchange authentication, no
  inbound Telegram.

## 7b. Accepted limitations

- **PostgreSQL only:** the scheduler service requires PostgreSQL, and SQLite
  is not supported for scheduler execution.
- **No replay:** fires missed during downtime are not replayed.
- **No exactly-once external delivery.**
- **Research crash window:** a crash between the research commit and the
  attempt close re-runs append-only (a second DEV/VALIDATION evaluation),
  not exactly-once.
- **Docker runtime not executed locally.**
- **Telegram:** a real smoke test was completed for Step 11. The automated
  Step 13 acceptance used the fake/Mock transport only.

## 8. Out of scope for Phase 6

The following are excluded (`docs/phase-6.md` §23):
- real trading, order execution and exchange authentication;
- balances, positions, transfers, withdrawals and leverage;
- inbound Telegram commands and any inbound ingress;
- scheduler-initiated held-out TEST consultations;
- gap backfilling;
- portfolio optimisation.
