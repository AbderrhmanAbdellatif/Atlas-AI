# QA Handoff — Atlas AI Phase 4 remediation (P4-01 … P4-07)

Contract for the independent review: what was wrong, what changed, how to
falsify it, and what it does **not** claim.

---

## 1. Scope and baseline

| Field | Value |
|---|---|
| Tested commit (this round's subject) | `b386577a74ad1535a9b4258e32e8ac3e034fe64d` — Phase 4, independent result **FAIL** on seven defects |
| Accepted baseline below it | `a1f593d131112942cb0364d771431eb99c6a8b40` — Phase 3 accepted, **PASS** |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §10 |
| Purpose | Fix P4-01 … P4-07 without weakening any test or any accepted behaviour |
| Out of scope | Phase 5 (**not started**); live trading (permanently); authenticated exchange access |
| Independent tests | `reports/evidence/phase4_independent/` — **unmodified**, re-run on the host and inside the image |

No accepted Phase 1/2/3 behaviour was redesigned. The only changes outside
`app/research/` and `app/strategies/` are three composite foreign keys in
`app/database/models.py` and the migration that adds them.

## 2. The seven defects — root cause and fix

### P4-01 — hostile input echoed into diagnostics and logs

**Root cause.** Our own `detail` strings never quoted the payload, but the
schema-error path passed Pydantic's `msg` through, and Pydantic quotes the
input it rejected ("Input should be '1h', '4h' … got '<payload>'"). The
rejected value also reached `path` for unknown fields — Pydantic puts the
offending *key* in the location — and `repository.record_specification`
logged `specification.timeframe` for every document, accepted or not.

**Fix.** Structural, not textual. `_SAFE_DETAIL` maps each issue code to one
fixed sentence, chosen **by code**, so the payload is never a candidate for
the output. `_safe_segment()` emits a path segment only when it is a known
schema name — a declared field of a DSL model, or a union-member class name
— and otherwise emits `<unknown>`. The two pre-Pydantic refusals (bad schema
version, non-`dict` document) now name only our supported versions and the
type we require. The repository logs the timeframe only for an accepted
document; a rejected one is logged by id, hash and issue codes.

No regex recognises the QA marker or any other specific string: the fix does
not filter the payload out of a message, it never puts it in one.

The rejected payload is still stored verbatim in the row's `document`
column. That is deliberate — the audit copy is the finding, it sits behind a
JSON column, and it is never a format string.

**Files.** `app/strategies/validator.py`, `app/research/repository.py`.

### P4-02 — research windows overlapped by one bar

**Root cause.** A `ResearchPeriod` is half-open, `[start, end)`. The window
was handed straight to a dataset loader that selects candles **inclusively**
by open time, so the first candle of the next role was pulled into the
previous one: development saw the first validation bar, validation saw the
first test bar.

**Fix.** `query_bounds(window_start, window_end, timeframe)` converts a
declared half-open window into the inclusive open-time bounds the loader
wants, by subtracting one `timeframe_delta` from the end. Both
`load_dataset` and `run_experiment` receive the converted bounds, so the
dataset fingerprint and the experiment agree. The evaluation row keeps
recording the **declared** half-open `period_start`/`period_end`, so the
stored window still reads as the role's contract; only the query moves.

**Files.** `app/research/service.py`.

### P4-03 — the recorded hash need not be the executed rule

**Root cause.** `evaluate_specification()` accepted a `StrategySpecification`
argument *and* a stored record, compiled the argument, and recorded the
record's hash. Two sources of truth for one run. When they disagreed the
table said hash A while the engine ran rule B — the worst kind of audit
failure, because nothing in the row looks wrong.

**Fix.** `load_accepted_specification()` is the only way in and the rules
**always** come from the stored document. Before anything is written it
verifies that the row exists; that its status is `accepted`; that it belongs
to this hypothesis; and that the stored document still re-validates and
still hashes to the stored `specification_hash`. The `specification=`
argument survives only as a cross-check — a mismatch raises
`SpecificationIdentityError` and nothing is written.

On ownership: a different hypothesis *version number* is legitimate, because
a status transition appends a version, so a specification accepted against
the draft is evaluated under the validated one. What is refused is a
different hypothesis `content_hash` — a rule accepted for one statement may
not be reported as evidence about a reworded one.

**Files.** `app/research/service.py`.

### P4-04 — the TEST window was reachable immediately

**Root cause.** The guard asked whether the *hypothesis* was VALIDATED. It
never asked whether the *rule* had been examined in sample, and
`run_research_cycle()` accepted `split_role="test"`, so a cycle could
propose a specification and evaluate it straight against held-out data. A
test window used first is not a test window.

**Fix.** Two rules. `run_research_cycle()` raises `LifecycleError` for
`split_role="test"`: a cycle *creates* a rule, and creation may only touch
in-sample data. And `require_frozen_for_test()` requires a prior development
or validation evaluation **of the same `specification_hash`** before any
test-window run. The question is about the rule, so it is asked by hash
(`evaluations_by_specification_hash`), not by row id — editing the rule
produces a new hash and sends it back to in-sample.

**Files.** `app/research/service.py`, `app/research/repository.py`.

### P4-05 — research rows could cite versions that do not exist

**Root cause.** `(id, version)` was the identity of the hypothesis and
specification tables, and the citing columns were plain columns with no
constraint behind them.

**Fix.** Migration `d28f2cabc5e3` adds three composite foreign keys —
`specification_hypothesis_version`, `evaluation_hypothesis_version`,
`evaluation_specification_version` — all `ondelete=RESTRICT`, because
nothing here is ever deleted. It uses `op.batch_alter_table`, so one code
path serves both engines: a plain `ALTER` on PostgreSQL, Alembic's
copy-and-move rebuild on SQLite, which cannot `ALTER` a constraint in.
Declaring them on both keeps `alembic check` clean on both.

SQLite enforces foreign keys only under `PRAGMA foreign_keys=ON`, so
`require_hypothesis_version()` and `require_specification_version()` check
the reference **before** the insert and raise `OrphanReferenceError`, a
subclass of SQLAlchemy's `IntegrityError`. Caller code that catches
`IntegrityError` behaves identically on both engines; on PostgreSQL the
server refuses the same write even when the insert bypasses the repository,
which the integration suite proves with raw SQL.

**Files.** `app/database/models.py`, `app/research/repository.py`,
`app/database/migrations/versions/d28f2cabc5e3_…py`.

### P4-06 — UNAVAILABLE collapsed to False

**Root cause.** An incomplete window produced a sentinel, but the boolean
operators treated it as falsy. `not <unavailable>` was therefore **true**,
and a `NOT` rule fired during warm-up on evidence that did not exist.

**Fix.** `UNAVAILABLE` is a third truth value with Kleene semantics:

| | operand(s) | result |
|---|---|---|
| `NOT` | U | U |
| `ALL` | any F | F |
| `ALL` | no F, any U | U |
| `ALL` | all T | T |
| `ANY` | any T | T |
| `ANY` | no T, any U | U |
| `ANY` | all F | F |

An operator answers only when the missing operand could not have changed the
answer. Two guards keep it honest: `_Unavailable.__bool__` **raises
`TypeError`**, so `if value:` on an unknown is a crash rather than a silent
false; and `decide()` acts only on `is True`, for entries and exits alike.

**Files.** `app/strategies/compiler.py`.

### P4-07 — the model proposed a rule its hypothesis did not describe

**Root cause.** `generate_hypothesis()` wrote its periods into
`provenance.parameters`; `propose_specification()` derived periods
independently from the hypothesis `content_hash`. Two derivations of one
fact, so the default model stated "SMA(3) crossing SMA(7)" and proposed
SMA(5)/SMA(13) — every evaluation of a default-model hypothesis was evidence
about a different rule than the one on trial.

**Fix.** `_windows_of(hypothesis)` resolves periods in one order: the
model's pinned windows, else the periods **the hypothesis itself recorded**
in `provenance.parameters`, and only for a hypothesis from another source
with no recorded parameters, the `content_hash` derivation. The hypothesis
is the source of truth about its own claim.

**Files.** `app/research/model.py`.

### The pattern

Five of the seven are the same mistake: **a fact was derived twice, or left
underivable, instead of having one place it comes from.** Two window
conventions (P4-02); two sources for the rules (P4-03); an identity with no
constraint behind it (P4-05); a truth value two layers disagreed about
(P4-06); two derivations of one period (P4-07). The other two are guards
that stopped one step short: diagnostics that were ours except where they
were not (P4-01), and a lifecycle gate that asked about the hypothesis when
the thing at risk was the rule (P4-04).

## 3. Files changed

| File | Change |
|---|---|
| `app/strategies/validator.py` | safe details by issue code, redacted path segments, no Pydantic `msg` (P4-01) |
| `app/strategies/compiler.py` | `UNAVAILABLE` as a third value, Kleene operators, `__bool__` raises (P4-06) |
| `app/research/service.py` | `query_bounds`, `load_accepted_specification`, `require_frozen_for_test`, `LifecycleError`, `SpecificationIdentityError` (P4-02/03/04) |
| `app/research/repository.py` | reference checks + `OrphanReferenceError`, `hypothesis_version`, `evaluations_by_specification_hash`, no timeframe in rejection logs (P4-01/04/05) |
| `app/research/model.py` | `_windows_of` (P4-07) |
| `app/database/models.py` | three composite `ForeignKeyConstraint`s (P4-05) |
| `app/database/migrations/versions/d28f2cabc5e3_…py` | **new** — those keys, via `batch_alter_table` (P4-05) |
| `tests/unit/test_phase4_regressions.py` | **new** — 59 cases, one group per defect |
| `tests/integration/test_research_postgres.py` | 20 → 27 cases: server-side orphan refusals, boundary and identity on real candles |
| `tests/unit/test_research_layer.py` | one test updated to the corrected lifecycle (see §7) |
| `docs/phase-4.md`, `docs/QA_HANDOFF.md` | this round |

## 4. Reproduction, before and after

`reports/evidence/phase4_fix/00_reproduction.txt` is the reviewer's two
Phase 4 files run against the tested commit's behaviour: **22 failed, 163
passed**. The same files, unmodified, against this submission:
**185 passed** (`01_phase4_independent.txt`).

## 5. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9 (host), Python 3.12 (image),
PostgreSQL 16.10 on a disposable loopback cluster (port 55432). Evidence:
`reports/evidence/phase4_fix/`, one numbered log per command, each ending in
its `EXIT=`.

| Suite | Result | exit | Log |
|---|---|---:|---|
| Independent Phase 4 QA (2 files, unmodified) | **185 passed** | 0 | `01_phase4_independent.txt` |
| Default project suite | **1097 passed**, 99 deselected | 0 | `02_full_suite.txt` |
| PostgreSQL 16.10 integration (`-m integration`) | **91 passed, 1 skipped** | 0 | `03_postgres_integration.txt` |
| Live public exchange (`-m network`) | **7 passed** | 0 | `04_network.txt` |
| `ruff check .` | All checks passed! | 0 | `05_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `06_pip_check.txt` |
| **All prior independent QA suites** (Phase 1 + 2 + 3, unmodified) | **401 passed, 5 skipped** | 0 | `07_all_prior_independent.txt` |
| Migration chain on PostgreSQL (7 revisions) | upgrade → check → downgrade → upgrade clean; 7 immutability triggers present | 0 | `08_migration_chain.txt` |
| Research smoke (`scripts/research_smoke.py --json`) | 10/10 checks PASS | 0 | `09_research_smoke.txt` |
| Docker build + Compose acceptance | **62 gate rows, all PASS** | 0 | `10_docker_acceptance.txt` |

**Project suite: 1196 pytest cases executed — PASS 1195, FAIL 0, SKIP 1,
BLOCKED 0.** (1097 default + 92 integration + 7 network.) The one skip is
`tests/integration/test_postgres.py:266`, the opt-in server-restart test; it
is **not** counted as a pass. The 5 skips in the prior independent suites
are their own documented SQLite-dialect skips; likewise not counted.

This round added **66** cases: 59 unit regressions and 7 PostgreSQL.

### PostgreSQL

`91 passed, 1 skipped`. The seven new integration cases prove on the real
server what SQLite cannot: an orphan specification and an orphan evaluation
are refused by the **server** through raw SQL that bypasses the repository;
the three constraints exist in `pg_constraint`; a refused insert rolls the
transaction back atomically; the half-open boundary holds against real
stored candles; the recorded hash equals the executed hash; and a research
cycle cannot reach the test window.

### Docker

Built `--no-cache` from the working tree into a throwaway Compose project on
ephemeral loopback ports; stack and volumes removed and `.env` deleted in
`finally`. Runner: `reports/evidence/phase4_fix/run_docker_acceptance.py`.

Every previously accepted gate still passes in the image (non-root `atlas`,
`pip check`, lock-file match with Linux markers, Compose health, the full
migration chain, HTTP health/ready/info, no secret in logs, restart
persistence, Phase 2 collector, Phase 3 deterministic backtest twice with
identical hashes, immutability trigger, no order-placement surface, the
Phase 3 decimal and canonical-replay gates, the Phase 4 research smoke and
boundary gates).

**`docker-p4fix-remediation`** re-proves all seven defects inside the
container against containerised PostgreSQL: a hostile value reaches neither
the report, nor the stored issues, nor the JSON logs, while the audit
`document` still holds it; the development window stops before the
validation boundary; the recorded hash is the executed hash and a mismatched
specification is refused; a fresh cycle cannot reach the test window; an
orphan reference is refused by the repository *and* by the server;
`NOT(unavailable)` stays unavailable and `bool(UNAVAILABLE)` raises; and the
default model's hypothesis and specification describe one rule.

**`docker-phase4-independent`** copies the reviewer's Phase 4 files into the
image and runs them there, unmodified, against a separate disposable
database in our own cluster: **185 passed, 0 failed, 0 skipped** in 38.9 s. JUnit XML:
`reports/evidence/phase4_fix/container-phase4.xml`.

## 6. Falsification instructions

```powershell
git checkout fix/phase1-qa-remediation
git log -1 --format=%H
git diff --stat b386577a74ad1535a9b4258e32e8ac3e034fe64d HEAD

.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe -m pytest reports/evidence/phase4_independent/test_phase4_independent.py reports/evidence/phase4_independent/test_phase4_followup.py
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
$env:DATABASE_URL = $env:ATLAS_TEST_DATABASE_URL
.venv/Scripts/python.exe -m pytest -m integration -rs
.venv/Scripts/python.exe scripts/local_postgres.py destroy
```

Please attack these specifically:

1. **P4-01.** Put a marker in *any* field — a key, a value, a nested value,
   a wrong type, an unknown field, a bad schema version, a non-`dict`
   document — and grep the report, the stored `validation_issues`, the JSON
   log stream and the exception text for it. Then check the `document`
   column still holds it verbatim. Try a field name that is also a valid
   schema name; try a unicode and a very long key.
2. **P4-02.** Store candles exactly on a role boundary and confirm the
   development run cannot see the first validation bar, on both engines.
   Then confirm the evaluation row still records the declared half-open
   window, not the query window.
3. **P4-03.** Hand `evaluate_specification` a valid specification that is
   not the stored one; hand it a rejected record; hand it a record belonging
   to another hypothesis. All three must refuse **before** any row is
   written. Then tamper with a stored `document` and confirm the hash check
   catches it.
4. **P4-04.** Ask a fresh cycle for the test window; ask for the test window
   with a rule that has never been evaluated in sample; evaluate in sample,
   edit the rule, and ask again (the new hash must be refused).
5. **P4-05.** Insert a specification and an evaluation citing a
   non-existent version, through the repository *and* through raw SQL on
   PostgreSQL. Confirm the exception type is an `IntegrityError` on both
   engines and that the transaction rolls back.
6. **P4-06.** Every operator with every combination of T/F/U, nested; exit
   rules as well as entry rules; `bool(UNAVAILABLE)` must raise; and a
   complete window must still decide normally.
7. **P4-07.** For several contexts, compare the default model's hypothesis
   statement, its `required_features` and its proposal's periods. Check an
   explicitly parameterised model agrees with itself too.
8. **Non-regression.** Re-run every prior independent suite from
   `reports/evidence/phase3_accepted/` and `reports/evidence/phase4_independent/`
   rather than trusting `07_all_prior_independent.txt`.

## 7. Two of my own tests changed — and why that is not weakening

No independent test was touched. Two tests **I** wrote in the previous round
encoded the defective behaviour and had to change:

* `tests/unit/test_research_layer.py::test_the_test_window_needs_a_validated_hypothesis`
  asserted that a validated hypothesis suffices for the test window. That is
  precisely P4-04. It now asserts the corrected lifecycle: the cycle refuses
  the test role, an in-sample evaluation must exist first, and only then is
  the test window allowed.
* Two assertions in my new regression file were wrong when first written (an
  expected redacted path, and a validation window shorter than the rule's
  warm-up) and were corrected against the implementation's actual, correct
  behaviour.

`git diff` on `reports/` shows no change to any reviewer file.

## 8. Known limitations

Unchanged from the previous round except where noted:

1. The DSL is deliberately small — no EMA, RSI or MACD.
2. One position, long only, spot only (inherited from Phase 3).
3. A specification names symbols; an experiment runs one symbol.
4. No optimisation, no parameter search, no automated research loop.
5. No external LLM adapter ships in this phase.
6. The period guard governs *windows*, not knowledge: it stops a run using
   the test window, not a human reading it. P4-04 narrows the machine part
   of this — the window is now reachable only for an already-frozen rule —
   but the human part is unchanged and unenforceable in code.
7. Verdicts are in-sample labels on one window.
8. Immutability is trigger-enforced on PostgreSQL only; SQLite has the ORM
   guard. **New:** the composite foreign keys are *declared* on both engines
   but *enforced* by SQLite only under `PRAGMA foreign_keys=ON`, which is
   why the repository checks every reference before inserting.
9. Evidence is recorded, not verified.
10. `description` is free text — stored, never interpreted.
11. **The audit `document` column holds rejected payloads verbatim.** That
    is intended (it is the finding), but it means any *future* code that
    formats a stored document into a message would reintroduce P4-01. The
    regression suite asserts the current paths; it cannot constrain code
    that does not exist yet.
12. Carried over: CI has never run; `/info` is unauthenticated; readiness
    proves connectivity rather than schema version; the lock file has no
    hashes.

## 9. What this round does not claim

* Seven defects are fixed and re-proved on two engines and in the image.
  That is not a claim that no eighth exists.
* The Kleene table is complete for the operators that exist. A new operator
  would need its own row and its own test.
* The foreign keys constrain *references*, not meaning: they prove a cited
  version exists, not that citing it was sensible.
* Nothing here changes what Phase 4 is — research and simulation only, with
  no path to order placement.

## 10. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `b386577a74ad1535a9b4258e32e8ac3e034fe64d` |
| Code, tests and evidence | `ae46fa255635a51a07804d5e3ab965f6c3e692a0` |
| Branch tip (this line) | one commit above it, recording this SHA; its own SHA is in the accompanying reply |

## 11. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/evidence/phase4_fix/` | **This round's evidence**, including `run_docker_acceptance.py` | New |
| `reports/evidence/phase4_independent/` | The reviewer's Phase 4 tests and snapshot — untouched | No |
| `reports/evidence/phase4/`, `phase3_accepted/`, earlier rounds | Prior evidence — untouched | No |

**Not merged. Phase 5 not started.** Independent verification comes first.
