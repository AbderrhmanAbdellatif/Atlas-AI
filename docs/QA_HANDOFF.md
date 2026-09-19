# QA Handoff — Atlas AI Phase 1 (remediation round 2)

This document is the contract for the independent review. It states what is
being handed over, what it claims to do, how to verify each claim, and — just
as explicitly — what it does **not** claim. Its absence was itself a QA
finding in round 1.

---

## 1. Scope of this handoff

| Field | Value |
|---|---|
| Milestone | Phase 1 — Foundation (v0.1.0) |
| Previous review | commit `bce7e5bdb644eaed7423b39d0e6d6dfdc3acad7b` — **FAIL**, 39 passed / 11 failed, 10 defects |
| This submission | branch `fix/phase1-qa-remediation`, commit SHA recorded in §8 |
| Purpose | Remediate all 10 documented defects; **not** to start Phase 2 |
| Out of scope | Phases 2–6, live trading (permanently out of scope), CI setup |

Phase 1 delivers: environment-based configuration, a PostgreSQL research
database with Alembic migrations, structured logging, health/readiness
endpoints, a Docker image and Compose definition, and a test suite. It
delivers no market data collection, no LLM, no simulation and no Telegram —
those are Phases 2–6 and must not be treated as failed Phase 1 criteria.

## 2. Acceptance criteria

The review should treat these as the pass conditions. Each is stated so it
can be falsified.

### A. Defect remediation

| # | Criterion | Verify with |
|---|---|---|
| A1 | No credential appears in `/info`, `safe_dump()`, `repr(Settings)` or `str(Settings)` — whether it sits in DSN userinfo **or** in a query parameter | `tests/unit/test_redaction.py`, QA `test_query_password_redacted_from_info` |
| A2 | `/health/ready` returns 503 with a generic detail; no driver exception text, host, port or credential reaches the client | `tests/unit/test_qa_regressions.py::test_readiness_does_not_expose_dsn_details_to_the_client` |
| A3 | Routes serve the `Settings` instance `create_app()` was given, with no monkeypatch or dependency override in the test | `test_routes_use_the_settings_passed_to_the_factory`, `test_two_apps_with_different_settings_do_not_interfere` |
| A4 | No secret reaches a log line: nested in a dict, inside a list, inside an exception message, inside a traceback, or interpolated into the event string | `tests/unit/test_redaction.py` (QA-004 block) |
| A5 | stdlib log records (uvicorn, SQLAlchemy, any library) render as the same JSON events, with the same redaction | `test_stdlib_records_are_rendered_as_json`, `test_stdlib_extra_fields_are_redacted` |
| A6 | `alembic upgrade head --sql` succeeds with a URL-encoded password (`%40`, `%25`, `%23`), and a migration failure never echoes the DSN | `test_offline_migration_survives_percent_encoded_passwords`, `test_migration_failure_does_not_echo_the_dsn` |
| A7 | `api_port` is rejected outside 1–65535; pool size, pool timeout, connect timeout and LLM timeout are bounded | `test_api_port_outside_the_valid_range_is_rejected`, `test_other_numeric_settings_are_bounded` |
| A8 | An out-of-range `severity` is rejected by the application **and** by a database CHECK constraint that a non-ORM writer cannot bypass | `test_invalid_severity_is_rejected_by_the_application`, `test_database_rejects_invalid_severity_even_without_the_orm`, and on PostgreSQL `test_severity_check_constraint_is_enforced_by_the_server` |
| A9 | A 500 response carries `x-request-id` (echoed when supplied) and the id in the body, with no internal detail | `test_error_responses_carry_a_request_id` |
| A10 | The image installs from `requirements.lock.txt` and does not re-resolve the dependency tree | `test_dockerfile_installs_from_the_lock_file`, `test_lock_file_covers_the_declared_runtime_dependencies` |

### B. Safety invariants (unchanged from Phase 1, must not regress)

| # | Criterion | Verify with |
|---|---|---|
| B1 | `DRY_RUN_ONLY=false` is rejected at startup — simulation-only cannot be switched off | QA `test_environment_cannot_disable_simulation` |
| B2 | No exchange-account credential field exists in the configuration schema | grep `.env.example`, `app/config/settings.py`; `test_env_example_contains_no_real_secret` |
| B3 | The API exposes exactly `/health`, `/health/ready`, `/info` — no order or trading route | QA `test_no_order_routes` |
| B4 | Every published container port binds to `127.0.0.1`; the app runs as non-root | `tests/unit/test_deployment_config.py` |
| B5 | `API_HOST` defaults to loopback (new in this round; the round-1 default was `0.0.0.0`) | `test_api_host_defaults_to_loopback` |

### C. Regression baseline

| # | Criterion |
|---|---|
| C1 | All 35 original Phase 1 tests still pass, none weakened or deleted |
| C2 | All 15 independent QA tests in `reports/qa_tests/test_independent.py` pass, **unmodified** — the file is byte-identical to the reviewer's |
| C3 | `ruff check .` is clean on project source |
| C4 | Migrations apply, `alembic check` reports no drift, and downgrade is reversible |

## 3. How to run everything

Prerequisites: Python 3.11 or 3.12, and the repo's virtualenv.

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"

# C1 + A1..A10 regression tests (SQLite-backed; no server required)
.venv/Scripts/python.exe -m pytest

# C2 — the reviewer's own tests, unmodified
.venv/Scripts/python.exe -m pytest reports/qa_tests/test_independent.py

# C3
.venv/Scripts/python.exe -m ruff check .

# C4
.venv/Scripts/python.exe -m alembic upgrade head    # needs DATABASE_URL
.venv/Scripts/python.exe -m alembic check
.venv/Scripts/python.exe -m alembic downgrade base
```

Integrity check for C2 — the independent test file must not have been edited.
It was untracked in round 1 (reports/ was gitignored) and is added verbatim by
this round's commit, so compare the content hash rather than the Git history:

```bash
sha256sum reports/qa_tests/test_independent.py
# expected: 93934131a3b8f534a869adf6b46ea980a351561a626e67dc22856944d1710122
# 150 lines, 15 test functions
```

### PostgreSQL / Docker verification (see §5 — NOT executed here)

```bash
docker compose up -d postgres
docker compose exec postgres createdb -U atlas atlas_test

ATLAS_TEST_DATABASE_URL=postgresql+psycopg://atlas:<password>@127.0.0.1:5432/atlas_test \
  .venv/Scripts/python.exe -m pytest -m integration

docker compose up -d --build
docker compose exec api alembic upgrade head
curl -sf http://127.0.0.1:8000/health
curl -s  http://127.0.0.1:8000/health/ready
docker compose restart api && curl -sf http://127.0.0.1:8000/health   # recovery
```

## 4. What changed since `bce7e5b`

| Area | Change |
|---|---|
| `app/redaction.py` (new) | Single redaction implementation: key-based (any depth), URL-based (userinfo + query params), pattern-based (free text and tracebacks) |
| `app/observability.py` | Rebuilt on `ProcessorFormatter` so stdlib records share the pipeline; redaction now runs **after** exception rendering |
| `app/config/settings.py` | Uses the shared redaction; bounded numeric fields; `api_host` defaults to loopback; new `database_connect_timeout_seconds` |
| `app/api/dependencies.py` (new) | `settings_from_request` — one settings source, taken from `app.state` |
| `app/api/routes/health.py` | Settings injected per app; readiness detail is generic |
| `app/api/app.py` | 500 responses built in middleware and in the handler, both carrying the request id |
| `app/database/models.py` | `severity` validator + CHECK constraint |
| `app/database/migrations/versions/2a4f1c9b7d10_*.py` (new) | Adds the CHECK constraint, normalising existing rows first |
| `app/database/migrations/env.py` | DSN bypasses ConfigParser interpolation; bounded connect timeout; failures do not echo the URL |
| `app/database/session.py` | A `connect_timeout` in the DSN is no longer overridden |
| `Dockerfile` | Installs from the lock file, then the project with `--no-deps`, then `pip check` |
| `tests/` | +72 tests: `test_redaction.py`, `test_qa_regressions.py`, `test_deployment_config.py`, `tests/integration/test_postgres.py` |
| `.gitignore` | QA report, independent tests and evidence are now tracked |

Two tests in the original suite were **adjusted, not weakened**, because the
fixed behaviour changed their expectations:

- `test_unhandled_errors_do_not_leak_internals` — now also asserts the
  request id is present (it previously asserted the body equalled exactly
  `{"detail": ...}`, which the QA-009 fix intentionally extends).
- `conftest.py::client` — monkeypatch and `dependency_overrides` **removed**.
  That is a strengthening: the fixture no longer hides QA-003.

## 5. Explicitly not verified

These are limitations, not passes. Treat any claim to the contrary as false.

1. **Docker / Docker Compose: never executed.** Not installed on this
   machine (`docker` absent from PATH, no Docker Desktop, no WSL
   distribution). The Compose and Dockerfile changes are covered only by the
   static checks in `tests/unit/test_deployment_config.py`, which cannot
   prove the image builds or the stack starts.
2. **PostgreSQL: never connected to.** No server, no `psql`. The 15
   integration tests in `tests/integration/test_postgres.py` are written and
   **collect** (round 1 collected zero), but they *skip* without a server.
   JSONB, `timestamptz`, server-side CHECK enforcement and pool recovery
   remain unproven on the real engine.
3. **Python 3.12: not executed.** Local runs use 3.11.9; the image targets
   3.12.
4. **No CI.** The commands in §3 are run manually.
5. **No real uvicorn/TCP test in this round.** The API is exercised through
   `TestClient`. (A live-server smoke test was run in the original Phase 1
   and is recorded in `docs/phase-1.md`.)
6. **`/info` remains unauthenticated.** It is now loopback-bound by default
   and carries no secrets, but it has no auth. Accepted for Phase 1;
   must be revisited before any exposed deployment.
7. **No CVE scan.** `pip check` proves resolvability, not the absence of
   known vulnerabilities. The lock file pins versions but carries no hashes.
8. **The audit table is append-only by convention**, not enforced by
   database permissions.

## 6. Known open items not fixed in this round

| Item | Why it is open |
|---|---|
| CI pipeline (QA required action 5) | Needs a decision on the runner (GitHub Actions vs local); no CI is better than a CI that has never run |
| Lock file hashes | `pip freeze` produces no hashes; moving to `pip-compile --generate-hashes` is a tooling change worth doing deliberately, not inside a remediation round |
| Auth on `/info` | Phase 6 concern (deployment); mitigated by the loopback default |
| Schema-version check in readiness | Readiness proves connectivity, not that migrations ran; flagged by QA §6 and queued for Phase 2 |

## 7. Evidence

All under `reports/`, now tracked in Git:

| Path | Contents |
|---|---|
| `reports/QA_REPORT.md`, `QA_REPORT.json` | Round-1 review, unmodified |
| `reports/qa_tests/test_independent.py` | The reviewer's tests, unmodified |
| `reports/evidence/` | Round-1 evidence, unmodified |
| `reports/evidence/remediation/` | This round: JUnit XML, logs, coverage, environment, exit codes |

## 8. Results of this round

| Suite | Round 1 | This round | Evidence |
|---|---|---|---|
| Original + new project tests | 35 passed | **107 passed, 15 skipped** (integration, no server) | `reports/evidence/remediation/original-pytest.{log,xml}` |
| Independent QA tests | 4 passed, **11 failed** | **15 passed, 0 failed** | `reports/evidence/remediation/independent-pytest.{log,xml}` |
| `ruff check .` | passed | passed | `reports/evidence/remediation/ruff.log` |
| `pip check` | passed | passed | `reports/evidence/remediation/pip-check.log` |
| Integration collection | **0 collected** | **15 collected**, 15 skipped (no server) | `reports/evidence/remediation/integration-collection.log` |
| Line coverage of `app/` | 92.95% | **94%** | `reports/evidence/remediation/coverage.json` |
| Docker / PostgreSQL execution | BLOCKED | **still BLOCKED** | `reports/evidence/remediation/environment.json` |

**Commit SHA for review:** `7fe55548af58cd311c234e7829d9fb5a99d4616c`
(branch `fix/phase1-qa-remediation`, parent `bce7e5bdb644eaed7423b39d0e6d6dfdc3acad7b`).
The SHA is recorded here after the fact, so this line differs from the
committed tree by design; verify with `git log -1 --format=%H`.

**This branch is not merged.** Independent verification comes first.
