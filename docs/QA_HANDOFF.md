# QA Handoff — Atlas AI Phase 4, P4FA-01

Contract for the independent review: what was wrong, what changed, how to
falsify it, and what it does **not** claim.

---

## 1. Scope and baseline

| Field | Value |
|---|---|
| Tested HEAD (this round's subject) | `d0521a50e7fc43decee06605bdf83befce281485` — independent result **FAIL** on one defect |
| Implementation SHA already reviewed | `bb1c69b2084f4d372f3ec3f65326060e264eb962` — P4F-01 and P4F-02 **PASS** |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §8 |
| Purpose | Fix P4FA-01 without reopening verified defects, over-restricting the lifecycle, or weakening a test |
| Out of scope | Phase 5 (**not started**); live trading (permanently); authenticated exchange access |
| Independent tests | `reports/evidence/phase4_accepted/` — **unmodified**, re-run on both engines and inside the image |

Changed files: `app/research/service.py` (the fix), one new test group in
`tests/unit/test_phase4_final_regressions.py`, three new server-side tests in
`tests/integration/test_research_postgres.py`, and the two documents. No
schema change, no migration, and nothing outside `app/research/`.

## 2. Reproduced first

`reports/evidence/phase4fa_fix/00_reproduction.txt` — the independent test
run unchanged before any implementation change:

```
FAILED test_claimed_hypothesis_status_cannot_override_persisted_version[sqlite-draft]
FAILED test_claimed_hypothesis_status_cannot_override_persisted_version[sqlite-archived]
```

with the failure payload showing exactly what the defect allowed:

```
{'claimed_status': 'validated', 'persisted_status': 'archived',
 'persisted_hypothesis_version': 3, 'recorded_hypothesis_version': 3, ...}
```

A test-window experiment existed, for an **archived** hypothesis, recorded
against a version whose persisted status forbids the test window. Both
documented cases (A: persisted DRAFT, handle claims VALIDATED; B: DRAFT v1 →
VALIDATED v2 → ARCHIVED v3 with a handle mixing v2/v3) reproduced on both
engines.

## 3. P4FA-01 — root cause

Last round's rule was: *after the accepted record is loaded and verified,
the record is the identity.* It was written for the **specification** handle
and applied only there. The **hypothesis** handle also carries identity —
and, uniquely, a lifecycle `status` — and `evaluate_specification()` passed
`stored_hypothesis.status` straight into the two guards:

```python
guard_window(..., hypothesis_status=stored_hypothesis.status)
require_frozen_for_test(..., hypothesis_status=stored_hypothesis.status)
```

So the anti-overfitting check in docs/phase-4.md §11 was asking the caller
whether the caller was allowed. The recorded `hypothesis_id` and
`hypothesis_version` came from the handle too, so case B also *attributed*
the run to a version that had not authorised it.

Nothing about this was visible from execution: the rules ran correctly, the
dataset was right, the specification identity was right. Only the lifecycle
decision and the hypothesis attribution were taken on trust.

## 4. The fix — the persisted record is authoritative

`load_verified_hypothesis(session, stored_hypothesis)` is now the **first**
thing `evaluate_specification()` does. It:

1. loads the `HypothesisRecord` for the `(hypothesis_id, version)` the
   caller named, and refuses if there is no such row;
2. requires the handle to describe **that** row — `row_id`,
   `hypothesis_id`, `version`, `content_hash` and `status` must all agree;
3. returns the row, and the row is what everything downstream uses:
   `guard_window`, `require_frozen_for_test`, the recorded `hypothesis_id`
   and `hypothesis_version`, and the returned `EvaluationResult`.

`stored_hypothesis.status` is no longer read anywhere after that call.

**Error type**: `HypothesisIdentityError`, a subclass of
`SpecificationIdentityError`. A subclass deliberately — the accepted
independent tests and any caller catch `SpecificationIdentityError` to mean
"the research handles do not describe the stored records", and that contract
should not change because the disagreement is on the other handle. The
distinct name is for reading a traceback.

**Safe diagnostics**: the refusal names only the disagreeing *field names*
plus the row's own values, never the claimed values — the P4-01 rule. A
marker planted in a handle field does not appear in the message
(asserted by `test_p4fa_01_the_refusal_names_fields_not_claimed_values`, and
the independent suite asserts `QA_UNTRUSTED` never appears).

**Ordering**: the refusal happens before the window is computed, before the
dataset is loaded, before `run_experiment`, and therefore before any
`Experiment` or `HypothesisEvaluation` row exists. Asserted by counting both
tables after each refusal, on SQLite and on PostgreSQL.

One line removed: `require_frozen_for_test`'s VALIDATED check was marked
`# pragma: no cover`, because `guard_window` always reached it first from the
handle. It is now genuinely reachable and covered.

## 5. Legitimate version transitions are preserved

This was the easy thing to break while fixing the above, so it is stated as
its own rule in docs/phase-4.md §9:

> **trusted persisted version + trusted persisted status**, not
> **current/latest version only**.

The lookup is by the version the caller named. Consequences, all tested:

| Situation | Result |
|---|---|
| DRAFT v1 → VALIDATED v2 → ARCHIVED v3, referencing **v2** honestly | TEST **runs**, and the row records `hypothesis_version = 2` — the version that ran |
| Referencing **v3** (ARCHIVED) honestly | refused by the lifecycle guard (`PeriodGuardError`), not by identity — the handle is truthful, the status simply does not permit TEST |
| Referencing **v1** (DRAFT) honestly, in-sample | **runs** — only the test window requires VALIDATED, so nothing became stricter than it was |
| A specification accepted against v1 evaluated under v2 | still works — a status change appends a version and carries `content_hash` forward, which the P4-03 ownership check already relied on |

## 6. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9 (host), Python 3.12 (image),
PostgreSQL 16.10 on a disposable loopback cluster (port 55432), with a fresh
database created and dropped per run. Evidence:
`reports/evidence/phase4fa_fix/`.

| Suite | Result | exit | Log |
|---|---|---:|---|
| Reproduction, before the fix | **2 failed** (4 executions incl. PostgreSQL) | 1 | `00_reproduction.txt` |
| `test_final_identity_eligibility.py` (the reviewer's file, unmodified, PostgreSQL) | **46 passed** | 0 | `per-file-test_final_identity_eligibility.py.log` |
| Default project suite | **1134 passed**, 99 deselected | 0 | `02_full_suite.txt` / `.xml` |
| PostgreSQL 16.10 integration (`-m integration`) | **94 passed, 1 skipped** | 0 | `05_postgres_integration.xml` |
| Research PostgreSQL suite alone (33 cases, 3 new) | **33 passed** | 0 | `09_research_postgres.xml` |
| Live public exchange (`-m network`) | **7 passed** | 0 | `06_network.xml` |
| `ruff check .` | All checks passed! | 0 | `07_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `08_pip_check.txt` |
| **Every independent QA file, each on its own database** (22 files) | **761 passed, 5 skipped, 1 failed** — that failure is pre-existing, §7 | 1 | `03_independent_per_database.txt`, `per-file-postgres.json` |
| PostgreSQL gates (migration chain, trusted lookup, spoof refusals, eligibility, append-only history, restart) | **27 gates, all PASS** | 0 | `10_postgres_checks.txt`, `postgres-checks.json` |
| Docker build + Compose acceptance | **68 gate rows, all PASS** | 0 | `11_docker_acceptance.txt`, `docker-acceptance.json` |

**Project suite: 1236 cases executed — PASS 1235, FAIL 0, SKIP 1,
BLOCKED 0.** That is 1134 default + 95 integration (94 passed, 1 skipped) +
7 network. The one skip is `tests/integration/test_postgres.py:266`, the
opt-in server-restart test, and it is **not** counted as a pass. The 5 skips
in the independent files are the reviewer's own documented SQLite-dialect
skips; likewise not counted.

This round added **17** cases: 14 unit and 3 PostgreSQL.

### PostgreSQL

The 27 gates (`run_postgres_checks.py`) cover the brief's §7 list: the
migration chain up/check/down/up; the trusted hypothesis lookup returning
the persisted row; version/status consistency; the DRAFT spoof and the mixed
v2/v3 spoof both refused with the experiment and evaluation counts unchanged
(rollback verified); the honest ARCHIVED handle refused by the lifecycle;
the legitimate VALIDATED v2 still executing and recorded as v2; the
append-only history `draft → validated → archived` intact with one
`content_hash` throughout; and, after a real server stop/start, the trusted
lookup, the recorded test evaluation and the status-spoof refusal all still
behaving.

### Docker

Built `--no-cache` from the working tree into a throwaway Compose project on
ephemeral loopback ports; stack, volumes, `.env` and images removed
afterwards. Runner: `reports/evidence/phase4fa_fix/run_docker_acceptance.py`.
**68 gate rows, all PASS**, and every previously accepted gate
still passes (non-root, `pip check`, lock-file match, Compose health,
migration chain, HTTP health/ready/info, no secret in logs, restart
persistence, Phase 2 collector, Phase 3 deterministic backtest twice,
immutability trigger, no order-placement surface, the decimal and
canonical-replay gates, and the P4-01 … P4-07, P4F-01, P4F-02 gates).

**`docker-p4fa-accepted`** is new and re-proves P4FA-01 in the container
against containerised PostgreSQL: the DRAFT spoof is rejected with nothing
written and zero test evaluations; the ARCHIVED/mixed-version spoof is
rejected; the honest ARCHIVED handle is refused by the lifecycle; the
legitimate VALIDATED v2 executes and is recorded as v2; and the append-only
history is intact.

**`docker-phase4-independent`** runs the reviewer's Phase 4 files in the
image, unmodified: **301 passed, 0 failed, 0 skipped (the original 185, the 70 corrected acceptance cases, and the 46 of this round's file)**.

### A harness mistake of my own, for the record

The first Docker run of this round failed its new gate, and the cause was
the gate, not the code: it asserted `count(*) = 0` for test-role evaluation
rows, in a container database that the earlier P4F gate had legitimately
written one such row into. The gate now captures the counts before and after
the refusal and compares them (`counts experiments 10 10 test rows 1 1` in
`docker-p4fa-accepted.log`), which is the assertion I should have written
first. I verified the underlying logic on the host before changing the gate,
so the fix was to the measurement, not to what was measured.

## 7. The one failing independent case — attributed again, not dismissed

`test_final_acceptance_boundaries.py::test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`
fails on this host: it expects a `StatementError` wrapping a `TypeError` and
gets the bare `TypeError: Object of type Decimal is not JSON serializable`.

I re-attributed it against **this round's tested HEAD** rather than relying
on last round's note: the same test, same cluster, same virtualenv, against
the application code at `d0521a50` in a throwaway `git worktree`, fails
identically. Evidence: `reports/evidence/phase4fa_fix/04_baseline_attribution.txt`
(and `phase4f_fix/07_baseline_attribution.txt` for `c2ae2b18`).

So it is unrelated to P4FA-01 and to the previous round, and looks like an
environment difference in where the JSON serializer raises
(SQLAlchemy 2.0.54 / psycopg 3.3.6 here). The contract the test is about
still holds: a raw `Decimal` in strategy parameters is refused and no
partial experiment is written. I have not changed accepted Phase 3 code or a
reviewer test to make it green — flagging it for confirmation against your
environment instead.

## 8. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `d0521a50e7fc43decee06605bdf83befce281485` |
| Code, tests and evidence | `594c27325fb9c7a6b097e0193c6637c469c65f13` |
| Branch tip | one commit above it, recording this SHA; its own SHA is in the accompanying reply |

## 9. Falsification instructions

```powershell
git checkout fix/phase1-qa-remediation
git log -1 --format=%H
git diff --stat d0521a50e7fc43decee06605bdf83befce281485 HEAD

.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
$env:DATABASE_URL = $env:ATLAS_TEST_DATABASE_URL
.venv/Scripts/python.exe -m pytest -m integration -rs
.venv/Scripts/python.exe -m pytest reports/evidence/phase4_accepted/test_final_identity_eligibility.py
.venv/Scripts/python.exe reports/evidence/phase4fa_fix/run_postgres_checks.py
.venv/Scripts/python.exe reports/evidence/phase4fa_fix/run_independent_per_database.py
.venv/Scripts/python.exe scripts/local_postgres.py destroy
```

Please attack these specifically:

1. **Every field of `StoredHypothesis`**, alone and combined: `row_id`,
   `hypothesis_id`, `version`, `content_hash`, `status`, and a version that
   does not exist. For each: is anything written, and is the exception a
   `SpecificationIdentityError`?
2. **Status spoofs against every persisted status** — DRAFT, VALIDATED,
   TESTED, REJECTED, ARCHIVED — for the test window and for in-sample roles.
3. **The over-correction.** Confirm an earlier VALIDATED version is still
   evaluable after archiving, that it is recorded as *that* version, and
   that a DRAFT version still runs in-sample.
4. **Attribution.** After a run, check the evaluation row's
   `hypothesis_version` against the persisted row, not against the handle.
5. **Concurrency-ish.** Transition the hypothesis between building a handle
   and evaluating it, and confirm the stale handle is refused rather than
   silently honoured.
6. **Non-regression.** Re-run all 22 independent files, each on its own
   database, and the Phase 4 files inside Docker.

## 10. Known limitations

1. **Eligibility and status are checked when the run is requested.** They
   read the rows that exist then; nothing is latched.
2. **A handle remains part of the API.** An inconsistent handle is refused;
   a *consistent* handle for the wrong version is a choice of version, and
   the recorded identity will correctly describe whatever ran.
3. **An earlier VALIDATED version stays evaluable by design.** "Only the
   newest version may be evaluated" would be a different policy needing its
   own rule; the documented lifecycle appends versions rather than replacing
   them.
4. The DSL is deliberately small; one position, long only, spot only; one
   symbol per experiment; no optimisation or automated research loop; no
   external LLM adapter ships.
5. The period guard governs windows, not knowledge; verdicts are in-sample
   labels on one window.
6. Immutability is trigger-enforced on PostgreSQL only; the composite
   foreign keys are declared on both engines but enforced by SQLite only
   under `PRAGMA foreign_keys=ON`, which is why the repository checks every
   reference before inserting.
7. Evidence is recorded, not verified; `description` is free text; the audit
   `document` column holds rejected payloads verbatim by design.
8. Carried over: CI has never run; `/info` is unauthenticated; readiness
   proves connectivity rather than schema version; the lock file has no
   hashes.
9. One independent case fails on this host for a reason that predates this
   round and the previous one (§7).

## 11. What this round does not claim

* One defect is fixed and re-proved on both engines and in the image. That
  is not a claim that no fourth exists — three rounds have each found the
  same rule missing from one more place, and the honest summary is that the
  *rule* is now written down with a single entry point, not that I have
  proved it is applied everywhere by construction.
* The verification constrains what is *trusted*, not what is *asked*.
* Nothing here changes what Phase 4 is — research and simulation only, with
  no path to order placement.

## 12. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/evidence/phase4fa_fix/` | **This round's evidence**, including `run_docker_acceptance.py`, `run_postgres_checks.py`, `run_independent_per_database.py` | New |
| `reports/evidence/phase4_accepted/` | The reviewer's tests and snapshot for this round — untouched | No |
| `reports/evidence/phase4f_fix/`, `phase4_fix/`, earlier rounds | Prior evidence — untouched | No |

**Not merged. Phase 5 not started.** Independent verification comes first.
