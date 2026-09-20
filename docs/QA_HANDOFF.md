# QA Handoff — Atlas AI Phase 1 (remediation round 7)

This document is the contract for the independent review: what is handed
over, what it claims, how to verify each claim, and — just as explicitly —
what it does **not** claim.

---

## 1. Scope

| Round | Commit | Outcome |
|---|---|---|
| 1 | `bce7e5b` | FAIL — 10 defects (QA-001…QA-010) |
| 2 | `da4533d` | FAIL — 4 defects (F-01…F-04) |
| 3 | `e87d760` | FAIL — 1 defect (R-01), 6 cases |
| 4 | `485ff25` | FAIL — 2 defects (RF-01, RF-02), 5 cases |
| 5 | `9e3165d` | FAIL — 1 defect (AC-01), 3 cases |
| 6 | `3c2d817` | FAIL — 1 defect (R6-01), 2 cases; **PostgreSQL gate closed** |
| **This** | see §7 | Fix R6-01; investigate Docker and CI |

Out of scope: Phases 2–6, live trading (permanently).

## 2. R6-01 — root cause and implementation

### Root cause

`ProcessorFormatter` builds its event by calling `LogRecord.getMessage()`,
which runs `str(self.msg)` and `self.msg % self.args`. Both happen **inside
the formatter** — after every structlog processor, including
`foreign_pre_chain`. So bytes passed as a stdlib message or as a `%s`
argument were rendered by stdlib as `b'...'` and reached the sink:

```
logger.warning(payload)             -> str(bytes)        -> b'...'
logger.warning("payload=%s", value) -> msg % (bytes,)    -> b'...'
                                       ^ inside format(), too late
```

Round 5 placed the binary policy first *in the processor chain*. The chain
is simply not early enough for this path.

### Implementation

A `logging.Filter` on **this project's handler** — the narrowest hook that
still runs before rendering, because `Handler.handle()` applies filters and
then calls `emit()`, which is what calls `format()`:

```python
handler.addFilter(BinaryPolicyFilter())
```

`BinaryPolicyFilter.filter()` rewrites only `record.msg` and `record.args`,
and only when they contain binary values. Python's logging machinery is not
modified globally; no other handler or logger is touched. `exc_info`,
`stack_info` and every other attribute are left alone, so
`logger.warning("count=%d", 3)` still renders `count=3`.

`normalize_binary` now returns the **original object** when nothing was
binary, rather than rebuilding containers. It runs on every log record, so
that matters on a hot path — and it makes "this record was not rewritten" an
assertable property.

### A second change, in the same area

The rendered traceback is now sanitized **line by line** instead of as one
blob. Suppressing the whole field over a single unsafe line discarded the
frames, which are the only reason to log a traceback. Per-line handling
keeps `Traceback (most recent call last):` and the frame list while still
replacing any line that cannot be made safe — the suppression decision is
unchanged, only its granularity is.

Consequence worth flagging to the reviewer: the two cases round 6 recorded
as *exploratory and out of contract*
(`test_exception_traceback_remains_useful_and_redacted`) now **pass**. They
were not counted against the contract and were not the reason for this
change; keeping diagnostics while removing the secret is simply better. All
6 cases in `test_binary_boundaries.py` pass unmodified.

## 3. Files changed

| File | Change |
|---|---|
| `app/observability.py` | `BinaryPolicyFilter` + handler installation; per-line traceback sanitization via `_TRACEBACK_KEYS` / `_sanitize_traceback` |
| `app/redaction.py` | `normalize_binary` returns the input unchanged when nothing is binary |
| `app/database/migrations/versions/2a4f1c9b7d10_*.py` | Constraint name fix (§4) |
| `tests/unit/test_stdlib_record_policy.py` | **New.** 22 tests for `msg`/`args`, formatting, exceptions, scope |
| `tests/integration/test_postgres.py` | +2 tests: constraint name, opt-in server restart |
| `scripts/local_postgres.py` | **New.** Disposable PostgreSQL cluster manager |
| `.github/workflows/probe.yml` | **New.** CI diagnostic probe (§6) |
| `docs/QA_HANDOFF.md` | This document |

No previous test was weakened, deleted or skipped. The reviewer's files are
byte-identical.

## 4. A defect found by running against real PostgreSQL

Worth recording because it is exactly what the PostgreSQL gate existed for.
The severity constraint was created with an **already-prefixed** name while
`Base.metadata` carries the convention
`ck_%(table_name)s_%(constraint_name)s`, so the convention applied twice and
the server held:

```
ck_system_events_ck_system_events_severity_allowed_values
```

SQLite's schema dump never surfaces constraint names, so six rounds of
SQLite-only runs could not have shown it. Fixed by passing the bare name in
both `create_check_constraint` and `drop_constraint` (the convention applies
to both), verified by a full `downgrade base` → `upgrade head` cycle against
the real server, and pinned by
`test_check_constraint_has_the_conventional_name`.

The revision was edited in place rather than superseded: the only databases
that have ever had it applied are disposable test clusters, which the
fixtures drop and recreate.

## 5. Results — actual output

Environment: Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`.
Evidence: `reports/evidence/round7/` (`.log`, `.xml`, `.exit` per suite).

| Suite | Result | exit |
|---|---|---:|
| Project suite (no database configured) | **332 passed, 17 skipped** | 0 |
| Project suite **with PostgreSQL 16.10** | **348 passed, 1 skipped** | 0 |
| Independent QA, rounds 1–5 (15+7+8+22+12, unmodified) | **64 passed** | 0 |
| **Round-6 binary boundaries (unmodified)** | **6 passed** (was 2 passed / 4 failed) | 0 |
| Round-6 exception contract (unmodified) | **4 passed** | 0 |
| Live HTTP/TCP (copy, unmodified content) | **5 passed** | 0 |
| PostgreSQL integration | **16 passed, 1 skipped** (opt-in restart) | 0 |
| PostgreSQL integration, restart opt-in | **1 passed** | 0 |
| `ruff check .` | All checks passed! | 0 |
| `pip check` | No broken requirements found. | 0 |
| `actionlint` on both workflows | no findings | 0 |

**PASS 448, FAIL 0.** The single remaining skip is the opt-in server-restart
test, which passes when enabled (see below). Coverage of `app/`: 92%.

The two named R6-01 cases — `stdlib-message` and `stdlib-argument` — pass,
asserted on the emitted JSON line.

## 6. Infrastructure

Two of the three long-standing gates are now closed. Only CI remains.

### PostgreSQL 16 — CLOSED

A real server is now installed and used. `scripts/local_postgres.py`
provisions it as **disposable by construction**: its own data directory,
port 55432 (never 5432, so it cannot be mistaken for a real server),
loopback-only, and a database used solely by the tests.

```powershell
.venv/Scripts/python.exe scripts/local_postgres.py start
.venv/Scripts/python.exe scripts/local_postgres.py test
.venv/Scripts/python.exe scripts/local_postgres.py destroy   # removes the data dir
```

Installed without administrator rights, as the portable PostgreSQL 16.10
binaries under `~/pgtools/pgsql` — a plain folder, no service, no registry
entries. Remove it by deleting `~/pgtools`.

Verified on the real engine (`reports/evidence/postgres-verified/`,
`reports/evidence/round7/postgres*.xml`):

| Property | Result |
|---|---|
| Migration chain applies; `alembic check` clean; downgrade reversible | pass |
| `details` column is genuinely `jsonb`; containment query works | pass |
| `timestamptz` round-trips `15:00+03:00` as `12:00Z` | pass |
| Naive datetimes rejected | pass |
| CHECK constraint enforced **by the server**, bypassing the ORM | pass |
| NOT NULL violation rolls back | pass |
| Pool recovers after `pg_terminate_backend`, on a different PID | pass |
| Uncommitted work invisible to another session | pass |
| **Genuine server restart** preserves the row and its JSONB | pass (opt-in) |
| App over real TCP: `/health`, `/health/ready` ok, `/info` redacts the DSN | pass |
| The DSN password appears nowhere in the server's own log | pass |

### Docker — CLOSED

Docker Desktop 4.91.0 was installed by the project owner during this round
(`winget install --id Docker.DockerDesktop`), which required the elevation
this session could not perform. Engine **29.8.0, linux/x86_64**; Compose
**v5.5.1**; the `docker-desktop` WSL distribution is running.

Every Docker gate has now been executed. Evidence:
`reports/evidence/docker-verified/` (per-step `.log` and `.exit`, plus
`summary.json`).

| Gate | Result | Evidence |
|---|---|---|
| `docker build` | **PASS** | `build.log`, exit 0 |
| `pip check` inside the image | **PASS** — no broken requirements | `pip-check.log` |
| **Image Python version** | **3.12.14** — the 3.12 target, unexercised until now | `python-version.log` |
| Runs as non-root | **PASS** — user `atlas` | `whoami.log` |
| **Installed versions vs the lock file** | **PASS — 39/39 match, zero drift** | `image-freeze.txt` |
| `docker compose up -d --build` | **PASS** | `compose-up.log`, `compose-ps.log` |
| Container healthcheck | **PASS** — `healthy` | `healthcheck.log` |
| Migrations inside the container | **PASS** — both revisions applied | `migrations.log` |
| `alembic check` inside the container | **PASS** — no drift | `alembic-check.log` |
| Readiness against containerised PostgreSQL | **PASS** — `database: ok` | `ready.json` |
| **Restart and persistence** | **PASS** — row, JSONB value and tz-aware timestamp all survived `docker compose restart api postgres` | `restart-persistence.log` |
| Credential in container logs or `/info` | **PASS — 0 occurrences**; `/info` shows `postgresql+psycopg://atlas:***@postgres:5432/atlas` | `stack.log`, `info.json` |
| Published ports | **PASS** — `127.0.0.1:8000`, `127.0.0.1:5432` only | `ports.log` |
| Exposed routes | **PASS** — `/health`, `/health/ready`, `/info` only | — |

The stack was torn down with `docker compose down -v`, and the throwaway
`.env` used for the run was deleted. The password in it
(`compose_verify_throwaway`) was created for this verification and is not
used anywhere else.

This closes QA-010 / F-04 with a real build rather than a `--dry-run`: the
image installs from the lock file and the installed set matches it exactly.

### GitHub Actions — BLOCKED, cause still not determined

Run <https://github.com/AbderrhmanAbdellatif/Atlas-AI/actions/runs/35492602927>
— `startup_failure`, zero jobs, zero check runs.

What the round-6 **authenticated** evidence establishes
(`reports/evidence/round6/ci-diagnostics.json`, `ci-first-attempt.json`):

| Field | Value | What it rules out |
|---|---|---|
| `actions.permissions.enabled` | `true` | Actions disabled |
| `allowed_actions` | `all` | an action allow-list |
| jobs / check runs | `0` / none | — no annotation to read |
| `run.path` | **`"BuildFailed"`** | — GitHub never resolved the workflow file |
| `run.name` | `""` | — it never read the `name:` field |
| `workflows.total_count` | **`0`** | — no workflow is registered at all |

Billing is excluded by `enabled: true` with `allowed_actions: all`.

Added this round, with tools rather than reasoning: **`actionlint` 1.7.12**,
which implements GitHub's own workflow schema, expression checker and
shellcheck integration, reports **no findings, exit 0** on `ci.yml`. A
separate schema check (tabs, BOM, duplicate keys, `runs-on`, `steps`,
`uses`/`run` exclusivity, action pinning, expression contexts, `needs`
resolution) is also clean. And `git ls-tree` confirms `ci.yml` is present at
the pushed commit, on a branch that matches `on.push.branches: fix/**`.

So two possibilities remain, and **no local check can separate them**:

* **A** — something in `ci.yml` that GitHub's parser rejects and actionlint
  does not model.
* **B** — a repository- or account-level condition preventing any workflow
  from being built.

`.github/workflows/probe.yml` is added to discriminate. It is deliberately
trivial: no services, no matrix, no expressions, no third-party actions.
Push this branch and read the Actions tab:

| Probe result | Conclusion |
|---|---|
| probe also `startup_failure` | cause is **B** — not in our workflow; a GitHub-side or account condition, and worth a support query with these run IDs |
| probe runs, `ci.yml` still fails | cause is **A** — inside `ci.yml`, and bisecting it by removing one job at a time becomes cheap |

I did not guess a cause, and I did not extract the credential Windows
Credential Manager holds for `git push`.

**No CI job has executed. No CI success is claimed.**

## 7. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `3c2d817de6e637cb510a6c7cefc7296154a60620` |
| Review SHA | `git log -1 --format=%H`; stated in the accompanying reply |

## 8. Remaining limitations

1. **CI has never run.** Cause undetermined; the probe is the next step.
   This is now the **only** remaining blocked gate.
2. **`workflow_dispatch` is unavailable** until a workflow reaches `main`.
4. **Free-text credential detection is heuristic and incomplete.** A bare
   secret with no key name, URL or parseable structure passes. The defence
   is `app/errors.py`: not putting credentials into messages.
5. **Binary content is never logged** — `<bytes len=N>` only. A deliberate
   loss of debugging information.
6. **Per-line suppression still loses lines.** A traceback line that cannot
   be made safe is replaced; the frames around it survive.
7. **Python 3.12 and Linux are now exercised**, but only inside the image
   (3.12.14, linux/x86_64). The test suite itself still runs on 3.11.9 on
   Windows; the suite has not been run *inside* the container.
8. **The PostgreSQL install is a local portable folder**, not a managed
   service — appropriate for tests, not a deployment.
9. **Lock file has no hashes**; the base image is not digest-pinned.
10. **`/info` is unauthenticated.** Loopback by default, no secrets in the
    payload.
11. **No CVE scan.**
12. **Readiness proves connectivity, not schema version.**
13. **The audit table is append-only by convention**, not by grants.
14. **The allow-list test is an `ast` scan**, so a dynamically constructed
    log call would escape it.

## 9. Evidence layout

| Path | Contents | Modified this round? |
|---|---|---|
| `reports/QA_REPORT*.md` / `.json` | Reviews, rounds 1–6 | No |
| `reports/qa_tests/`, `evidence/final/`, `release/`, `release_final/`, `acceptance/`, `round6/` | Reviewer tests and evidence | No |
| `reports/evidence/remediation/`, `final2/`, `release2/`, `release_final2/`, `acceptance2/` | Earlier fix rounds | No |
| `reports/evidence/postgres-verified/` | First real-PostgreSQL verification | New |
| `reports/evidence/round7/` | **This round's test evidence** | New |
| `reports/evidence/docker-verified/` | **Docker gate evidence** | New |

**Not merged.** Independent verification comes first.
