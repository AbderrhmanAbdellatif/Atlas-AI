# QA Handoff — Atlas AI Phase 5 (experiment tracking and cross-run evaluation)

Contract for the independent review: what was built, how to falsify it, and
what it does **not** claim.

---

## 1. Scope and baseline

| Field | Value |
|---|---|
| Accepted baseline | `9b013221b95f0406115dec3cdf0937abc459308f` — Phase 4 accepted, independent result **PASS** |
| Scope contract commit | `852a7a8083f7a5ae709c189072214d1316003f83` — `docs/phase-5.md`, committed **before any code** |
| Implementation commit | in §9 |
| Purpose | Phase 5: a read-only registry over Phases 2-4, cross-run aggregation, comparability enforcement, selection discipline, a derived test-consultation budget, three-valued data suitability, provenance resolution, deterministic report payloads |
| Out of scope | Phase 6 (**not started**); live trading (permanently); browser/news; external LLM; optimisation |
| Independent tests | `reports/evidence/phase4_accepted/` — **unmodified**, re-run per file and inside the image |

The scope document was written and committed first, deliberately, so the
acceptance criteria were recorded by someone who could not yet see whether
they were convenient. Nothing in it was relaxed to make the code pass; the
three things the implementation *taught* us are recorded in
`docs/phase-5.md` §20 and summarised in §8 below.

## 2. What was built

| Module | Responsibility | Writes |
|---|---|---|
| `app/tracking/repository.py` | read-only registry over `experiments` + `hypothesis_evaluations`; `held_out_consultations()` is the derived TEST ledger | nothing |
| `app/tracking/provenance.py` | number → evaluation → experiment → config hash → fingerprint → candles → collection run → quality issues | nothing |
| `app/evaluation/suitability.py` | `USABLE` / `IMPERFECT` / `UNUSABLE` + a separate `cause`, from recorded Phase 2 rows only | nothing |
| `app/evaluation/aggregate.py` | comparability gate, per-window series, compounding, dispersion, sign stability, decay halves, exclusion accounting | nothing |
| `app/evaluation/selection.py` | `authorise_test_consultation()`, `consultation_budget()`, `candidate_from_hash()`, `rank_candidates()`, `record_decision()` | `selection_decisions` |
| `app/evaluation/report.py` | canonical payload, `report_hash`, `verify_report()` | `analysis_reports` |
| `app/api/routes/research.py` | nine **GET** routes under `/research` | nothing |
| `scripts/evaluation_smoke.py` | the in-container end-to-end check (21 checks) | its own rows |
| `app/database/models.py` + migration `0afe4998f42d` | `analysis_reports`, `selection_decisions` — append-only, composite FKs, PostgreSQL triggers | — |
| `app/config/settings.py` | `MAX_TEST_CONSULTATIONS_PER_SPECIFICATION`, default **1** | — |
| `app/errors.py` | two names added to the log allow-list (§7) | — |

Everything derivable stayed derived: no stored aggregate, no stored ranking,
**no counter table** for test consultations.

## 3. The five rules a reviewer should attack

1. **Ranking uses validation evidence.** `DEFAULT_RANKING_CRITERION` is
   `validation_compounded_excess_return`, and it is the only shipped
   criterion. A criterion naming `test` is refused with
   `test_metrics_as_criterion`; so is a ranking handed test-role evidence.
   Development metrics are reported as `development_diagnostics` and are
   **never** a fallback: a candidate with no qualifying validation evidence
   is `UNRANKABLE`, with a reason.
2. **The budget is derived and cannot be bypassed.**
   `held_out_consultations()` counts qualifying test-window evaluations from
   `hypothesis_evaluations`, cross-checked against the experiment's own
   stored `specification_hash`. Phase 4 is **not** modified and does not
   depend on Phase 5 — but an evaluation a low-level Phase 4 call creates
   lands in the same ledger, so the next Phase 5 report, ranking or decision
   that leans on it is refused. Proved on the host (case A) and in Docker.
3. **Comparability is a gate.** Nine-component key; a mismatch raises
   `comparability_mismatch`, names the disagreeing components and writes
   nothing.
4. **Exclusions are mandatory and must balance.** `candidate_count ==
   included_count + excluded_count` is asserted in `Aggregate.__post_init__`;
   every exclusion carries a reason from a fixed vocabulary and cites ids on
   both sides.
5. **Reports are deterministic and immutable.** Same rows + same query +
   same `as_of` ⇒ identical bytes and hash, under seven hostile decimal
   contexts, across a fresh process, and after a server restart.
   `generated_at` lives outside the hashed payload.

## 4. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9 (host), 3.12 (image), PostgreSQL
16.10 on a disposable loopback cluster (port 55432), databases created and
dropped per run. Evidence: `reports/evidence/phase5/`.

| Suite | Result | exit | Log |
|---|---|---:|---|
| Default project suite | **1204 passed**, 99 deselected | 0 | `01_full_suite.txt` / `.xml` |
| Phase 5 acceptance suite (new) | **70 passed** | 0 | inside the project suite |
| PostgreSQL 16.10 integration (`-m integration`) | **106 passed, 1 skipped** | 0 | `02_postgres_integration.xml` |
| Phase 5 PostgreSQL suite (new, 9 cases) | **9 passed** | 0 | inside the integration run |
| Live public exchange (`-m network`) | **7 passed** | 0 | `03_network.xml` |
| `ruff check .` | All checks passed! | 0 | `04_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `05_pip_check.txt` |
| **Every independent QA file, each on its own database** (22 files) | **761 passed, 5 skipped, 1 failed** — pre-existing, §6 | 1 | `06_independent_per_database.txt`, `per-file-postgres.json` |
| PostgreSQL migration + data-survival + restart gates | **26 gates, all PASS** | 0 | `07_postgres_checks.txt`, `postgres-checks.json` |
| Docker build + Compose acceptance | **74 gate rows, all PASS** | 0 | `08_docker_acceptance.txt`, `docker-acceptance.json` |

**Project suite: 1318 cases executed — PASS 1317, FAIL 0, SKIP 1,
BLOCKED 0.** That is 1204 default + 107 integration (106 passed, 1 skipped)
+ 7 network. The one skip is `tests/integration/test_postgres.py:266`, the
opt-in server-restart test, and it is **not** counted as a pass. The 5 skips
in the independent files are the reviewer's own documented SQLite-dialect
skips; likewise not counted.

Phase 5 added **82** cases: 70 unit acceptance, 9 PostgreSQL, 3 duplicate-window
regressions (inside the 70), plus the 21-check smoke script.

### Independent regression

All 22 non-network reviewer files ran **each against its own disposable
database** (`run_independent_per_database.py`), which is how the reviewer's
harness runs them. Phase 4's four suites pass unchanged: `test_phase4_independent`
170, `test_corrected_acceptance` 70, `test_final_identity_eligibility` 46,
`test_phase4_followup` 15 — **301 cases**, and the same 301 re-run inside the
Docker image.

### PostgreSQL (brief §18)

26 gates in `run_postgres_checks.py`: `upgrade head` → `alembic check` →
`downgrade` → `downgrade base` → `upgrade head` → `check`; the two tables
appear and disappear with the revision; **accepted Phase 1-4 data is
snapshotted row by row before the revision and compared after the upgrade
and after the downgrade — unchanged both times**; the composite references
and both immutability triggers exist on the server; raw SQL `UPDATE`/`DELETE`
on either new table is refused (4 refusals); an orphan reference is refused
with `23503` and rolls back atomically; a failed migration leaves the
stamped version untouched; and after two real server stop/starts a stored
report still hashes to its payload and the budget is still readable.

### Docker (brief §19)

Clean `--no-cache` build into a throwaway Compose project on ephemeral
loopback ports; stack, volumes, `.env` and images removed afterwards.
**74 gate rows, all PASS.** Every previously accepted gate still passes
(non-root `atlas`, `pip check`, lock-file match with Linux markers, Compose
health, migration chain, HTTP health/ready/info, no secret in logs, restart
persistence, Phase 2 collector, Phase 3 deterministic backtest twice with
identical hashes, immutability trigger, no order-placement surface, the
Phase 3 decimal and canonical-replay gates, the Phase 4 research smoke,
boundary, P4-01…P4-07, P4F-01/02 and P4FA-01 gates, and the reviewer's 301
Phase 4 cases re-run in the image).

Three gates are new:

* **`docker-phase5`** — suitability three-valued with an `unknown` cause;
  aggregation balancing its books and refusing a mismatch; ranking on
  validation and refusing TEST criteria; **a Phase 4 TEST evaluation spending
  the derived budget and blocking a Phase 5 report**; one report hash under
  four hostile decimal contexts, verified after reload; provenance resolving
  or naming the missing link; a system decision citing its rows; four raw-SQL
  mutation refusals; accepted tables intact.
* **`docker-phase5-smoke`** — `scripts/evaluation_smoke.py --json`, 21 checks.
* **`docker-phase5-readonly`** — the `/research` surface is `GET`-only
  (405 on POST/PUT/PATCH/DELETE), serves no `document`/`validation_issues`/
  secret field, and `/info` still reports `dry_run_only: true`.

## 5. Determinism, proved four ways

1. two identical requests in one process — identical bytes and hash;
2. seven hostile ambient decimal contexts (prec 1/6/9/28/60, tight
   exponents, `capitals=0`) — one hash, and the caller's context is neither
   consulted nor mutated;
3. a **fresh interpreter** re-deriving the payload from the same rows — same
   hash;
4. after a **PostgreSQL restart** — the stored payload still hashes to its
   stored `report_hash`, verified by `verify_report()`.

## 6. The one failing independent case — attributed, not dismissed

`test_final_acceptance_boundaries.py::test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`
fails on this host: it expects a `StatementError` wrapping a `TypeError` and
gets the bare `TypeError: Object of type Decimal is not JSON serializable`.

It has been re-attributed to the baseline twice already, against `c2ae2b18`
and against `d0521a50`, in both cases by running the same test against the
unmodified application code in a throwaway `git worktree`
(`reports/evidence/phase4f_fix/07_baseline_attribution.txt`,
`reports/evidence/phase4fa_fix/04_baseline_attribution.txt`). Phase 5 does
not touch `app/backtest` or the JSON storage path, and the failure is
identical. It looks like an environment difference in where the serializer
raises (SQLAlchemy 2.0.54 / psycopg 3.3.6 here); the contract it tests still
holds — a raw `Decimal` is refused and no partial experiment is written.

## 7. Changes to accepted code — three, all additive

Named here because they are outside Phase 5's own modules:

1. **`app/api/app.py`** includes the new read-only router. One line, plus a
   comment.
2. **`app/config/settings.py`** gains `max_test_consultations_per_specification`
   (env `MAX_TEST_CONSULTATIONS_PER_SPECIFICATION`, default 1). This
   deliberately breaks the `area_` prefix convention so the environment
   variable matches the approved name exactly.
3. **`app/errors.py`** allow-lists `report_kind` and `report_hash`, because
   the evaluation layer logs which report it produced. A fixed vocabulary
   value and a SHA-256 digest of a payload this system assembled; the
   payload itself is never logged. My own allow-list test
   (`tests/unit/test_serialization_safety.py`) forced this to be deliberate
   rather than silent, exactly as it did for `specification_hash` in the
   previous round.

No accepted table, migration or behaviour was modified. `app/reporting` and
`app/scheduler` remain empty, asserted by a test.

## 8. What the implementation taught us (docs/phase-5.md §20)

Four things, all recorded rather than quietly fixed:

1. **An absence is not a disagreement.** `validator_version` and
   `compiler_version` exist only when an evaluation cites a run, so `None` is
   compatible with any value while two *stated* differing versions are still
   refused. Treating "not applicable" as "different" refused plainly
   comparable groups.
2. **`experiments.split_role` is not the research role.** Phase 3's column is
   the walk-forward window role and is null for research-driven runs; the
   research role lives on `hypothesis_evaluations.split_role`. Selecting on
   the wrong one silently produced empty aggregates.
3. **A public function must not be called `test_*`.** `test_consultation_budget`
   was collected by pytest as a test case in every importing module. Renamed
   to `consultation_budget()` / `held_out_consultations()`.
4. **A repeated window is a repeat, not an overlap.** Re-running an
   experiment is explicitly allowed, so two rows may cover the same window;
   compounding both would square its contribution. An exact repeat is now an
   accounted exclusion (`duplicate_window`) with a deterministic keep rule,
   while genuinely overlapping *distinct* windows are still refused. Both of
   Phase 5's own gates caught this on the first container run, which is the
   best outcome a first run can have.

## 9. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Accepted parent | `9b013221b95f0406115dec3cdf0937abc459308f` |
| Scope contract | `852a7a8083f7a5ae709c189072214d1316003f83` |
| Implementation | `f0b7f4b9e7558d1e74a5f9ff5460203cfbb240b7` |

## 10. Falsification instructions for Astra Codex

```powershell
git checkout fix/phase1-qa-remediation
git log --oneline -3
git diff --stat 852a7a8083f7a5ae709c189072214d1316003f83 HEAD

# host suite, lint, dependencies
.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check

# PostgreSQL 16, disposable
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
$env:DATABASE_URL = $env:ATLAS_TEST_DATABASE_URL
.venv/Scripts/python.exe -m pytest -m integration -rs

# the Phase 5 gate runners
.venv/Scripts/python.exe reports/evidence/phase5/run_postgres_checks.py
.venv/Scripts/python.exe reports/evidence/phase5/run_independent_per_database.py

# the end-to-end deployment check (after the Phase 3/4 smoke scripts)
.venv/Scripts/python.exe scripts/backtest_smoke.py --json
.venv/Scripts/python.exe scripts/research_smoke.py --json
.venv/Scripts/python.exe scripts/evaluation_smoke.py --json

# Docker
python reports/evidence/phase5/run_docker_acceptance.py

.venv/Scripts/python.exe scripts/local_postgres.py destroy
```

Please attack these specifically:

1. **Selection discipline.** Try to rank on TEST through every door: the
   `criterion` argument, test-role evidence smuggled into a candidate's
   `validation` slot, the `/research/aggregates` route, the CLI. Then try to
   get a candidate with no validation evidence ranked on development.
2. **The budget.** Create a test evaluation by any route — `run_research_cycle`,
   `evaluate_specification`, raw repository calls — and confirm the next
   Phase 5 report, ranking and decision are refused, with nothing written.
   Then confirm the count is derivable from `hypothesis_evaluations` alone,
   with no counter column anywhere.
3. **Comparability.** Vary each of the nine key components in turn, and check
   both that a mismatch refuses and that an *absent* validator/compiler
   version does not (and that two stated differing ones do).
4. **Exclusion accounting.** Construct an `Aggregate` whose books do not
   balance; mix incomplete, invalid, unaccepted, metric-less, unusable and
   duplicate-window runs and check every one is counted and reasoned.
5. **Determinism.** Re-derive a report in a fresh process, under hostile
   decimal contexts, after a restart, and after copying the rows into
   another database. Then try to smuggle a float into a payload.
6. **Provenance.** Break each link in turn — unlink candles from their run,
   delete a run, null a fingerprint — and confirm the chain says which link
   is missing and that a provenance-requiring report refuses.
7. **Suitability.** Every combination of run status and issue severity, and
   confirm no numeric threshold exists anywhere and that an unrepresented
   cause is `unknown` rather than `delisting`.
8. **Immutability.** Raw SQL `UPDATE`/`DELETE` on both new tables, on
   PostgreSQL and through the ORM on SQLite; confirm accepted Phase 2-4 rows
   are untouched by any Phase 5 operation.
9. **The read surface.** Every verb on every route; look for a stored
   `document`, `validation_issues`, a secret or a connection URL in any
   payload.
10. **Non-regression.** Re-run all 22 independent files each on its own
    database, and the Phase 4 suites inside Docker, rather than trusting §4.

## 11. Known limitations

1. **Accounting is not correction.** `candidates_compared` makes selection
   pressure visible; it does not adjust for it. No p-values, no FDR, no
   deflated Sharpe.
2. **The budget governs the machine, not the researcher.** A human who reads
   a test result and re-specifies is invisible to code; Phase 4 forces a new
   hash with no in-sample history in that case, and the human part remains
   unenforceable.
3. **A supported Phase 5 path enforces the budget; a direct Phase 4 call is
   not one.** It cannot *hide* — its evaluation counts in the ledger — but it
   can still be made.
4. **Descriptive statistics only.** Dispersion, sign stability and decay
   halves are descriptions, not inference.
5. **Suitability has no thresholds by design**, so it cannot express "mostly
   fine": one `warning` makes a window `IMPERFECT`.
6. **`code_version` is advisory** and often null, so an aggregate cannot
   guarantee one code version produced it.
7. **One symbol per experiment** (Phase 3 §10.2), so no portfolio result is
   produced — or claimed.
8. **No retention.** Reports are append-only and accumulate; pruning is
   deferred.
9. **The read routes are unauthenticated**, loopback by default — carried
   over from `/info`.
10. Carried over: CI has never run; immutability is trigger-enforced on
    PostgreSQL only; the lock file has no hashes; evidence is recorded, not
    verified.
11. One independent case fails on this host for a reason that predates
    Phase 5 (§6).

## 12. What Phase 5 does not claim

* A ranking describes what already happened on recorded data. It is **not** a
  prediction, and every payload says so.
* The selection rules constrain what is *recorded and chosen*; they cannot
  make a researcher ask a good question.
* Nothing here changes what Atlas is: research and simulation only, with no
  path to order placement, no credential and no network in this phase.

## 13. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/evidence/phase5/` | **This phase's evidence**: suite/integration/network XML, `run_postgres_checks.py`, `run_independent_per_database.py`, `run_docker_acceptance.py`, per-file logs, `docker-acceptance.json`, `container-phase4.xml` | New |
| `reports/evidence/phase4_accepted/` | The reviewer's Phase 4 tests — untouched (restored after their `test_migration_backfill.py` rewrote its own logs; `git status` on `reports/` is clean) | No |
| earlier rounds | Prior evidence — untouched | No |

**Not merged. Phase 6 not started.** Independent verification comes first.
