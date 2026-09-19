# Atlas AI

Autonomous cryptocurrency **market research and paper-trading** system.

> **Research and simulation only.** Atlas AI reads public market data, does
> research with an LLM, and simulates trades. It has no exchange account, no
> trading credentials, no order placement and no withdrawal capability. There
> is no code path to live trading, and adding one is explicitly out of scope.

---

## Status

| Phase | Scope | State |
|-------|-------|-------|
| 1 | Foundation: config, database, migrations, logging, health checks, tests, Docker | **Implemented, tested** (Docker unverified locally — see *Known limitations*) |
| 2 | Public market-data collector + validation | Not started |
| 3 | Freqtrade integration, baseline strategy, backtest | Not started |
| 4 | LLM research agent, browser research, hypotheses | Not started |
| 5 | Experiment tracking and evaluation | Not started |
| 6 | Telegram reporting, scheduling, deployment | Not started |

## Requirements

- Python 3.11 or 3.12
- PostgreSQL 16 (via Docker Compose, or an existing server)
- Docker + Docker Compose (for the containerised run)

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
| `GET /info` | Runtime configuration snapshot with all secrets redacted. |
| `GET /docs` | OpenAPI UI (disabled when `ENVIRONMENT=production`). |

## Configuration

All configuration comes from the environment (or `.env`); nothing is
hard-coded. See [`.env.example`](.env.example) for the full list. Secrets are
typed as `SecretStr` and redacted from logs, reports, `repr()` and `/info`.

`TELEGRAM_ENABLED=false` and `LLM_PROVIDER=disabled` are fully supported
modes — the system runs without either credential.

## Database

Two databases, deliberately separate:

- **Research database** (PostgreSQL, this repo): market data, research
  findings, hypotheses, strategies, experiments, audit trail. Schema is
  managed exclusively by Alembic migrations.
- **Simulation database** (Freqtrade's own, Phase 3): simulated trades and
  positions. Never mixed with research data.

```bash
alembic upgrade head                      # apply migrations
alembic revision --autogenerate -m "..."  # create a new migration
alembic downgrade -1                      # roll back one revision
alembic check                             # fail if models and schema drifted
```

## Tests

```bash
pytest                    # full suite (SQLite-backed, no server needed)
pytest -m "not integration"
ruff check .
```

## Documentation

- [`docs/architecture.md`](docs/architecture.md) — components, data flow, design decisions
- [`docs/phase-1.md`](docs/phase-1.md) — what Phase 1 delivers, with real test output

## Known limitations

- **Docker and Docker Compose are not installed on the current development
  machine**, so `docker compose up` has not been executed. The Compose file
  and Dockerfile are written but unverified.
- **PostgreSQL is not installed locally either.** The test suite runs on
  SQLite; migrations were verified end-to-end (upgrade → `alembic check` →
  downgrade) on SQLite only. PostgreSQL-specific behaviour (JSONB,
  `timestamptz`) is covered by design but not yet executed.
- Python 3.12 is specified as the target; the local environment has 3.11.9.
  The code is compatible with both, the Docker image uses 3.12.
- `aibot/` and `main.py` are the pre-Atlas CCXT smoke-test scaffold. They are
  superseded by `app/` and will be folded into `app/collectors/` in Phase 2.
