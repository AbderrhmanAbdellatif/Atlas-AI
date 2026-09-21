# QA Handoff — Atlas AI Phase 4 final remediation (P4F-01, P4F-02)

Contract for the independent review: what was wrong, what changed, how to
falsify it, and what it does **not** claim.

---

## 1. Scope and baseline

| Field | Value |
|---|---|
| Tested commit (this round's subject) | `c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b` — independent result **FAIL** on two defects |
| Implementation commit already reviewed | `ae46fa255635a51a07804d5e3ab965f6c3e692a0` — P4-01 … P4-07, all seven **PASS** |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §9 |
| Purpose | Fix P4F-01 and P4F-02 without reopening the seven, redesigning Phase 4, or weakening a test |
| Out of scope | Phase 5 (**not started**); live trading (permanently); authenticated exchange access |
| Independent tests | `reports/evidence/phase4_final_acceptance/` — **unmodified**, re-run on both engines and inside the image |

Changed files: `app/research/service.py`, `app/research/repository.py`,
`app/errors.py` (two names added to the log allow-list, §4), two test files
of my own, one new test file, and the two documents. No migration, no schema
change, and nothing in `app/strategies/`, `app/backtest/` or
`app/collectors/`.

## 2. P4F-01 — evaluation metadata could be attributed to a mismatching handle

**Reproduced first**, unchanged, before any implementation change:
`reports/evidence/phase4f_fix/00_reproduction.txt` — the reviewer's three
cases, **3 failed**.

**Root cause.** The P4-03 fix made *execution* read the stored record, and
stopped there. `evaluate_specification()` still wrote `specification_id`,
`specification_version` and `specification_hash` into the evaluation row and
the returned result from the caller's `StoredSpecification` **handle**, and
never checked that the handle described the row its `row_id` named. So:

* a handle with `specification_hash='0'*64` ran rule A and recorded 64
  zeros;
* a handle carrying a real *sibling* version's version and hash ran v1 and
  attributed it to v2 — every existence check and foreign key satisfied,
  because both versions genuinely exist.

One rule had been applied to one of the two places it was needed. The
`record` local was even reused for both the specification record and the
evaluation row, which is how the two came to be mixed up.

**Fix — the authoritative identity.** Written down in docs/phase-4.md §9:
*after the accepted record has been loaded and verified, the record is the
identity.* A handle is how a run is requested; it is never what a run is
recorded as.

1. `load_accepted_specification()` now verifies the handle **describes its
   own row** — `specification_id`, `version`, `specification_hash` and the
   `accepted` flag must all agree — and raises `SpecificationIdentityError`
   otherwise, before anything is written. The refusal names the fields that
   disagree and never the claimed values, for the reason P4-01 gave.
2. Everything downstream reads the record: the evaluation row, the returned
   `EvaluationResult` (which now also carries `specification_id` and
   `specification_version`), and the `hypothesis_evaluated` log line. There
   is no remaining read of an identity field from the handle after the load.
3. The two locals are now named `accepted` (the verified specification
   record) and `evaluation` (the row written at the end).

**The invariant**: recorded identity == returned identity == executed
identity, where "executed" is the experiment's own
`strategy_parameters["specification_hash"]` — two independently written
records, so a row cannot vouch for itself.

**Cases tested** (`tests/unit/test_phase4_final_regressions.py`, plus the
server-side halves in `tests/integration/test_research_postgres.py`):
correct handle; wrong hash; wrong version; a version that exists but belongs
to a different rule; wrong `specification_id`; a handle claiming
`accepted=False`; wrong hypothesis id; wrong hypothesis version; a fresh
`Session` with the identity map emptied; and that the refusal text names
fields rather than values.

## 3. P4F-02 — a rejected prior in-sample evaluation unlocked TEST

**Root cause.** The guard asked `evaluations_by_specification_hash()` for
rows with this hash and an in-sample role. "A row exists" stood in for "the
rule was examined", and eligibility had never been written down — so a row
with `validation_status='rejected'`, verdict `invalid_data` and **no
experiment at all** opened the held-out window. A record of the attempt was
mistaken for a record of a result.

**Fix — one eligibility rule**, in `repository.qualifying_evaluations()`
with the policy constants in `app/research/service.py`
(`IN_SAMPLE_ROLES`, `EVALUATED_VERDICTS`). A prior evaluation unlocks the
test window only when all of these hold:

| Condition | Why |
|---|---|
| `split_role` ∈ `{development, validation}` | `full` covers the test window too, so it cannot license using it |
| `validation_status == "accepted"` | a refused row records a refusal |
| verdict ∈ `{supported_in_sample, not_supported, insufficient_data}` | i.e. everything except `INVALID_DATA`, which *is* "nothing was examined" |
| `experiment_id` and `experiment_row_id` both set, and the joined experiment's own `experiment_id` agrees | a dangling or mismatched citation is not an experiment |
| the experiment's status is `COMPLETED` | a run that failed examined nothing |
| the experiment's `strategy_parameters["specification_hash"]` equals this hash | the experiment must have run **this** rule |

The last condition is why this is a function rather than a `WHERE` clause on
one table: it compares two independently written records.

**Profitability is deliberately not required.** `NOT_SUPPORTED` and
`INSUFFICIENT_DATA` both qualify, exactly as the brief asks: the question is
whether the rule was honestly examined in sample, not whether it did well.
Requiring `SUPPORTED_IN_SAMPLE` would turn a lifecycle guard into a
profitability filter, and that is not documented anywhere as the rule.

**Cases tested**: a valid development evaluation opens TEST; a valid
validation evaluation opens TEST; a rejected row does not; an accepted row
with no experiment does not; a row whose experiment ran *other* rules does
not; a `full`-role row does not; a different hash does not, and opens only
once that rule has its own history; a new specification *version with the
same hash* inherits the history (the guard follows the rule, not the row); a
fresh `Session` still sees eligibility; an empty or unknown hash qualifies
nothing; and the eligibility query itself is asserted against PostgreSQL's
own rows.

## 4. Two changes to accepted code, both additive

Named here because they touch code outside this round's defects:

1. **`EvaluationResult` gained `specification_id` and
   `specification_version`.** A caller can now see the identity without
   re-reading the row. Every existing field keeps its meaning.
2. **`SAFE_DIAGNOSTIC_FIELDS` in `app/errors.py` gained
   `specification_hash` and `specification_version`.** The evaluation log
   line now names the rule it ran, from the verified record. Both values are
   read off a persisted `SpecificationRecord` — a SHA-256 digest of a
   document this system canonicalised, and an integer row version — and the
   document itself is still never logged. My own allow-list test
   (`tests/unit/test_serialization_safety.py`) is what forced this to be a
   deliberate, documented change rather than a silent one.

## 5. Two of my own tests changed — no independent test was touched

* `tests/unit/test_phase4_regressions.py::test_p4_04_an_in_sample_evaluation_opens_the_test_window`
  used the shared four-hour validation window, which is shorter than the
  default rule's warm-up plus the policy minimum — so the "prior evaluation"
  it created was `INVALID_DATA`, which P4F-02 now correctly refuses to
  count. The test means *a valid prior evaluation opens the window*, so it
  now declares six-bar windows and a rule that can be examined on them, and
  asserts the prior verdict is not `INVALID_DATA`.
* The same file's `test_p4_04_a_fresh_specification_cannot_be_judged_on_test`
  matches on the refusal text; the new message keeps the phrase
  "no prior in-sample evaluation" so the assertion still holds.

`git diff` shows no change under `reports/`. The reviewer's files are read
and executed, never edited.

## 6. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9 (host), Python 3.12 (image),
PostgreSQL 16.10 on a disposable loopback cluster (port 55432) and
disposable databases created and dropped per run. Evidence:
`reports/evidence/phase4f_fix/`.

| Suite | Result | exit | Log |
|---|---|---:|---|
| Reproduction of the three failing cases (before the fix) | **3 failed** | 1 | `00_reproduction.txt` |
| Corrected acceptance + original Phase 4 independent (3 files, unmodified, PostgreSQL) | **255 passed, 0 skipped** | 0 | `03_phase4_independent.txt` / `.xml` |
| Default project suite | **1120 passed**, 99 deselected | 0 | `02_full_suite.txt` |
| PostgreSQL 16.10 integration (`-m integration`) | **94 passed, 1 skipped** | 0 | `04_postgres_integration.txt` / `.xml` |
| Research PostgreSQL suite alone (30 cases, 3 new) | **30 passed** | 0 | `11_research_postgres.xml` |
| Live public exchange (`-m network`, `ATLAS_ALLOW_NETWORK_TESTS=1`) | **7 passed** | 0 | `08_network.txt` |
| `ruff check .` | All checks passed! | 0 | `09_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `10_pip_check.txt` |
| **Every independent QA file, each on its own database** (20 files) | **715 passed, 5 skipped, 1 failed** — the one failure is pre-existing, §7 | 1 | `06_independent_per_database.txt`, `per-file-postgres.json` |
| Same files in one process on SQLite | 545 passed, 173 skipped (PostgreSQL params), 3 need the PG env | — | `05_all_independent_sqlite.txt` |
| PostgreSQL identity / eligibility / migration / restart gates | **17 gates, all PASS** | 0 | `12_postgres_checks.txt`, `postgres-checks.json` |
| Docker build + Compose acceptance | **65 gate rows, all PASS** | 0 | `13_docker_acceptance.txt`, `docker-acceptance.json` |

**Project suite: 1222 cases executed — PASS 1221, FAIL 0, SKIP 1,
BLOCKED 0.** That is 1120 default + 95 integration (94 passed, 1 skipped) +
7 network. The one skip is `tests/integration/test_postgres.py:266`, the
opt-in server-restart test, and it is **not** counted as a pass.

This round added **26** cases: 23 unit (`test_phase4_final_regressions.py`)
and 3 PostgreSQL.

### The independent suites

All 20 non-network reviewer files were run **each against its own disposable
database**, which is how the reviewer's own harness runs them
(`reports/evidence/phase4f_fix/run_independent_per_database.py`). That
matters: running all 20 in one process against one database produces 40
spurious errors, because the research and experiment tables are append-only
and one file's rows make another file's cleanup fixture fail on the
immutability trigger. That is an artefact of sharing a database, not a
defect, and the per-file run removes it.

Result: **715 passed, 5 skipped, 1 failed** out of 721. The 5 skips are the
reviewer's own documented SQLite-dialect skips; none is counted as a pass.

### Docker

Built `--no-cache` from the working tree into a throwaway Compose project on
ephemeral loopback ports; stack, volumes, `.env` and images removed
afterwards. Runner: `reports/evidence/phase4f_fix/run_docker_acceptance.py`.
**65 gate rows, all PASS.**

Every previously accepted gate still passes in the image (non-root `atlas`,
`pip check`, lock-file match with Linux markers, Compose health, the full
migration chain, HTTP health/ready/info, no secret in logs, restart
persistence, the Phase 2 collector regression, the Phase 3 deterministic
backtest twice with identical hashes, the immutability trigger, no
order-placement surface, the Phase 3 decimal and canonical-replay gates, the
Phase 4 research smoke and boundary gates, and the seven P4-01 … P4-07
gates).

**`docker-p4f-final`** is new and proves both defects fixed inside the
container against containerised PostgreSQL: the recorded identity equals the
executed identity when read back from the server; three inconsistent handles
(wrong hash, wrong version, wrong `specification_id`) are each refused with
nothing written and without the refusal echoing the claimed value; a
rejected prior row leaves the eligibility query empty and TEST denied; and
the rule with real in-sample history does open TEST.

**`docker-phase4-independent`** runs the reviewer's files in the image,
unmodified, against a separate disposable database: **255 passed, 0 failed,
0 skipped** — the original 185 plus the 70 corrected acceptance cases. JUnit
XML: `reports/evidence/phase4f_fix/container-phase4.xml`.

## 7. The one failing independent case — attributed, not dismissed

`test_final_acceptance_boundaries.py::test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`
fails on this host: it expects a `StatementError` wrapping a `TypeError`,
and gets the bare `TypeError: Object of type Decimal is not JSON
serializable`.

I checked whether my change caused it rather than assuming: the same test,
same disposable cluster, same virtualenv, against the **application code at
`c2ae2b18`** in a throwaway `git worktree` fails **identically**. Evidence:
`reports/evidence/phase4f_fix/07_baseline_attribution.txt`.

So it predates this round and is independent of P4F-01/P4F-02. It looks like
an environment difference in where the JSON serializer raises
(SQLAlchemy 2.0.54 / psycopg 3.3.6 on this host) rather than a behaviour
change — the contract the test is about still holds: a raw `Decimal` in
strategy parameters is refused and no partial experiment is written. I have
not "fixed" it, because that would mean changing accepted Phase 3 behaviour
or a reviewer test, and neither is warranted by a defect I cannot reproduce
as a behaviour change. Flagging it for the reviewer to confirm against their
own environment.

## 8. Falsification instructions

```powershell
git checkout fix/phase1-qa-remediation
git log -1 --format=%H
git diff --stat c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b HEAD

.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
$env:DATABASE_URL = $env:ATLAS_TEST_DATABASE_URL
.venv/Scripts/python.exe -m pytest -m integration -rs
.venv/Scripts/python.exe -m pytest reports/evidence/phase4_final_acceptance/test_corrected_acceptance.py reports/evidence/phase4_final_acceptance/test_phase4_independent.py reports/evidence/phase4_final_acceptance/test_phase4_followup.py
.venv/Scripts/python.exe reports/evidence/phase4f_fix/run_postgres_checks.py
.venv/Scripts/python.exe reports/evidence/phase4f_fix/run_independent_per_database.py
.venv/Scripts/python.exe scripts/local_postgres.py destroy
```

Please attack these specifically:

1. **Identity.** Every field of `StoredSpecification`, alone and in
   combination; a handle for a sibling version; a handle for a rejected
   row; a handle whose `row_id` is right and everything else wrong, and the
   reverse. For each: is anything written, and does the row, the result,
   the log line and the experiment agree?
2. **Tamper with the stored document** after acceptance and confirm the
   hash check refuses it before execution.
3. **Eligibility.** Every combination of `validation_status`, verdict,
   `experiment_id`, `experiment_row_id`, experiment status and experiment
   parameters. Then confirm profitability is *not* required: a
   `NOT_SUPPORTED` in-sample evaluation must still open TEST.
4. **Same hash, new version** must inherit history; **changed hash** must
   not. Confirm by hash, not by row id.
5. **Refusal text.** Put a marker in a handle field and grep the exception,
   the report, the stored issues and the JSON log stream for it.
6. **Non-regression.** Re-run all 20 independent files, each on its own
   database, rather than trusting §6 — and re-run the original 185 Phase 4
   cases inside Docker.

## 9. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b` |
| Code, tests and evidence | `bb1c69b2084f4d372f3ec3f65326060e264eb962` |
| Branch tip | one commit above it, recording this SHA; its own SHA is in the accompanying reply |

## 10. Known limitations

Unchanged from the previous round, plus two that are new to this one:

1. **Eligibility is checked when the test window is requested.** It reads
   the rows that exist then. It proves the in-sample work happened,
   completed and ran this exact rule — not that it was methodologically
   sound.
2. **A handle remains part of the API.** An *inconsistent* handle is now a
   refusal rather than a corruption, but a caller can still pass a
   *consistent* handle for the wrong rule. That is choosing a rule, not
   corrupting one, and the recorded identity will correctly describe
   whatever ran.
3. The DSL is deliberately small; one position, long only, spot only; one
   symbol per experiment; no optimisation or automated research loop; no
   external LLM adapter ships.
4. The period guard governs windows, not knowledge.
5. Verdicts are in-sample labels on one window.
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
   round (§7).

## 11. What this round does not claim

* Two defects are fixed and re-proved on both engines and in the image.
  That is not a claim that no third exists.
* The eligibility rule is a lifecycle rule, not a quality judgement. It says
  a rule was examined; it says nothing about whether the examination was
  good.
* The identity rule constrains what is *recorded*. It cannot make a caller
  ask about the right rule.
* Nothing here changes what Phase 4 is — research and simulation only, with
  no path to order placement.

## 12. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/evidence/phase4f_fix/` | **This round's evidence**, including `run_docker_acceptance.py`, `run_postgres_checks.py`, `run_independent_per_database.py` | New |
| `reports/evidence/phase4_final_acceptance/` | The reviewer's corrected acceptance tests and snapshot — untouched | No |
| `reports/evidence/phase4_fix/`, `phase4_independent/`, earlier rounds | Prior evidence — untouched | No |

**Not merged. Phase 5 not started.** Independent verification comes first.
