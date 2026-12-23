# Atlas AI — Operations Guide

**Applies to:** the final accepted Phase 6 Step 13 commit
`b46a36e92cd4516ad0cecf05ade61c70cbe7aa2c` (tree
`223106f4b903ee9706c7a6eeefe7c08ce8372361`), branch
`fix/phase1-qa-remediation`, not merged. **Phase 6 status: PASS.**
**Audience:** developers and operators. For architecture see
`docs/PHASE6_FINAL_ARCHITECTURE.md`; for Step 13 internals see
`docs/PHASE6_STEP13_DOCUMENTATION.md`.

Atlas AI is a research and simulation system. It reads **public** market
data only.
- **It does not trade.** It holds no exchange account, API key or trading
  credential.
- **It accepts no inbound commands.** There is no inbound Telegram.

Every secret below is a placeholder: `<POSTGRES_PASSWORD>`, `<BOT_TOKEN>`,
`<CHAT_ID>`.

## 1. Prerequisites

| Need | Version / note |
|---|---|
| Python | 3.11 or 3.12 (`requires-python = ">=3.11,<3.13"`) |
| PostgreSQL | 16 (Compose uses `postgres:16-alpine`); the scheduler refuses SQLite |
| Docker + Compose | optional, for the Compose deployment and the gated Docker test |
| Telegram bot | optional, only for delivery; created by you in Telegram (BotFather) |

## 2. Installation

```bash
python -m venv .venv
.venv/Scripts/activate              # Windows;  source .venv/bin/activate on Linux
pip install -r requirements.lock.txt
pip install -e ".[dev]"
cp .env.example .env                # .env is git-ignored; never commit it
```

The lock pins the Step 13 scheduler dependencies: `APScheduler==3.11.3` and
`tzlocal==5.4.4`.

## 3. PostgreSQL setup

**Compose:**

```bash
# in .env: POSTGRES_PASSWORD=<POSTGRES_PASSWORD>
docker compose up -d postgres
docker compose up -d --build api
docker compose exec api alembic upgrade head
```

**Host:** set
`DATABASE_URL=postgresql+psycopg://atlas:<POSTGRES_PASSWORD>@localhost:5432/atlas`,
then run `alembic upgrade head`.

**Disposable test cluster** (integration tests only; never your real
database):

```bash
python scripts/local_postgres.py init
python scripts/local_postgres.py start
python scripts/local_postgres.py url      # the DSN for ATLAS_TEST_DATABASE_URL
python scripts/local_postgres.py stop
```

## 4. Environment configuration

`.env.example` documents every variable with safe defaults. The values that
matter most:

```dotenv
ENVIRONMENT=production
LOG_FORMAT=json
API_HOST=127.0.0.1
POSTGRES_PASSWORD=<POSTGRES_PASSWORD>
DATABASE_URL=postgresql+psycopg://atlas:<POSTGRES_PASSWORD>@localhost:5432/atlas
EXCHANGE_ID=binance
MARKET_SYMBOLS=BTC/USDT,ETH/USDT
MARKET_TIMEFRAMES=1h
ATLAS_ALLOW_NEW_TEST_CONSULTATION=false
```

Inside Compose, the `api` and `scheduler` services override `DATABASE_URL`
to use the host `postgres`.

## 5. Scheduler configuration

```dotenv
SCHEDULER_ENABLED=true
SCHEDULER_TIMEZONE=UTC
SCHEDULER_PIPELINE_INTERVAL_SECONDS=3600
SCHEDULER_RECONCILIATION_INTERVAL_SECONDS=600
SCHEDULER_MISFIRE_GRACE_SECONDS=60
SCHEDULER_ATTEMPT_LEASE_SECONDS=3600            # must exceed the next value
SCHEDULER_LONGEST_EXPECTED_JOB_SECONDS=1800
SCHEDULER_COLLECTION_ENABLED=true
# SCHEDULER_RESEARCH_JOBS=<specification_id>:<version>:development
# SCHEDULER_REPORT_JOBS=<specification_hash>:validation
```

The values above are examples; choose cadences for your deployment.

**Rules:**
- The pipeline interval, reconciliation interval and both lease values are
  required when the scheduler is enabled.
- Research roles may be `development` or `validation` only. A `test`
  research job refuses startup.
- A `test` report role needs `ATLAS_ALLOW_NEW_TEST_CONSULTATION=true` **and**
  remaining Phase 4/5 budget. Otherwise the report job is `SKIPPED`.
- An invalid value, including one that fails to parse (e.g. a non-number in
  an interval), makes the service exit with code 2. It logs one line,
  `scheduler.refused_to_start`, with `stage` and `error_type` only; the
  rejected value is never echoed.
- A valid configuration whose startup fails (e.g. PostgreSQL unreachable)
  logs `scheduler.failed` by type and exits with code 1.

## 6. Telegram configuration (optional)

```dotenv
TELEGRAM_ENABLED=true
TELEGRAM_BOT_TOKEN=<BOT_TOKEN>
TELEGRAM_RECIPIENTS=ops=<CHAT_ID>      # or TELEGRAM_CHAT_ID=<CHAT_ID>, named "default"
SCHEDULER_DELIVERY_RECIPIENTS=ops      # allowlist NAMES, never destinations
DELIVERY_MAX_ATTEMPTS=1
DELIVERY_UNKNOWN_POLICY=never_resend
```

- **What is delivered:** only reports built by a configured
  `SCHEDULER_REPORT_JOBS` entry.
- **Startup refusal:** an unknown or duplicated name, or names set without
  `TELEGRAM_ENABLED=true`, refuses startup.

## 7. Starting the system

```bash
docker compose up -d --build            # postgres, api, scheduler
docker compose logs -f scheduler        # expect scheduler.reconciled, then scheduler.started jobs=2
```

**Without Docker** (each in its own terminal, with `DATABASE_URL` on
PostgreSQL):

```bash
python -m app.main
python -m app.scheduler.service
```

**While disabled:** with `SCHEDULER_ENABLED=false` the scheduler idles
(`scheduler.disabled`) and schedules nothing.

## 8. Stopping the system

```bash
docker compose stop scheduler           # expect scheduler.stopped; waits for a running fire
docker compose stop                     # everything
docker compose down                     # remove containers; volumes are kept
```

**Without Docker:** press Ctrl+C, or send SIGTERM (SIGBREAK on Windows). The
service stops cleanly.

## 9. Checking status

```bash
curl -s http://127.0.0.1:8000/health          # liveness, no database
curl -s http://127.0.0.1:8000/health/ready    # components.scheduler
docker compose ps
```

`components.scheduler.status`:

| Status | Meaning |
|---|---|
| `disabled` | no attempt yet |
| `ok` | latest attempt `SUCCEEDED`, `SKIPPED` or `RUNNING` |
| `degraded` | latest attempt `FAILED`, or the database is unreachable |

The response also carries `last_attempt_status` and
`last_attempt_age_seconds`.

## 10. Inspecting failed jobs

Read-only:

```sql
SELECT j.job_type, j.scheduled_for, a.attempt, a.status, a.error_class,
       a.correlation_id, a.started_at, a.finished_at
FROM job_attempts a JOIN scheduled_jobs j ON j.id = a.scheduled_job_fk
WHERE a.status IN ('FAILED', 'SKIPPED')
ORDER BY a.id DESC LIMIT 50;
```

| `error_class` | Meaning / action |
|---|---|
| `no_qualifying_evidence` | nothing to do (no evaluations; or the same fire's report did not succeed); correct behaviour |
| `lock_not_acquired` | another process holds the job; correct behaviour |
| `test_consultation_not_authorised` | TEST gate refused (default); intentional |
| `test_budget_exhausted` | Phase 4/5 budget refused; intentional |
| `report_evidence_refused` | evidence untrusted/incomplete or `as_of` before evidence; check research inputs |
| `research_refused` | Phase 4 refused the specification (unaccepted rule, unverifiable hypothesis); fix the definition |
| `report_refused` | Phase 5 refusal, unverifiable rendering, or report not found |
| `delivery_failed` | Telegram send failed or attempts exhausted; see `delivery_attempts` |
| `delivery_unconfirmed` | Telegram outcome UNKNOWN; see §11 |
| `unhandled_error` | unexpected exception, by type only; check logs by `correlation_id` |

## 11. Handling an UNKNOWN delivery

`UNKNOWN` means the send may or may not have arrived, for example after a
timeout once Telegram may already have accepted the message.

**What the system does:**
- It records the attempt `UNKNOWN` in `delivery_attempts`, and the delivery
  job as `SKIPPED` / `delivery_unconfirmed`.
- Under `never_resend` (the default) it never sends that report to that
  recipient again automatically.

**What you do:**
1. Check the Telegram chat manually.
2. If the message is missing and must be resent, the only supported route is
   `DELIVERY_UNKNOWN_POLICY=resend_after` with
   `DELIVERY_UNKNOWN_RESEND_AFTER_SECONDS`. This permits a resend after that
   age; it is a deliberate operator decision.

## 12. Restart procedure

```bash
docker compose restart scheduler
docker compose logs --tail 50 scheduler       # scheduler.stopped → scheduler.reconciled → scheduler.started
```

- **Fire grid:** it is anchored at `2000-01-01T00:00:00Z`, so fire times are
  identical after a restart.
- **Missed fires:** fires missed while the service was down are **not**
  replayed; the next grid fire runs.
- **More than one scheduler:** running two at once is safe. Each job for
  each fire still runs once, and the other gets `lock_not_acquired`.

## 13. Reconciliation behaviour

- **When it runs:** at every boot, before any timer, and then every
  `SCHEDULER_RECONCILIATION_INTERVAL_SECONDS`.
- **What it closes:** stale `RUNNING` attempts left by a crashed process,
  once `SCHEDULER_ATTEMPT_LEASE_SECONDS` has passed.
- **Live owners:** an attempt whose owner is still alive and holds its lock
  is never touched.
- **No re-execution:** reconciliation executes nothing. The work runs again
  only at the next scheduled fire.
- **Deliveries:** a delivery that died mid-send is closed `UNKNOWN`, and §11
  applies.
- **Log:** `scheduler.reconciled reconciled=<n> refused=<n>`.

## 14. Running tests

```bash
pytest                                           # default: not integration / network / docker
pytest tests/unit/test_scheduler_service.py      # Step 13 unit (62 tests)
ATLAS_TEST_DATABASE_URL=<test DSN> pytest -m integration tests/integration/test_scheduler_service_postgres.py
python scripts/local_postgres.py test            # whole PostgreSQL suite on the disposable cluster
ATLAS_ALLOW_DOCKER_TESTS=1 pytest -m docker tests/docker    # needs a Docker daemon
ruff check .
pip check
```

- **Run long suites externally:** run the long PostgreSQL suites and the
  full regression in a plain terminal. IDE or agent sessions can kill
  long-running background processes under memory pressure.
- **Docker test:** for the accepted commit `b46a36e` the Docker runtime
  test was **NOT RUN**, because the Docker Desktop / Linux daemon was
  unavailable. Only the static Compose audit passed. Run the Docker test on a
  Docker host before relying on Compose start or restart behaviour.
- **Network:** automated tests never contact real Telegram or a real
  exchange.

## 15. Backup considerations

- **PostgreSQL is the system of record.** It holds market data, research,
  reports, job history and delivery history. Back up the `postgres_data`
  volume, or use `pg_dump`:

  ```bash
  docker compose exec postgres pg_dump -U atlas -d atlas -Fc > atlas_<date>.dump
  ```

- **Append-only audit history.** `job_attempts` and `delivery_attempts` are
  append-only. A restore loses everything written after the backup; a
  report delivered after it would then appear undelivered.
- **Before restoring, stop the scheduler.**
  - Afterwards, check `delivery_attempts` against the Telegram chat before
    re-enabling delivery.
  - Consider `SCHEDULER_DELIVERY_RECIPIENTS=` (empty) until checked.
- **Artefacts:** the `atlas_data` volume holds downloaded candles and
  backtest artefacts; back it up with the database.
- **`.env`:** never put `.env` in shared backups. Store secrets in a secret
  manager.

## 16. Safe secret handling

- **Where secrets live:** in `.env` (git-ignored) or a secret manager only.
  Never commit, print, paste or screenshot `.env`.
- **In docs and tickets:** use placeholders (`<BOT_TOKEN>`, `<CHAT_ID>`,
  `<POSTGRES_PASSWORD>`).
- **What the system never logs or stores:** the bot token and destination,
  in logs or job and delivery rows. Rows hold a hashed recipient key. Errors
  are logged by type only.
- **Exchange credentials:** none. There is no setting for them, by design.
- **Ports:** keep `postgres` and `api` on loopback (the default). The
  scheduler publishes no port.
- **If the bot token is ever exposed:** revoke it in Telegram (BotFather),
  put the new token in `.env`, and restart the scheduler.
- **The Docker test** never reads `.env`; it uses synthetic values.

## 17. Current status

- **Phase 6: PASS.** Steps 1–13 are independently accepted.
- **Step 13** (`b46a36e`):
  - P6S13-01 and P6S13-02 are closed.
  - Category A = 0 and category E = 0.
- **Final acceptance results:**
  - Step 13 unit: 62 PASS.
  - Step 13 PostgreSQL: 12 PASS.
  - Project suite: 2411 PASS.
  - Full PostgreSQL integration: 577 PASS.
  - Ruff and pip check: PASS.
  - Schema diff: 0.
  - Unexpected network attempts: 0.
- **Historical non-passes:** the reviewer's historical, oracle and tooling
  non-passes (B = 89, C = 18, D = 24) are kept raw. Not every archived test
  is green.
- **Docker:** runtime NOT RUN (daemon unavailable); static Compose audit PASS.
- **Merge:** the branch is not merged.

### Accepted limitations

- **PostgreSQL only:** the scheduler service requires PostgreSQL; SQLite is
  not supported for scheduler execution.
- **No replay:** fires missed while the service is down are not replayed.
- **No exactly-once external delivery:** an `UNKNOWN` delivery needs a human
  check (§11).
- **Research crash window:** a crash between the research commit and the
  attempt close re-runs append-only, not exactly-once.
- **Docker runtime not executed locally.**
- **Telegram:** a real smoke test was completed for Step 11. Automated Step 13
  acceptance used a fake/Mock transport only.
