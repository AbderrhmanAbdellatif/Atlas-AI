# QA Handoff — Atlas AI Phase 1 (remediation round 3)

This document is the contract for the independent review. It states what is
being handed over, what it claims, how to verify each claim, and — just as
explicitly — what it does **not** claim.

---

## 1. Scope of this handoff

| Field | Value |
|---|---|
| Milestone | Phase 1 — Foundation (v0.1.0) |
| Round 1 review | `bce7e5b` — **FAIL**, 39 passed / 11 failed, 10 defects (QA-001…QA-010) |
| Round 2 review | `da4533d` — **FAIL**, 127 passed / 7 failed, 4 defects (F-01…F-04) |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §8 |
| Purpose | Resolve F-01…F-04 and produce a reproducible release candidate |
| Out of scope | Phases 2–6, live trading (permanently), CI setup |

Phase 1 delivers configuration, the research database with migrations,
structured logging, health/readiness endpoints, a Docker image and Compose
definition, and a test suite. It delivers no market-data collection, no LLM,
no simulation and no Telegram — those are Phases 2–6 and are not failed
Phase 1 criteria.

## 2. The four defects and how they were fixed

### F-01 — DSN redaction disagreed with SQLAlchemy's parser (High)

`urlsplit` treats `#` as a fragment and `/` as a path separator, so for
`postgresql+psycopg://atlas:prefix#SECRET@localhost/atlas` it never saw the
`@` and returned the URL untouched — while SQLAlchemy read the whole
`prefix#SECRET` as the password and sent it to the driver.

**Fix:** `app/redaction.py` now parses database URLs with
`sqlalchemy.engine.make_url`, the same parser the driver uses, so whatever
SQLAlchemy calls the password is what gets redacted. Three supporting rules:

- **Ambiguous authority** (more than one `@` before the path) is redacted
  wholesale to `scheme://***` instead of guessed at.
- **Fail-closed check:** if the original password survives rendering in any
  form, the result collapses to `scheme://***`.
- **Never raises.** `redact_url` runs inside the `/info` handler and the
  logging pipeline; while fixing this, a URL containing `[` was found to
  raise `ValueError: Invalid IPv6 URL` inside the redactor and turn `/info`
  into a 500. The query is now read from SQLAlchemy's parsed mapping, and
  the whole function is wrapped so any unforeseen input degrades to
  `scheme://***` rather than failing the request.

Verified for `# / ? : & = % space [ ] ' " \` and for `%40 %23 %2F %25`.

### F-02 — credential formats that the scrubber missed (High)

Three real-world formats leaked: `password='value'` (single quotes),
`Authorization: Bearer <token>` (redacted the scheme, kept the token), and
`password="two words value"` (stopped at the first space).

**Fix:** three ordered patterns in `scrub_text` —

1. `_AUTH_FIELD`: an `Authorization`/`Proxy-Authorization` field's **entire**
   value is the credential, consumed to the end of the line.
2. `_AUTH_SCHEME`: `Bearer|Basic|Digest|ApiKey <token>` anywhere, even with
   no field name in front.
3. `_INLINE_SECRET`: quoted alternatives (`"…"`, `'…'`) are tried **before**
   the bare one, so a quoted value is consumed whole, spaces included.

Applied to log messages, exception text, tracebacks and stdlib records.

### F-03 — cross-application database contamination (Medium)

`get_engine` cached one module-level engine. The first application to start
decided which database every later application in the process talked to: an
app configured with an unopenable database returned `readiness=200` because
it was checking the *other* app's database.

**Fix:** `app/database/session.py` keys engines and session factories by the
engine-affecting settings (`EngineKey`), not by process. Same settings still
share one engine and one pool; different settings never do. `dispose_engine`
takes optional settings so one application shutting down does not close a
pool another application is still serving from, and the app lifespan passes
its own settings. `get_db` moved to `app/api/dependencies.py` where it can
resolve the request's application settings.

### F-04 — the image's install command was invalid (High)

`--require-hashes=false` is not valid syntax: `--require-hashes` is a flag.
pip exited 2 before installing anything, so the image could never have
built — and the round-2 test only grepped for the filename, which passed.

**Fix:** the line is now `RUN pip install --no-cache-dir -r
requirements.lock.txt`. The regression test **executes** pip with the
Dockerfile's own arguments (`--dry-run --no-index`) instead of grepping, and
a second test does the same for every pip line in the file.

## 3. Acceptance criteria

### A. Round-3 defects

| # | Criterion | Verify with |
|---|---|---|
| F1 | Every password SQLAlchemy accepts is redacted from `/info`, `repr`, `safe_dump` | `tests/unit/test_redaction.py::test_passwords_sqlalchemy_accepts_are_redacted` (13 cases), `test_percent_encoded_passwords_are_redacted`, `test_ambiguous_authority_is_redacted_wholesale` |
| F1b | Redaction never raises and never collapses a valid URL needlessly | `test_username_and_host_survive_redaction`, `test_short_password_does_not_collapse_the_whole_url` |
| F2 | Quoted, whitespace-bearing and Bearer credentials are scrubbed from text, logs, exceptions and stdlib | `test_credential_formats_are_scrubbed_from_{text,logs,exceptions,stdlib_logging}` |
| F3 | Each app checks and writes to its own database; disposing one does not break another | `test_each_app_checks_its_own_database`, `test_engines_are_keyed_by_configuration`, `test_writes_land_in_the_configured_database`, `test_disposing_one_app_leaves_the_other_usable` |
| F4 | Every pip command in the Dockerfile is accepted by pip when executed | `test_dockerfile_lock_install_command_is_accepted_by_pip`, `test_every_dockerfile_pip_command_is_syntactically_valid` |

### B. Earlier criteria (must not regress)

A1–A10 and B1–B5 from the round-2 handoff are unchanged and still asserted;
see §6 for the result table. C1–C4 (original tests, unmodified QA tests,
ruff, migrations) likewise.

## 4. How Codex reproduces this

Working directory: repository root. Environment: the existing `.venv`
(Python 3.11.9); no installs or upgrades are required.

```powershell
# 1. project suite (169 tests; 15 PostgreSQL tests skip without a server)
& ".venv/Scripts/python.exe" -m pytest --cov=app --cov-report=term-missing

# 2. round-1 independent tests, unmodified
& ".venv/Scripts/python.exe" -m pytest reports/qa_tests/test_independent.py

# 3. round-2 edge tests, unmodified
& ".venv/Scripts/python.exe" -m pytest reports/evidence/final/test_release_edges.py

# 4. round-2 live HTTP/TCP tests, unmodified
& ".venv/Scripts/python.exe" -m pytest reports/evidence/final/test_live_http.py

# 5. integration (skips unless a disposable PostgreSQL is provided)
& ".venv/Scripts/python.exe" -m pytest -m integration -rs

# 6. lint and dependency consistency
& ".venv/Scripts/python.exe" -m ruff check .
& ".venv/Scripts/python.exe" -m pip check

# 7. F-04 directly: pip must accept the Dockerfile's own arguments
& ".venv/Scripts/python.exe" -m pip install --no-cache-dir -r requirements.lock.txt --dry-run --no-index
```

Integrity of the reviewer's own files — none were edited:

```powershell
Get-FileHash reports/qa_tests/test_independent.py -Algorithm SHA256
# 93934131A3B8F534A869ADF6B46EA980A351561A626E67DC22856944D1710122
git status --porcelain reports/qa_tests reports/evidence/final reports/QA_REPORT_FINAL.md
# (no output = unchanged)
```

When PostgreSQL 16 is available (never a production database):

```powershell
docker compose up -d postgres
docker compose exec postgres createdb -U atlas atlas_test
$env:ATLAS_TEST_DATABASE_URL = "postgresql+psycopg://atlas:<pw>@127.0.0.1:5432/atlas_test"
& ".venv/Scripts/python.exe" -m pytest -m integration

docker compose up -d --build
docker compose exec api alembic upgrade head
docker compose exec api pip check
curl http://127.0.0.1:8000/health ; curl http://127.0.0.1:8000/health/ready
docker compose restart api ; curl http://127.0.0.1:8000/health
```

## 5. Files changed since `da4533d`

| File | Change |
|---|---|
| `app/redaction.py` | SQLAlchemy-based DSN parsing, ambiguous-authority rule, fail-closed guard, exception-proof wrapper, three credential-format patterns (F-01, F-02) |
| `app/database/session.py` | Engines and session factories keyed by settings; per-settings `dispose_engine`; `active_engine_count` (F-03) |
| `app/api/dependencies.py` | `get_db` moved here so a session follows the request's application |
| `app/api/app.py` | Lifespan disposes only its own engine |
| `app/database/__init__.py` | Exports updated |
| `Dockerfile` | Valid pip invocation (F-04) |
| `tests/unit/test_redaction.py` | +41 cases for F-01/F-02 |
| `tests/unit/test_qa_regressions.py` | +6 cases for F-03/F-04 |
| `tests/unit/test_config.py` | Expected redaction output updated: the username is kept, the password removed |
| `tests/unit/test_api_health.py` | Uses `active_engine_count()` instead of the removed `_engine` global |
| `tests/integration/test_postgres.py` | Pool-recovery test now kills the backend from a separate administrative engine and asserts a different backend PID afterwards — addressing the review's §8 note that the old form could pass without proving anything |
| `docs/QA_HANDOFF.md` | This document |

Three project tests changed expectations. None were weakened:

- `test_redact_url[postgresql+psycopg://u:p@host:5432/db]` — expected output
  is now `u:***@host:5432/db` instead of `***:***@host:5432/db`. The
  username is not a credential; the password assertion is unchanged.
- `test_engine_is_disposed_on_shutdown`, `test_dispose_engine_is_idempotent`
  — assert `active_engine_count() == 0` instead of reading a module global
  that no longer exists. Same property, public API.

## 6. Results — actual output

Environment: Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`.
Evidence in `reports/evidence/final2/` (`.log`, `.xml`, `.exit` per suite).

| Suite | Result | exit | Evidence |
|---|---|---:|---|
| Project test suite | **154 passed, 15 skipped** | 0 | `project.log` / `project.xml` |
| Round-1 independent QA tests (unmodified) | **15 passed** | 0 | `independent.log` / `.xml` |
| Round-2 edge tests (unmodified) | **7 passed** (was 0 of 7) | 0 | `edges.log` / `.xml` |
| Round-2 live HTTP/TCP tests (unmodified) | **5 passed** | 0 | `live-http.log` / `.xml` |
| PostgreSQL integration | **0 passed, 15 skipped** — BLOCKED, no server | 0 | `postgres.log` / `.xml` |
| `ruff check .` | All checks passed! | 0 | `ruff.log` |
| `pip check` | No broken requirements found. | 0 | `pip_check.log` |
| Dockerfile pip command executed | accepted | 0 | `docker-pip-command.log` / `.exit` |

Counts: **181 executed, 181 passed, 0 failed, 15 blocked** (the 15
PostgreSQL cases). Line coverage of `app/`: 93%.

Round-2 defect status: F-01 fixed, F-02 fixed, F-03 fixed, F-04 fixed for
pip syntax — the actual image build remains BLOCKED. A1–A10 and B1–B5 pass
within the executed scope; A6/A8 remain SQLite-only and A10's build gate is
BLOCKED.

## 7. Infrastructure — BLOCKED, with specifics

Probed and recorded in `reports/evidence/final2/docker-postgres-availability.json`:

| Requirement | Status |
|---|---|
| `docker`, `docker-compose`, `podman`, `nerdctl` | **not on PATH** |
| `C:\Program Files\Docker\Docker\...`, `C:\ProgramData\DockerDesktop` | **do not exist** |
| WSL distributions | **none installed** (WSL2 present, no distro) |
| `psql`, `pg_ctl`, `initdb` | **not on PATH** |
| `C:\Program Files\PostgreSQL` | **does not exist** |
| `ATLAS_TEST_DATABASE_URL` | **not set** |

**Exactly what is missing:** a container runtime (Docker Desktop, or a WSL2
distribution with Docker Engine) and a PostgreSQL 16 server. Installing
either needs administrator rights on this machine; neither was installed as
part of this round.

**Consequently not executed, and not claimed:** image build, `pip check`
inside the image, Compose startup, container healthchecks, container
restart/persistence, and all 15 PostgreSQL tests (JSONB, `timestamptz`,
server-side CHECK, pool recovery, transaction isolation). No production or
non-disposable database was touched; the integration fixtures refuse any URL
that is not PostgreSQL and require an explicitly supplied disposable one.

## 8. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `da4533d2e5930e988074f50b4274df182bf3be4d` |
| Review SHA | printed by `git log -1 --format=%H` on this branch; also stated in the reply that accompanied this handoff |

## 9. Remaining limitations

Unchanged from round 2 unless noted. None of these are claimed as passes.

1. **Docker: never executed.** No runtime available (§7).
2. **PostgreSQL: never connected to.** 15 tests written and collected, all
   skipped. JSONB, `timestamptz`, server-side CHECK and pool recovery remain
   unproven on the real engine.
3. **Python 3.12 / Linux: not executed.** Local runs are 3.11.9 on Windows;
   the image targets 3.12-slim.
4. **Lock file carries no hashes** and the base image is not digest-pinned,
   so the build is version-reproducible but not bit-reproducible. Moving to
   `pip-compile --generate-hashes` is queued, not done.
5. **No CI.** The commands in §4 are run manually.
6. **`/info` is unauthenticated.** Loopback by default, no secrets in the
   payload, but no auth. Revisit before any exposed deployment.
7. **No CVE scan.** `pip check` proves resolvability only.
8. **Readiness proves connectivity, not schema version.** A database that is
   reachable but un-migrated still reports ready. Queued for Phase 2.
9. **The audit table is append-only by convention**, not by grants.
10. **Redaction is heuristic for free text.** Key-name, URL and pattern rules
    cover the formats tested here; a credential logged in an unrecognised
    shape with no key name would still pass. Structured fields, not
    interpolated strings, remain the right way to log a value.

## 10. Evidence layout

| Path | Contents | Modified by this round? |
|---|---|---|
| `reports/QA_REPORT.md` / `.json` | Round-1 review | No |
| `reports/QA_REPORT_FINAL.md` / `.json` | Round-2 review | No |
| `reports/qa_tests/test_independent.py` | Round-1 tests (sha256 in §4) | No |
| `reports/evidence/` | Round-1 evidence | No |
| `reports/evidence/final/` | Round-2 evidence and tests | No |
| `reports/evidence/remediation/` | Round-2 fix evidence | No |
| `reports/evidence/final2/` | **This round's evidence** | New |

**One disclosure about the round-2 evidence folder.** The reviewer's own
`test_live_http.py` writes `tcp-server.log` and `tcp-server-restarted.log`
into `reports/evidence/final/` every time it runs. Re-running that suite —
which §4 asks for — therefore overwrites those two files by design of the
test, not by any edit on my part. The copies committed under
`reports/evidence/final/` are consequently from my runs, and the reviewer's
original two log files were overwritten the first time I executed the suite.
Copies of my runs are also placed in `reports/evidence/final2/` under the
same names. Every other file in `reports/evidence/final/`, including
`test_live_http.py`, `test_release_edges.py`, the JUnit XML and the exit
files, is untouched - verifiable with `git status --porcelain`. To keep a run
from touching that folder in future, invoke the suite with
`--rootdir`-independent copies of the two test files, or run it from a
scratch working directory.

**Not merged.** Independent verification comes first.
