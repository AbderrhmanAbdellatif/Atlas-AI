# Atlas AI — Phase 6 Step 4, Second Internal Pass (adversarial)

**Reviewed SHA:** `b4fa31fc57912d8b5739a61482c70631c2bad2d2`
**Result:** no mandatory defect found. Two minor findings, neither blocking.
**Evidence:** `reports/evidence/phase6_step4_provisional/` (files `10`–`12` and
the two worker scripts are new in this pass).

## 0. This is not an independent review

I wrote the Step 4 code. A review by me cannot be independent acceptance
however adversarial it is, because the blind spots that would produce a defect
are the same blind spots I bring to looking for it. This document is a second
internal pass whose only claim is that it tried to *falsify* the first one.
Astra's review of `b4fa31f` is still required.

Working-tree `app/` is byte-identical to `b4fa31f` (`git diff --stat b4fa31f
HEAD -- app` is empty), so this pass reviews the accepted code. The only code
added is test and probe scripts.

## 1. What the first pass got wrong about its own evidence

The most useful thing this pass found is a weakness in the **earlier
verification**, not in the implementation.

The Step 4 concurrency tests used Python **threads** holding the real advisory
lock. Under those conditions the lock serialises every claimer, so the
`INSERT ... ON CONFLICT DO NOTHING` is reached by one thread at a time and its
atomicity is **never exercised**. A green result there is consistent with an
`ON CONFLICT` clause that does not work at all.

Re-tested two ways with real OS processes (no GIL, genuine parallelism), each
process spin-waiting on a shared wall-clock instant so they truly race:

**(a) With the lock** — `11_multiprocess_concurrency.json`

| processes | outcomes | rows | attempts |
|---|---|---|---|
| 2 | 1 `created`, 1 `lock_not_acquired` | 1 | `[1]` |
| 10 | 1 `created`, 9 `lock_not_acquired` | 1 | `[1]` |

Correct — and it confirms the lock, not the statement, is doing the work here.
Which is exactly why this alone is insufficient evidence.

**(b) With the lock deliberately bypassed** — `12_onconflict_race.json`.
Each process passes a synthetic handle naming the right job so the
precondition check passes and all of them arrive at the INSERT together:

| processes | outcomes | rows | all saw the same row | errors |
|---|---|---|---|---|
| 2 | 1 `created`, 1 `already_exists` | 1 | yes | 0 |
| 10 | 1 `created`, 9 `already_exists` | 1 | yes | 0 |
| 20 | 1 `created`, 19 `already_exists` | 1 | yes | 0 |

**This is the test that was missing.** Twenty processes racing the statement
with no serialisation whatsoever still produce exactly one row, exactly one
`CREATED`, and every process resolves to the same `scheduled_job_id`, with no
integrity errors. The claim is atomic on its own merits.

## 2. A hypothesis I formed and then falsified

Reading the code fresh, the line that looked most fragile was:

```python
created = _insert_ignoring_conflict(session, {...})
stored = session.execute(select(ScheduledJob).where(...)).scalar_one()
```

`scalar_one()` assumes the row is **visible to this transaction**. Under a
snapshot taken before a concurrent claimer committed, it would find nothing
and raise `NoResultFound` — an exception type outside the documented surface.

**Tested and disproved** (`10_adversarial.json`, probe 1). Under
`REPEATABLE READ`, the failure arrives earlier and cleanly: the *INSERT* raises

```
psycopg.errors.SerializationFailure: could not serialize access due to
concurrent update
```

so `scalar_one()` is never reached. Under the project's default
`READ COMMITTED` (probe 2) the claim simply returns `already_exists`, which is
correct. The suspected path is not reachable.

Worth recording as a documentation gap rather than a defect — see finding 2.

## 3. Other probes

| Probe | Question | Result |
|---|---|---|
| 3 | claim twice inside one transaction | `created` then `already_exists`, 1 row — idempotent within a transaction |
| 5 | naive `scheduled_for` | key is **identical** to the aware one (same instant → same identity); the insert is then refused by the `UtcDateTime` column with `StatementError`. Loud, consistent, no corruption |
| 6 | duplicate `scheduled_job_id` | `IntegrityError` — **not** swallowed. `ON CONFLICT` names `logical_job_key` only, so a different unique violation still surfaces |
| 7 | gap after a rolled-back allocation | next attempt is `1` again — no committed gap, matching the documented contract |

Probe 6 matters: a blanket `ON CONFLICT DO NOTHING` would have hidden an
unrelated constraint violation. Targeting the index explicitly is what keeps
that visible.

## 4. Findings

### Finding 1 — `create_next_attempt(None, ...)` raises `AttributeError` (minor)

`claim_scheduled_job` returns `scheduled_job=None` for `LOCK_NOT_ACQUIRED`. A
caller that passes that straight through gets:

```
AttributeError: 'NoneType' object has no attribute 'logical_job_key'
```

rather than a typed `LockNotHeldError`. It **fails safely** — the precondition
check is the first thing in the function and nothing is written — but the
exception is unhelpful and is not part of the documented surface. A one-line
guard would convert it into the module's own error type.

Not blocking: no incorrect state is reachable. Reported rather than fixed,
because this is a review.

### Finding 2 — the isolation-level assumption is undocumented (minor)

The claim is written for `READ COMMITTED`, the project default, and is correct
there. Under `REPEATABLE READ` or `SERIALIZABLE` a concurrent claim surfaces
as a `SerializationFailure` that the **caller must retry** — standard for those
levels, but nowhere stated. Since Step 5's runner will own the transaction, the
assumption should be written down before a caller chooses a stricter level and
is surprised.

Neither finding was fixed in this pass.

## 5. Re-confirmed, independently of the first pass's reasoning

* identity derived, not accepted — no key parameter exists on the signature;
* canonical-equivalent configuration resolves to one job; any difference in
  type, time or configuration resolves to a different one;
* a row bearing our key but describing another job raises
  `ClaimIdentityMismatch`;
* contention writes nothing at all, not even a `SKIPPED` attempt;
* allocation is per-parent, 1-based, caller-uncontrollable, always `RUNNING`;
* neither helper commits;
* `scheduled_jobs` has no column that could hold execution state;
* the only `JobAttemptStatus` value the module uses is `RUNNING`;
* every logged field is on the allow-list; the configuration payload is never
  logged, and the mismatch error reports *that* `config_identity` differs
  without reproducing it.

## 6. Incidental observation

The probe harness's own cleanup (`DELETE FROM job_attempts`) was **refused by
the Step 2 append-only trigger**, which is the trigger working exactly as
designed. The harness was changed to `TRUNCATE`, which does not fire row
triggers. Recorded because it is incidental confirmation from an unexpected
direction that the append-only guarantee holds against arbitrary SQL.

## 7. Conclusion

No mandatory defect. The strongest new evidence is that the claim's atomicity
now rests on a test that actually exercises it — twenty racing processes with
no lock — rather than on a thread-based test the lock was quietly satisfying.

Step 4 remains **not accepted**; this pass does not change that. Independent
review of `b4fa31f` by Astra is still required.
