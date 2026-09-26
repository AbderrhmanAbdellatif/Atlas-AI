# Atlas AI — Phase 6 Step 4, Provisional Internal QA

**Result: PROVISIONAL PASS**
No mandatory defect found internally, but independent Astra review is still
required.

| | |
|---|---|
| Tested SHA | `b4fa31fc57912d8b5739a61482c70631c2bad2d2` |
| Accepted Step 3 | `0302b6f13fe5983cba66470f9eb6c51097e85532` |
| PostgreSQL | 16.10, disposable cluster on port 55432, database recreated before the run |
| Python / pytest | 3.11.9 / 8.4.2 |
| Evidence | `reports/evidence/phase6_step4_provisional/` |
| Code modified during this review | **tests only** — two permanent PostgreSQL regression tests (§3 of the brief). No change to `app/`. |

**This is not independent acceptance.** Step 4 is not accepted, nothing is
merged, and Step 5 has not started. All evidence is preserved so Astra can
review the same SHA.

---

## 1. Scope reviewed

Only the atomic claim, attempt allocation, transaction boundaries, lock
preconditions, PostgreSQL concurrency and failure atomicity. No adjacent
behaviour was examined or changed.

---

## 2. Claim API

`claim_scheduled_job(session, *, job_type, scheduled_for, config, lock) -> ClaimResult`

| Requirement | Result | Where |
|---|---|---|
| first claim → `CREATED` | PASS | unit + PostgreSQL |
| second identical claim → `ALREADY_EXISTS` | PASS | unit + PostgreSQL |
| contention → `LOCK_NOT_ACQUIRED` | PASS | unit + PostgreSQL |
| caller cannot control `logical_job_key` | PASS | asserted on the signature — no such parameter exists |
| canonical-equivalent config → same identity | PASS | key order varied; second claim is `ALREADY_EXISTS` |
| different type/time/config → different identity | PASS | parametrised over all three |
| existing-row identity mismatch rejected | PASS | planted row with a matching key and a different `job_type` raises `ClaimIdentityMismatch` |

---

## 3. The psycopg3 `rowcount` regression

The defect was real and is fixed. The first implementation read
`result.rowcount == 1`; psycopg3 reports **`-1`** for
`INSERT ... ON CONFLICT DO NOTHING`, so that test was *always false* on
PostgreSQL. Every claim would have reported `ALREADY_EXISTS`, including the
one that created the row — correct data, lying outcome, and a green SQLite
unit suite throughout.

**Current code uses `RETURNING` as the authoritative signal**, verified three
ways (`05_returning_audit.log`):

```python
statement = statement.on_conflict_do_nothing(
    index_elements=["logical_job_key"]
).returning(table.c.id)
return session.execute(statement).first() is not None
```

* no `rowcount` appears anywhere in `app/scheduler/` except the docstring that
  explains why it is not used;
* an AST walk of `_insert_ignoring_conflict` confirms `rowcount` is not among
  the attributes it accesses;
* `RETURNING` is present on the statement.

**Two permanent PostgreSQL regression tests added** (the only code change in
this review):

* `test_the_claim_outcome_does_not_depend_on_dbapi_rowcount` — asserts the row
  is inserted, the outcome is `CREATED`, **and** that `rowcount` is still `-1`
  for this statement. The third assertion is what keeps the test honest: if a
  future psycopg started returning `1`, the first two would pass for the wrong
  reason and this one would say so.
* `test_a_second_claim_is_not_reported_as_created` — the other half of the
  bug. A constant signal cannot distinguish the two cases; asserting both
  outcomes against one key proves the classification is real.

Both pass. `rowcount`-based logic is not reintroduced.

---

## 4. Atomic claim concurrency

Fresh PostgreSQL 16.10, genuinely concurrent workers lined up on a barrier so
they contend rather than finish in sequence.

| Case | Result |
|---|---|
| 2 concurrent same-key claimers | **one** `scheduled_jobs` row; exactly **one** `CREATED`; the rest `ALREADY_EXISTS`/`LOCK_NOT_ACQUIRED` |
| 10 concurrent same-key claimers | **one** row; exactly **one** `CREATED` |
| 4 different logical keys concurrently | 4 rows, all `CREATED` — no cross-serialisation |

No duplicate parent, no inconsistent identity.

---

## 5. Attempt allocation

`create_next_attempt(session, scheduled_job, *, correlation_id, started_at, lock) -> JobAttempt`

| Requirement | Result |
|---|---|
| first attempt = 1 | PASS |
| second = 2 | PASS |
| caller cannot choose the number | PASS — no `attempt` parameter on the signature |
| status always `RUNNING` | PASS — and Step 2's ORM guard and trigger refuse anything else |
| per-parent uniqueness | PASS — duplicate refused by `UNIQUE(scheduled_job_fk, attempt)` |
| different parents may each have attempt 1 | PASS |
| 5 concurrent allocators, same job | attempt numbers `1..5`, no duplicates |

**`MAX(attempt) + 1` is never relied on without lock discipline.** The lock is
the serialisation mechanism and the unique constraint is the backstop, which
is deliberately *not* caught and retried — a concurrent allocation means the
lock was not held, and papering over that would hide the defect.

---

## 6. Lock correctness

| Requirement | Result |
|---|---|
| lock for job A cannot authorise job B | PASS — the handle names its job, the claim derives the key independently and compares; mismatch raises `LockNotHeldError` |
| lock connection separate from the session | PASS — asserted by comparing backend PIDs |
| no nested/reentrant acquisition | PASS — the helpers never acquire; Step 3 refuses reentrancy |
| contention writes zero rows | PASS — no job, no attempt, **not even a `SKIPPED` one** |
| lock held across claim + attempt commit | PASS — `pg_stat_activity` shows the lock connection `idle` after the commit, with the lock still held |

---

## 7. Stale / released `LockHandle` — investigated

**Classification: B — documented caller-precondition limitation.**
Not a mandatory Step 4 defect. No code was changed for it.

### What actually happens

Measured, not reasoned (`03_stale_handle.json`): acquire the correct lock,
release it, retain the handle, pass it back in.

```
release_confirmed:                   true
server_holds_after_release:          false
claim_with_stale_handle:             accepted → CREATED
allocate_with_stale_handle:          accepted → attempt 1
another session acquired meanwhile:  true
```

So a released handle **is accepted** by both helpers, and exclusion is
genuinely gone while it is in use.

### Does the handle expose enough state to reject itself?

**No** (`04_held_registry_reliability.json`). After release the public fields
are unchanged — `exclusion_guaranteed` is still `True`, `connection` is still
set — so nothing on the object distinguishes a live handle from a dead one.

The module's private `_HELD` registry *does* record an explicit release, but
it is not a reliable basis either. When a lock is lost the other way — the
session destroyed by Step 3's safety net — the measurement is:

```
after_invalidate_server_holds:               false
after_invalidate_private_HELD_lists_key:     true     ← registry is wrong
after_invalidate_handle_exclusion_guaranteed: true    ← handle is wrong
```

The registry reports the lock as held when the server has already released it.
Only an authoritative `pg_locks` query against the handle's backend would be
reliable, and that is a round trip on every claim and every allocation.

### Why this is a precondition and not a defect

The data invariants survive the violation. With the stale handle in play and
another session holding the lock legitimately, a duplicate attempt was
**refused by the database** (`IntegrityError`), and the final state was one
job and one attempt — consistent. A broken lock discipline degrades to a
**loud failure**, not silent corruption, because the unique constraints on
`logical_job_key` and `(scheduled_job_fk, attempt)` are independent of the
lock.

So there is no reproducible correctness problem, which is the bar the brief
set. The handle proves *a* lock was taken for *this* job; it does not prove
the lock is still held at the instant of the INSERT. That is now stated as a
limitation rather than implied to be a guarantee.

### What a fix would cost, if one is wanted

Two options, neither applied:

1. **Authoritative check** — query `pg_locks` for the handle's backend PID
   before the claim and before each allocation. Reliable, and it catches both
   the released and the session-died cases. Costs a round trip per call and
   widens Step 3's public surface.
2. **Handle invalidation** — make `release_job_lock` and `_discard_session`
   mark the handle dead. Cheap, but only covers releases *this process*
   performed; it would still report a lock lost to a network drop as held, so
   it narrows the window without closing it.

This is a design decision about Step 3's contract, not a bug fix, so it is
reported rather than taken unilaterally.

---

## 8. Transaction atomicity

| Case | Result |
|---|---|
| new parent + failed attempt → rollback removes both | PASS |
| existing parent + failed attempt → no partial attempt | PASS |
| process killed **before** commit → nothing committed | PASS |
| process killed **after** commit → parent + `RUNNING` attempt durable | PASS |
| helpers never call `commit()` | PASS — asserted against both parse trees |

The last one matters: a stray commit inside either helper would split the two
writes into separate transactions and make the first case unachievable by any
caller.

---

## 9. Parent immutability

`scheduled_jobs` has no column that could hold execution state — the full set
is `id, scheduled_job_id, logical_job_key, job_type, scheduled_for,
config_identity, created_at`. There is nowhere to write a status, an attempt
count, a last result or retry information.

A second claim is a pure read: `scheduled_job_id` and `created_at` are
identical before and after. Step 2's immutability trigger would reject an
update anyway.

---

## 10. Scope audit

Verified against the parse tree, not the prose (`06_scope_security_audit.log`).

Functions: `claim_scheduled_job`, `create_next_attempt`,
`_insert_ignoring_conflict`, `_require_matching_identity`, `canonical_now`.
Classes: `ClaimResult`, `ClaimOutcome`, and three exceptions.

* the only `JobAttemptStatus` value used anywhere is **`RUNNING`** — nothing
  closes an attempt;
* no symbol whose name suggests a runner, execution, closing, retry, backoff,
  reconciliation, formatter, delivery or health;
* imports are `app.database.{base,identity,models}`, `app.observability`,
  `app.scheduler.locks` and the standard library — no APScheduler, no HTTP
  client, no Telegram.

---

## 11. Security and logging

Three log events, and the union of every field they emit is
`attempt, claim_outcome, correlation_id, job_type, logical_job_key,
scheduled_job_id` — all on `SAFE_DIAGNOSTIC_FIELDS`, verified programmatically
against the allow-list.

**The configuration payload is never logged.** Neither is `config_identity`
itself: the identity-mismatch error reports *that* it differs without
reproducing it. No credential, report body or recipient appears in any call.
Existing redaction is untouched.

---

## 12. Regression

Fresh disposable PostgreSQL 16.10, database recreated before the run. All exit
codes `0`. JUnit XML preserved in the evidence directory.

| Suite | Result |
|---|---|
| Step 4 unit | **24 passed** |
| Step 4 PostgreSQL concurrency | **19 passed** (17 + the 2 new regressions) |
| Step 3 locks (unit + pool safety + PostgreSQL) | **77 passed** |
| Step 2 accepted, SQLite | **70 passed** |
| Step 2 accepted, PostgreSQL | **70 passed** |
| Import boundary + Phase 5 acceptance | **85 passed** |
| Full PostgreSQL integration | **249 passed, 1 skipped** |
| Project suite | **1398 passed, 0 failed** |
| Ruff | All checks passed |
| `pip check` | No broken requirements found |

The one skip is `test_postgres.py:266`, which needs `ATLAS_PG_ALLOW_RESTART=1`.
**Not counted as a pass.**

### Phase 5 archived matrices — historical failures, kept raw

See §13 below for the sweep result. The historical set is **not** converted to
PASS and is classified separately, exactly as in previous rounds:

* **39 setup errors per matrix** in `test_phase2_review.py`,
  `test_zero_acceptance.py`, `test_decimal_zero.py` — the reviewer's Phase 2
  fixtures clean up with `DELETE FROM simulated_trades`/`experiments`, which
  the Phase 3 append-only trigger refuses;
* **2 collection errors** in `phase5_independent`;
* **1 failure per matrix** —
  `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`,
  `Object of type Decimal is not JSON serializable`.

None is attributable to Phase 6: the Phase 1–5 code these exercise is
byte-identical to the accepted Step 2 baseline `82612ff`.

---

## 13. Sweep result

All 9 matrices completed on the fresh cluster. **Every count is identical to
the sweep taken at the Step 4 commit** — compared mechanically, not by eye
(`09_sweep_comparison.log`).

```
phase5_acceptance         1 failed, 1087 passed,  9 skipped, 39 errors
phase5_independent                                            2 errors (collection)
phase5_reacceptance       1 failed, 1157 passed,  9 skipped, 39 errors
phase5_final_independent  1 failed, 1049 passed,  9 skipped, 39 errors
phase5_final_acceptance   1 failed, 1209 passed,  9 skipped, 39 errors
phase5_frozen_acceptance  1 failed, 1327 passed,  9 skipped, 39 errors
phase5_union_acceptance   1 failed, 1244 passed,  9 skipped, 39 errors
phase5_lineage_acceptance 1 failed, 1353 passed,  9 skipped, 39 errors
phase5_delta_acceptance   1 failed, 1353 passed,  9 skipped, 39 errors
```

**Totals: 9,779 passed · 8 failed · 314 errors · 72 skipped.**
**No new failure or error signature.** No matrix moved in any column.

The 8 failures and 314 errors are the historical set described above, kept raw
and classified separately. None was converted to PASS.

---

## 14. Newly discovered defects

**None of mandatory severity.**

One finding, classified as a caller precondition rather than a defect (§7): a
released or invalidated `LockHandle` is accepted by both helpers, and neither
the handle's public state nor the module's private registry can reliably
detect it. The data invariants hold regardless, because the unique constraints
do not depend on the lock. Two possible hardening options are described; both
change Step 3's contract and neither was applied.

---

## 15. Standing limitations (unchanged from §28.8 of the handoff)

1. Nothing runs yet — an allocated attempt sits `RUNNING` until Step 5 closes
   it, and reconciling a stale one is later still.
2. SQLite proves the contract, not the concurrency.
3. The lock discipline is a contract, not an enforcement (§7).
4. Gaps in attempt numbering are possible in principle.
5. No retry policy, backoff or attempt limit — deliberately.

---

## 16. Status

**PROVISIONAL PASS.** No mandatory defect found internally.

Step 4 is **not officially accepted**. Independent Astra review of
`b4fa31fc57912d8b5739a61482c70631c2bad2d2` is still required. Nothing is
merged. Step 5 has not started.
