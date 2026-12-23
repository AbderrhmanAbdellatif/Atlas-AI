# Atlas AI

Autonomous cryptocurrency **market research and trade-simulation** system.

> **Research and simulation only.** Atlas AI collects public market data,
> evaluates stored strategy specifications on it with simulated trades, and
> reports the results. No LLM is connected: the only research model,
> `DeterministicResearchModel` in `app/research/model.py`, is a fixed stand-in
> that the tests and `scripts/research_smoke.py` use. The system has no
> exchange account, no trading credentials, no order placement and no
> withdrawal capability. There is no code path to live trading, and adding one
> is explicitly out of scope.

---

## Status

| Phase | Scope | State |
|-------|-------|-------|
| 1 | Foundation: config, database, migrations, logging, health checks, tests, Docker | **Implemented, accepted** at `41d52a5` |
| 2 | Public market-data collector + validation | **Implemented, tested** (SQLite, PostgreSQL 16.10, live public exchange) |
| 3 | Deterministic backtesting, strategy contract, baselines, experiments | **Implemented, tested** (SQLite, PostgreSQL 16.10, Docker) |
| 4 | Research hypotheses, strategy specification DSL, validator, compiler, evaluations | **Implemented, tested** (SQLite, PostgreSQL 16.10, Docker) |
| 5 | Experiment tracking and cross-run evaluation ([scope + design](docs/phase-5.md)) | **Implemented, tested** (SQLite, PostgreSQL 16.10, Docker) |
| 6 | Scheduled collection, research and Telegram reports; job locking and recovery ([architecture](docs/PHASE6_FINAL_ARCHITECTURE.md)) | **Implemented, tested** (SQLite, PostgreSQL 16.10) |
| 7 | Dashboard in React and TypeScript: read-only views plus one action, "run research" ([scope + design](docs/phase-7.md)) | **Implemented, tested** (Vitest, SQLite, PostgreSQL) |

The "independent" reviewer named in the docs (Astra Codex) is a second AI
coding agent, not a person.

## Requirements

- Python 3.11 or 3.12
- PostgreSQL 16 (via Docker Compose, or an existing server)
- Docker + Docker Compose (for the containerised run)
- Node.js 22.13+ or 24 (only for the dashboard)

## Quick start — local (no Docker)

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows;  source .venv/bin/activate on Linux
pip install -e ".[dev]"

cp .env.example .env            # then edit DATABASE_URL etc.
alembic upgrade head            # create the schema
python -m app.main              # http://localhost:8000
pytest                          # run the test suite (needs no database server)
```

The dashboard, while the API runs on port 8000:

```bash
cd frontend
npm ci
npm run dev                     # http://127.0.0.1:5173
```

## Quick start — Docker Compose

```bash
cp .env.example .env            # set POSTGRES_PASSWORD at minimum
docker compose up -d --build
docker compose exec api alembic upgrade head
curl http://localhost:8000/health
curl http://localhost:8000/health/ready
```

## Endpoints

| Endpoint | Purpose |
|----------|---------|
| `GET /health` | Liveness — process is up. Never touches the database. |
| `GET /health/ready` | Readiness — checks PostgreSQL; returns **503** when degraded. |
| `GET /info` | An allowlist of public settings; never a secret. |
| `GET /research/...` | Experiments, evaluations, selections, reports and their provenance. |
| `GET /operations/...` | Scheduler attempts, deliveries, collection runs and market-data state. |
| `POST /actions/research-runs` | The only write: queues a simulation run. Off unless `RESEARCH_RUN_REQUESTS_ENABLED=true`. |
| `GET /docs` | OpenAPI UI (disabled when `ENVIRONMENT=production`). |

## Configuration

All configuration comes from the environment (or `.env`); nothing is
hard-coded. [`.env.example`](.env.example) is the template and
`app/config/settings.py` the full list. Secrets are typed as `SecretStr` and
redacted from logs, reports, `repr()` and `/info`.

`TELEGRAM_ENABLED=false` is a fully supported mode. Leave
`LLM_PROVIDER=disabled`: the setting is reserved and no provider is
implemented.

## Database

One PostgreSQL database, with a schema managed exclusively by Alembic
migrations:

- **Research**: market data, research findings, hypotheses, strategies,
  experiments, audit trail.
- **Simulation results** (Phase 3): `experiments`, `simulated_orders` and
  `simulated_trades` - insert-only tables in the same database. Phase 3 chose
  an Atlas-native simulator over Freqtrade (docs/phase-3.md §1), so there is
  no second database; if a Freqtrade adapter is added later it keeps its own
  store behind that seam.

```bash
alembic upgrade head                      # apply migrations
alembic revision --autogenerate -m "..."  # create a new migration
alembic downgrade -1                      # roll back one revision
alembic check                             # fail if models and schema drifted
```

## Tests

```bash
pytest                    # 3,071 tests, SQLite-backed, no server needed
pytest -m integration     # 671 tests, needs PostgreSQL 16 (see Market data)
ruff check .

cd frontend
npm run lint
npm test                  # 342 dashboard tests
```

Last full run by hand: 2026-12-23 on Linux, with Python 3.11 and 3.12 (the
PostgreSQL tests on 3.12 only). Everything above passed. The one Docker test
was not run.

## Documentation

- [`docs/architecture.md`](docs/architecture.md) — components, data flow, design decisions
- [`docs/phase-1.md`](docs/phase-1.md) — what Phase 1 delivers, with real test output
- [`docs/phase-2.md`](docs/phase-2.md) — market-data collection: decisions, defects found, limitations
- [`docs/phase-3.md`](docs/phase-3.md) — deterministic backtesting: engine, strategy contract, baselines
- [`docs/phase-4.md`](docs/phase-4.md) — hypotheses, the strategy specification language, validator and compiler
- [`docs/phase-5.md`](docs/phase-5.md) — cross-run evaluation: comparability, selection discipline, deterministic reports, provenance
- [`docs/PHASE6_FINAL_ARCHITECTURE.md`](docs/PHASE6_FINAL_ARCHITECTURE.md) — scheduler, jobs and Telegram delivery as built
- [`docs/phase-7.md`](docs/phase-7.md) — dashboard and its read API
- [`docs/ATLAS_AI_OPERATIONS_GUIDE.md`](docs/ATLAS_AI_OPERATIONS_GUIDE.md) — installing, running and recovering the system
- [`reports/`](reports) — the review reports, mostly in Arabic; the raw evidence behind them is at the tag [`phase7-complete`](https://github.com/AbderrhmanAbdellatif/Atlas-AI/tree/phase7-complete/reports). They are kept as delivered, so the commit ids in them are from before the commit messages were edited on 2026-12-23

## Market data (Phase 2)

Public endpoints only — no exchange account, and no configuration field for a
key, secret or passphrase exists.

```bash
# a disposable local PostgreSQL for the integration tests
python scripts/local_postgres.py start
python scripts/local_postgres.py test

pytest                                   # unit + Phase 1 regression
pytest -m integration                    # needs ATLAS_TEST_DATABASE_URL
ATLAS_ALLOW_NETWORK_TESTS=1 pytest -m network   # a real public exchange
```

Data-quality defects are **recorded, never repaired**: a gap stays a gap. See
[`docs/phase-2.md`](docs/phase-2.md).

## Known limitations

- **CI has no completed run yet.** GitHub stopped every run so far at account
  level, before any job started. It is not a workflow error.
- **The scheduler is off by default** (`SCHEDULER_ENABLED=false`) and needs
  PostgreSQL. Its Compose service has not been run in Docker yet.
- **The API has no authentication.** It binds to loopback by default; put it
  behind a proxy that authenticates before exposing it.
- The dashboard's Logs page is a placeholder.

## Licence

All rights reserved. The code is published so that it can be read; ask before
reusing any of it.
