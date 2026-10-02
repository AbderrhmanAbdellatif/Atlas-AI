# Atlas AI — Architecture

## 1. Shape of the system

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
   deterministic layer (Phase 3/5) converts an approved proposal into
   predefined, parameterised strategy rules. There is no `exec`/`eval` path.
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
- `/info` exposes configuration with `safe_dump()`, which redacts every
  `SecretStr` and strips userinfo from connection URLs.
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
| `app/collectors` | Public OHLCV/ticker collection, retry, rate limits, freshness | 2 |
| `app/browser` | Playwright access to public pages (no login, no forms) | 4 |
| `app/research` | LLM adapter, research reports, hypothesis generation | 4 |
| `app/strategies` | Proposal schema, versioning, approval, deterministic compilation | 3–5 |
| `app/evaluation` | Metrics, out-of-sample splits, baseline comparison, experiments | 5 |
| `app/reporting` | Arabic Telegram report, read-only commands | 6 |
| `app/scheduler` | APScheduler jobs, graceful shutdown | 6 |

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
   rather than assume it.
