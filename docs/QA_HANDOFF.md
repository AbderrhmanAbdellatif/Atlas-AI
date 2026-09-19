# QA Handoff — Atlas AI Phase 1 (remediation round 4)

This document is the contract for the independent review: what is handed
over, what it claims, how to verify each claim, and — just as explicitly —
what it does **not** claim.

---

## 1. Scope

| Field | Value |
|---|---|
| Milestone | Phase 1 — Foundation (v0.1.0) |
| Round 1 | `bce7e5b` — FAIL, 10 defects (QA-001…QA-010) |
| Round 2 | `da4533d` — FAIL, 4 defects (F-01…F-04) |
| Round 3 | `e87d760` — FAIL, 1 defect (R-01 / F-02), 6 failing cases |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §8 |
| Purpose | Fix the **root cause** of secret leakage; prepare CI for the blocked gates |
| Out of scope | Phases 2–6, live trading (permanently) |

## 2. Root cause

The release review asked for a root-cause fix rather than another regex. The
diagnosis has two parts, and both were real.

**Cause 1 — the application produced credential-bearing strings.**
`check_database_connection` returned `f"{type(exc).__name__}: {exc}"`. A
psycopg or SQLAlchemy exception message routinely embeds the entire DSN, so
this function was a *credential source*: every downstream redaction layer
existed to clean up a string the application itself had chosen to build. No
amount of sanitizing makes that sound.

**Cause 2 — regex was the primary boundary.** `scrub_text` matched patterns
over text. Every serialization format is then a new escape hatch, and the
six R-01 cases were exactly that:

| Case | Why the pattern lost |
|---|---|
| `repr({'password': …})` | the key pattern allowed double quotes only; `repr` emits single quotes |
| `json.dumps({'password': 'prefix"…'})` | the regex has no notion of `\"`, so the value "ended" at the escaped quote and the rest of the secret stayed |
| DSN with a space in the password | the URL pattern stopped at the space, so the userinfo span excluded the secret |

A pattern can only ever chase formats it has already seen.

## 3. Architectural changes

### 3.1 Containment at the source (`app/errors.py`, new)

Error reporting is now built from an **allow-list of non-sensitive facts**:
a stable `ErrorCode`, the exception class name, and its module. The exception
*message* is never part of a structured payload.

- `check_database_connection` returns `(ok, error_code)` — an enum value,
  never a driver message. `ErrorCode.DATABASE_UNAVAILABLE` vs
  `DATABASE_CONFIG_INVALID`, classified from the exception *type*.
- `classify_database_error(exc)` decides from `type(exc).__name__`; it never
  reads `str(exc)`.
- The API's unhandled-exception handler logs `error_context(exc, code)`.
- Readiness logs the code; the client still gets the generic detail.

Audited every `logger.*` call in `app/`: no `str(exc)`, no `{exc}`, no
settings or config object is passed to a log. The only remaining
message-bearing channel is `logger.exception`, whose traceback is
third-party text that goes through §3.3.

### 3.2 Structurally safe log fields (`safe_url_summary`)

`redact_url` removes a credential; `safe_url_summary` never touches one. It
returns `{dialect, host, port, database}` assembled from parsed components —
there is nothing in it to redact, so a future parser change cannot turn it
into a leak. Engine lifecycle logs now use it instead of a redacted URL.

### 3.3 Sanitization as defence in depth (`sanitize_text`)

Four layers, for text that arrives from elsewhere:

1. **Structural** — a JSON document or Python literal is *parsed* and
   re-serialised with `redact_value`. The parser decides where a value ends,
   so quoting and escaping cannot be got wrong. This eliminates the
   `repr`/`json.dumps` class of bug entirely rather than patching it.
2. **URL parsing** — `_redact_embedded_urls` is a small parser, not a
   pattern: for each `scheme://` it takes the **last** `@` followed by
   something host-shaped and treats everything before it as userinfo. Any
   password character — space, `#`, `/`, `%`, quote — falls inside the span.
3. **Patterns** — a defensive layer for third-party text fitting neither
   shape. The quoted alternatives now understand backslash escapes.
4. **The gate** — `contains_credential_marker` runs *after* every layer. If
   anything credential-shaped survives, **the whole string is replaced** by
   `<suppressed: unsafe text>`. It also requires a properly terminated
   value, so a *partially* replaced value such as `"password": "***"SECRET"`
   is detected as unsafe rather than mistaken for redacted.

Suppression is the deliberate trade-off the review asked for: a suppressed
log field costs diagnostics, a surviving fragment costs a secret.

**This is explicitly not a guarantee for arbitrary text.** A bare secret
carrying no key name, no URL and no recognisable structure is
indistinguishable from ordinary data and will pass. That is why §3.1 exists:
credentials must not be interpolated into messages in the first place.

### 3.4 A separate bug found while fixing this

`alembic/env.py` called `fileConfig(...)`, whose `disable_existing_loggers`
defaults to **True**. Running migrations therefore silenced every logger
already created in the process. A deploy that migrates and then serves in
one process would lose all of its logging — and its audit trail — with no
error anywhere. Found because a containment test mysteriously saw empty
output; fixed with `disable_existing_loggers=False` and covered by
`test_running_migrations_does_not_silence_application_logging`.

## 4. Files modified

| File | Change |
|---|---|
| `app/errors.py` | **New.** `ErrorCode`, `classify_database_error`, `error_context` — the allow-list for error reporting |
| `app/redaction.py` | `sanitize_text` (4 layers), `_redact_embedded_urls` (parser), `_redact_serialized_structure` (JSON/literal), `contains_credential_marker` + `_is_fully_redacted_value` (the gate), `safe_url_summary`, escape-aware quoted values |
| `app/database/session.py` | Returns an `ErrorCode`, not a driver message; engine logs use `safe_url_summary` |
| `app/api/app.py` | Startup and error handler log codes and `error_context` |
| `app/api/routes/health.py` | Readiness logs `error_code` |
| `app/database/migrations/env.py` | `disable_existing_loggers=False` (§3.4) |
| `tests/unit/test_secret_containment.py` | **New.** 79 tests |
| `tests/unit/test_deployment_config.py` | +8 tests for the CI workflow |
| `.github/workflows/ci.yml` | **New, never executed.** See §7 |
| `docs/QA_HANDOFF.md` | This document |

No existing test was weakened, deleted or skipped. The reviewer's own test
files are untouched — verify with `git status --porcelain` and the hashes in
§5.

## 5. Regression tests

`tests/unit/test_secret_containment.py` covers 13 credential shapes across
5 channels, plus the boundary and containment properties:

| Shapes (13) | Channels (5) |
|---|---|
| `repr()` dict, nested `repr()` dict | `sanitize_text` directly |
| JSON escaped quote, JSON escaped backslash, nested JSON | structured log message |
| DSN with space / `#` / second `@` / in a sentence | exception traceback |
| single-quoted, double-quoted with spaces | standard `logging` |
| `Authorization: Bearer`, bare `api_key=` | structured log **field** value |

Plus: structural parsing keeps non-sensitive context (`BTC/USDT` survives,
JSON stays valid); every DSN password character is removed; ambiguous text is
suppressed **entirely**; ordinary diagnostics are never suppressed; the
database failure path reports a code; engine logs contain no `***` at all
because there was nothing to redact; `error_context` excludes the message.

The single assertion that matters throughout: `QA_RELEASE_SYNTHETIC_SECRET`
never appears in emitted output. All credentials are synthetic.

Reviewer file integrity:

```powershell
Get-FileHash reports/qa_tests/test_independent.py -Algorithm SHA256
# 93934131A3B8F534A869ADF6B46EA980A351561A626E67DC22856944D1710122
git status --porcelain reports/qa_tests reports/evidence/final reports/evidence/release reports/QA_REPORT*.md
# (no output = unchanged)
```

## 6. Results — actual output

Environment: Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`.
Evidence: `reports/evidence/release2/` (`.log`, `.xml`, `.exit` per suite).

| Suite | Command | Result | exit |
|---|---|---|---:|
| Project suite | `pytest` | **240 passed, 15 skipped** | 0 |
| Round-1 QA tests (unmodified) | `pytest reports/qa_tests/test_independent.py` | **15 passed** | 0 |
| Round-2 edge tests (unmodified) | `pytest reports/evidence/final/test_release_edges.py` | **7 passed** | 0 |
| **Round-3 release tests (unmodified)** | `pytest reports/evidence/release/test_additional_edges.py` | **8 passed** (was 2 passed / 6 failed) | 0 |
| Live HTTP/TCP (unmodified) | `pytest reports/evidence/release/test_live_http.py` | **5 passed** | 0 |
| PostgreSQL integration | `pytest -m integration -rs` | **0 passed, 15 skipped — BLOCKED** | 0 |
| Lint | `ruff check .` | All checks passed! | 0 |
| Dependencies | `pip check` | No broken requirements found. | 0 |
| Dockerfile's pip command | `pip install --no-cache-dir -r requirements.lock.txt --dry-run --no-index` | accepted | 0 |

**Counts: 275 executed, 275 passed, 0 failed, 15 blocked.** Line coverage of
`app/`: 92%.

R-01 status: all 6 previously failing cases pass, and they pass because the
text is parsed or suppressed, not because a new pattern was added.

## 7. Infrastructure — BLOCKED

Probe recorded in `reports/evidence/release2/infrastructure-availability.json`:

| Requirement | Status |
|---|---|
| `docker`, `docker-compose`, `podman` | **not on PATH** |
| WSL distributions | **none installed** |
| `psql`, `pg_ctl` | **not on PATH** |
| `gh` (GitHub CLI), `act` (local Actions runner) | **not on PATH** |

**`.github/workflows/ci.yml` has never been executed.** No CI run has ever
been triggered for this repository. The file is an untested artefact; its
existence is not evidence of anything, and this handoff makes no claim about
it beyond "the YAML parses and the steps say what §7.1 describes".

### 7.1 What the workflow would verify

Three jobs, all against services they start themselves — no URL in the file
points anywhere but `127.0.0.1` or a compose service name, asserted by
`test_workflow_never_references_a_production_database`:

- **`tests`** — Python 3.11 **and 3.12** on Linux: install from the lock
  file, `pip check`, ruff, the project suite, and all four independent QA
  suites unmodified.
- **`postgres`** — `postgres:16-alpine` service container, the 15 integration
  tests with `ATLAS_TEST_DATABASE_URL` pointing at a database created and
  destroyed with the job, then `alembic upgrade → check → downgrade →
  upgrade`. A step parses the JUnit XML and **fails the job if the tests only
  skipped**, so a skip cannot be reported as a pass.
- **`docker`** — `docker build`, `pip check` inside the image, a diff of the
  image's `pip freeze` against `requirements.lock.txt`, non-root user check,
  `docker compose up`, health polling, migrations, a grep proving the CI
  credential appears in neither the container logs nor `/info`, a write →
  `restart` → read persistence check, a loopback-binding check, and teardown
  with `down -v`.

To run it: push this branch (the trigger matches `fix/**`) or use
**Actions → CI → Run workflow**, then read the result in the Actions tab.
Until a run exists, treat every gate in it as BLOCKED.

## 8. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `e87d760e65205efb7751d930d74665b8ea03e48f` |
| Review SHA | `git log -1 --format=%H` on this branch; stated in the accompanying reply |

## 9. Remaining limitations

None of these are claimed as passes.

1. **Docker: never executed.** No runtime available.
2. **PostgreSQL: never connected to.** 15 tests written and collected, all
   skipped. JSONB, `timestamptz`, server-side CHECK, pool recovery and
   transaction isolation remain unproven on the real engine.
3. **CI: never run.** The workflow is unverified (§7).
4. **Python 3.12 / Linux: not executed locally.** The workflow would cover
   both; it has not run.
5. **Free-text redaction is not perfect and is not claimed to be.** A bare
   secret with no key name, URL or structure passes. The boundary is §3.1:
   do not put credentials into messages.
6. **Suppression loses diagnostics.** A traceback that trips the gate is
   replaced wholesale. `error_type`, `error_code` and the request id remain,
   which is the intended way to diagnose.
7. **Lock file carries no hashes**; the base image is not digest-pinned.
   Version-reproducible, not bit-reproducible.
8. **`/info` is unauthenticated.** Loopback by default, no secrets in the
   payload, no auth.
9. **No CVE scan.** `pip check` proves resolvability only.
10. **Readiness proves connectivity, not schema version.**
11. **The audit table is append-only by convention**, not by grants.

## 10. Evidence layout

| Path | Contents | Modified this round? |
|---|---|---|
| `reports/QA_REPORT.md` / `.json` | Round-1 review | No |
| `reports/QA_REPORT_FINAL.md` / `.json` | Round-2 review | No |
| `reports/QA_REPORT_RELEASE.md` / `.json` | Round-3 review | No |
| `reports/qa_tests/`, `reports/evidence/final/`, `reports/evidence/release/` | Reviewer tests and evidence | No |
| `reports/evidence/remediation/`, `final2/` | Earlier fix rounds | No |
| `reports/evidence/release2/` | **This round's evidence** | New |

Note carried forward: `reports/evidence/final/test_live_http.py` writes its
own log files next to itself, so running it overwrites them. The round-3
review avoided this by running byte-identical copies from its own directory;
that is the recommended approach.

**Not merged.** Independent verification comes first.
