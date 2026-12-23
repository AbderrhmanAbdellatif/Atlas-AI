<p align="center">
  <img src="docs/images/banner.svg" width="100%" alt="Atlas AI. Tests trading rules on real past prices. Never places an order. A chart shows the Bitcoin price from June to November 2026, one simulated rule falling behind it after fees, and a locked test window.">
</p>

<p align="center">
  <a href="LICENSE"><img alt="Licence: MIT" src="https://img.shields.io/badge/licence-MIT-3d6f8a?labelColor=19212c"></a>
  <img alt="Python 3.11 or 3.12" src="https://img.shields.io/badge/python-3.11%20%7C%203.12-3d6f8a?labelColor=19212c">
  <img alt="PostgreSQL 16" src="https://img.shields.io/badge/postgresql-16-3d6f8a?labelColor=19212c">
  <img alt="React and TypeScript" src="https://img.shields.io/badge/react-typescript-3d6f8a?labelColor=19212c">
</p>

Atlas AI tests trading rules for crypto markets. It collects public prices, runs
a rule on them in simulation, charges it fees and slippage, and records whether
it did better than simply holding the coin. If holding was better, that is the
answer you get.

It has no exchange account, no API keys and no code that can place an order.

![The dashboard after a real run: collection, research and reports succeeded, with the state of the API, the scheduler and the two market series below, and a table of recent jobs](docs/images/dashboard.png)

## A real run

Three common moving-average rules on hourly Binance prices, from 28 June to
12 October 2026. Each trade paid 0.10% in fees and 0.05% in slippage, and so did
holding.

| Rule | Its result | Just holding | Trades | Verdict |
|---|--:|--:|--:|---|
| BTC: 24 h average crosses 96 h | +6.4% | +39.7% | 13 | Not supported |
| BTC: 12 h average crosses 48 h | +4.6% | +39.7% | 38 | Not supported |
| ETH: 24 h average crosses 96 h | −0.4% | +62.9% | 20 | Not supported |

In the next 36 days both coins fell. The 24/96 rule lost less than holding
(−9.6% against −23.3% on BTC), so there the same rule counts as supported. One
period proves little, which is why Atlas splits history into three windows and
keeps the last one sealed. The picture at the top is this run.

These are simulated results, not financial advice.

## Why the answer can be trusted

- **No peeking.** A rule sees closed candles only, and a decision is filled at
  the opening price of the next candle.
- **Costs always count.** Fees are charged on both sides, and slippage always
  goes against the rule.
- **The last window stays sealed.** A rule faces the test window only after it
  has been tried on earlier data, and by default only once. Changing the rule
  sends it back to the start.
- **A rule is data, not code.** It is a small, closed document identified by the
  SHA-256 of its content. Nothing in it is ever executed as code.
- **Results stay as they were.** Experiments, orders and trades are insert-only,
  and each run records the data and settings behind it.
- **Bad data is reported, not repaired.** A gap in the prices stays a gap, and a
  test over one is refused.

## How it works

1. **Collect.** Candles come from a public exchange, without an account. Each one
   is checked, and every defect is recorded.
2. **Simulate.** The rule trades on past prices inside one window of history.
3. **Compare.** Buying and holding goes through the same simulator at the same
   costs. A rule is supported only if it made more, or lost less.
4. **Report.** Results are stored in PostgreSQL and shown on the dashboard.
   Telegram delivery is optional.

One Python codebase runs as two processes, an API and a scheduler, over one
database. The scheduler repeats the four steps at the interval you set, and two
of them can run side by side without doing a job twice. The React dashboard shows
what was stored and has one action: asking for another simulated run of an
accepted rule.

**No language model is connected.** The design leaves a place for one to propose
rules, as untrusted input that must pass the same checks. Today a fixed stand-in
fills it (`DeterministicResearchModel` in `app/research/model.py`).

## Run it yourself

You need Python 3.11 or 3.12, PostgreSQL 16, and Node.js 22.13+ or 24 for the
dashboard.

```bash
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cp .env.example .env            # then set DATABASE_URL
alembic upgrade head            # create the tables
python -m app.main              # http://localhost:8000
```

The dashboard, in a second terminal:

```bash
cd frontend
npm ci
npm run dev                     # http://127.0.0.1:5173
```

A new database is empty. Two scripts add a small test series, clearly labelled
as one, and run a rule on it:

```bash
python scripts/backtest_smoke.py
python scripts/research_smoke.py
```

<details>
<summary><b>With Docker Compose</b></summary>

```bash
cp .env.example .env            # set POSTGRES_PASSWORD at minimum
docker compose up -d --build
docker compose exec api alembic upgrade head
curl http://localhost:8000/health/ready
```

</details>

<details>
<summary><b>Configuration</b></summary>

All configuration comes from the environment or `.env`; nothing is hard-coded.
[`.env.example`](.env.example) is the template and `app/config/settings.py` the
full list. Secrets are typed as `SecretStr` and redacted from logs, reports,
`repr()` and `/info`.

The scheduler is off until `SCHEDULER_ENABLED=true`; the
[operations guide](docs/ATLAS_AI_OPERATIONS_GUIDE.md) lists what it needs.
`TELEGRAM_ENABLED=false` is fully supported. Leave `LLM_PROVIDER=disabled`: the
setting is reserved and no provider is implemented.

</details>

<details>
<summary><b>Endpoints</b></summary>

| Endpoint | Purpose |
|----------|---------|
| `GET /health` | Liveness: the process is up. Never touches the database. |
| `GET /health/ready` | Readiness: checks PostgreSQL and returns **503** when degraded. |
| `GET /info` | An allowlist of public settings; never a secret. |
| `GET /research/...` | Experiments, evaluations, selections, reports and their provenance. |
| `GET /operations/...` | Scheduler attempts, deliveries, collection runs and market-data state. |
| `POST /actions/research-runs` | The only write: queues a simulation run. Off unless `RESEARCH_RUN_REQUESTS_ENABLED=true`. |
| `GET /docs` | OpenAPI UI (disabled when `ENVIRONMENT=production`). |

</details>

<details>
<summary><b>Database</b></summary>

One PostgreSQL database, with a schema managed only by Alembic migrations:

- **Research**: market data, research findings, hypotheses, strategies,
  experiments, audit trail.
- **Simulation results**: `experiments`, `simulated_orders` and
  `simulated_trades`, all insert-only. Phase 3 chose a built-in simulator over
  Freqtrade ([docs/phase-3.md §1](docs/phase-3.md)), so there is no second
  database.

```bash
alembic upgrade head                      # apply migrations
alembic revision --autogenerate -m "..."  # create a new migration
alembic downgrade -1                      # roll back one revision
alembic check                             # fail if models and schema drifted
```

</details>

## Tests

```bash
pytest                    # 3,073 tests on SQLite, no server needed
pytest -m integration     # 671 tests, needs PostgreSQL 16
ruff check .

cd frontend
npm run lint
npm test                  # 342 dashboard tests
```

`python scripts/local_postgres.py start` and then `test` runs the PostgreSQL
tests on a disposable server. `ATLAS_ALLOW_NETWORK_TESTS=1 pytest -m network`
checks the collector against a real public exchange.

Last full run by hand: 23 December 2026, on Linux with Python 3.12. Everything
above passed. The one Docker test was not run.

## Status

Seven phases are built and tested.

| Phase | Scope |
|-------|-------|
| 1 | Configuration, database, migrations, logging, health checks, Docker |
| 2 | Public market-data collector and validation |
| 3 | Deterministic backtesting, baselines, experiments |
| 4 | Hypotheses, the rule language, its validator and compiler |
| 5 | Comparing runs, selection rules, reports, provenance ([design](docs/phase-5.md)) |
| 6 | Scheduled collection, research and Telegram reports, with locking and recovery ([architecture](docs/PHASE6_FINAL_ARCHITECTURE.md)) |
| 7 | The dashboard ([design](docs/phase-7.md)) |

Known limits:

- **CI has no completed run yet.** GitHub stopped every run so far at account
  level, before any job started. It is not a workflow error.
- **The API has no authentication.** It binds to loopback by default; put it
  behind a proxy that authenticates before exposing it.
- **The scheduler needs PostgreSQL**, and its Compose service has not been run
  in Docker yet.
- The dashboard's Logs page is a placeholder.

## Documentation

- [`docs/architecture.md`](docs/architecture.md): components, data flow, design decisions
- [`docs/ATLAS_AI_OPERATIONS_GUIDE.md`](docs/ATLAS_AI_OPERATIONS_GUIDE.md): installing, running and recovering the system
- [`docs/phase-1.md`](docs/phase-1.md): what Phase 1 delivers, with real test output
- [`docs/phase-2.md`](docs/phase-2.md): market-data collection, defects found, limitations
- [`docs/phase-3.md`](docs/phase-3.md): the backtesting engine, strategy contract and baselines
- [`docs/phase-4.md`](docs/phase-4.md): hypotheses and the rule language
- [`docs/phase-5.md`](docs/phase-5.md): comparability, selection discipline, reports
- [`docs/PHASE6_FINAL_ARCHITECTURE.md`](docs/PHASE6_FINAL_ARCHITECTURE.md): scheduler, jobs and Telegram delivery as built
- [`docs/phase-7.md`](docs/phase-7.md): the dashboard and its read API
- [`reports/`](reports): the review reports, mostly in Arabic. The raw evidence behind them is at the tag [`phase7-complete`](https://github.com/AbderrhmanAbdellatif/Atlas-AI/tree/phase7-complete/reports). They are kept as delivered, so the commit ids in them are from before the commit messages were edited on 2026-12-23.

The "independent" reviewer named in the docs (Astra Codex) is a second AI coding
agent, not a person.

## Licence

[MIT](LICENSE). Built by Abdurrahman Demirel, [abdellatif.ai](https://abdellatif.ai).
