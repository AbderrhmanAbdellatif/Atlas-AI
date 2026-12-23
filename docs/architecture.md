# Atlas AI — Architecture

## 1. Shape of the system

> This section and §3 describe the Phase 1 plan. What was built has no LLM and
> no Freqtrade: §8 covers the built-in simulator and §12 the running system.

A **modular monolith**: one deployable application (`app/`) with strict
internal module boundaries, plus Freqtrade running as a separate process/
container with its own database.

```
PUBLIC MARKET DATA            PUBLIC NEWS
        |                          |
        v                          v
  app/collectors            app/browser + app/research
        |                          |
        +------------+-------------+
                     v
             DATA VALIDATION
                     v
          PostgreSQL (research DB)
                     v
            app/research  (LLM)
                     v
        structured hypotheses (Pydantic)
                     v
        app/strategies  (versioned, approved)
                     v
               HUMAN REVIEW
                     v
        Freqtrade simulator (own DB, dry-run)
                     v
             app/evaluation
                     |
        +------------+-------------+
        v                          v
   audit tables            app/reporting (Telegram)
```

## 2. Why a modular monolith

Microservices would add network boundaries, deployment surface and failure
modes that buy nothing at this scale — this is a single-server research
system with one writer. The module boundaries (`collectors`, `research`,
`strategies`, `evaluation`, `reporting`) are the seams along which a service
could later be extracted if one component genuinely needs independent
scaling. Extraction is cheap later; premature distribution is not.

## 3. Trust boundaries

Three separations that are deliberate and load-bearing:

1. **Research vs simulation.** The LLM research pipeline writes to the
   research database. Freqtrade owns its own database. The LLM gets
   **read-only** access to simulation results and never writes to them.
2. **Proposals vs execution.** The LLM never emits executable code. It emits
   a JSON strategy *proposal* validated against a Pydantic schema. A
   deterministic layer converts an approved proposal into predefined,
   parameterised strategy rules. There is no `exec`/`eval` path.
   (This document originally attributed that layer to "Phase 3/5". **Phase 4
   built it** - see §9; the reference was stale and is corrected here.)
3. **Public content is untrusted data.** Anything fetched by the browser or
   an RSS feed is treated as data, never as instructions to the agent.
   Prompts will carry it inside explicit data delimiters with an instruction
   that content inside is never to be obeyed.

## 4. Safety invariants

- `Settings.dry_run_only` is typed `Literal[True]`. Setting it to `false` in
  the environment is a **validation error at startup**, not a warning.
  (`tests/unit/test_config.py::test_dry_run_only_cannot_be_disabled`.)
- No exchange API key, secret or passphrase exists anywhere in the
  configuration schema. Public endpoints only.
- `/info` publishes a closed allowlist of non-secret settings
  (`InfoConfig`, docs/phase-7.md Step 4B0); a setting not named there is
  never returned. `safe_dump()`, which redacts every `SecretStr` and strips
  userinfo from connection URLs, is for logs, not for HTTP responses.
- The logging pipeline has a `_redact_sensitive` processor that blanks known
  sensitive keys regardless of what a caller passes.
- SQLAlchemy statement logging is off unless `DATABASE_ECHO=true`, because
  bound parameters at INFO level are a data-leak channel.

## 5. Key design decisions

| Decision | Rationale | Alternative rejected |
|---|---|---|
| Split `/health` (liveness) from `/health/ready` (readiness) | An orchestrator must not kill a healthy process because PostgreSQL blipped | Single endpoint that checks everything |
| App starts even when the database is down | Startup that hard-fails on a dependency turns a transient outage into a crash loop; readiness reports the truth instead | Fail fast at startup |
| Custom `UtcDateTime` column type | SQLite drops timezone info; comparing naive and aware datetimes raises at runtime. This system compares timestamps everywhere (freshness checks, chronological splits), so UTC-awareness is enforced in one place | Per-call-site conversion; `DateTime(timezone=True)` alone |
| Naive datetimes rejected on write | A silent naive timestamp corrupts freshness checks and train/test split boundaries | Coerce silently to UTC |
| Alembic reads the URL from settings, but a caller-supplied URL wins | Otherwise a test run would silently migrate the real database | Always read from settings |
| Migrations contain no application imports | A migration must keep applying after the model layer is refactored | `render_item` off, import models in migration |
| `structlog` over stdlib `logging` | Structured key/value events are queryable; a report can cite the run that produced it | Plain text logs |
| Engine created lazily | Importing the app (in tests, in CLI tools) must not open a socket | Module-level engine |
| SQLite for the test suite | The suite must run with zero infrastructure; PostgreSQL-specific behaviour gets `@pytest.mark.integration` tests | Require PostgreSQL for all tests |
| Freqtrade in its own container | Its dependency tree is heavy and pinned; mixing it into the app image couples two release cycles | Single image |

## 6. Module responsibilities

| Module | Responsibility | Phase |
|---|---|---|
| `app/config` | Environment-based settings, validation, secret handling | 1 ✅ |
| `app/observability` | Structured logging, redaction | 1 ✅ |
| `app/database` | Engine/session lifecycle, models, Alembic migrations | 1 ✅ |
| `app/api` | FastAPI app, health/readiness, request context | 1 ✅ |
| `app/collectors` | Public OHLCV/ticker collection, retry, rate limits, freshness | 2 ✅ |
| `app/backtest` | Datasets, look-ahead boundary, deterministic simulator, experiments | 3 ✅ |
| `app/browser` | Playwright access to public pages (no login, no forms) | **unassigned** - listed under 4, never built, and explicitly out of scope for 5 (docs/phase-5.md §19.4) |
| `app/research` | Hypotheses, evidence, the LLM boundary, the research lifecycle | 4 ✅ |
| `app/strategies` | Strategy contract + baselines (3); specification DSL, validator, compiler (4) | 3-4 ✅ |
| `app/evaluation` | Metrics (3); research verdicts on simulated runs (4) | 3-4 ✅ |
| `app/tracking` | Read-only registry + provenance resolution over Phase 2-4 records | 5 ✅ |
| `app/evaluation` (cont.) | Suitability, cross-run aggregation, selection discipline, report payloads | 5 ✅ |
| `app/reporting` | Deterministic report formatter; allowlisted outbound Telegram delivery (inbound read-only commands deferred, docs/phase-6.md §13) | 6 ✅ |
| `app/scheduler` | APScheduler service process, per-fire pipeline, reconciliation, graceful shutdown (6); manual research consumer (7) | 6-7 ✅ |
| `frontend/` | Dashboard: read-only operational views plus Run Research (§12) | 7 ✅ |

## 7. Unsupported assumptions found in the original brief

1. **Python 3.12 exactly** — the development machine has 3.11.9 only. The
   code targets `>=3.11,<3.13`; the Docker image is 3.12.
2. **"Verify the development environment starts"** — Docker is not installed
   on this machine, so Compose is written but unexecuted.
3. **OKX TR / regional exchanges** — correctly flagged in the brief. Phase 2
   will use CCXT with a configurable exchange id and will not assume that a
   regional venue exposes the same public endpoints as the global one.
4. **Freqtrade "paper trading with public market data"** — Freqtrade's dry-run
   mode normally still authenticates for some exchange calls. Phase 3 must
   verify which public-only configuration works, and document the result
   rather than assume it. **Resolved in Phase 3 (see §8).**

## 8. Amendment, Phase 3: the backtesting engine

The diagram in §1 shows "Freqtrade simulator (own DB, dry-run)" as the
execution box. Phase 3 replaced it with an **Atlas-native deterministic
simulator** (`app/backtest`), for the reasons set out in full in
docs/phase-3.md §1. The short version:

* Freqtrade is a live trading bot. Installing it puts `create_order`,
  `cancel_order` and exchange authentication in the image, which contradicts
  the hard invariant that this system has no code path capable of executing
  a real financial transaction. Safety by configuration flag is weaker than
  safety by absence of the code.
* It computes in float via pandas; Atlas stores exact `NUMERIC(38, 18)`
  decimals, and Phase 2 spent three QA rounds on precisely that contract.
* It owns its own data files and database, so the dataset fingerprint and
  the data-quality policy would stop applying to what the backtest read.

What this changes in the diagram: the simulator box is `app/backtest`, and
there is no second database - experiments live in the research database, in
insert-only tables. The option is not closed: `BacktestEngine` is a Protocol
and every result records its `engine_id`, so a Freqtrade adapter can be added
later as a second implementation for cross-checking, isolated behind that
seam. The "Simulation database (Freqtrade's own)" line in the README is
superseded accordingly.

## 9. Amendment, Phase 4: the research layer

§3 of this document promised that "the LLM never emits executable code. It
emits a JSON strategy *proposal* validated against a Pydantic schema. A
deterministic layer converts an approved proposal into predefined,
parameterised strategy rules." Phase 4 is that layer, and the shape is
stricter than the promise:

```
Research model -> Hypothesis -> Specification -> Validator -> Compiler -> Phase 3 -> Evaluation
```

* The specification is a **closed, typed data structure** (`app/strategies/spec.py`):
  a fixed set of indicators, comparisons and boolean combinators, parsed
  with ``extra="forbid"``. There is no expression string, so there is
  nothing to `eval`, and no field in which a model could express a path, a
  URL, SQL or a command.
* The **validator** (`app/strategies/validator.py`) is the only gate, and it
  reports structured, storable refusals. The compiler re-validates rather
  than trusting its caller.
* The **compiler** (`app/strategies/compiler.py`) walks the tree and
  evaluates it; it generates no code. Its `parameters()` are the canonical
  document, so a Phase 3 experiment's identity covers the rules.
* Research records are **append-only and versioned** - a status change
  writes a new hypothesis version, a changed rule a new specification hash -
  with the same ORM guard and PostgreSQL trigger as the Phase 3 experiment
  tables.
* A research model receives no session, no engine, no exchange client and no
  credential, and is never called during a backtest. Phase 4 ships a
  deterministic model, so the whole phase works with **no external LLM**.

Full detail, including the evidence semantics and the anti-overfitting
period guard, is in docs/phase-4.md.

## 10. Note on the import graph

`app/backtest/__init__.py` re-exports lazily (PEP 562). It used to import
its whole API eagerly, which meant importing any submodule pulled in the
engine, the service layer and the strategy baselines - and made
``import app.strategies`` or ``import app.evaluation`` fail on a clean
interpreter depending on what had been imported first. docs/phase-4.md §12
records the repair; no behaviour changed.

## 11. Amendment, Phase 5: the evaluation boundary

Phase 5 is **experiment tracking and cross-run evaluation**: a read-only
registry over the Phase 2-4 records, cross-run aggregation, comparability
enforcement, selection discipline with a test-consultation budget,
three-valued data suitability, provenance resolution, and deterministic
report *payloads*. Full contract: docs/phase-5.md.

Two boundaries this fixes in the diagram of §1:

* The `app/evaluation` box now has two tenants with different jobs. Phases
  3-4 answer "what did this run do?" (metrics, one research verdict per
  run). Phase 5 answers "what holds up across runs, and what did we choose?"
  - and keeps *aggregation* and *selection* in separate modules, because
  comparing rules is where multiple-comparisons risk enters and a sort at
  the end of an aggregate would hide it.
* The arrow from `app/evaluation` to `app/reporting` carries a **payload and
  a report hash**, not a message. Phase 5 contains no delivery-channel
  logic; Phase 6 owns Telegram, formatting, scheduling and notification, and
  cites a `report_id` rather than re-deriving numbers.

Phase 5 writes only its own two append-only tables (`analysis_reports`,
`selection_decisions`, migration `0afe4998f42d`), reads everything else, and
adds no network access, no credential, no LLM call and no order path. The
read surface is nine `GET` routes under `/research`.

Two naming hazards this phase documented because they cost real debugging
time, both in docs/phase-5.md §20: `experiments.split_role` (Phase 3's
walk-forward role) is *not* `hypothesis_evaluations.split_role` (the research
role), and a public function named `test_*` is collected as a test case by
pytest in every module that imports it.

## 12. Amendment, Phases 6-7: the current running system

Still a **modular monolith**: one codebase (`app/`) and one image, run as two
processes over one PostgreSQL database, plus the static `frontend/` dashboard.

```
browser (frontend/)  --same-origin-->  API process (python -m app.main)
                                            |  GET reads; one mutation
                                            v
                                   PostgreSQL (authoritative state)
                                            ^
                                            |  claims, attempts, results
                     scheduler process (python -m app.scheduler.service)
```

* **PostgreSQL is the only authoritative state.** Neither process keeps work
  in memory that the other needs; job identity, attempts and outcomes are rows.
* **The scheduler process orchestrates all job execution** (Phase 6): the
  per-fire pipeline (collection, research, report, delivery), reconciliation
  of abandoned attempts, and - since Phase 7 - manual research. The API process
  executes no job and imports nothing from `app.scheduler`, `app.reporting`,
  `app.research` or `app.collectors`.
* **Manual research flow** (docs/phase-7.md Steps 5B1b-5C):

  ```
  Run Research UI -> POST /actions/research-runs -> research_run_requests
    -> scheduler manual consumer -> run_research_job
    -> scheduled_jobs / job_attempts -> evaluation
  ```

  The API only records the request. A manual run produces an evaluation and
  no report or delivery.
* **Exactly one API mutation**: `POST /actions/research-runs`. Every other
  route is GET.
* **Simulation only**: `dry_run_only` is `Literal[True]`, `/info` reports
  `live_trading_supported: false`, and no order, exchange-authentication or
  withdrawal path exists.
* **Scheduler connections**: the service engine has `pool_size=6`,
  `max_overflow=0`, with `EXECUTOR_WORKERS = 2`; six is the measured worst case
  (a manual run beside a delivery stage), docs/phase-7.md Step 5B2.
* **`/info`** publishes an explicit allowlist of public settings (§4).
* **Logs is deferred**: `system_events` has no production writer yet, so the
  dashboard's `/logs` page stays a placeholder (docs/phase-7.md).

