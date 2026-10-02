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
| Phase 5 remediation (P5-01 … P5-11), frozen as tested | `4773e035e7ccf570eb0b0f0c24cffc848afb30cd` |
| Trusted-evidence round (P5F-01 … P5F-08) | `2914d66ffe19cacd27aaa834d7c4ae9c2229ade8` |
| Reconstruction round (P5A-01 … P5A-06) | `a552a55d05301cbe2d2318b1f88b0989655339c1` |
| Trust-boundary round (P5B-01 … P5B-03) | `e25433ce59bae6356d4e5e62a5ba978a5edb1362` |
| Contract alignment (exact windows, derived code_version) | `05a53c1bf8b83874f9e29d0a3d9cca67db68b62d` |
| Citation-union round (P5C-01) | `38637cf1cda289316901b1804afa3ee9f92d535d` |
| Union-finalisation round (P5D-01 … P5D-03) | `c44b7a187afcb6eab7b9db8f5aa343b7d53fd632` |
| Lineage round (P5E-01) | `c7ece660daba45adb75931a9e1fc2048f90953e6` |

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

## 14. The trusted-evidence round — P5F-01 … P5F-08

Astra Codex reviewed `4773e035e7ccf570eb0b0f0c24cffc848afb30cd` and returned
**FAIL** with eight defects. The original eleven (§21 of `docs/phase-5.md`)
stayed fixed; these eight are the sections of the same artefacts that were
still resting on a caller's object.

### 14.1 Root causes

Full table in `docs/phase-5.md` §22. The one-sentence version: `trusted.py`
was built for the *aggregate* section of a report, and every other section —
the ranking, the citations, the `as_of`, the provenance, the hypothesis
version — was still taken on trust. The architecture answer is two entry
points, `reconstruct_report` and `reconstruct_decision`, which rebuild an
entire artefact from persisted rows and refuse any disagreement.

| Defect | One-line cause |
|---|---|
| P5F-01 | Role discovery started from the caller's citation list, so the reverse evaluation link in the database was never read |
| P5F-02 | The ranking section was never recomputed; citations were compared to the payload instead of rebuilt from evidence |
| P5F-03 | `record_decision` verified the candidate and copied the ranking's criterion, count, `as_of` and `selection_hash` |
| P5F-04 | Provenance was resolved once at build time; the coverage test used `and` over two sets and ignored ranking candidates |
| P5F-05 | `period_end + timeframe_delta` asked for a candle beyond an already half-open window |
| P5F-06 | `isoformat()` on `Ranking.as_of`, the `selection_hash` inputs, and aggregate/suitability/provenance timestamps |
| P5F-07 | The `as_of` bound was checked at build time against a cached value |
| P5F-08 | Only `hypothesis_id` was compared, not the `(id, version)` pair the specification row stores |

### 14.2 Files changed

| File | Change |
|---|---|
| `app/evaluation/trusted.py` | `reconstruct_report`, `reconstruct_decision`, `rebuild_ranking`, `rebuild_aggregate_payload`, `discover_related_evidence`, `provenance_gaps`, `_require_hypothesis_relationship`, `_without_ledger_reading`; the module docstring now states the one rule and classifies every public function |
| `app/evaluation/report.py` | `persist_report` rebuilds the whole report, rebuilds citations, revalidates `as_of` against persisted rows and re-resolves provenance; `build_payload`'s provenance coverage now includes ranking candidates and refuses on either uncovered set |
| `app/evaluation/selection.py` | `record_decision` writes from the reconstruction; `Ranking.as_dict` and the `selection_hash` identity use canonical UTC |
| `app/backtest/config.py` | `canonical_utc_text` — the one canonical spelling for an instant |
| `app/evaluation/aggregate.py` | aggregate window bounds through `canonical_utc_text` |
| `app/evaluation/suitability.py` | suitability window bounds through `canonical_utc_text` |
| `app/tracking/provenance.py` | provenance timestamps through `canonical_utc_text` |
| `app/tracking/repository.py` | payload filter timestamps through `canonical_utc_text` |
| `app/api/routes/research.py` | passes `period_end` exactly; the unused `timeframe_delta` import is gone |
| `docs/phase-5.md` | §22 |
| `docs/QA_HANDOFF.md` | this section |

No test file was modified, in this repository or in the reviewer's evidence:
all 27 independent QA suite files verify byte-for-byte against the reviewer's
own `evidence-sha256.json`, and the trusted-edge suite hashes to
`cd151d66f711f1816d17a3c8728edb11430557dbf46bfffa7623d7925da88c05` — the same
value recorded when the defects were first reproduced.

### 14.3 Results — raw counts, SKIP never counted as PASS

Reproduction first, on `4773e035e7ccf570eb0b0f0c24cffc848afb30cd`, before any
implementation change (`reports/evidence/phase5f_fix/00_reproduction.txt`,
mapping in `01_defect_mapping.txt`): **19 failed, 4 passed, 23 skipped**. The
19 are P5F-01 … P5F-08; the 4 that already passed are the genuine-path and
top-level-tampering sanity cases, and they still pass.

| Suite | PASS | FAIL | SKIP | BLOCKED |
|---|---|---|---|---|
| Trusted-edge matrix, SQLite (unmodified) | 23 | 0 | 23 (PostgreSQL variants) | 0 |
| Trusted-edge matrix, PostgreSQL 16.15 (unmodified, both engine variants) | 46 | 0 | 0 | 0 |
| Project suite, host (`-m 'not integration and not network'`) | 1240 | 0 | 0 | 0 |
| Phase 5 project regressions + acceptance | 106 | 0 | 0 | 0 |
| Phase 1–4 project regressions | 380 | 0 | 0 | 0 |
| PostgreSQL 16.15 integration | 106 | 0 | 1 | 0 |
| PostgreSQL restart persistence (`ATLAS_PG_ALLOW_RESTART=1`) | 1 | 0 | 0 | 0 |
| Network, public read-only (`ATLAS_ALLOW_NETWORK_TESTS=1`) | 7 | 0 | 0 | 0 |
| Independent corpus, per file on a fresh database | 26 files exit 0 | 1 file exit 1 | — | 0 |
| In-container independent (Phase 2/3/4, boundaries, identity, trust) | 617 | 1 | 0 | 0 |
| In-container Phase 5 matrices | — | — | — | run cut short |
| In-container trusted-edge matrix | — | — | — | **not reached** |

114 host tests are deselected by the default marker policy (the whole
`tests/integration` directory); 107 of them were run separately against
PostgreSQL and 7 are the network tests, also run separately. Nothing is
counted twice in the table above and no SKIP is reported as a PASS.

**The one FAIL, twice over, is not a P5F defect.**
`test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`
expects `StatementError` and gets a bare `TypeError`, because psycopg
serialises JSON client-side and refuses a `Decimal` before the statement is
sent. Three independent facts attribute it:

* it reproduces on `4773e03` with every change in this round stashed;
* `app/backtest` is unchanged from the accepted Phase 4 baseline
  (`git diff 9b01322 4773e03 -- app/backtest` → empty, which the reviewer
  recorded in `historical-diagnostic-verification.json`);
* the reviewer classified it themselves: *"Two raw-Decimal exception-type
  mismatches … Kept FAIL in raw counts, not mandatory Phase 5 blockers."*

It is left visible in the raw counts rather than excluded.

### 14.4 PostgreSQL

Disposable PostgreSQL **16.15** in a container, never a user database, dropped
afterwards. Verified: the trusted report reconstruction and the trusted
decision reconstruction (the full 46-test matrix on this engine), the held-out
budget, the persistence-time provenance re-check, the `as_of` re-check, the
composite `(hypothesis_id, hypothesis_version)` verification, append-only
enforcement, rollback, restart persistence, and the migration cycle
`upgrade head → check (no drift) → downgrade base → upgrade head` ending at
`0afe4998f42d` (`reports/evidence/phase5f_fix/04_migrations.txt`).

### 14.5 Docker — incomplete, and what that means

The containerised run is **not complete for this round**, and the gate that
matters most for P5F is the one it did not reach. The run was stopped by the
development harness when the host ran critically low on memory, not by a
failure in the run; its containers and volumes were torn down cleanly
afterwards.

What it did verify, from `reports/evidence/phase5f_fix/` (38 steps, exit codes
beside each log):

* `--no-cache` image build from this working tree, `pip check`, `import app`,
  non-root user, Compose up with both services healthy;
* migrations in-container: `up`, `check`, `down`, `up again`;
* the Phase 2/3/4 + boundary + identity + trust independent suites, in the
  image, against containerised PostgreSQL: **617 passed, 1 failed** — the
  historical diagnostic above;
* the Phase 5 matrices were running when the run was stopped; the
  **trusted-edge matrix inside the container was not reached**.

So P5F-01 … P5F-08 are proved on the host and on disposable PostgreSQL 16.15,
and are **unproved inside the image**. The command to finish it, unchanged:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5f_fix/run_docker_acceptance.py
```

That runner is derived from the reviewer's with three deliberate differences,
listed at the top of the file: it reads their suites and probe scripts but
writes only into `reports/evidence/phase5f_fix/`, and it builds the working
tree rather than their frozen snapshot — building the snapshot would test the
unfixed code.

### 14.6 Remaining limitations of this round

1. **The trusted-edge matrix is unproved inside the image.** It passes on the
   host and on disposable PostgreSQL 16.15; §14.5 says how to finish the
   containerised run and why it stopped.
2. **One historical diagnostic stays FAIL** in the raw counts
   (`test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`),
   attributed three ways in §14.3 and unchanged from accepted Phase 4 code.
3. **A report must state the current consultation count.** For reports the
   ranking comparison is strict, so a payload built before the held-out ledger
   advanced and persisted after it is refused rather than silently updated.
   That is deliberate — a report is a dated claim about the record — but it
   means a long-lived `ReportPayload` can expire. Decisions are not affected
   (§22.2 of `docs/phase-5.md`).
4. **A ranking whose candidates carry no aggregate cannot be persisted.** Its
   comparability key cannot be established from persisted rows, so
   `reconstruct_report` refuses instead of accepting a caller's key. No
   supported path produces such a report; a reviewer looking for a false
   refusal should start here.
5. **`canonical_utc_text` reads a naive datetime as UTC.** That is correct for
   every producer in this codebase and for SQLite's return values, but it is a
   convention, not a detection: a genuinely local-time naive value handed in
   from outside would be recorded as though it were UTC.
6. **Evidence-byte caveats in the reviewer's directory, caused by this round.**
   `reports/evidence/phase5_final_independent/` is untracked, and two of my
   actions wrote into it: a first containerised run used the reviewer's own
   runner, whose output directory is theirs (8 files overwritten, all restored
   from the stash object and `docker-acceptance.json` confirmed to hold their
   original FAIL verdict), and a `git stash -u` round-trip rewrote text files
   with CRLF (104 restored to manifest-exact bytes). **53 files still do not
   match their `evidence-sha256.json`**: all live-process logs
   (`postgres-server.log`, `pg-restart.log`, `tcp-server.log`), plus
   `final_verify.py` and three migration logs. Neither their LF nor their CRLF
   form matches the manifest, which indicates the manifest was sealed before
   those files' final bytes were written rather than damage from this round —
   but that is an inference, not a proof, and it is recorded here rather than
   glossed. What *is* proved: all 27 independent QA suite files are
   byte-identical to the manifest, so no QA test was modified.
7. **Committing this evidence normalises its line endings.** `core.autocrlf`
   is on, so text files under `reports/` are stored with LF and restored as
   CRLF on a fresh checkout. The bytes in this working tree are the bytes that
   were produced; a later clone's are not. Preserving them across checkouts
   would need a `.gitattributes` marking those paths binary, which this round
   did not add on its own initiative.

### 14.7 The rules a reviewer should attack next

1. **Persisted rows are authoritative; derived objects are transport only.**
   Find a section of a report or decision that still reaches persistence
   without being rebuilt.
2. **Never `isoformat()` a timestamp that enters an identity.** Find one that
   still does.
3. **Provenance is a reading, not a fact.** Find a path where a chain's
   completeness is trusted after the rows behind it changed.
4. **A relationship is all of its columns.** Find a reference check that
   compares part of a composite key.

## 15. The reconstruction round — P5A-01 … P5A-06

Astra Codex reviewed HEAD `09ecff79d59593b3c68d940c68ed55ae5772bb82`
(implementation `2914d66ffe19cacd27aaa834d7c4ae9c2229ade8`) and returned
**FAIL** with five mandatory defects plus one documented deployment failure.
The trusted-edge matrix from the previous round stayed green throughout.

Root causes and the architecture answer: `docs/phase-5.md` §23. In one
sentence — §22 built two entry points that rebuild an artefact before a
write, and this round is about what "the artefact" means: five of the six
defects are a *part* of a report or a decision the reconstruction did not
reach, and the sixth is a deployment script that was filing a claim the
record could not confirm.

| Defect | One-line cause |
|---|---|
| P5A-01 | Decision-path discovery started from citations, so a held-out experiment in the development slot with its evaluation id dropped carried no role |
| P5A-02 | Nothing compared the evidence's own specification hash with the candidate's, so one rule's metrics could be ranked under another real rule |
| P5A-03 | Ranking membership was tested by specification hash, and a hash names a rule rather than an evidence set |
| P5A-04 | Suitability verdicts, comparability key, config/dataset/collection citations and provenance link detail were never rebuilt |
| P5A-05 | `_require_unusable` added `timeframe_delta`, so an exclusion could be justified by a window one bar too long |
| P5A-06 | `evaluation_smoke.py` ranked under `key_of(runs[0])` — a Phase 3 key with no Phase 4 specification identity |

### 15.1 Files changed

| File | Change |
|---|---|
| `app/evaluation/trusted.py` | `rebuild_report_body` (whole-payload reconstruction: suitability re-judged, provenance walked again, comparability key and config/dataset/collection citations derived); `_experiment_ids_of` and decision-path discovery; `_require_specification_owns_evidence`; `_without_ledger_reading_candidate`; `reconstruct_decision` rewritten to locate and select the rebuilt ranked candidate; `_require_unusable` passes `period_end` exactly; `CALLER_OWNED_REPORT_FIELDS` and `CALLER_OWNED_DECISION_FIELDS` |
| `app/evaluation/report.py` | `persist_report` requires the payload to equal the reassembled canonical body |
| `app/evaluation/selection.py` | `record_decision` rebinds both the ranking and the candidate to the reconstruction, so nothing below can reach a caller object |
| `scripts/evaluation_smoke.py` | the comparability key is derived from the same trusted evidence the candidate is built from |
| `tests/integration/test_smoke_sequence.py` | **new** — the three smoke scripts in order on a freshly migrated disposable PostgreSQL, each required to exit 0 |
| `docs/phase-5.md` | §23 |
| `docs/QA_HANDOFF.md` | this section |

No independent QA test was modified. The reconstruction-boundary suite still
hashes to
`e06507df1cd4d7c2f5456b75caeff24b70c2590fe791b9a0c1bb6e348f7a62c3`, the value
recorded when the defects were first reproduced.

### 15.2 The derived-vs-caller-owned policy, in full

Every evidence-bearing field on both write paths is derived from persisted
rows. The exceptions are enumerated in code with a reason each:

* **Report (4)** — `filters` and `report_kind` (which question was asked),
  `as_of` (the instant committed to, bounded below by the evidence) and
  `versions.code_version` (the build that produced it).
* **Decision (8)** — `decision`, `reason_code`, `reason_note`, `decided_by`,
  `approver_id`, `approved_at`, `report_id` (verified to exist) and
  `uses_test_evidence` (an explicit declaration, honoured as well as derived).

Everything else is rebuilt: aggregates, the whole ranking section, suitability
verdicts, the comparability key, config-hash / dataset-fingerprint /
collection-run citations, provenance chains and their link detail, experiment
and evaluation ids, the evidence dict, the comparison count, the criterion,
the selection hash and the consultation count.

### 15.3 Results — raw counts, SKIP never counted as PASS

Reproduction first, on HEAD `09ecff79`, before any implementation change
(`reports/evidence/phase5a_fix/00_reproduction.txt`, mapping in
`01_defect_mapping.txt`): **12 failed, 7 passed, 19 skipped**. The 12 are
P5A-01 … P5A-05; the 7 already passing still pass. P5A-06 was reproduced
separately as a clean deployment sequence on a fresh disposable PostgreSQL
database: `backtest_smoke` exit 0, `research_smoke` exit 0,
`evaluation_smoke` **exit 1** with
`metrics_not_reproducible: the ranking offered for the decision is not the
ranking its cited rows produce`.

| Suite | PASS | FAIL | SKIP | BLOCKED |
|---|---|---|---|---|
| Reconstruction-boundary matrix, SQLite (unmodified) | 19 | 0 | 19 (PostgreSQL variants) | 0 |
| Four Phase 5 matrices together on PostgreSQL 16.15 — reconstruction-boundary, trusted-edge, independent, boundary | 292 | 0 | 4 | 0 |
| Project suite, host (`-m 'not integration and not network'`) | 1240 | 0 | 0 | 0 |
| PostgreSQL 16.15 integration, restart enabled (includes the new smoke-sequence regression) | 108 | 0 | 0 | 0 |
| Deployment smoke sequence on a clean disposable database | 3 scripts exit 0 | 0 | 0 | 0 |
| Network, public read-only (`ATLAS_ALLOW_NETWORK_TESTS=1`) | 7 | 0 | 0 | 0 |
| Independent corpus, per file on a fresh database | 26 files exit 0 | 1 file exit 1 | — | 0 |
| Ruff `check` | clean | 0 | 0 | 0 |
| `pip check`, in-container | clean | 0 | 0 | 0 |
| In-container Phase 2/3/4 suites | — | — | — | run cut short |
| In-container Phase 5 matrices, trusted-edge, reconstruction-boundary, smoke sequence | — | — | — | **not reached** |

115 host tests are deselected by the default marker policy (the whole
`tests/integration` directory, one more than last round because the new
smoke-sequence regression is integration-marked); 108 of them were run
against PostgreSQL and 7 are the network tests, also run separately.

**The one FAIL is the historical raw-Decimal diagnostic, unchanged and kept
visible** as §9 of the review requires:
`test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`.
It reproduces on the previous commit with this round's changes stashed,
`app/backtest` is unchanged from the accepted Phase 4 baseline, and the
reviewer classified it themselves as "not mandatory Phase 5 blockers".

### 15.4 PostgreSQL

Disposable PostgreSQL **16.15** in a container, never a user database,
dropped afterwards. The §10 checklist, and where each is proved:

| Requirement | Evidence |
|---|---|
| TEST ledger discovery | `test_decision_discovers_omitted_test_evaluation_in_development_diagnostics` at budgets 0, 1 and 3, on both engines |
| Cross-spec metric rejection | `test_ranking_report_cannot_attribute_one_rules_metrics_to_another_real_rule` |
| Trusted ranked-candidate selection | `test_selected_candidate_matches_ranked_evidence_not_just_specification_hash` |
| Complete source-claim reconstruction | `test_every_source_claim_in_a_report_is_verified_or_rebuilt`, six sections |
| Half-open suitability | `test_persisted_exclusion_uses_same_half_open_window_as_api` plus the API twin |
| Report and decision write atomicity | `nothing_written` after every refusal in the matrix; `test_genuine_report_hash_and_citations_match_after_commit_and_fresh_session` |
| Append-only triggers, rollback | the PostgreSQL integration suite, 108 passed |
| Migration up / check / down / up | `06_migrations.txt`, ending at `0afe4998f42d`, no drift |
| Restart persistence | the restart test, run with `ATLAS_PG_ALLOW_RESTART=1` |

### 15.5 Docker — incomplete for the second round, same cause

The containerised run is **not complete**, and the four gates that matter
most for this round are among the ones it did not reach. It was stopped by
the development harness when the host ran critically low on memory — not by
a failure in the run — at the same point as last round, and its containers
and volumes were torn down cleanly afterwards.

What it verified before stopping: **37 steps, every one exit 0** —
`--no-cache` image build from this working tree, `pip check`, `import app`,
non-root user, Compose up with both services healthy, in-container
migrations `up` / `check` / `down` / `up again`, the Phase 3 and
zero-collection probes, and every QA suite copied into the image. It was
inside `docker-remediation-tests` when it stopped.

Not reached, and therefore **unproved inside the image**: the Phase 2/3/4
independent suites' result, the original Phase 5 acceptance matrices, the
trusted-edge suite, **the reconstruction-boundary suite**, the in-container
smoke sequence, and the restart/credential-leakage checks.

So P5A-01 … P5A-06 are proved on the host and on disposable PostgreSQL
16.15, and unproved in the image. The command to finish it, unchanged:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5a_fix/run_docker_acceptance.py
```

That runner is derived from the reviewer's with three deliberate differences,
listed at the top of the file: it reads their suites and probe scripts but
writes only into `reports/evidence/phase5a_fix/`, and it builds the working
tree rather than their frozen snapshot — building the snapshot would test the
unfixed code.

### 15.6 Reduced-scope Docker verification — PASS

The full Docker acceptance **remains BLOCKED** by host-memory pressure: two
consecutive runs were reaped mid-flight. This is a narrower run that covers
only the gates that acceptance never reached, and it is not a substitute for
it. Evidence: `reports/evidence/phase5a_fix/reduced-docker.json`, per-step
logs `reduced-*.log`, and three JUnit files.

| Field | Value |
|---|---|
| Implementation under test | `a552a55d05301cbe2d2318b1f88b0989655339c1` |
| HEAD | `152b2ec28a68d93b11128171467e47a119931144` (documentation only) |
| Image | `atlas-p5a-frozen:p5a`, id `sha256:43e77d7dd9d338d373b9c8b775d9bfb4522a075130979e55690abeccd5fca178` |
| Compose project | `atlas-p5a-red-815dd812`, containerised PostgreSQL |
| Steps | 41, every wrapper exit code 0 |

| Gate | pytest exit | tests | fail | error | skip |
|---|---|---|---|---|---|
| Phase 5 original matrices (`test_phase5_independent` + `test_phase5_boundary_matrix`) | 0 | 212 | 0 | 0 | 4 |
| Trusted-edge matrix | 0 | 46 | 0 | 0 | 0 |
| Reconstruction-boundary matrix | 0 | 38 | 0 | 0 | 0 |
| Smoke sequence — `backtest_smoke`, `research_smoke`, `evaluation_smoke` | script exits 0, 0, 0 | — | — | — | — |
| Restart / persistence | — | — | — | — | — |
| Credential and log leakage | — | — | — | — | — |

Restart/persistence: seed → `compose restart api postgres` → verify, which
reported *"fresh process reconstructs identical Phase 5 bytes/hash and durable
decision"*. Credential leakage: the synthetic disposable password appears in
neither the container logs nor any HTTP response, and `/info` reports
`dry_run_only: true`, `live_trading_supported: false`.

**Every in-container pytest exit code is recorded separately from its
wrapper's.** The inner process prints `PYTEST_EXIT=<code>` and exits 0, so a
transport success can never be read as a test success, nor the reverse.

Two honest qualifications on this run:

1. **The image was built with the layer cache, not `--no-cache`.** The
   `--no-cache` build of this tree was already proved in the reaped run
   (`docker-build` exit 0); rebuilding cleanly here would have re-exposed the
   run to the memory pressure that killed it twice, for no gain, since
   `requirements.lock.txt` is unchanged. Before any gate ran, the image was
   verified to carry the frozen implementation: the SHA-256 of every
   `app/**.py` and `scripts/**.py` inside it was compared with this working
   tree's, and they match.
2. **The first attempt at this run aborted on that very check**, and it was
   right to. The image left over from the reaped acceptance predated a
   docstring edit to `app/evaluation/trusted.py` made while that build was
   running — 17 documentation lines, with the executable code AST-identical
   once docstrings are stripped. Rather than reason about whether a docstring
   can matter, the image was rebuilt from the frozen tree and re-verified.

Still not proved inside the image, and still BLOCKED: the Phase 1–4 full
independent corpora. Those were deliberately excluded here — they are what
the reaped runs died inside, and this round changed nothing they cover. The
Phase 2 collector probe and the Phase 3 determinism/immutability probe from
the reaped run are cited in §15.5 as historical evidence from that image and
are **not** relabelled as full-suite passes.

### 15.7 Remaining limitations of this round

1. **The full Docker acceptance is still BLOCKED** by host-memory pressure
   (§15.5). The Phase 5 gates it never reached were since proved in a
   reduced-scope run (§15.6); what remains unproved in the image is the
   Phase 1-4 full independent corpora, which this round did not touch. If the
   next review needs the complete acceptance, that run has to come first, on
   a machine with memory to spare.
2. **One historical diagnostic stays FAIL**, unchanged and attributed (§15.3).
3. **`filters` and `code_version` in a report are caller-owned and inert.**
   They are carried into the hashed payload without validation because
   nothing in the record can produce them. A caller can therefore record a
   misleading *description* of a query whose numbers are all correct. Naming
   this is the honest position; validating it would require a record of what
   was queried, which Phase 5 does not keep.
4. **Suitability is re-judged from the payload's own stated window.** The
   window says which question was asked, so a payload can ask about a window
   that no experiment used; the *answer* is always the record's. A reviewer
   looking for a gap here should look at whether a stated window can be made
   to flatter a run.
5. **The evidence-byte caveats from the previous round still stand** for
   `reports/evidence/phase5_final_independent/`, recorded in §14.6. Nothing
   in this round wrote into a reviewer directory: the runner above writes
   only to its own, and all 28 QA suite files in
   `reports/evidence/phase5_acceptance/` verify byte-for-byte against that
   round's `evidence-sha256.json`.

## 16. The trust-boundary round — P5B-01 … P5B-03

Astra Codex reviewed implementation `a552a55d…` at HEAD `37b740d0…` and
returned **FAIL** with three mandatory defects. Two of them were the soft
spots §15.6 of this document had named: the caller-owned suitability window
and the loose Python comparison. Writing a weakness down is not closing it.

Root causes and the rules that replace them: `docs/phase-5.md` §24.

| Defect | One-line cause |
|---|---|
| P5B-01 | Suitability was re-judged from the window the *payload stated*, so a caller could narrow or shift it to drop a bad bar from a run the report cites |
| P5B-02 | Provenance was re-resolved for coverage but its rows never entered the evidence accumulator, so held-out evidence reachable only through provenance escaped the budget and the `as_of` bound |
| P5B-03 | The payload was compared with the reconstruction using Python `dict ==`, and `True == 1`, so a reconstructed integer counter could be stored as a JSON boolean |

### 16.1 Files changed

| File | Change |
|---|---|
| `app/evaluation/trusted.py` | `_windows_cut_into` and the containment rule in `_rejudge_suitability` (P5B-01); `provenance_sources`, folded into the accumulator by `reconstruct_report` (P5B-02); `canonical_typed_json` and `typed_equal` (P5B-03); `CALLER_OWNED_REPORT_FIELDS` narrowed to the final four |
| `app/evaluation/report.py` | `persist_report` reordered — budget and `as_of` before the payload comparisons — compares with `typed_equal`, and **persists the reconstruction rather than the argument** |
| `tests/unit/test_phase5_acceptance.py` | two persisted-suitability windows widened from `PERIODS[0].end - 1h` to the cited experiment's own `PERIODS[0].end` |
| `tests/integration/test_phase5_postgres.py` | the same, in `_report` |
| `docs/phase-5.md` | §24 |
| `docs/QA_HANDOFF.md` | this section |

**Two of the project's own tests were changed, and it is worth being exact
about why.** They built a suitability judgement over a window one hour
narrower than the experiment they cited — an arbitrary choice when the file
was written, unrelated to what those tests assert (which tables are written,
that the aggregator version is recorded, that both tables are append-only).
Under the new contract a report's suitability claim may not describe less of a
cited run than the record does, so those payloads are now refused and the
tests were updated to state the experiment's own window. No assertion was
weakened and no independent QA test was touched: all 30 suite files in
`reports/evidence/phase5_reacceptance/` verify byte-for-byte against the
reviewer's `evidence-sha256.json`, and the two new matrices still hash to
`2ae61a7f…` and `083dd61d…`, the values recorded at reproduction.

The free-standing `judge_suitability` tests in the same file were deliberately
**not** changed. They call the function directly with arbitrary windows and
persist nothing, which is exactly the distinction the new rule draws.

### 16.2 Results — raw counts, SKIP never counted as PASS

Reproduction first, before any implementation change
(`reports/evidence/phase5b_fix/00_reproduction.txt`, mapping in
`01_defect_mapping.txt`): **24 failed, 11 passed, 35 skipped** — 12 for
P5B-01, 8 for P5B-02, 4 for P5B-03.

| Suite | PASS | FAIL | SKIP | BLOCKED |
|---|---|---|---|---|
| Soft-spots + typed-claims matrices, SQLite (unmodified) | 35 | 0 | 35 (PostgreSQL variants) | 0 |
| Six Phase 5 matrices on PostgreSQL 16.15 — soft-spots, typed-claims, reconstruction-boundary, trusted-edge, independent, boundary | 362 | 0 | 4 | 0 |
| Project suite + all six matrices, host | 1419 | 0 | 187 | 0 |
| Project suite alone, host (`-m 'not integration and not network'`) | 1240 | 0 | 0 | 0 |
| PostgreSQL 16.15 integration, restart enabled, incl. the smoke-sequence regression | 108 | 0 | 0 | 0 |
| Network, public read-only | 7 | 0 | 0 | 0 |
| Independent corpus, per file on a fresh database | 29 files exit 0 | 1 file exit 1 | — | 0 |
| Ruff `check` | clean | 0 | 0 | 0 |
| Migration up / check / down / up on PostgreSQL | clean, ends at `0afe4998f42d` | 0 | 0 | 0 |

The one FAIL is the historical raw-Decimal diagnostic, unchanged, kept visible
as §6 of the review requires, and attributed in §15.3.

### 16.3 PostgreSQL

Disposable PostgreSQL **16.15**, never a user database, dropped afterwards.
The §7 checklist: experiment-bound suitability, provenance → TEST budget,
provenance → `as_of`, and strict JSON typing are the 362-test matrix run above
on this engine; report atomicity, append-only, rollback and restart
persistence are the 108-test integration suite; the migration cycle is
`05_migrations.txt`.

### 16.4 Docker — reduced run incomplete, full corpus still BLOCKED

Both Docker statuses are **BLOCKED by host-memory pressure**, not FAIL. This
is now the third consecutive reaping, and the first time it has taken the
reduced run as well.

What the reduced run proved before it was stopped — 30 steps, every wrapper
exit code 0, image `atlas-p5b-frozen:p5b` verified to carry this tree's
implementation by comparing the SHA-256 of every `app/**.py` and
`scripts/**.py` inside it:

| Gate | pytest exit | tests | fail | error | skip |
|---|---|---|---|---|---|
| Phase 5 original matrices | 0 | 212 | 0 | 0 | 4 |
| Trusted-edge matrix | 0 | 46 | 0 | 0 | 0 |
| Reconstruction-boundary matrix | 0 | 38 | 0 | 0 | 0 |
| **Soft-spots matrix** (P5B-01, P5B-02) | 0 | 60 | 0 | 0 | 0 |

Not reached: the **typed-claims matrix** (P5B-03's in-container proof), the
smoke sequence, restart/persistence and the credential-leakage check. All four
pass on the host and on disposable PostgreSQL 16.15; none is proved in the
image. Containers and volumes were removed and the temporary `.env` deleted.

To finish, on a machine with memory to spare:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5b_fix/run_reduced_docker.py
```

### 16.5 Remaining limitations of this round

1. **Docker is unfinished in both scopes** (§16.4). P5B-03 in particular has
   no in-container evidence. Three consecutive rounds have ended this way; the
   next review that needs container evidence should run Docker first.
2. **One historical diagnostic stays FAIL**, unchanged and attributed.
3. ~~**A suitability claim may still be broader than the runs it cites.**~~
   **Corrected in §17**: broader is refused too. The question this limitation
   posed has been answered — a wider window misattributes a defect even though
   it cannot hide one. The superseded reasoning, kept for the record: widening
   can only find more reasons to doubt a window, and the argument was in
   `docs/phase-5.md` §24.1 and rests on suitability's causes being triggered
   by presence rather than absence.
4. **`filters` remains caller-owned and unvalidated.** It is provably inert
   (§24.4 and the independent `test_documented_report_metadata_is_inert`), but
   it is still free text inside a hashed payload: a report can carry a
   misleading *description* of a query whose numbers are all correct.
   `code_version` was on this list and is **no longer caller-owned at all** —
   §17 explains why it never should have been.
5. **The evidence-byte caveats of §14.6 still stand** for the
   `phase5_final_independent` directory. Nothing in this round wrote into a
   reviewer directory.

## 17. Contract alignment — exact suitability windows, derived `code_version`

Two corrections to §16, both narrowings, both made before any Docker rerun as
instructed. Reasoning: `docs/phase-5.md` §25.

**1. An experiment-bound suitability claim uses the experiment's exact
persisted window.** §16 allowed a *broader* window on the argument that
widening cannot flatter a verdict. True, and beside the point: widening
**misattributes** — a REJECTED issue outside the run enters the verdict
attached to metrics produced without it. Narrower, wider and shifted are all
refused now. The free-standing `judge_suitability` API still takes any window,
because it claims nothing about a stored run.

**2. `code_version` is derived, not caller-owned.** It is a provenance claim —
which build turned these rows into these numbers — so the system supplies it
from `ATLAS_CODE_VERSION`, else the git revision, else `None`. Both the hashed
payload and the indexed column carry the derived value; a spoofed one is
replaced rather than refused. The caller-owned list is down to three:
`filters`, `report_kind` and the bounded `as_of`.

### 17.1 Files changed

| File | Change |
|---|---|
| `app/evaluation/trusted.py` | `_windows_misdescribed` replaces the containment helper — equality, not coverage; `code_version` dropped from `CALLER_OWNED_REPORT_FIELDS`; `_without_derived_stamp` excludes it from the typed comparison |
| `app/evaluation/report.py` | `trusted_code_version()`; `build_payload` stamps it regardless of its argument; `persist_report` derives the column instead of taking the keyword |
| `scripts/evaluation_smoke.py` | the report's judgements are one per **cited** development run, each on that run's own window; the free-standing probe still spans everything |
| `tests/unit/test_phase5_contract_alignment.py` | **new** — 10 tests stating both rules |
| `docs/phase-5.md` | §25, and §24 reconciled so it cannot be read as still permitting a broader window |

### 17.2 Verification

Every item the correction asked for, each run after both changes:

| Check | Result |
|---|---|
| Narrower experiment window (start and end variants) | refused, nothing written |
| Wider experiment window (start and end variants) | refused, nothing written |
| Shifted experiment window | refused, nothing written |
| Exact experiment window | accepted, hash verifies |
| Free-standing arbitrary window (3 shapes, incl. wholly outside the run) | still allowed |
| A claim about another series, overlapping nothing cited | accepted and stored unchanged |
| Caller spoofs `versions.code_version` and the `code_version=` column keyword | both replaced by the trusted value; the forged string appears nowhere in the row |
| `build_payload(code_version=…)` | argument ignored; the trusted value is stamped |

| Suite | PASS | FAIL | SKIP |
|---|---|---|---|
| New contract-alignment tests | 10 | 0 | 0 |
| Project suite + soft-spots + typed-claims, host | 1285 | 0 | 35 |
| Project suite + all six Phase 5 matrices, host | 1429 | 0 | 187 |
| Six Phase 5 matrices on PostgreSQL 16.15 | 362 | 0 | 4 |
| PostgreSQL integration, restart enabled, incl. the smoke sequence | 108 | 0 | 0 |
| Deployment smoke sequence on a clean database | 3 scripts exit 0 | 0 | 0 |
| Ruff `check` | clean | 0 | 0 |
| `pip check` | clean | 0 | 0 |

The project's own smoke regression caught the first version of this change
within two minutes — `evaluation_smoke.py` was attaching a series-wide
judgement to a report citing individual runs — which is the second time that
regression has paid for itself since it was added in §15.

Docker was **not** rerun: the correction said not to until these commits
landed. Both Docker statuses remain as recorded in §16.4.

### 17.3 Reduced-scope Docker acceptance — PASS

Run against the frozen implementation `05a53c1b…` at HEAD `e0be28ec…`, on
containerised PostgreSQL, sequentially, with the host memory safety left on.

| Field | Value |
|---|---|
| Image | `atlas-p5c-frozen:p5c`, id `sha256:df5a7fb05f95b7c2dd15034b5360a844ef1d28ccc893bfa5ec5eaf363d914995` |
| Compose project | `atlas-p5c-red-2139348e` |
| Steps | 53, every wrapper exit code 0 |

| Gate | pytest exit | tests | fail | error | skip |
|---|---|---|---|---|---|
| Original Phase 5 matrices | 0 | 212 | 0 | 0 | 4 |
| Trusted-edge | 0 | 46 | 0 | 0 | 0 |
| Reconstruction-boundary | 0 | 38 | 0 | 0 | 0 |
| Soft-spots | 0 | 60 | 0 | 0 | 0 |
| Typed-claims | 0 | 10 | 0 | 0 | 0 |
| Contract-alignment (the seven new checks) | 0 | 10 | 0 | 0 | 0 |

Smoke sequence in-container: `backtest_smoke` 0, `research_smoke` 0,
`evaluation_smoke` 0. Restart/persistence: seed → `compose restart api
postgres` → verify, reporting *"fresh process reconstructs identical Phase 5
bytes/hash and durable decision"*. Credential leakage: the synthetic
disposable password appears in no log and no HTTP response. `/info`:
`dry_run_only: true`, `live_trading_supported: false`.

**376 tests executed in the image, 0 failed, 4 skipped** — the four
SQLite-only trigger variants in the boundary matrix, by design and not
counted as passes. Every in-container pytest exit code is recorded separately
from its wrapper's. Containers and volumes were removed and the temporary
`.env` deleted.

The image was verified to carry the frozen implementation before any gate
ran, by comparing the SHA-256 of every `app/**.py` and `scripts/**.py` inside
it with this working tree.

**The full historical Docker corpus remains BLOCKED**, not FAIL: the Phase 1-4
full independent suites were deliberately excluded from this scope, and three
earlier attempts at the complete acceptance were reaped for host memory. The
Phase 2 collector and Phase 3 determinism probes from those attempts are cited
in §15.5 as historical evidence from their own image and are not relabelled as
full-suite passes.

## 18. The citation-union round — P5C-01

One defect, and it was created by the round that fixed P5B-02: provenance rows
were made to count towards the held-out budget, the specification identity and
`latest_evidence_at`, but were never added to the citation union the payload is
checked against. A **valid** report — validation aggregate, complete validation
provenance, complete held-out provenance, budget remaining — was refused with
`citations_disagree`. Root cause and the rules that replace it:
`docs/phase-5.md` §26.

### 18.1 Reproduction, before any change

`reports/evidence/phase5c2_fix/00_reproduction.txt`, suite unmodified
(`test_phase5_final_contract.py`, sha256 `a9eca575…`): **7 failed, 19 passed,
26 skipped**. Four are P5C-01, in all four documented forms — validation
aggregate + validation provenance + TEST provenance, and provenance-only with
multiple chains, each with builder-derived and complete-union citations — and
the refusals were `citations_disagree` (2) and `metrics_not_reproducible` (2),
exactly as the review described.

The other three were a second, unrelated defect the same suite caught:
`trusted_code_version()` delegated to an `lru_cache`d helper, so a build that
stamps `ATLAS_CODE_VERSION` after import — or a container that sets it at
all — had its stamp ignored in favour of whatever the first caller resolved.
The environment is now read on every call.

### 18.2 What changed

| File | Change |
|---|---|
| `app/evaluation/trusted.py` | `TrustedCitations`; `rebuild_report_body` writes the union's two id lists into the body it returns; `_without_derived_stamp` also excludes those lists, since they are substituted rather than compared |
| `app/evaluation/report.py` | `trusted_code_version()` reads the environment on every call; `persist_report` refuses a payload citing **more** than the union and persists the union in both the payload and the indexed columns; `build_payload` orders aggregates, suitability and provenance by canonical content and collapses duplicate chains |
| `tests/unit/test_phase5_citation_union.py` | **new** — 8 tests: the four required cases on a valid report, over budget, with an early `as_of`, plus order-independence and the subset rule |

No independent QA test was modified: all 31 suite files in
`reports/evidence/phase5_final_acceptance/` verify byte-for-byte against the
reviewer's `evidence-sha256.json`.

### 18.3 Results — raw counts, SKIP never counted as PASS

| Suite | PASS | FAIL | SKIP |
|---|---|---|---|
| New citation-union tests (Cases 1-4, order, subset) | 8 | 0 | 0 |
| Project suite + all seven Phase 5 matrices, host | 1463 | 0 | 213 |
| Seven Phase 5 matrices on PostgreSQL 16.15 | 414 | 0 | 4 |
| PostgreSQL integration + the new tests, restart enabled | 116 | 0 | 7 |
| Network, public read-only | 7 | 0 | 0 |
| Ruff `check` / `pip check` | clean | 0 | 0 |
| Migration up / check / down / up on PostgreSQL | clean, ends at `0afe4998f42d` | 0 | 0 |

The 4 PostgreSQL skips are the SQLite-only trigger variants; the 7 in the
integration run are the network tests, run separately. The historical
raw-Decimal diagnostic remains visible and unchanged in the per-file corpus.

### 18.4 Docker — reduced acceptance PASS

Image `atlas-p5d-frozen:p5d`, id
`sha256:fb5ee155918648f646fd55b5f2b938be3dbb8ecdf99d09cae07adaac04f033b5`,
verified to carry this tree before any gate ran. 57 steps, every wrapper exit
code 0, containerised PostgreSQL, sequential, host memory safety untouched.

| Gate | pytest exit | tests | fail | error | skip |
|---|---|---|---|---|---|
| Original Phase 5 matrices | 0 | 212 | 0 | 0 | 4 |
| Trusted-edge | 0 | 46 | 0 | 0 | 0 |
| Reconstruction-boundary | 0 | 38 | 0 | 0 | 0 |
| Soft-spots | 0 | 60 | 0 | 0 | 0 |
| Typed-claims | 0 | 10 | 0 | 0 | 0 |
| Final-contract (the reviewer's new suite) | 0 | 52 | 0 | 0 | 0 |
| Contract-alignment + **the new P5C-01 tests** | 0 | 18 | 0 | 0 | 0 |

**436 tests executed in the image, 0 failed, 4 skipped.** Smoke sequence:
`backtest_smoke` 0, `research_smoke` 0, `evaluation_smoke` 0.
Restart/persistence: *"fresh process reconstructs identical Phase 5 bytes/hash
and durable decision"*. Credential leakage: the synthetic password appears in
no log and no response. `/info`: `dry_run_only: true`,
`live_trading_supported: false`. Containers and volumes removed, temporary
`.env` deleted.

**The full historical Docker corpus remains BLOCKED**, not FAIL — the Phase 1-4
full independent suites were out of this scope, and no unexecuted suite is
relabelled as passing.

### 18.5 Remaining limitations

1. **The full historical Docker corpus is still BLOCKED** (§16.4). Four
   attempts at the complete acceptance have now been reaped for host memory;
   the reduced scope has passed three times running.
2. **One historical diagnostic stays FAIL**, unchanged and attributed (§15.3).
3. **`filters` remains the one caller-owned free-text field.** Provably inert,
   still unvalidated: a report can carry a misleading description of a query
   whose numbers are all correct.
4. **A payload may cite less than the union.** This is deliberate — a builder
   cannot see what a chain reaches — and safe because the union is what gets
   persisted. A reviewer should confirm there is no path where the *stored*
   citations are narrower than the evidence the guards used; the new tests
   assert the stored row carries the full union on both engines.

## 19. The union-finalisation round — P5D-01 … P5D-03

Three defects, all in one seam: §18 built a single union and then *read* it at
three different moments. Root causes and the lifecycle that replaces them:
`docs/phase-5.md` §27.

| Defect | One-line cause |
|---|---|
| P5D-01 | The citation snapshot was taken before reverse discovery and the body after it, so the payload's citations and the indexed columns named different evidence |
| P5D-02 | Configuration and dataset identities were derived by walking the `aggregates` section, so a ranking-only report named neither — though its candidates carry exactly that evidence |
| P5D-03 | Three of the five citation lists were still compared as sequences, so reversing a caller's transport order changed the canonical bytes |

### 19.1 Reproduction, before any change

`reports/evidence/phase5d_fix/00_reproduction.txt`, suite unmodified
(`test_phase5_union_contract.py`, sha256 `8a73cfc8…`): **6 failed, 13 passed,
16 skipped** — two P5D-01, two P5D-02, one P5D-03, and one further failure the
review had flagged as non-blocking: `trusted_code_version` fell back to the
Phase 3 helper's memo, so a stamp that was set and later *removed* left the
fallback returning a build no longer claimed. That is fixed too, since the
independent suite tests it.

### 19.2 What changed

| File | Change |
|---|---|
| `app/evaluation/trusted.py` | `reconstruct_report` runs every discovery *then* freezes one union; `TrustedReport.citations` is the body's own citation block; `provenance_scope` records what chains must cover; `rebuild_report_body` derives all five lists from the frozen union, adding config and dataset identities from the trusted experiment rows; the whole `citations` block is derived-and-substituted rather than compared |
| `app/evaluation/report.py` | membership guards over all five lists; columns written from the frozen snapshot; `_checked_out_revision()` gives the build stamp its own cache that an environment variable cannot poison |

No independent QA test was modified: all 32 suite files in
`reports/evidence/phase5_union_acceptance/` verify byte-for-byte against the
reviewer's `evidence-sha256.json`.

### 19.3 Results — raw counts, SKIP never counted as PASS

| Suite | PASS | FAIL | SKIP |
|---|---|---|---|
| Union-contract matrix, SQLite (unmodified) | 19 | 0 | 16 (PostgreSQL variants) |
| Project suite + all eight Phase 5 matrices, host | 1482 | 0 | 229 |
| Eight Phase 5 matrices on PostgreSQL 16.15 | 449 | 0 | 4 |
| PostgreSQL integration, restart enabled | 108 | 0 | 0 |
| Network, public read-only | 7 | 0 | 0 |
| Ruff `check` / `pip check` | clean | 0 | 0 |
| Migration up / check / down / up on PostgreSQL | clean, ends at `0afe4998f42d` | 0 | 0 |

The 4 PostgreSQL skips are the SQLite-only trigger variants. The historical
raw-Decimal diagnostic remains visible and unchanged.

### 19.4 Docker — reduced acceptance PASS

Image `atlas-p5e-frozen:p5e`, id
`sha256:bf057e1378fec56bdcdbb0286bdc1a5ed260be7f8107514a80d8f81e469bcfb2`,
verified to carry this tree before any gate ran. 61 steps, every wrapper exit
code 0, containerised PostgreSQL, sequential, host memory protections intact.

| Gate | pytest exit | tests | fail | error | skip |
|---|---|---|---|---|---|
| Original Phase 5 matrices | 0 | 212 | 0 | 0 | 4 |
| Trusted-edge | 0 | 46 | 0 | 0 | 0 |
| Reconstruction-boundary | 0 | 38 | 0 | 0 | 0 |
| Soft-spots | 0 | 60 | 0 | 0 | 0 |
| Typed-claims | 0 | 10 | 0 | 0 | 0 |
| Final-contract | 0 | 52 | 0 | 0 | 0 |
| **Union-contract** | 0 | 35 | 0 | 0 | 0 |
| Contract-alignment + citation-union | 0 | 18 | 0 | 0 | 0 |

**471 tests executed in the image, 0 failed, 4 skipped.** Smoke sequence
`backtest_smoke` 0, `research_smoke` 0, `evaluation_smoke` 0.
Restart/persistence: *"fresh process reconstructs identical Phase 5 bytes/hash
and durable decision"*. Credential leakage: none. `/info`:
`dry_run_only: true`, `live_trading_supported: false`. Containers and volumes
removed, temporary `.env` deleted.

**The full historical Docker corpus remains BLOCKED**, not FAIL: the Phase 1-4
full independent suites are out of this scope, and no unexecuted suite is
relabelled as passing.

### 19.5 Remaining limitations

1. **The full historical Docker corpus is still BLOCKED** (§16.4). The reduced
   scope has now passed four times running.
2. **One historical diagnostic stays FAIL**, unchanged and attributed (§15.3).
3. **`filters` remains the one caller-owned free-text field**, provably inert
   and still unvalidated.
4. **A payload may cite less than the union.** Deliberate, and safe because
   the union is what gets persisted — but it means a *transport* payload is
   not a complete statement of the evidence. Only the stored row is.
5. **Provenance coverage is scoped to the report's sections**, not to the
   final union (§27.2). A reviewer should confirm that scope cannot be used to
   smuggle an unexplained row: rows reverse discovery adds are still counted
   for the budget, the `as_of` bound and the citations — they are simply not
   required to carry a chain the caller never claimed.

## 20. The lineage round — P5E-01

One defect: a ranking-only report cited its experiments, evaluations,
configuration and dataset, and then went silent about where the data came
from. Collection-run ids only ever entered a report through its *provenance*
section, and a ranking-only report has none. Root cause and the rule:
`docs/phase-5.md` §28.

### 20.1 Reproduction, before any change

`reports/evidence/phase5e_fix/00_reproduction.txt`, suites unmodified
(`test_phase5_frozen_scope.py` sha256 `7021a503…`, `test_phase5_freeze_trace.py`
sha256 `9c190575…`): **2 failed, 40 passed, 41 skipped**.

* `test_ranking_only_complete_five_lists_from_persisted_rows[collection_run_ids]`
  — P5E-01 itself: four of the five lists correct, `collection_run_ids` empty
  although the persisted candles were linked to a `CollectionRun`.
* `test_final_freeze_follows_discovery_and_drives_write_guards_and_hash` — the
  freeze-boundary trace, which requires reverse discovery to run **once**.
  `provenance_sources` was running its own pass as well: harmless, but it made
  the boundary impossible to audit, and the test was right to object.

### 20.2 The rule

For every trusted experiment in the frozen union, the collection runs that
stored candles inside that experiment's own half-open window, on its own
series — `exchange`, `symbol`, `timeframe`, `[period_start, period_end)` —
taking the non-null `collection_run_id` of those candles, sorted and
deduplicated.

Excluded by construction: another market or timeframe, a run whose candles lie
outside the window (including one starting at the exclusive end, which belongs
to the next window), and any run id a caller supplies that the record does not
support. When no candle in the window carries a run, the answer is **empty** —
an invented id would point a reader at a collection that never happened.

A report no longer needs a provenance section to obtain lineage citations.

### 20.3 One definition of the candle scope

`app.tracking.provenance` already resolved this exact scope when walking a
chain. Rather than write a second, subtly different query, `candles_in_window`
was factored out as the single definition and is now used by `_candle_links`
for provenance and by `collection_runs_for_window` for citations. A report and
its own chain cannot disagree about which runs are involved.
`trusted_collection_runs_for_evidence` is the evaluation-side entry point.

### 20.4 Files changed

| File | Change |
|---|---|
| `app/tracking/provenance.py` | `candles_in_window` extracted as the one definition of a window's candles; `collection_runs_for_window` derives the run ids; `_candle_links` reuses both |
| `app/evaluation/trusted.py` | `trusted_collection_runs_for_evidence`; lineage derived as the last discovery before the freeze and carried in `TrustedCitations`; `provenance_sources` no longer runs its own reverse-discovery pass |
| `tests/unit/test_phase5_lineage_citations.py` | **new** — 7 tests covering cases A–G |

No independent QA test was modified: all 34 suite files in
`reports/evidence/phase5_frozen_acceptance/` verify byte-for-byte against the
reviewer's `evidence-sha256.json`.

### 20.5 Results — raw counts, SKIP never counted as PASS

| Suite | PASS | FAIL | SKIP |
|---|---|---|---|
| New lineage tests (cases A–G) | 7 | 0 | 0 |
| Project suite + all ten Phase 5 matrices, host | 1524 | 0 | 270 |
| Ten Phase 5 matrices on PostgreSQL 16.15 | 532 | 0 | 4 |
| PostgreSQL integration, restart enabled | 108 | 0 | 0 |
| Network, public read-only | 7 | 0 | 0 |
| Ruff `check` / `pip check` | clean | 0 | 0 |
| Migration up / check / down / up on PostgreSQL | clean, ends at `0afe4998f42d` | 0 | 0 |

The 4 PostgreSQL skips are the SQLite-only trigger variants. The historical
raw-Decimal diagnostic remains visible and unchanged.

### 20.6 Docker — reduced acceptance PASS, P5E-01 proved in the image

**Memory preflight first**, as §12 required: 15.71 GB total, **1.96 GB
available, 87% load** at the moment of the decision
(`reports/evidence/phase5e_fix/06_memory_preflight.json`). That is tight — the
same headroom under which four earlier full-corpus runs were reaped — and the
recorded decision was to proceed because the *reduced* scope had completed at
this level on its last four runs, with the rule that a reaping would be
reported BLOCKED rather than FAIL. Host protections were left enabled. During
the run, free memory fell to 0.82 GB at 94% load; it completed anyway.

Image `atlas-p5f-frozen:p5f`, id
`sha256:8c0e30477f0288a78cdee9bd337003e2d8ab8d0627518e4705d871eb3fbc876e`,
verified to carry this tree before any gate ran. 66 steps, every wrapper exit
code 0, containerised PostgreSQL, sequential.

| Gate | pytest exit | tests | fail | error | skip |
|---|---|---|---|---|---|
| Original Phase 5 matrices | 0 | 212 | 0 | 0 | 4 |
| Trusted-edge | 0 | 46 | 0 | 0 | 0 |
| Reconstruction-boundary | 0 | 38 | 0 | 0 | 0 |
| Soft-spots | 0 | 60 | 0 | 0 | 0 |
| Typed-claims | 0 | 10 | 0 | 0 | 0 |
| Final-contract | 0 | 52 | 0 | 0 | 0 |
| Union-contract | 0 | 35 | 0 | 0 | 0 |
| **Frozen-scope + freeze-trace (P5E-01)** | 0 | 83 | 0 | 0 | 0 |
| Contract-alignment + citation-union + **lineage** | 0 | 25 | 0 | 0 | 0 |

**561 tests executed in the image, 0 failed, 4 skipped.** P5E-01 is
demonstrated inside the image twice over: by the reviewer's frozen-scope
matrix and by the project's own lineage cases. Smoke sequence 0/0/0;
restart/persistence *"fresh process reconstructs identical Phase 5 bytes/hash
and durable decision"*; no credential leakage; `/info` reports
`dry_run_only: true`, `live_trading_supported: false`. Containers and volumes
removed, temporary `.env` deleted.

**The full historical Docker corpus remains BLOCKED**, not FAIL.

### 20.7 Remaining limitations

1. **The full historical Docker corpus is still BLOCKED** (§16.4); the reduced
   scope has now passed five times running.
2. **One historical diagnostic stays FAIL**, unchanged and attributed (§15.3).
3. **`filters` remains the one caller-owned free-text field**, provably inert
   and still unvalidated.
4. **Lineage is derived per experiment window, not per candle used.** If an
   experiment read a strict subset of the candles in its window, every run
   touching that window is still cited. That is deliberate — the record does
   not store which individual candles an engine read — but it means the
   citation is "the runs that could have contributed", not "the runs that
   certainly did". A reviewer wanting to tighten this would need Phase 3 to
   record per-candle provenance, which Phase 5 cannot add on its own.
5. **Provenance coverage remains scoped to the report's sections** (§27.2),
   unchanged by this round as instructed.

## 21. Phase 5 accepted; Phase 6 scope approved

| Field | Value |
|---|---|
| **Phase 5 accepted implementation** | `7548e680aedad00c8217d3248af67af7f1f89be1` |
| Independent result | **ACCEPTED** — 0 mandatory product defects; host delta, PostgreSQL and reduced Phase 5 Docker all PASS |
| Final gate | `fresh-no-cache-build` **PASS** — `docker build --no-cache --progress=plain`, exit 0, image `atlas-p5-nocache:7548e68` (`sha256:c6780e0a…`), in-image source digest identical to the tree, 59/59 applicable locked packages with no drift, `pip check` clean, `import app` and `create_app()` succeed, runtime user `atlas` (uid 10001) |
| Full historical Docker corpus | **BLOCKED** — host-memory pressure, documented in §16.4; not a failure of the build |
| **Phase 6 status** | **scope APPROVED, not started.** `docs/phase-6.md` is a binding scope contract with ten policy decisions; no implementation, no migration, no dependency added, nothing merged |

### 21.1 Phase 6 scope — APPROVED with policy decisions

`docs/phase-6.md` is now a scope contract, not a proposal. Ten policy
decisions were taken by the project owner and are binding on the
implementation; the document records them as constraints with their rationale,
and its open-decisions section (§20) is split accordingly.

**The four that change what Phase 6 may do:**

1. **Unattended jobs may not initiate new held-out TEST consultations.**
   `allow_new_test_consultation = false` by default; a new consultation needs a
   deliberate, non-scheduled human action. This is an *additional* scheduling
   authorization boundary layered over the accepted Phase 4/5 derived budget,
   never a replacement for it: both must permit an action, and the gate can
   only ever make the system more conservative. A job that would need one ends
   `SKIPPED`, visible and not an error (`docs/phase-6.md` §2).
2. **Outbound Telegram only.** No inbound listener, webhook, command parser or
   authorization design in Phase 6 — no network ingress is added. Read-only bot
   commands remain on the roadmap for a later increment with its own security
   review (§12).
3. **Recipients come from a configured allowlist.** No recipient may originate
   from research output, a report payload or any runtime-derived value: a
   report cannot name its own audience (§11).
4. **Execution status and delivery status are different facts in different
   tables.** A persisted Phase 5 report stays successful whatever happens to
   the message; delivery failure is auditable, has its own retry state, never
   re-runs research, and never consumes held-out budget (§14).

**The rest:** cadences and the job lease are configuration rather than contract
(§3, §10.1); `SKIPPED` is persisted and observable but not notified by default,
configurable per channel (§13); production keeps exactly one scheduling
authority — the Compose service — with a documented Windows developer path that
runs the same entry point with identical semantics (§7.1); boot reconciliation
closes stale `RUNNING` rows and re-enters through the normal retry/idempotency
path rather than executing directly (§10.1).

### 21.2 The planned acceptance-test transition

`test_criterion_16_the_reporting_and_scheduler_packages_stay_empty` asserts
that `app/reporting/` and `app/scheduler/` hold nothing but an empty
`__init__.py`. Phase 6's first module breaks it by design.

It is **amended, never deleted**, alone, in the first Phase 6 implementation
commit. Emptiness was always a temporary proxy for the real invariant, which
replaces it:

* no Phase 1–5 module may import a Phase 6 scheduler, reporting or delivery
  module;
* Phase 6 may depend on accepted Phase 1–5 public service boundaries;
* no circular dependency, proved by walking the import graph rather than by
  grepping for names.

`test_criterion_16_phase5_contains_no_delivery_channel` is **not** amended: its
file list excludes Phase 6 packages, and it keeps passing precisely because the
first invariant holds.

### 21.3 Contract revisions — four inconsistencies resolved

Review of the approved scope found four places where the contract contradicted
itself. Each would have surfaced as a defect during implementation; all four
are resolved in `docs/phase-6.md`, and the acceptance criteria now test them.

1. **Job identity conflicted with retries.** A unique `idempotency_key` on the
   run table and "a retry is a new append-only row" cannot both hold — the
   second insert collides. Split into two concepts: a **logical job**
   (`logical_job_key = sha256(job_type | scheduled_for | config_identity)`,
   unique on `scheduled_jobs`, and creating that row *is* the atomic claim) and
   an **attempt** (`(logical_job_key, attempt)` unique on `job_attempts`,
   append-only). `PENDING` is not persisted: an unclaimed job has no row, which
   removes a class of stuck state (§8).
2. **A transaction would have spanned execution.** `pg_advisory_xact_lock` is
   withdrawn — it would hold a transaction open across network collection,
   research, report building and a Telegram call. Replaced by a **session-level
   advisory lock on a dedicated connection**, with a five-step lifecycle:
   acquire → claim and commit → execute with no open claim transaction →
   persist outcome → release in `finally`. Process death releases the lock
   automatically; the stale *attempt row* is what the configured lease handles
   (§9).
3. **Exactly-once delivery was an impossible promise.** The contract already
   admitted an `UNKNOWN` outcome, which contradicts it. Replaced by four honest
   guarantees — never intentionally resend after `CONFIRMED_SUCCESS`; no
   duplicate concurrent sends per `delivery_key`; `UNKNOWN` never auto-resent
   unless policy allows; retries are append-only — plus a stated limitation: a
   transport timeout after remote acceptance can still duplicate at the
   recipient (§14.2).
4. **`/health` would have inverted the import arrow.** It is a Phase 1 module
   and may not import Phase 6. Rule: table **definitions** are data and live in
   the shared model module; **behaviour** lives in `app/scheduler/` and
   `app/reporting/`; `/health` reads state through the shared persistence or
   `SystemEvent` read model and imports no scheduler, runner, policy, claims,
   locks or delivery module. The import-boundary test asserts `app.api.*`
   transitively (§17).

Two further corrections came out of the same review: **`scheduled_for` is the
trigger's canonical UTC fire time**, never a truncated wall clock, with cadence
identity folded into `config_identity` and DST behaviour specified (§9.1); and
**delivery mirrors the job split** — `delivery_key = (report_id, channel,
recipient)` unique on `deliveries`, attempts append-only and unique on
`(delivery_key, attempt)`, so no constraint makes a retry impossible (§14.1).

### 21.4 Status

No architectural question remains open. What is left (`docs/phase-6.md` §21.2)
are operator-set values with validated ranges — the held-out gate flag, three
cadences, the attempt lease, retry bound and backoff, the recipient allowlist,
the `UNKNOWN` reconciliation policy, and notify-on-skip.

Implementation order (§22) now builds the concurrency core first: locks, then
the atomic claim, then the runner lifecycle — each with its own tests — before
any real job can run through it, and the held-out gate before anything can
reach research.

**Phase 6 is approved but not started. No code, no migration, no dependency,
nothing merged.**

---

## 22. Phase 6 step 2 — persistence schema and migration

Step 1 replaced the emptiness proxy with the import boundary. Step 2 adds the
four tables Phase 6 will run on, and nothing else: no runner, no lock, no
claim, no scheduler, no adapter, no dependency, no Compose change. The models
live in the shared `app/database/models.py` because a table definition is
data, not behaviour — the same reading that keeps `app.database.models` on the
Phase 1–5 side of the boundary test, which still passes unchanged.

Migration `dffa20836c26`, parent `0afe4998f42d` (the accepted Phase 5 head).

### 22.1 The shape, and why it is this shape

Two pairs, both the same shape, and the shape is the design:

```
scheduled_jobs  → job_attempts          deliveries → delivery_attempts
(one, ever)       (1..N, append-only)   (one, ever)  (1..N, append-only)
```

The earlier draft put the logical key on the attempt table as well. Both
statements cannot hold — the second attempt's insert collides with the first,
which is to say the system cannot retry. So the uniqueness that permits a
retry is `(parent, attempt)`, and the uniqueness that prevents a duplicate is
on the logical row alone.

### 22.2 Three decisions taken during implementation

Each is a departure from the approved draft, recorded here rather than left
for a reviewer to discover in a diff.

1. **No execution status on the logical rows.** `terminal_status` and
   `attempts_made` on `scheduled_jobs`, and `state`/`attempts_made`/
   `settled_at` on `deliveries`, are withdrawn. All are derivable from the
   attempts, and a stored copy is a second truth able to disagree with the
   audit — the disagreement an audit exists to prevent. The lease scan reads
   `ix_job_attempts_status_started_at`, which is what it was indexed for.
2. **`config_identity` is canonical JSON *text*, in a `Text` column, and it is
   literally the string that was hashed** — not a JSON column whose byte form
   belongs to the driver, and not a rendering of some other stored shape. A
   reader who distrusts `logical_job_key` recomputes it from the column beside
   it, exactly as `analysis_reports.payload` works with `report_hash`. One
   algorithm, in `app/database/identity.py`, and no second serialisation
   anywhere that could disagree with the stored one.
3. **The field separator is `\x1f`, not the `|` the draft sketched.** A `|` is
   legal inside a JSON string, so with it `("a|b", "c")` and `("a", "b|c")`
   would hash alike. Canonical JSON escapes every control character, so Unit
   Separator cannot occur inside a field and the concatenation is unambiguous
   by construction rather than by convention.

`provider_message_ref` is deferred to the transport step: until an adapter
exists nothing could write it, and `detail` holds it without a speculative
column.

### 22.3 The one-close rule, and what it is not

These four tables are **not** immutable, and the difference from Phase 5 is
stated rather than assumed. `analysis_reports` and `selection_decisions` are
evidence and refuse every UPDATE. An attempt is a log entry about work: it is
inserted `RUNNING` and closed exactly once. The *history* is append-only — a
retry is always a new row — while an individual row admits a single
transition.

Enforced twice, because stating it in the runner's UPDATE alone would make it
true of exactly one code path:

* `_reject_settled_mutation` (ORM, both engines) permits one close, refuses a
  second, refuses any change to a column the close does not own, and refuses
  deletes outright;
* `atlas_reject_settled_attempt()` (PostgreSQL trigger) enforces the same rule
  for writers that never load the ORM. A new function, not a reuse of the
  Phase 3 one, because the rule is different — signalling with the same
  `restrict_violation` errcode, because a caller should not need two exception
  classes to hear that the schema refused to rewrite history.

The logical rows (`scheduled_jobs`, `deliveries`) keep the *full*
immutability: their columns are the identity every attempt cites, and changing
one would silently redirect all of them.

A PostgreSQL test asserts that adding the weaker trigger did not relax the
stronger Phase 5 one.

### 22.4 Security

No column on any of the four tables can hold a token, a credential, an
exchange key or a plaintext recipient, and a test asserts it by column name.
`recipient_key` is `sha256(channel ⟂ allowlist-reference)` with a
`CHECK length = 64`, so a chat id cannot be stored there even by accident; the
real destination is resolved at send time from the startup-validated allowlist
and never read back out of a row. `error_class` is a validated code, never an
exception string — which is also how a secret reaches a log. `detail` is
structured metadata only. No network access is used by any Step 2 test.

### 22.5 Verification

| Check | Result |
|---|---|
| Phase 6 schema tests (SQLite) | 51 passed |
| Phase 6 PostgreSQL tests | 24 passed |
| Migration round-trip, SQLite | upgrade → check (no drift) → downgrade `0afe4998f42d` → upgrade → current `dffa20836c26` |
| Migration round-trip, PostgreSQL | same, with Phase 1–5 rows written before and read back after |
| Models/migration drift | `alembic check`: no new upgrade operations |
| Phase 5 acceptance file | 70 passed |
| Import boundary (step 1) | passes unchanged — no Phase 1–5 module reaches Phase 6 |

`app/scheduler/` and `app/reporting/` still contain a single empty
`__init__.py` each. No dependency added, no Compose change, no `/health`
change.

**Step 2 complete and committed. Not merged. Steps 3–13 not started.**

---

## 23. Phase 6 step 2 remediation — P6S2-01, P6S2-02, P6S2-03

Independent QA returned **FAIL** on `7b071696`. Three defects, all of them the
same mistake in different places: the lifecycle was *described* accurately and
*enforced* partially, so the parts nobody exercised were not true.

Migration `dffa20836c26` was **amended in place**, not superseded (§23.5).

### 23.1 P6S2-01 — the ORM guard asked the wrong question

**The defect.** `_reject_settled_mutation` read SQLAlchemy's attribute history
and asked what `status` had been changed *from*. That is not the same question
as "may this row be written", and its answer is empty in three ordinary
situations:

* the caller never touched `status` — a `detail`-only or `report_id`-only
  edit of an already-closed attempt;
* the attribute was expired, which is what a `commit()` does to every
  attribute by default;
* a fresh `Session` loaded the row and changed one other field.

In each case the old guard saw "no previous status", concluded nothing was
being closed, and allowed the write. A settled attempt could therefore be
edited afterwards — which is the one thing an execution audit must not permit.

**The fix.** The guard no longer reasons about the caller's in-memory
bookkeeping. `_reject_invalid_close` reads the **persisted row** through the
flush connection — same transaction, before this row's UPDATE is emitted — and
requires all three of:

1. the stored status is `RUNNING`;
2. the pending status is a terminal state *for that table*;
3. no immutable column changed.

Attribute history is still consulted for (3) only, to see which columns the
caller actually set, which is what it can answer reliably: an unloaded column
cannot have been set. It is never used to decide whether the row may be
written.

**Result: PASS.** Cases A–H all covered, on SQLite (where the ORM guard is the
only enforcement) and again on PostgreSQL asserting `SettledAttemptError`
specifically, so a trigger answering first would be visible rather than
mistaken for success.

| | Case | Result |
|---|---|---|
| A | close `RUNNING` → terminal | accepted |
| B | terminal, `detail`-only edit | rejected |
| C | terminal, `finished_at` edit | rejected |
| D | terminal, `report_id` edit | rejected |
| E | expired status, then reopen | rejected |
| F | fresh `Session` mutation | rejected |
| G | `RUNNING` → `RUNNING` edit | rejected |
| H | second **identical** close | rejected |

### 23.2 P6S2-02 — an attempt could be created already finished

**The defect.** Nothing stopped a caller inserting a row that was already
`SUCCEEDED`. The CHECK constraints could not catch it: they see one row, and
such a row is internally consistent. But it is not a record of anything —
nothing claimed the job and nothing ran, and the audit would show a result the
system never produced.

**The fix.** `INSERT` is `RUNNING` only, with `finished_at` and `error_class`
null, enforced by `_reject_non_running_insert` in the ORM and by
`atlas_require_running_attempt()` as a `BEFORE INSERT` trigger on both attempt
tables. A terminal state is now *reached*, never *created*.

**Result: PASS** — refused through the ORM on SQLite, through the ORM on
PostgreSQL, and through direct SQL on PostgreSQL, for each of the three
terminal states on each table.

**Fixtures updated, not weakened.** The Step 2 test helpers used to construct
terminal attempts directly. They now start an attempt and perform the one
permitted close — `make_attempt` no longer takes a status at all, so the wrong
thing is not merely discouraged but unavailable. The CHECK-constraint tests
that genuinely need a terminal row to exist in order to test the *database*
now go through Core inserts on SQLite, stepping around the ORM to reach the
constraint underneath; on PostgreSQL the same constraints are reached through
the close instead, because the trigger answers first. No independent QA test
was modified.

### 23.3 P6S2-03 — the logical parents were only protected in the ORM

**The defect.** `scheduled_jobs` and `deliveries` were guarded by
`_reject_mutation` in the ORM and by nothing at all on the server. Every column
on those tables is identity: a changed `scheduled_for` or `config_identity`
makes `logical_job_key` describe a job that no longer exists while every
attempt still points at it, and the duplicate guard is then guarding nothing.

**The fix.** `atlas_reject_identity_mutation()`, a `BEFORE UPDATE OR DELETE`
trigger on both tables, refusing both outright. It is separate from the
lifecycle trigger and does nothing else — it creates no attempt, claims
nothing, allocates no retry, and never touches a child row, which is asserted
by counting rows across a refused UPDATE inside a savepoint.

**Result: PASS** — every identity-bearing field of both tables tested
individually through direct SQL, plus `DELETE` on each. The existing ORM
protection is unchanged.

### 23.4 Enforcement, in one place

| Layer | `scheduled_jobs`, `deliveries` | `job_attempts`, `delivery_attempts` |
|---|---|---|
| ORM, both engines | `_reject_mutation` — no UPDATE, no DELETE | `_reject_non_running_insert`, `_reject_invalid_close`, `_reject_attempt_delete` |
| PostgreSQL | `atlas_reject_identity_mutation()` | `atlas_require_running_attempt()` (INSERT), `atlas_reject_settled_attempt()` (UPDATE/DELETE) |
| SQLite | ORM only — no triggers; single-process, declared at startup | same |

All three functions are new, rather than reuses of Phase 3's
`atlas_reject_experiment_mutation()`, because the rules genuinely differ and
one name should mean one thing. All signal `restrict_violation`, so a caller
needs one exception class to hear that the schema refused to rewrite history.
The immutable set on an attempt is the complement of the closeable one, stated
identically in both layers: primary key, external attempt id, parent foreign
key, attempt number, correlation id, `started_at`.

### 23.5 Migration discipline

`dffa20836c26` was **amended in place**. It has not been accepted, is not
merged, and exists only on this branch, so there is no deployed database
carrying it and nothing to migrate *from*. Adding a second revision to patch
an unaccepted one would leave the repository permanently describing a schema
state that never legitimately existed. Its parent is unchanged
(`0afe4998f42d`) and it remains the only Phase 6 revision.

### 23.6 Documentation corrections

* **§9.3** no longer writes `terminal_status` and `attempts_made` back to
  `scheduled_jobs`. Those columns do not exist; the close is a single UPDATE
  of the attempt, which is also all the lifecycle permits.
* **§8.3** now states the lifecycle completely — INSERT/UPDATE/DELETE, the
  full table of refused operations, the immutable set, and which layer
  enforces what.
* **§14.1 `recipient_key`** no longer implies the schema proves recipient
  authorisation. The helper derives the fingerprint deterministically; the
  schema validates the *structural shape* only (`CHECK length = 64`). A
  constraint cannot know that a 64-character string came from the allowlist.
  Authorisation belongs to the delivery writer and adapter.
* **§16 `detail`** no longer implies redaction is a schema property. Step 2
  provides structured JSON storage; a container does not inspect its contents.
  Populating it from allow-listed structured fields, through the existing
  redaction rules, is an obligation on the runner and the adapter.

### 23.7 Remaining Step 2 limitations

Stated so they are not mistaken for things already done:

1. **SQLite has no server-side enforcement.** The ORM guards are the whole
   protection there, so a writer bypassing the models — raw SQL, another
   process, a migration script — is unconstrained. This is why single-process
   operation is declared at startup.
2. **`recipient_key` authorisation is not provable by the schema** (§23.6).
3. **`detail` redaction is not provable by the schema** (§23.6).
4. **`error_class` vocabulary is ORM-validated, not CHECK-constrained**, on
   purpose: §10's list grows with each later step, and a constraint would make
   every new failure mode a migration. The *shape* — a failure carries a code,
   a success does not — is enforced by the database.
5. **No concurrency is proven yet.** Claims, advisory locks and retry
   allocation are Steps 3–4. The unique constraints make a duplicate logical
   row impossible; nothing here has been tested under concurrent writers.
6. The `attempt` number is not proven gapless or monotonic by the schema —
   only unique per parent. The allocator is Step 4.

### 23.8 Two reviewer observation tests are now failing *by design*

The reviewer's `test_step2_independent.py` was run unchanged and is not
modified. Two of its cases record the **pre-remediation** behaviour as an
observation, and the remediation was explicitly required to remove that
behaviour, so they now fail. This is stated here rather than resolved,
because resolving it by editing an independent test would be the one thing
that must not happen.

| Case | What it asserts | Why it now fails |
|---|---|---|
| `test_running_detail_can_be_updated_without_closing_observation` | a `RUNNING` attempt's `detail` can be updated twice via direct SQL, leaving it `RUNNING` | the remediation was required to reject "`RUNNING` → `RUNNING`" and "detail-only update while `RUNNING`" |
| `test_structured_detail_has_no_schema_redaction` | sets `detail` on a `RUNNING` attempt through the ORM, then reads it back to show the schema does not redact | same rule — the write it uses is now refused before the storage claim can be demonstrated |

**The second observation is still true**, and §16 now says so in the
document's own voice: the schema provides structured JSON storage and cannot
prove its contents are redacted. Only the *mechanism* the test used to show it
is now forbidden; the same point is demonstrable by setting `detail` at insert
time, or as part of the one permitted close.

The conflict is genuine and not a matter of interpretation: the remediation
instruction lists "detail-only update while RUNNING" among the writes that
**must** be rejected, and an observation recorded before that instruction
cannot also hold. If the intended contract is instead that a `RUNNING` attempt
may accumulate progress in `detail`, that is a change to the lifecycle in §8.3
and needs to be decided explicitly — it is not something to infer from a
failing test.

### 23.9 Verification

Evidence: `reports/evidence/phase6_step2_remediation/` — a new directory. No
archived reviewer directory was written into; the archived matrices were run
from copies in a temporary path, and all **11,724** files under
`reports/evidence/phase5*` were verified byte-identical before and after
(`04_…`/`07_reviewer_evidence_after.sha256`).

| Check | Result |
|---|---|
| P6S2-01 cases A–H, ORM on SQLite | 22 passed |
| P6S2-01/02/03, ORM + direct SQL on PostgreSQL | 47 passed |
| Step 2 SQLite suite | **70 passed** |
| Step 2 PostgreSQL suite | **70 passed** |
| Full PostgreSQL integration suite | **177 passed, 1 skipped** (skip not counted as pass) |
| Project suite | **1350 passed, 0 failed** |
| Step 1 import boundary + Phase 5 acceptance | **85 passed**, unchanged |
| Migration tests | 3 passed |
| SQLite round-trip | upgrade → check → downgrade `0afe4998f42d` → upgrade → check → current `dffa20836c26` |
| PostgreSQL round-trip | same, Phase 1–5 rows seeded before the revision and verified after upgrade, downgrade and re-upgrade |
| `alembic check` | no new upgrade operations, at both ends |
| Ruff | All checks passed |
| `pip check` | No broken requirements found |
| Reviewer `test_step2_independent.py`, SQLite params, unchanged | 20 passed, 1 failed — the §23.8 observation test |

#### Not completed

**The archived Phase 5 matrix sweep against live PostgreSQL did not finish.**
`phase5` and `phase5_fix` contain no pytest cases; `phase5_acceptance` was
still running when the host's low-memory reaper stopped both the PostgreSQL
server and the runner, and the remaining eight matrices did not run. They were
not restarted, because the reaper's instruction is not to restart reaped work
unprompted and available memory was still ~2.5 GiB of 15.7 GiB.

**The reviewer's `test_step2_independent.py` PostgreSQL parameters were
therefore not run either** — only its SQLite half. The PostgreSQL behaviour it
covers is asserted by this project's own Step 2 PostgreSQL suite (70 passed),
including every P6S2-01/02/03 case through direct SQL, but that is this
project's test code, not the reviewer's, and the two are not interchangeable
as evidence.

Neither gap is evidence of a defect, and neither is a claim of a pass. Both
need a rerun on a host with memory to spare before Step 2 is accepted.

**Step 2 remediation complete and committed. Not merged. Step 3 not started.**

---

## 24. Phase 6 step 3 — advisory lock primitives

`app/scheduler/locks.py` is the first Phase 6 runtime module. It does one
thing: it stops two runners executing the same logical job at once. It claims
nothing, inserts nothing, allocates no attempt number, closes nothing and
reconciles nothing — those are Steps 4 onwards, and keeping them out is what
makes the lock testable on its own. No migration, no dependency, no Compose
change, no `/health` change.

### 24.1 The lock key

```
lock_key(logical_job_key) =
    int.from_bytes(sha256(logical_job_key.encode("utf-8")).digest()[:8],
                   byteorder="big", signed=True)
```

SHA-256 of the UTF-8 bytes; first 8 bytes; big-endian, two's-complement
signed. Every step is a property of the input alone — no `hash()`, no locale,
no process salt, no clock, no machine identity. Two runners in two processes
must agree on which lock to contend for, or they do not contend at all.

Asserted rather than assumed: fixed vectors are pinned; the key is recomputed
in a **fresh interpreter with a different `PYTHONHASHSEED`** and required to
match; the module's parse tree is checked for a `hash()` call, because the
module *discusses* `hash()` at length and a grep cannot tell an explanation
from a call. The sign matters — reading the same bytes unsigned would overflow
a `bigint` for half of all inputs, so both signs are asserted to occur.

### 24.2 The API

| Call | Meaning |
|---|---|
| `lock_key(logical_job_key) -> int` | pure derivation |
| `try_acquire_job_lock(connection, logical_job_key) -> LockHandle \| None` | `SELECT pg_try_advisory_lock(:key)`; `None` = another session owns this job |
| `release_job_lock(handle) -> bool` | `SELECT pg_advisory_unlock(:key)`; returns the server's confirmation |
| `job_lock(engine, logical_job_key, *, single_process_fallback=False)` | context manager owning a dedicated connection |

`LockHandle` carries the **connection that owns it**, which is what makes
ownership explicit: releasing another session's lock is not an expressible
call. Never blocking — `pg_try_advisory_lock`, never `pg_advisory_lock`. A
runner that cannot get the lock does not queue; the tick becomes `SKIPPED` /
`lock_not_acquired` and the next fire time comes round on its own.

### 24.3 Connection lifecycle

Dedicated connection, `AUTOCOMMIT`, released and closed in `finally` on every
path. **Autocommit is not a detail**: the lock must be held with no
transaction open, or the design has merely swapped one long-running
transaction for another — which is the thing §9.2 rejected
`pg_advisory_xact_lock` to avoid. Verified from a *second* connection via
`pg_stat_activity.state == 'idle'` and `txid_current_if_assigned() IS NULL`.

SQLAlchemy's `Connection.in_transaction()` is deliberately **not** asserted:
under `AUTOCOMMIT` it reports `True` because it describes SQLAlchemy's own
logical block, not a server transaction. The first draft asserted it, and the
test failed while the property under test was actually satisfied — the server
was idle. The question that matters is the server's, so the server is asked.

**A trap, named because it nearly bites.** Returning a pooled connection to
the pool does **not** end the PostgreSQL session, so it does **not** release a
session-level advisory lock; the lock would outlive the code that took it with
nothing left to release it. Every path unlocks explicitly, and an unconfirmed
unlock **invalidates** the connection rather than returning it — dropping the
DBAPI connection ends the session and the lock with it. A dropped connection
is cheaper than a leaked lock.

### 24.4 Reentrancy: refused, not counted

PostgreSQL advisory locks are session-reentrant — a second acquisition on one
session succeeds and requires a matching unlock. **The helper refuses it** and
raises `LockReentrancyError`. That counter is a liability in application code:
one exception unwinding one level of it leaves the lock held for the life of
the connection and nothing would notice. Refusing turns a silent leak into a
loud error where the mistake was made. Returning `None` would have been worse
than raising — `None` means *someone else holds this*, and saying that when
*you* hold it is a lie the caller would act on. The refusal is per key.

### 24.5 SQLite

`job_lock` **raises** `UnsupportedLockBackend` by default. A silent no-op is
the worst available outcome: two processes would each believe they were
serialised, both would run the same job, and the duplicated work would surface
far from its cause. `single_process_fallback=True` is the documented developer
path (§7.1) — an explicit declaration, not an emulation. The handle it yields
has `lock_key == 0` and no connection, and no real key derives 0, so it cannot
be mistaken for one that locked something.

### 24.6 Observability

`logical_job_key`, `lock_key`, `acquired`, `released` were added to
`SAFE_DIAGNOSTIC_FIELDS` in `app/errors.py`. This was **not** a free choice:
the existing Phase 1 test `test_every_field_the_application_logs_is_on_the_allow_list`
failed the moment the module logged them, which is the allow-list doing its
job. A logical job key is a SHA-256 over a job's identity, so it names a job
without disclosing its configuration; the configuration itself is never
logged, and neither is a payload or a credential.

### 24.7 Verification

| Check | Result |
|---|---|
| Lock unit tests | **22 passed** |
| Lock PostgreSQL integration (all 9 required cases) | **16 passed** |
| Step 1 import boundary + Phase 5 acceptance | **85 passed** |
| Accepted Step 2, SQLite | **70 passed** |
| Accepted Step 2, PostgreSQL | **70 passed** |
| Full PostgreSQL integration suite | **193 passed, 1 skipped** |
| Project suite | **1372 passed, 0 failed** |
| Ruff / `pip check` | clean / clean |

The one skip is `test_postgres.py:266`, which needs `ATLAS_PG_ALLOW_RESTART=1`
to restart the server; it is not counted as a pass.

Import boundary: `app.scheduler.locks` now exists and imports only
`app.observability`. No Phase 1–5 module reaches Phase 6 — asserted by the
Step 1 graph, which now has a real Phase 6 module to find rather than an empty
namespace.

### 24.8 A false regression, and how it was told apart from a real one

Partway through this step the PostgreSQL integration suites began failing with
varying counts on every run — 21/56, 33/47, 41/34, 44/35 passed/errored — with
`alembic_version already exists` after a reset that should have dropped it.

It would have been easy to read that as a Step 3 regression. It was not. The
accepted Step 2 commit `82612ff`, checked out into a **separate git worktree**
with none of this step's changes, failed identically; so did the Phase 1–4
PostgreSQL suites, which Phase 6 does not touch. That placed the fault outside
this step's code entirely, which is the part worth keeping.

**The cause was a second process of my own.** The Step 2 archived-matrix sweep
(§23.9) had been reported as stopped by the harness's low-memory reaper. The
reaper killed its *wrapper shell*; the `pytest` child survived as an orphan and
went on running for hours — visible afterwards as a 299 MB stray `python.exe`
and an `idle in transaction` backend. Those matrices run `alembic downgrade
base` and rebuild the schema between tests, against the same disposable
database every integration suite uses. Two processes resetting one schema
explains every symptom exactly: the varying counts, the "already exists" on a
table that had just been dropped, and the runs that took 1–6 hours instead of
five minutes.

Rebuilding the cluster (`destroy && init && start`) appeared to fix it, and I
first recorded that as the cause. That was wrong, and the sequencing is why:
the orphan finished at about the same moment. What the rebuild actually did
was terminate its connections. The honest cause is the concurrency, not a
damaged data directory.

Afterwards the accepted commit passed **70/70** unchanged, and everything in
§24.7 was run with nothing else touching the database.

Two things to carry forward. First, the method held: when a suite starts
failing in a way that looks like a regression, run the *accepted* commit in an
isolated worktree before changing anything — a varying failure count across
identical runs is not the signature of a logic defect. Second, a reaped
background job is not necessarily a stopped one; its children can outlive the
shell, and a stray writer on a shared test database is invisible until you
look for it.

**The §23.9 matrix results are therefore void.** The sweep did complete, but
every matrix ran against a database a second process was concurrently
resetting, so its failure counts measure the collision and not the code. They
are recorded in the Step 2 evidence file, marked invalid, and need a clean
rerun before they mean anything. They are not part of Step 3's acceptance.

**Step 3 complete and committed. Not merged. Step 4 not started.**

---

## 25. Phase 6 step 3 remediation — P6S3-01, P6S3-02, P6S3-03

Independent QA returned **FAIL** on `3f7d4a8`. Two of the three findings are
the same mistake seen from two sides: the module knew that a lock-owning
session must not be pooled, and enforced it only on the paths someone had
thought about.

### 25.1 The invariant, stated once

**A PostgreSQL session that may still own an advisory lock must never go back
into the connection pool.**

A session-level lock lives on the *session*. Returning a pooled connection does
not end the session, so a connection handed back while it might still hold a
lock takes the lock with it — invisibly, into some later unrelated piece of
work, where nothing will ever release it. `Connection.close()` is therefore not
a cleanup step here; it is a **hand-back**, and it is only safe once ownership
is known to be clean.

Two safe outcomes, and every path now reaches one:

| Ownership | Action |
|---|---|
| **confirmed clean** — nothing granted, or `pg_advisory_unlock` returned `true` | close normally, back to the pool |
| **uncertain** — anything else at all | `invalidate()`: drop the socket, end the session, release whatever it held |

"Uncertain" is deliberately broad because the cost is asymmetric. Discarding a
healthy connection costs one reconnection. Pooling a lock-owning one costs a
job that can never run again until the process restarts, with no error anywhere
near the cause.

### 25.2 P6S3-01 — the acquisition outcome was never established

**The defect.** Between PostgreSQL granting the lock and a `LockHandle`
existing there is a window: bookkeeping, then object construction. An exception
in that window left `handle is None`, so the cleanup concluded there was
nothing to release and closed the connection — handing a session that *did*
own a lock straight back to the pool.

**The fix.** `try_acquire_job_lock` settles the outcome explicitly and discards
the session on **any** `BaseException` raised before it is settled. A refused
acquisition is *not* uncertain — the server granted nothing — so a contended
tick still returns its connection to the pool rather than churning one per
tick.

**Result: PASS.** Proved by injecting a failure after `pg_try_advisory_lock`
has returned true, for `RuntimeError`, `KeyboardInterrupt` and `SystemExit`.

### 25.3 P6S3-02 — cleanup did not survive BaseException

**The defect.** Cleanup caught `Exception`. `KeyboardInterrupt` and
`SystemExit` do not derive from it, so they passed straight through to
`close()` — returning a session that *certainly* held a lock. Those two arrive
precisely when a process is being torn down, which is when an unreleased lock
matters most.

**The fix.** The session is discarded when the unlock returns `false`, raises
an `Exception`, or raises any other `BaseException`.

**Result: PASS**, for `RuntimeError`, `KeyboardInterrupt`, `SystemExit`, and
the already-correct `unlock == false` case.

### 25.4 Exception precedence

Two exceptions can be in flight — one from the body, one from cleanup — and
only one can propagate.

* **The body raised** → make the session safe, then re-raise the **body's**
  exception. The cleanup failure is attached with `add_note()` and logged.
  Letting cleanup win would replace *"the research job blew up"* with
  *"unlocking went wrong"* — true, useless, and the real cause gone from the
  traceback.
* **The body succeeded** → make the session safe, then re-raise the
  **cleanup** exception, including `KeyboardInterrupt` and `SystemExit` as
  themselves. Converting a `SystemExit` into a `RuntimeError` would stop an
  interpreter shutdown that was asked for.

"Safe first" is the invariant. Which exception surfaces is a reporting decision
taken after the lock is no longer at risk.

### 25.5 How the invalidation is proved

Not by an application boolean — a flag saying "this is unsafe" protects nothing
if the socket is open and the backend still holds the lock.

On a real `QueuePool` with `pool_size=1, max_overflow=0`. **Not `NullPool`**:
there every connection is closed for real, the bug cannot occur, and a green
run would mean nothing. A pool of exactly one makes reuse *observable*.

Every case asserts three independent things, because any one alone could pass
while the lock is still stranded:

1. a **contender on a separate engine acquires the key** — the server really
   released it;
2. the **next checkout has a different backend PID** — the suspect session was
   destroyed, not reused;
3. **`pg_locks` holds nothing** — nothing invisible remains.

A further test reads `pg_stat_activity` and requires the old backend PID to be
**gone**, not merely unused.

**The tests were checked against the old implementation**, which is the only
way to know they test anything: with `3f7d4a8`'s `locks.py` restored, **9 of
17 fail** — exactly the P6S3-01 and P6S3-02 cases. The `RuntimeError`-during-
unlock case passes on the old code too, because the old handler did catch
`Exception`; that it passes on both is correct, not a gap.

### 25.6 P6S3-03 — the fallback claimed too much

`LockHandle` now carries `backend` (`"postgresql"` |
`"sqlite_single_process_fallback"`) and `exclusion_guaranteed`, and
`describe()` reports both. The bare `acquired: True` field is gone — it was
identical in both cases, so a fallback log line read exactly like a real
acquisition.

**The `lock_key == 0` sentinel is withdrawn.** A SHA-derived signed int64 may
legitimately be zero; the old test asserting otherwise was unprovable — it held
for the sample tried and said nothing about the key not yet tried — and had a
real key ever been zero, a genuine lock would have been read as "no exclusion".
The fallback handle now carries the **real derived key**, for traceability, and
identity lives in `backend`.

**What `single_process_fallback=True` means**, in full (docs/phase-6.md §9.2):
no PostgreSQL advisory lock exists; no cross-process exclusion exists; **no
cross-thread or cross-task exclusion exists either** — it is not an in-process
mutex; and later scheduler code must serialise local execution itself if
concurrency is possible. That serialisation is not implemented in step 3. The
flag records a property of the deployment; it does not create one.

### 25.7 One independent test now fails by design

The reviewer's `test_lock_independent.py` was run **unchanged**: **199 passed,
2 skipped, 1 failed**.

The failure is `test_sqlite_default_rejects_and_opt_in_is_concurrently_a_noop`,
at `assert all(h['connection'] is None and h['key'] == 0 ...)`. It asserts the
sentinel this remediation was instructed to remove ("Do not use `lock_key == 0`
to identify fallback"). Everything else in that test — that SQLite rejects by
default, that the opt-in is a concurrent no-op, that the handle carries no
connection — still passes.

Two readings are available and it is your call, not mine:

* **as implemented** — the fallback carries the real derived key, so a log line
  correlates with the same job on a PostgreSQL deployment, and `0` means
  nothing anywhere;
* **the narrower reading** — keep storing `0` while identifying by `backend`,
  which also satisfies the instruction and keeps the independent test green.

One line from you settles it. I did not edit their test.

A second reviewer test, `test_ast_has_only_session_lock_sql_and_no_persistence_writes`,
*did* fail legitimately and is fixed: it asserts the module's two SQL strings
appear in order under an AST walk, and my restructuring had nested the
acquisition statement one level deeper, which reorders a breadth-first walk.
Both statements are now module-level constants (`ACQUIRE_SQL`, `RELEASE_SQL`),
which is better anyway — the complete set of SQL this module can issue is
readable in one place.

### 25.8 Unchanged, deliberately

Key derivation, `pg_try_advisory_lock` / `pg_advisory_unlock`, non-blocking
acquisition, the dedicated `AUTOCOMMIT` connection, wrong-owner behaviour,
process-death release, independent keys, persistence separation and the import
boundary are all untouched. Reentrancy is still **refused, not counted**, and a
test now proves the refusal issues no SQL — so one release still fully frees
the lock, and a refusal does not discard an otherwise healthy connection.

`SAFE_DIAGNOSTIC_FIELDS` gained `backend` and `exclusion_guaranteed`, which the
corrected metadata requires.

### 25.9 Verification

Fresh PostgreSQL **16.10** cluster, fresh databases, no stray `python` process
before or after. The archived matrices ran from copies; the reviewer's
directories are untouched (11,945 files hashed, nothing tracked modified).

| Check | Result |
|---|---|
| Focused pool safety (P6S3-01/02) | **17 passed** |
| Lock unit tests | **24 passed** |
| Lock PostgreSQL integration | **16 passed** |
| Step 1 import boundary + Phase 5 acceptance | **85 passed** |
| Accepted Step 2, SQLite | **70 passed** |
| Accepted Step 2, PostgreSQL | **70 passed** |
| Full PostgreSQL integration suite | **210 passed, 1 skipped** |
| Project suite | **1374 passed, 0 failed** |
| Reviewer `test_lock_independent.py`, unchanged | **199 passed, 2 skipped, 1 failed** (§25.7) |
| Ruff / `pip check` | clean / clean |

The one integration skip is `test_postgres.py:266`, which needs
`ATLAS_PG_ALLOW_RESTART=1`. Not counted as a pass.

#### The archived Phase 5 matrices — and the failures that are not ours

The sweep §23.9 left void was rerun on a quiet cluster and **completed**, in
five to eight minutes per matrix rather than the one-to-six hours the orphan
contention produced. Every matrix with tests returned the **same** shape:

```
phase5_acceptance        1 failed, 1087 passed,  9 skipped, 39 errors
phase5_reacceptance      1 failed, 1157 passed,  9 skipped, 39 errors
phase5_final_independent 1 failed, 1049 passed,  9 skipped, 39 errors
phase5_final_acceptance  1 failed, 1209 passed,  9 skipped, 39 errors
phase5_frozen_acceptance 1 failed, 1327 passed,  9 skipped, 39 errors
phase5_union_acceptance  1 failed, 1244 passed,  9 skipped, 39 errors
phase5_lineage_acceptance 1 failed, 1353 passed, 9 skipped, 39 errors
phase5_delta_acceptance  1 failed, 1353 passed,  9 skipped, 39 errors
phase5_independent                                          2 errors (collection)
phase5_fix / phase5                                         no tests
```

An error count that is *invariant* across matrices of different sizes is not
scattered breakage; it is one cause repeated in the test files they share.

**The 39 errors** are all at **setup**, all `[postgres]`-only, in
`test_phase2_review.py` (20), `test_zero_acceptance.py` (17) and
`test_decimal_zero.py` (2). Cause: those fixtures clean up with `DELETE FROM
simulated_trades` / `experiments`, and the **Phase 3 append-only trigger**
(migration `687b325adec0`) refuses it — *"table simulated_trades is
append-only"*. They appear only when PostgreSQL is available, which is why the
earlier PG-less runs showed 2 errors rather than 39.

**The 1 failure** is
`test_final_acceptance_boundaries.py::test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`
— `TypeError: Object of type Decimal is not JSON serializable`.

**Neither is attributable to step 3.** The application code these matrices
exercise — `app/database`, `app/collectors`, `app/backtest`, `app/evaluation`,
`app/research`, `app/strategies`, `app/tracking` — is **byte-identical to the
accepted Step 2 baseline `82612ff`**; `git diff --stat` over those paths is
empty. This commit's only application changes are `app/scheduler/locks.py`,
which no Phase 1–5 module imports (enforced by the Step 1 boundary test), and
four strings added to a frozenset in `app/errors.py`. Neither can produce a
`RestrictViolation` on `simulated_trades`.

They are therefore classified **separately as pre-existing**, exactly as the
previous independent review classified the known-stale Step 2 tests, and are
**not counted as PASS**. They are a real standing item for whoever owns those
Phase 2 fixtures — the fixtures contradict a Phase 3 guarantee that has been
accepted since Phase 3 — but they are not a Phase 6 defect and were not
touched here.

### 25.10 Remaining step 3 limitations

1. **SQLite has no exclusion at all** (§25.6), and the in-process
   serialisation that a SQLite deployment would need is not implemented.
2. **Collision risk is the ordinary 64-bit one.** Two distinct logical job
   keys can in principle map to one lock key, which would serialise two
   unrelated jobs. Not mitigated, because the mitigation (a wider key) is not
   available: `pg_try_advisory_lock` takes a bigint.
3. **The lock protects nothing by itself.** Nothing yet *uses* it — no claim,
   no attempt row, no runner. A lock around no work is Step 4's job to make
   meaningful.
4. **`invalidate()` is the only enforcement mechanism.** If SQLAlchemy failed
   to drop the socket *and* logging failed, a lock could still be stranded;
   the code logs that case and cannot do more from inside the failing process.
   An external `pg_terminate_backend` sweep is not implemented and would need
   a second connection to be useful.
5. **Nothing is proven under real concurrent load.** Every contention case
   here is two connections, or one killed process, arranged deliberately.

**Step 3 remediation complete and committed. Not merged. Step 4 not started.**

---

## 26. Phase 6 step 3 final remediation — P6S3-R01

Independent QA returned **FAIL** on `83fa731` with exactly one defect left, and
it is the interesting one: the previous fix closed the window *inside* the
acquisition helper and left the window *between the two frames*.

### 26.1 The defect

`try_acquire_job_lock` settled its outcome and discarded the session on any
`BaseException` before settlement. That is correct as far as it goes. But the
helper can finish — its own `finally` having decided everything is fine — and
be interrupted **on its way out**, after the `return` is reached and before
`job_lock` binds `handle`.

At that instant:

* PostgreSQL owns the lock;
* the helper has returned, so its safety net is gone;
* the caller has no handle, and has not yet installed cleanup;
* the caller's `finally: connection.close()` runs — and pools the owner.

No exception handler in either function reaches it, because the gap is not
inside either function. This is why the instruction was explicit that another
narrow `try` around `settled = True` would not do.

### 26.2 The fix: ownership is recorded, not inferred

Ownership state now lives in the scope that owns the **connection**, and the
acquirer writes into it before returning.

```python
class _Outcome(StrEnum):
    NOT_ATTEMPTED  # nothing sent - nothing can have been granted
    IN_FLIGHT      # sent, answer not recorded here yet - unknowable
    REFUSED        # server said false - it granted nothing
    GRANTED        # server said true - this session owns it
    RELEASED       # pg_advisory_unlock said true - ownership is over
```

`job_lock` creates an `_Ownership` record **before opening the connection** —
so there is never a connection in hand without a record describing what the
server holds on it — and passes it down. The acquirer marks `IN_FLIGHT`
immediately *before* the statement goes out, and `GRANTED` the instant the
server answers true and *before* any bookkeeping or object construction. Each
transition is a single attribute assignment, which the interpreter cannot be
interrupted part-way through.

`safe_to_pool` is `outcome in {NOT_ATTEMPTED, REFUSED, RELEASED}`. Everything
else — including every state we are merely unsure of — ends the session:

```python
finally:
    if not record.safe_to_pool:
        _discard_session(connection, reason=...)
    connection.close()
```

**The acquisition call sits outside the body's `try`.** If it is interrupted,
in the helper or in the handoff, control goes straight to that outer `finally`.
No release is attempted: the body never ran, the caller never received the
handle, and issuing further statements on a connection whose control flow was
just interrupted is not a way to become more certain about it.

**A handle is never evidence.** Cleanup is driven by the record and releases by
`record.lock_key`. `if handle is None: close()` was the original inference that
produced this whole family of defects, and a test now asserts `job_lock`
contains no `handle is/is not None` comparison at all.

**Contention stays cheap.** A conclusive `false` means nothing was granted, so
the connection is provably clean and returns to the pool. Invalidating on every
overlap would cost a reconnection in the normal case rather than the
exceptional one; a test acquires the key elsewhere and runs three contended
ticks, asserting the backend PID never changes.

### 26.3 Results

**P6S3-R01 — PASS.** The mandated independent test
`test_interruption_at_settled_handle_handoff_cannot_pool_owner` was run
**unchanged** and passes. It was also run against `83fa731`, where it
**fails** — which is what makes the pass mean something.

Seven boundary cases were added, injecting a `KeyboardInterrupt` by line
tracing (a monkeypatch cannot target a moment *between* two statements):

| Boundary | Recorded state | Outcome |
|---|---|---|
| before the statement is sent | `NOT_ATTEMPTED` | poolable — nothing was granted |
| after SQL executes, before the result is read | `IN_FLIGHT` | invalidated |
| during result processing | `IN_FLIGHT` | invalidated |
| at `mark_granted`, before bookkeeping | `GRANTED` | invalidated |
| during `LockHandle` construction | `GRANTED` | invalidated |
| after handle construction | `GRANTED` | invalidated |
| at `return handle` — **the handoff** | `GRANTED` | invalidated |

Each asserts the original exception propagates, the body never runs, a
contender on a separate engine acquires the key, the next checkout has a
different backend PID, the old PID is absent from `pg_stat_activity`,
`pg_locks` retains nothing, and `pool.checkedout()` is zero.

Run against `83fa731`, the `return handle` case and the no-handle-inference
check both fail; `mark_granted` and `record.handle` cannot run there at all,
since those lines do not exist.

**P6S3-01 — still closed.** The after-SQL and handle-construction cases pass,
now via the record rather than the helper's local flag.

**P6S3-02 — still closed.** `RuntimeError`, `KeyboardInterrupt`, `SystemExit`
during unlock and `unlock == false` all invalidate; the contender acquires, the
old PID disappears, `pg_locks` is empty.

**Exception precedence — unchanged.** Body error stays primary with the cleanup
failure attached via `add_note()`; a cleanup `BaseException` after a successful
body propagates as itself.

**P6S3-03 — unchanged.** `backend` and `exclusion_guaranteed` are intact and
the fallback still carries the real derived key. The zero sentinel is **not**
restored.

### 26.4 Preserved

Key derivation, `pg_try_advisory_lock` / `pg_advisory_unlock`, session-level
semantics, `AUTOCOMMIT`, wrong-owner behaviour, process-death release,
reentrancy refusal, independent keys, persistence separation, the import
boundary and diagnostic redaction are all untouched. `try_acquire_job_lock`
keeps its public signature; `record` is a keyword-only addition, and called
without one the function keeps its older contract.

### 26.5 Classified separately — not converted to PASS

| Item | Status |
|---|---|
| Reviewer SQLite zero-sentinel assertion (`test_lock_independent.py:264`) | raw **FAIL**, stale against the §10 contract that removed the sentinel |
| Accepted Step 2 stale detail tests | raw **FAIL**, as the previous review classified them |
| Phase 2 immutable-fixture errors (39 per matrix) | raw **ERROR**, pre-existing; fixtures `DELETE FROM simulated_trades`, refused by the Phase 3 append-only trigger |
| Raw `Decimal` JSON diagnostic | raw **FAIL**, pre-existing Phase 2 boundary test |

None is attributable to Phase 6: the Phase 1–5 code these exercise is
byte-identical to the accepted Step 2 baseline `82612ff`.

### 26.6 Verification

Fresh PostgreSQL 16.10, fresh databases, no stray processes before or after.
Archived matrices run from copies; reviewer directories untouched.

| Check | Result |
|---|---|
| Handoff + pool safety (P6S3-R01) | **25 passed** |
| Lock unit tests | **24 passed** |
| Lock PostgreSQL integration | **16 passed** |
| Reviewer `test_lock_remediation.py`, unchanged | **24 passed** (includes the mandated handoff test) |
| Reviewer `test_lock_independent.py`, unchanged | **51 passed, 1 failed** — the stale zero-sentinel assertion (§26.5) |
| Step 1 import boundary + Phase 5 acceptance | **85 passed** |
| Accepted Step 2, SQLite / PostgreSQL | **70 / 70 passed** |
| Full PostgreSQL integration suite | **218 passed, 1 skipped** |
| Project suite | **1374 passed, 0 failed** |
| Ruff / `pip check` | clean / clean |

The one integration skip is `test_postgres.py:266` (needs
`ATLAS_PG_ALLOW_RESTART=1`). Not counted as a pass.

**Phase 5 archived sweep: all 9 matrices completed, and every count is
identical to the sweep at `83fa731`.** Compared mechanically rather than by
eye: 9,779 passed, 8 failed, 314 errors, 72 skipped, with no matrix moving in
any column. **No new failure was introduced.** The 8 failures and 314 errors
are the historical set classified in §26.5 — 39 setup errors per matrix from
Phase 2 fixtures colliding with the Phase 3 append-only trigger, 2 collection
errors in `phase5_independent`, and one raw-`Decimal` JSON diagnostic per
matrix — none attributable to Phase 6, and none converted to PASS.

**Step 3 final remediation complete and committed. Not merged. Step 4 not
started.**

---

## 27. Phase 6 step 3 helper safety — P6S3-F01

Independent QA returned **FAIL** on `4eece4d` with one defect left, and it is
the same family again, one layer down: the previous fix made `job_lock` safe
and left the **public helper** unsafe when called on its own.

### 27.1 The defect

`§26` moved ownership into an `_Ownership` record so that `job_lock` could see
a granted lock even when `handle` was never bound. The helper's own cleanup was
then narrowed on purpose — it invalidated on `IN_FLIGHT` only, and left
`GRANTED` to `job_lock`, precisely so that two layers would not tear down the
same connection independently.

That reasoning holds when a record is supplied. It does not hold for

```python
try_acquire_job_lock(connection, logical_job_key)
```

where the helper makes its own record and nobody upstream is watching it. If
`LockHandle` construction fails there, the state is `GRANTED`: PostgreSQL is
holding the lock, the caller gets an exception and a live connection, and
closing it returns the owner to `QueuePool`. The reviewer's test makes the
point sharply by asserting inside the patched constructor that the lock *is*
held at the moment of failure — so this is not a hypothetical state.

### 27.2 The fix: make responsibility explicit, and exclusive

```python
helper_owns_cleanup = record is None
record = _Ownership() if record is None else record
```

| Call | Responsibility |
|---|---|
| record supplied (`job_lock`) | the caller sees every outcome and acts; the helper never invalidates |
| no record (plain public call) | the helper is responsible until a handle is returned |

For a helper-owned record, any **exceptional** exit while the record is not
`safe_to_pool` — `IN_FLIGHT` or `GRANTED` — destroys the session before the
exception escapes. `REFUSED` returns to the pool in both modes: the server
granted nothing, and a scheduler whose *normal* case is contention must not pay
a reconnection for it.

### 27.3 Why there is no flag, and no new gap

The obvious implementation is the one the instruction explicitly forbids:

```python
transferred = True
return handle          # an interruption here reads as "all finished"
```

That is the shape of P6S3-R01, and putting it back one layer down would have
reproduced the bug while appearing to fix it.

The cleanup is therefore driven by the **exception state**, not by a boolean:

```python
except BaseException:
    if helper_owns_cleanup and not record.safe_to_pool:
        _discard_session(connection, reason=...)
    raise
```

An `except` clause runs if and only if control left the block abnormally —
whatever line that happened on, including the `return` itself. There is no
instant between "decide it is safe" and "leave", because the decision is not
made in advance. `settled` survives only as a diagnostic: it distinguishes
"interrupted before the outcome was known" from "interrupted after", which is
useful in a log line and is used for nothing else.

**A normal return transfers responsibility**, and the remaining window belongs
to the signature rather than to this code: a returned value is the caller's
from the instant the frame pops, and an interruption between that instant and
the caller binding it would strand the lock. Nothing inside the helper can
cover a window outside it. `job_lock` exists to close it, and §9.2 now says so
in the helper's own docstring.

### 27.4 Results

**P6S3-F01 — PASS.** The reviewer's
`test_direct_helper_constructor_failure_diagnostic` was run **unchanged** and
passes for `RuntimeError`, `KeyboardInterrupt` and `SystemExit`. Run against
`4eece4d` all three **fail**, which is what makes the pass mean something.

Six direct-helper boundaries were added, injecting `KeyboardInterrupt` by line
tracing, plus the three constructor-failure classes:

| Boundary (direct call) | Record state | Outcome |
|---|---|---|
| after SQL / during result processing | `IN_FLIGHT` | invalidated |
| before `mark_granted` | `IN_FLIGHT` | invalidated |
| after `mark_granted` | `GRANTED` | invalidated |
| during `LockHandle` construction | `GRANTED` | invalidated |
| after handle construction | `GRANTED` | invalidated |
| immediately before the return | `GRANTED` | invalidated |
| confirmed refusal | `REFUSED` | pooled, PID unchanged over three ticks |
| handle returned normally | caller's | pooled after a confirmed release |

Each asserts the original exception propagates, a contender on a separate
engine acquires the key, the next checkout has a different backend PID, the old
PID is absent from `pg_stat_activity`, `pg_locks` retains nothing, and
`pool.checkedout()` is zero.

Against `4eece4d`, seven of these fail — the three constructor classes and the
four boundaries at or after `mark_granted`. The two `IN_FLIGHT` boundaries pass
on both, correctly: the old helper already covered that state.

**No double teardown.** A test replaces `_discard_session` with a counter and
requires exactly **one** call for a failure inside `job_lock`. Two independent
teardowns of one connection is the kind of thing that works until it races.

**P6S3-R01, P6S3-02, P6S3-03 — unchanged and green.** The handoff test, the
acquisition-uncertainty cases, `RuntimeError`/`KeyboardInterrupt`/`SystemExit`
during unlock, `unlock == false`, body-error precedence, reentrancy refusal,
wrong-owner behaviour, process death, independent keys, and the SQLite
fallback metadata with its real derived key all still pass. The zero sentinel
is **not** restored.

### 27.5 Classified separately — not converted to PASS

Unchanged from §26.5: the reviewer's SQLite zero-sentinel assertion
(`test_lock_independent.py:264`), the accepted Step 2 stale detail tests, the
39 Phase 2 immutable-fixture setup errors per matrix, and the raw `Decimal`
JSON diagnostic. None is attributable to Phase 6; the Phase 1–5 code they
exercise is byte-identical to the accepted Step 2 baseline `82612ff`.

### 27.6 Verification

Fresh PostgreSQL 16.10, fresh databases, matrices run from copies, reviewer
directories untouched.

| Check | Result |
|---|---|
| Pool safety incl. direct helper | **37 passed** |
| Lock unit tests | **24 passed** |
| Lock PostgreSQL integration | **16 passed** |
| Reviewer ownership/lock suites, unchanged | **90 passed, 1 failed** — the stale zero-sentinel only |
| Step 1 import boundary + Phase 5 acceptance | **85 passed** |
| Accepted Step 2, SQLite / PostgreSQL | **70 / 70 passed** |
| Full PostgreSQL integration suite | **230 passed, 1 skipped** |
| Project suite | **1374 passed, 0 failed** |
| Ruff / `pip check` | clean / clean |

The one integration skip is `test_postgres.py:266` (needs
`ATLAS_PG_ALLOW_RESTART=1`). Not counted as a pass.

**Phase 5 archived sweep: 9 of 9 matrices, every count identical to the sweep
at `4eece4d`** — compared mechanically, not by eye. 9,779 passed, 8 failed,
314 errors, 72 skipped, with no matrix moving in any column and **no new
failure or error signature**. The failures and errors are the historical set
classified in §27.5, none attributable to Phase 6 and none converted to PASS.

**Step 3 helper-safety remediation complete and committed. Not merged. Step 4
not started.**

---

## 28. Phase 6 step 4 — atomic claim and attempt allocation

`app/scheduler/claims.py`, the second Phase 6 runtime module. Two operations
and nothing else: the row that says *this unit of work exists*, and the row
that says *an execution of it has begun*. No runner, no execution, no retry
orchestration, no reconciliation, no policy gate, no jobs, no scheduler
service. No migration was needed — Step 2's schema already carries everything.

### 28.1 The claim is the INSERT

```sql
INSERT INTO scheduled_jobs (...) VALUES (...)
     ON CONFLICT (logical_job_key) DO NOTHING
  RETURNING id
```

A `SELECT` followed by an `INSERT` is not a claim; it is a guess with a race in
the middle, and under two concurrent runners it produces either a duplicate row
or an unexplained integrity error. The duplicate guard is Step 2's unique
constraint, and the operation that consults it is one statement.

| `ClaimOutcome` | Meaning |
|---|---|
| `CREATED` | this process inserted the row |
| `ALREADY_EXISTS` | it was already there — normal, and expected for a retry |
| `LOCK_NOT_ACQUIRED` | the lock was contended; nothing read, nothing written |

`ClaimResult` carries the outcome, the persisted `ScheduledJob` (`None` only
for contention), the derived `logical_job_key` and `config_identity`.

**A defect the tests caught, worth recording.** The first implementation read
`result.rowcount == 1` to decide whether the insert happened. That is correct
on SQLite and **always false on PostgreSQL** — psycopg3 reports `-1` for this
statement. Every claim would have reported `ALREADY_EXISTS`, including the one
that created the row: the data correct and the outcome a lie, with the unit
suite green throughout. The PostgreSQL concurrency tests failed on it
immediately, which is the argument for having them. `RETURNING` yields one row
when the insert happened and none when the conflict clause swallowed it, on
both engines and without ambiguity.

### 28.2 Identity is derived, never accepted

The caller supplies what the job *is* — type, fire time, configuration — and
the claim layer computes `config_identity` and `logical_job_key` with the Step
2 functions. There is no parameter for a key, asserted on the signature.
Accepting one would let two callers who disagree about canonicalisation claim
"the same" job under different keys, and the constraint would never notice.

A stored row bearing our key is checked against the identity it should
describe; a mismatch raises `ClaimIdentityMismatch`. That should be impossible,
which is why it is checked: it means the row is corrupt or SHA-256 collided,
and either way treating it as the same job would run our work against someone
else's record. This is **distinct** from the 64-bit advisory *lock* key, which
is a truncation of the same hash and may collide at the ordinary 64-bit rate —
a lock collision only costs two unrelated jobs some serialisation.
`logical_job_key` remains the authoritative identity.

### 28.3 Lock ownership: the caller holds it

The helper never acquires the lock, and this is forced rather than chosen. The
lock must outlive the claim transaction because it protects the *execution*
that follows the commit, and Step 3's context manager releases on exit;
acquiring internally would also push the runner into a nested acquisition,
which Step 3 refuses outright. One ownership model, stated in the docstring.

The caller passes its `LockHandle`, which makes the evidence checkable: the
handle names the job it was taken for, the claim derives the key independently,
and the two are compared. **Locking job A while claiming job B is not
expressible** — it raises `LockNotHeldError`. The same check guards attempt
allocation.

`lock=None` means contention. Nothing is read or written — **not even a
`SKIPPED` attempt**, because no execution was attempted and a row saying "we
skipped" would be a claim about work nobody reached. What a runner does with
that answer is Step 5's business.

### 28.4 Attempt allocation

`create_next_attempt(session, scheduled_job, *, correlation_id, started_at,
lock) -> JobAttempt`. Always inserted `RUNNING`, with no `finished_at` and no
`error_class` — Step 2's ORM guard and PostgreSQL trigger refuse anything else.

The number is `MAX(attempt) + 1` taken under the caller's lock, with the unique
constraint on `(scheduled_job_fk, attempt)` as the backstop. The lock is the
mechanism; the constraint is what makes a broken lock discipline fail loudly
instead of silently duplicating, and it is deliberately **not** caught and
retried — a concurrent allocation means the lock was not held, and papering
over that would hide the defect worth seeing.

The caller cannot choose the number, asserted on the signature: an attempt
number is a position in this job's history, and a caller that could pick one
could overwrite history or leave a hole in it.

**Numbering semantics.** 1-based; increasing per parent; unique per parent; not
globally unique. A rolled-back allocation commits nothing and so leaves no
committed gap — but the contract does **not** promise a mathematically gapless
history, because nothing in the schema enforces one and a future path that
commits an attempt and later excludes it would create a real gap. No per-job
sequence was added; none is needed.

Allocating attempt 2 proves only that another execution *can* be recorded. It
is not a retry policy (§10 of the instruction): no backoff, no retryable-error
classification, no attempt limit.

### 28.5 Transaction boundary

```
acquire job lock (dedicated connection, held across all of this)
  └─ BEGIN
       claim scheduled job
       allocate RUNNING attempt
     COMMIT                       ← short
  └─ execution would begin here (step 5), no transaction open
release
```

Neither helper commits — asserted against their parse trees — so the caller
owns one transaction and the claim and its first attempt land together or not
at all. The lock rides a different connection from the session (asserted by
comparing backend PIDs), so the session's commit and close cannot end the
session that holds the lock. A test reads `pg_stat_activity` after the commit
and requires the lock connection to be `idle`.

### 28.6 Results

**Concurrency, on a real server with genuinely concurrent workers** — threads
lined up on a barrier so they contend rather than finish in sequence, and a
separate OS process where durability across a death is the point:

| Case | Result |
|---|---|
| 2 concurrent claims, same key | **one** `scheduled_jobs` row; exactly one `CREATED` |
| 10 concurrent claims, same key | **one** row; exactly one `CREATED` |
| 4 different logical keys at once | 4 rows, all `CREATED` — no cross-serialisation |
| 5 concurrent allocators, same job | attempt numbers `1..5`, no duplicates |
| contender that cannot lock | `LOCK_NOT_ACQUIRED`; **zero** rows in both tables |
| process killed **after** commit | claim + `RUNNING` attempt durable |
| process killed **before** commit | nothing committed; job unclaimed |

**Failure atomicity:** a rollback after a new claim removes both rows; a failed
allocation against an already-committed job leaves the parent alone and writes
no partial attempt; a duplicate attempt number is refused by the database.

**No parent mutation:** re-claiming compares `scheduled_job_id` and
`created_at` before and after and requires them identical, and the parent has
no column that could hold execution state.

### 28.7 Regression

| Check | Result |
|---|---|
| Step 4 unit | **24 passed** |
| Step 4 PostgreSQL concurrency | **17 passed** |
| Step 3 locks (unit + pool safety + PostgreSQL) | **77 passed** |
| Step 1 import boundary + Phase 5 acceptance | **85 passed** |
| Accepted Step 2, SQLite / PostgreSQL | **70 / 70 passed** |
| Full PostgreSQL integration suite | **247 passed, 1 skipped** |
| Project suite | **1398 passed, 0 failed** |
| Ruff / `pip check` | clean / clean |
| Migrations, dependencies | unchanged — `git diff --stat` empty |

The one skip is `test_postgres.py:266` (needs `ATLAS_PG_ALLOW_RESTART=1`). Not
counted as a pass.

**Import boundary:** `app.scheduler.claims` depends on `app.database.models`,
`app.database.identity`, `app.database.base`, `app.observability` and
`app.scheduler.locks` — nothing else, and no Phase 1–5 module reaches it.

### 28.8 Remaining limitations

1. **Nothing runs yet.** A claimed job with a `RUNNING` attempt is exactly
   where Step 4 stops; the attempt will sit `RUNNING` until Step 5 closes it,
   and reconciling a stale one is a later step still.
2. **SQLite proves the contract, not the concurrency.** The fallback remains
   single-process; no cross-process guarantee is claimed there.
3. **The lock discipline is a contract, not an enforcement.** The handle proves
   *a* lock was taken for *this* job, not that it is still held at the moment
   of the INSERT. A caller that released early would pass the check; the unique
   constraints are what still hold in that case.
4. **Gaps are possible in principle** (§28.4).
5. **No retry policy, no backoff, no attempt limit** — deliberately.

**Phase 5 archived sweep: 9 of 9 matrices, every count identical to the sweep
at `0302b6f`** — compared mechanically, not by eye. 9,779 passed, 8 failed,
314 errors, 72 skipped, no matrix moving in any column, **no new failure or
error signature**. The failures and errors are the historical classified set
(Phase 2 fixtures colliding with the Phase 3 append-only trigger, two
collection errors, one raw-`Decimal` JSON diagnostic), none attributable to
Phase 6 and none converted to PASS.

**Step 4 complete and committed. Not merged. Step 5 not started.**

---

## 29. Phase 6 step 5 — the runner lifecycle

`app/scheduler/runner.py`, the third Phase 6 runtime module. Scope, taken from
the approved implementation order item 5: *"the §9.3 lifecycle, including the
'no transaction spans execution' test — still with no real jobs."*

One function that orders the accepted primitives, plus a narrow `close_attempt`
helper. No scheduling, no APScheduler, no policy gate, no reconciliation, no
retry policy, no real jobs, no formatter, no delivery, no `/health`. No
migration.

### 29.1 A contract correction: contention persists nothing

**§9.3 and §10.6 were wrong, and this step corrects them.** Both said a
contended lock produces a `SKIPPED` attempt with `lock_not_acquired`.

That is **not implementable**. An attempt needs a `scheduled_jobs` parent; a
parent needs a claim; a claim needs the lock that was just refused. Claiming
without the lock would break Step 4's precondition and race in exactly the
place the lock exists to prevent racing.

It is also the wrong record. A `SKIPPED` attempt asserts that an execution
began and declined to do its work. Under contention nothing began — another
runner is already doing it.

So the runner returns `RunOutcome.NOT_RUN` and writes nothing: no job row, no
attempt, no `SKIPPED` row. Accepted Step 4 already behaved this way (§9.5), so
this aligns the text with the code rather than changing behaviour. §12's
guarantee that a *job-level* skip is persisted and observable is untouched —
that is about a job deciding not to work, which is a different thing from a
job that never started.

### 29.2 Public API

```python
run_scheduled_job(*, engine, session_factory, job_type, scheduled_for,
                  config, work, correlation_id=None, now=utcnow) -> RunReport

close_attempt(session, attempt, *, status, finished_at,
              error_class=None, detail=None, report_id=None) -> JobAttempt
```

`work` is a `JobCallable`: it receives a `JobContext` and returns a
`JobResult`, or raises.

| Type | Shape |
|---|---|
| `RunOutcome` | `SUCCEEDED` \| `SKIPPED` \| `FAILED` \| `NOT_RUN` |
| `RunReport` | outcome, `logical_job_key`, `correlation_id`, `scheduled_job_id`, `attempt`, `claim_outcome`, `error_class`, `.ran` |
| `JobResult` | `.succeeded(detail=, report_id=)` / `.skipped(error_class, detail=)` |
| `JobContext` | `job_type`, `scheduled_for`, `logical_job_key`, `scheduled_job_id`, `attempt`, `correlation_id`, `config` |
| `JobFailure` | raised by a callback to choose its own `error_class` |
| `AttemptNotClosed` | persistence of the terminal state failed |

**`FAILED` is deliberately not constructible as a return value.** It is what
happens when a callback raises. Making it returnable would turn "it went
wrong" into an easy default and let classification drift toward whatever was
convenient at the call site.

### 29.3 Lock lifetime and transaction boundaries

```
acquire lock (dedicated connection, held for the WHOLE lifecycle)
  ├─ BEGIN  claim + allocate RUNNING  COMMIT   ← short
  ├─ run the callback                          ← NO transaction open
  ├─ BEGIN  close the attempt once    COMMIT   ← short
  └─ release
```

The runner owns the lock — unlike the claim layer, which requires its caller
to hold it — because the runner *is* that caller. It acquires once, passes the
handle down to Step 4's helpers, and releases on every path.

**Two sessions, not one reused.** The claim session is committed *and closed*
before the callback; a second is opened afterwards. Work can take minutes, and
a transaction held across it pins a connection and blocks vacuum — the same
objection §9.2 raised against transaction-scoped locks. Verified from the
server's side: while the callback runs, no backend on the database is
`idle in transaction`, and the advisory lock is still held.

### 29.4 Terminal semantics

| Callback does | Stored |
|---|---|
| returns `JobResult.succeeded()` | `SUCCEEDED`, `finished_at`, redacted `detail`, optional `report_id` |
| returns `JobResult.skipped(cls)` | `SKIPPED`, `finished_at`, `error_class` — terminal, and **no further attempt** |
| raises `JobFailure(cls)` | `FAILED`, `finished_at`, that class |
| raises any other `Exception` | `FAILED`, `unhandled_error` |
| raises `KeyboardInterrupt` / `SystemExit` | `FAILED`, `interrupted`, then **re-raised** |
| returns the wrong type | `FAILED`, `unhandled_error` |

`unhandled_error` is new to `JobErrorClass`. Step 5 is the first step that can
*have* an unclassified failure: the CHECK constraint requires a code on every
`FAILED` attempt, and inventing a specific cause for an exception nobody
anticipated would be a worse lie than admitting the class is unknown. No
migration — §8.2 keeps this vocabulary in the ORM precisely so it can grow.

### 29.5 Exception precedence

1. A callback `Exception` → recorded `FAILED`, **returned**. A failed job is
   an ordinary outcome for a scheduler; raising would force every future
   caller to wrap the runner to learn what the return value already says.
2. A callback `BaseException` that is not an `Exception` → recorded, then
   **re-raised**. Recording first means the attempt is not silently lost;
   re-raising means a shutdown that was asked for still happens. Converting it
   into a return value would stop an interpreter that is trying to exit.
3. If *closing* fails → `AttemptNotClosed` propagates, chained from the
   callback error when there was one. Never swallowed: a caller told "FAILED
   was recorded" when nothing was written would trust a record that does not
   exist. The attempt is left `RUNNING` and durable.

### 29.6 Detail is redacted by the writer

§16 says the schema cannot prove what is in a JSON column, so `safe_detail` is
the only path in: `redact_value` removes anything under a sensitive key,
`to_safe_json_value` reduces the rest to what JSON can hold, and a 32-key cap
keeps a diagnostic from becoming a payload. It is not configurable — a caller
that could opt out would, on the day it was inconvenient.

A raised exception's **type name only** is stored. `str(exc)` is excluded: an
exception message is exactly how a connection string reaches durable storage,
and `job_attempts` is append-only, so nothing could remove it afterwards. A
test raises `RuntimeError("postgresql://user:hunter2@host/db exploded")` and
asserts the stored detail is `{"error_type": "RuntimeError"}`.

### 29.7 Crash boundaries

| Boundary | Committed state |
|---|---|
| killed before the claim commit | **nothing** — the job is unclaimed |
| killed during the work | `scheduled_jobs` row + attempt 1 **`RUNNING`**, durable |
| killed after the terminal commit | the terminal state, durable |

The claim is committed *before* the work for exactly this reason: a crash
leaves evidence that the work began. Step 5 does **not** close that row —
reconciling a stale `RUNNING` attempt is step 7 — so it is left visible rather
than tidied away.

Two further properties tested: a crashed runner's **lock does not outlive it**
(the session dies, PostgreSQL releases it), and a stale `RUNNING` attempt
**does not wedge the job** — a later run allocates attempt 2 and completes it,
with attempt 1 left untouched. A retry is always a new row.

### 29.8 Concurrency

Two runners cannot execute the same logical job at once: the first blocks
inside its callback until the second has tried and given up, so the test
measures overlap rather than sequence. The second returns `NOT_RUN`, and only
one attempt exists.

### 29.9 Security

Logged: `logical_job_key`, `scheduled_job_id`, `job_type`, `attempt`,
`correlation_id`, `claim_outcome`, `error_class` — all on
`SAFE_DIAGNOSTIC_FIELDS`. The job's `config` travels to the callback, which
needs it, and is **never logged**. No credential, report body, recipient or
token appears anywhere.

### 29.10 Remaining limitations

1. **No reconciliation.** A `RUNNING` attempt left by a crash stays `RUNNING`
   until step 7 closes it. Deliberate, and the tests assert it.
2. **No retry policy.** A second run allocates attempt *n+1*; nothing decides
   whether or when that should happen.
3. **No scheduling.** Nothing calls the runner on a cadence yet.
4. **No real jobs.** The work is a callback by design.
5. **The lock precondition is inherited** (§27/§28): the runner holds a live
   lock for the whole lifecycle, but the claim layer's handle check proves
   *a* lock was taken for *this* job, not that it is still held at the instant
   of each INSERT.
6. **`AttemptNotClosed` leaves a `RUNNING` row** that only step 7 will clear.

### 29.11 Verification

Fresh PostgreSQL 16.10, database recreated. Matrices run from copies; reviewer
directories untouched.

| Check | Result |
|---|---|
| Step 5 unit | **22 passed** |
| Step 5 PostgreSQL (incl. all four crash boundaries) | **26 passed** |
| Step 4 claims (unit + PostgreSQL) | **43 passed** |
| Step 3 locks (unit + pool safety + PostgreSQL) | **77 passed** |
| Step 2 accepted, SQLite / PostgreSQL | **70 / 70 passed** |
| Step 1 import boundary + Phase 5 acceptance | **85 passed** |
| Full PostgreSQL integration | **275 passed, 1 skipped** |
| Project suite | **1420 passed, 0 failed** |
| Ruff / `pip check` | clean / clean |
| Migrations, dependencies | unchanged since accepted Step 4 |

The one skip is `test_postgres.py:266` (needs `ATLAS_PG_ALLOW_RESTART=1`). Not
counted as a pass.

**Phase 5 archived sweep: 9 of 9, every count identical to the sweep at the
accepted Step 4 SHA** — compared mechanically. 9,779 passed, 8 failed, 314
errors, 72 skipped, no matrix moving in any column, **no new signature**. The
failures and errors are the historical classified set, kept raw and not
converted to PASS.

**One guard fired during this step.** `app/errors.py` gained `error_class` on
`SAFE_DIAGNOSTIC_FIELDS` — not a free choice: the Phase 1 allow-list test
failed the moment the runner logged it. That is the second time this guard has
caught an omission in a Phase 6 runtime module.

**Step 5 complete and committed. Not merged. Step 6 not started.**

---

## 30. Phase 6 step 5 remediation — P6S5-01, P6S5-02, P6S5-03

Astra returned **FAIL** on `7dbccdf` with three mandatory defects. All three
are fixed, and Astra's independent Step 5 suite now passes **46/46 unchanged**.

### 30.1 P6S5-01 — durable detail is allow-listed

**The defect.** `safe_detail` was generic redaction plus a key cap. Redaction
asks *"does this key look sensitive?"*, and a field called `report_payload`,
`response_body` or `config` passes that test effortlessly — it is not a
credential; it is simply a thing that must never reach an append-only table.
A key cap does not help either: one key is enough to carry a whole report.

**The fix.** The question is inverted: nothing is stored unless the schema
names it.

| Field | Type | What it is |
|---|---|---|
| `error_type` | `str` | exception class name, written by the runner |
| `partial` | `bool` | §10.2 — a gap stays a gap, and says so |
| `attempted`, `rows`, `candles`, `markets`, `duration_ms` | `int` ≥ 0 | counts and durations |
| `collection_run_id`, `experiment_id`, `evaluation_id`, `report_id`, `report_hash`, `report_kind` | `str` | pointers at rows holding the real data |
| `window_start`, `window_end`, `timeframe` | `str` | the window covered |
| `symbols` | `list[str]` | a market list |

Strings ≤ 128 chars, lists ≤ 32 items, counts non-negative, `bool` checked
before `int` (it is a subclass), and **nesting is never kept** — a schema that
allowed it would have to pick a depth limit, and every limit is one a payload
can be shaped to fit.

Order: **allow-list → type/shape → redaction → persistence.** Redaction still
runs as a second defence for a legitimate field handed something it should not
have been.

**Dropped, not rejected — and this was decided by evidence.** Both were
permitted by the brief. Rejection was implemented first; Astra's own unchanged
tests then showed why it is wrong. They pass
`{'rows':7,'partial':False,'token':M,'nested':{…}}` and require `SUCCEEDED`
with the marker gone, and a skip carrying `{'reason': …}`. Rejecting would
fail a run whose work genuinely succeeded and whose only fault was its
logging. The work's outcome is the important fact; the diagnostic gives way.

Not silent: every dropped field is named in a `runner.detail_fields_dropped`
log line. **Names only** — the values are the part that might be a payload.

### 30.2 P6S5-02 — a result cannot misreport what was stored

**The defect.** `JobResult` accepted any status. A callback returning
`JobResult(status=FAILED, …)` stored `FAILED` while the mapping's generic
`else` made the returned `RunReport` say `SKIPPED`. The caller and the audit
disagreed, and neither half looked wrong on its own.

**The fix.** Two changes, because either alone leaves a hole:

* `JobResult.__post_init__` rejects any status outside
  `(SUCCEEDED, SKIPPED)` — a `ValueError` at construction, so the
  contradiction cannot be built;
* the mapping in `_record_outcome` is **exhaustive**, with no fallback: an
  unmapped status raises `ResultContractError` rather than defaulting.

`FAILED` remains non-constructible as a return value. It is what happens when
a callback raises; making it returnable would turn "it went wrong" into an
easy default.

**`error_class` is deliberately *not* validated at construction.** That
belongs to persistence, where the ORM validator and the CHECK constraint own
it — and where a rejection leaves the attempt durably `RUNNING`. That is the
honest record: the run produced a result the database would not accept, so
nothing is claimed about how the work ended. Astra's
`test_invalid_error_class_cannot_enter_persistence_or_logs` requires exactly
this.

### 30.3 P6S5-03 — the terminal session factory is inside the boundary

**The defect.** `session_factory()` was called *before* the `try/except` that
turns a terminal persistence failure into `AttemptNotClosed`. A factory that
raised — an exhausted pool, a server gone — escaped as its own exception and
bypassed the documented precedence entirely.

**The fix.** Opening the session *is* part of persisting the terminal state,
so the whole path is inside the boundary: factory, `get`, close, commit. The
rollback and close in the unwind are best-effort and never mask the error
being reported.

**Precedence (policy B, unchanged):** `AttemptNotClosed` is primary. Its
`__cause__` is the work's error when the work failed, otherwise the
persistence failure. The other one is named **by type** in the message, so
both remain diagnosable and neither leaks — a driver's exception message
routinely contains the connection string that produced it.

The attempt is left durably `RUNNING`, and a later run allocates attempt *n+1*
without reopening it.

### 30.4 An extra defect found while running Astra's suite

`app/scheduler/runner.py` contained non-ASCII characters — `←` from the
transaction diagram, whose UTF-8 encoding includes byte `0x90`. Astra's scope
test reads the module with `Path.read_text()`, i.e. the platform default
encoding, which is cp1252 on this host, and crashed with `UnicodeDecodeError`.

All three scheduler modules are now pure ASCII and read cleanly under cp1252.
This was a real fault in the code, not in their test: a source file that only
some tools can read is a source file with a bug.

### 30.5 Preserved

Contention → `NOT_RUN` with zero writes and no `SKIPPED` row; success →
`SUCCEEDED`; explicit skip → `SKIPPED`; ordinary `Exception` → `FAILED`
returned; `KeyboardInterrupt`/`SystemExit` → `FAILED`/`interrupted` then
re-raised; the lock held across claim, work and close; no transaction open
during the callback; second terminal transition refused; parent immutable; no
retry policy, no reconciliation, no scheduler. Step 3's body-error-first
precedence still applies to *lock* cleanup and was not touched.

### 30.6 Verification

Fresh PostgreSQL 16.10, databases recreated. Matrices run from copies.

| Check | Result |
|---|---|
| **Astra's Step 5 suite, unchanged** | **46 passed, 0 failed** |
| Step 5 unit | **47 passed** |
| Step 5 PostgreSQL | **42 passed** |
| Step 4 claims | **43 passed** |
| Step 3 locks | **77 passed** |
| Step 2, SQLite / PostgreSQL | **70 / 70 passed** |
| Import boundary + Phase 5 acceptance | **85 passed** |
| Phase 1 security / logging | **228 passed** |
| Full PostgreSQL integration | **291 passed, 1 skipped** |
| Project suite | **1445 passed, 0 failed** |
| Ruff / `pip check` | clean / clean |
| Migrations, dependencies | unchanged |

The one skip is `test_postgres.py:266` (needs `ATLAS_PG_ALLOW_RESTART=1`). Not
counted as a pass.

**Phase 5 archived sweep: 9 of 9, every count identical to the sweep at the
rejected Step 5 SHA** — compared mechanically. 9,779 passed, 8 failed, 314
errors, 72 skipped, no matrix moving in any column, **no new signature**. The
failures and errors are the historical classified set, kept raw and not
converted to PASS.

**Step 5 remediation complete and committed. Not merged. Step 6 not started.**

---

## 31. Phase 6 — Step 6: unattended held-out authorization gate

Parent: independently accepted Step 5
`95bba9497ecdcb6c97440a9efc03c8b64af5abf5`. The §22 implementation order makes
step 6 the §2 policy, **not** the scheduler service (step 13). This section
supersedes the prior section's "Step 6 not started" status only.

### Scope and public API

`app.scheduler.policy.HeldOutPolicy` is frozen data. `from_settings(settings)`
loads the boolean `Settings.atlas_allow_new_test_consultation` (environment:
`ATLAS_ALLOW_NEW_TEST_CONSULTATION`, default false). `check(...)` returns a
SKIPPED `JobResult` with `test_consultation_not_authorised` for a refused new
TEST consultation. `guard(work, requires_new_test_consultation=...)` returns
the callback to pass to the accepted `run_scheduled_job`.

The operation classification is explicit and mandatory, determined by future
concrete jobs from trusted requirements. Context configuration cannot override
it. Retrieving an existing persisted TEST report is distinct from constructing
a new report that requires consultation. An enabled scheduling permission does
not replace Phase 4/5 derived-budget enforcement; tests exercise the real
budget with zero available consultations on both SQLite and PostgreSQL.

### Preserved boundaries

No changes to runner, claims, locks, schema, migrations, dependencies, API,
Docker or Compose. The only shared configuration addition is the approved
permission. The policy has no I/O, persistence, exception conversion or timer.
Refusal passes through the runner's RUNNING -> SKIPPED lifecycle; contention
remains NOT_RUN with zero writes. Work still runs outside runner persistence
transactions. Canonical identity and explicit repeat-attempt semantics are
unchanged. No Step 7 reconciliation, real jobs, delivery or service entrypoint.

### Focused verification commands

```text
python -m pytest tests/unit/test_scheduler_policy.py
python -m pytest tests/integration/test_scheduler_policy_postgres.py -o addopts=-q -m integration
python -m pytest tests
python -m pytest tests/integration -o addopts=-q -m integration
python -m ruff check .
python -m pip check
```

PostgreSQL tests require `ATLAS_TEST_DATABASE_URL` pointing **only** to a
disposable database. They apply real migrations and verify terminal refusal,
budget enforcement, transaction boundaries, exception identity, canonical UTC
identity, same-key concurrency and released pool/lock resources. Regression
evidence and exact execution results are recorded separately in
`reports/PHASE6_STEP6_IMPLEMENTATION.md` and its fresh evidence directory.
Implementation verification does not replace independent acceptance.

Historical reviewer scope tests may still prohibit `policy.py` because they
were written for step 4/5. Keep such raw failures visible and classify them
against the current §22.6 contract; do not edit or weaken the reviewer tests.

---

## 32. Phase 6 — Step 7: unfinished-attempt reconciliation implementation

Parent: accepted Step 6 `ce99369f1f21602dca2c794575e7ef1c304277a5`.
This is implementation evidence, **not independent acceptance**. No Step 8,
merge, scheduler service, boot hook, or concrete job is included.

The scope is §22.7 / §10.1: discover stale durable RUNNING JobAttempt rows,
prove current ownership with the accepted Step 3 API, re-check eligibility,
and close once as FAILED / interrupted. Parent identities, correlation ids,
claim/allocation, terminal immutability and Step 6 policy remain unchanged.
The obsolete §10.1 parent-counter sentence is corrected to match the already
accepted immutable-parent model; there is no schema or migration change.

The public API and configuration live in §10.1. SQLite permits discovery only;
automatic closure requires real PostgreSQL ownership. A fresh advisory lock
is necessary even for an old attempt. Reconciliation binds its short closing
transaction to that same physical connection, verifies pg_locks, and re-reads
with FOR UPDATE NOWAIT. Two reconcilers serialize via Step 3; the terminal
transition remains protected by accepted Step 2 constraints.

No detail/config/payload is copied into durable reconciliation output. An
uncommitted failure leaves RUNNING intact; a post-commit acknowledgement error
raises without claiming rollback. Hard session invalidation is reused from
Step 5, with an optional externally-owned-connection mode whose runner default
is unchanged. Do not retry work based only on a reconciliation exception.

Focused commands (PostgreSQL URL must name a fresh disposable database):

```text
python -m pytest tests/unit/test_scheduler_reconciliation.py
python -m pytest tests/integration/test_scheduler_reconciliation_postgres.py -o addopts=-q -m integration
python -m pytest tests
python -m pytest tests/integration -o addopts=-q -m integration
python -m ruff check .
python -m pip check
```

Real child-process tests cover live-owner protection, durable RUNNING after
process death, disappearing backend/lock, and two reconcilers racing to close.
Failure injection checks commit/rollback/close/invalidation, parent preservation,
and QueuePool checkedout()==0. Exact commands, counts, JUnit properties (PID,
pg_locks, pool and concurrency observations), and all regression classifications
are preserved in `reports/evidence/phase6_step7_implementation_20260927/` and
`reports/PHASE6_STEP7_IMPLEMENTATION.md`. Historical reviewer tests remain raw;
newly permitted modules can make old fixed-scope assertions stale.

**Independent review is required before Step 7 can be officially accepted.**

---

## 33. Phase 6 — Step 8: the collection job implementation

Parent: independently accepted Step 7 `009eed035875002b1479278694435d7a88b1a8fe`.
This is implementation evidence, **not independent acceptance**. No Step 9,
merge, scheduler service, trigger, retry or new network surface is included.

The scope is §22 item 8: *"The collection job (existing, ready callable)."*
`app/scheduler/jobs.py` composes Phase 2 `collect_all` with the accepted
runner. The contract is §9.7. Runner, claims, locks, policy, reconciliation,
Phase 2 collectors, schema, migrations and dependencies are unchanged.

- **Identity** is built from `Settings` by trusted code, cadence included
  (§9.1). There is no config parameter, and the callback ignores
  `JobContext.config`. `scheduled_for` must be timezone-aware.
- **Held-out gate:** collection is classified
  `requires_new_test_consultation=False` by a module constant and passes
  through `HeldOutPolicy.guard`. No research, evaluation or budget surface is
  imported or reachable.
- **Outcomes:** all series failed → `FAILED`/`upstream_unavailable`; any gap
  or failed series with at least one success → `SUCCEEDED`, `partial=true`;
  client construction or pass exception → `FAILED`/`unhandled_error`.
- **Contention** → `NOT_RUN`: zero writes and no exchange client built.
- **Crash** → durable `RUNNING`, reconciled by Step 7, then re-entry through
  the normal path as attempt *n+1*.

Tests never touch the network. A scripted CCXT-client double runs underneath
the real `PublicExchange`, so the production collection path is exercised.

```text
python -m pytest tests/unit/test_scheduler_jobs.py
python -m pytest tests/integration/test_scheduler_jobs_postgres.py -o addopts=-q -m integration
python -m pytest tests
python -m pytest tests/integration -o addopts=-q -m integration
python -m ruff check .
python -m pip check
```

Historical reviewer scope tests that pin the scheduler package's file set
(Steps 4, 5, 6 and the Step 7 acceptance suite, if it pins one) can fail on the
new `jobs.py`. Keep them raw and classify them against §22.8; do not edit
them. Evidence is in `reports/PHASE6_STEP8_IMPLEMENTATION.md`.

**Independent review is required before Step 8 can be officially accepted.**

---

## 34. Phase 6 — Step 9: shared read model and `/health` extension

Parent: independently accepted Step 8 `083e6345fbb1e25b57b24e4818a42219edfdec8f`.
This is implementation evidence, **not independent acceptance**. No Step 10,
merge, formatter, delivery, Telegram, service or new route is included.

The scope is §22 item 9: *"The shared read model and the `/health` extension
(§17), with the import test extended."* The contract is §17.1.

- `app/database/scheduler_status.py` reads the latest `job_attempts` row
  (status and start time only), in a read-only transaction with a 2 s
  statement timeout on PostgreSQL. It imports no Phase 6 module and takes no lock.
- `/health/ready` reports `components.scheduler`: `ok`/`degraded`/`disabled`
  plus `last_attempt_status` and `last_attempt_age_seconds`. It is reported,
  never gating readiness. Liveness is unchanged, and the other components keep
  their exact shape.
- The import test now asserts the exact §17 condition on the real graph.

Runner, claims, locks, policy, reconciliation, the collection job, schema,
migrations and dependencies are unchanged.

```text
python -m pytest tests/unit/test_scheduler_status.py tests/unit/test_import_boundary.py tests/unit/test_api_health.py
python -m pytest tests/integration/test_scheduler_status_postgres.py -o addopts=-q -m integration
python -m pytest tests
python -m pytest tests/integration -o addopts=-q -m integration
python -m ruff check .
python -m pip check
```

Evidence is in `reports/PHASE6_STEP9_IMPLEMENTATION.md`.

**Independent review is required before Step 9 can be officially accepted.**

---

## 35. Phase 6 — Step 10: deterministic report formatter

Parent: independently accepted Step 9 `a09b202eb5d7c73b4c9a73b8379e5b349870ea05`.
This is implementation evidence, **not independent acceptance**. No Step 11,
merge, delivery, adapter, Telegram, recipient logic or network access is included.

The scope is §22 item 10: *"The formatter, with golden files."* The contract is
§15 with §6, and the implementation is described in §15.1.

- `app/reporting/formatter.py`: `format_report(row) -> MessagePayload`. It is
  pure and total, and it reads only the row's loaded attributes, so it issues
  no SQL even for an expired ORM row. It never recomputes or re-orders a value.
- Output carries `report_id`, `report_hash` and canonical-UTC `as_of`.
  Absence is explicit (`not available` / `none`), truncation is stated, and
  integrity is reported.
- Golden files in `tests/golden/formatter/` are four real Phase 5 rows plus
  four derived edge cases. `.gitattributes` keeps them byte-exact
  (`tests/golden/** -text`).
- Property test: every number in the output appears in the row.

Runner, claims, locks, policy, reconciliation, the collection job, the health
read model, Phase 5, schema, migrations and dependencies are unchanged.

```text
python -m pytest tests/unit/test_report_formatter.py
python -m pytest tests/integration/test_report_formatter_postgres.py -o addopts=-q -m integration
python -m pytest tests
python -m pytest tests/integration -o addopts=-q -m integration
python -m ruff check .
python -m pip check
```

Deliberately regenerate the golden text with `ATLAS_REGENERATE_GOLDEN=1`, and
review the diff before committing it. Evidence is in
`reports/PHASE6_STEP10_IMPLEMENTATION.md`.

**Independent review is required before Step 10 can be officially accepted.**

---

## 36. Phase 6 — Step 10 remediation: P6S10-01..04 and DOC-01

This remediates Astra's FAIL on `80b2110`. Parent: the rejected Step 10
commit `80b211097ff9c930da880bc2121c45138667151f`. It is implementation
evidence, **not re-acceptance**. No Step 11, merge, migration or dependency
change is included.

- **P6S10-01 — every rendered string is display-safe.** Mapping keys,
  `report_id`, `report_kind`, `report_hash`, values and unknown-field names
  all pass through `display_text`: credential masking, then escaping of any
  line-breaking or control character.
- **P6S10-02 — the log redactor is no longer used for fidelity.** Masking
  covers credential shapes only and parses nothing. Non-secret text is kept
  byte-for-byte.
- **P6S10-03 — one renderer, one list rule at every depth.** The JSON
  fallback path is gone.
- **P6S10-04 — bounded rendering and an iterative integrity preflight.**
  Deep rows return normally, unverified. Tested to 100,000 levels.
- **DOC-01 — the claim is now true.** The formatter no longer imports
  `app.database`, and a runtime test proves no database module is loaded.

The 8 golden files are unchanged, byte-for-byte. Astra's suite was run
unchanged from a copy in
`reports/evidence/phase6_step10_remediation_20260927/astra_rerun/`:
- All mandatory reproductions pass on SQLite and PostgreSQL.
- Three tests still fail, with the same signatures as in Astra's own run,
  and are kept raw:
  - `test_all_real_goldens_rebuild_from_phase5_public_pipeline` ×2: the
    rebuild leaves `suitability` empty, while the real fixture includes it.
  - `test_real_locale_timezone_hashseed_changes_and_process_restarts`:
    `locale.Error: unsupported locale setting` on this Windows host.

Evidence is in `reports/PHASE6_STEP10_REMEDIATION.md`.

**Astra re-acceptance is required.**

---

## 37. Phase 6 — Step 10 final remediation: P6S10-01 (quoted) and P6S10R-01

This remediates Astra's re-acceptance FAIL on `7471187`. Parent:
`7471187af13ba289cfc532aff0eeccf3ba7792f4`. It is implementation evidence,
**not acceptance**. No Step 11, merge, migration or dependency change is
included, and the golden files were not regenerated.

- **P6S10-01 — whole credential values are masked.** A credential value is
  matched with its boundaries understood: quoted with escapes, single-quoted,
  backslash-escaped JSON inside JSON, unterminated to the end, or bare. The
  entire value is replaced, whatever spaces, commas, semicolons or escaped
  quotes it contains. A URL password runs to the last `@` before the host.
- **P6S10R-01 — one value budget.** `_Renderer.take()` is the only place a
  unit is spent: one per mapping entry or list item, at any depth, including
  "Other". There is exactly one marker and nothing after it.

Tests are in `tests/unit/test_report_formatter_final.py`: 13 quoted shapes
with every fragment checked separately, the report_id and adjacent-citation
cases, exact boundaries at 99,999, 100,000, 100,001 and 100,005 for three
payload shapes, and a combined security-and-fidelity matrix.

Astra's original, qualified and targeted suites were run unchanged: 235 of 238
pass. The 3 failures are the known golden-rebuild fixture mismatch (×2) and the
unsupported Windows locale, with the same signatures as before.

Evidence is in `reports/PHASE6_STEP10_FINAL_REMEDIATION.md`.

**Astra final re-acceptance is required.**

---

## 38. Phase 6 — Step 10 final-final remediation

Parent/rejected: `2ca9bf9778f6a0ae99b634f8e5e76564ae16b19d`.
Scope: the three mandatory formatter findings in
`reports/QA_REPORT_PHASE6_STEP10_FINAL_REACCEPTANCE.md`. No Step 11,
migration, dependency, golden, attribute-file or other runtime change.

- **P6S10-01:** assignment prefixes and credential value spans are separate.
  The value scanner counts backslash runs at the opening escape layer, so
  embedded quotes cannot prematurely close a nested JSON credential. No
  decoding/re-serialization of public text; unclosed values mask to the end.
- **P6S10R-01:** every line goes through one sink guarded by the existing
  global exhausted state. Returning from a container, list truncation,
  sections, Other and disclaimer all respect that terminal state. Counting
  and the 20-item list limit are unchanged.
- **P6S10F-01:** bound the URL authority before locating its last userinfo
  `@`. Quoted text, adjacent JSON fields and path/query/fragment are outside
  that search, while literal `@` within the password remains supported.

New developer tests: `tests/unit/test_report_formatter_boundaries.py`.
Two assertions/helpers in the developer's previous final suite now require
the actual terminal marker rather than presuming a disclaimer after it.
Astra tests are unchanged. Verification evidence and the implementation
commit are recorded in `reports/PHASE6_STEP10_FINAL_FINAL_REMEDIATION.md`.

**These are implementation results, not independent acceptance. Stop for
Astra re-acceptance; do not begin Step 11.**

---

## 38. Phase 6 — Step 11: delivery and the Telegram adapter

Parent: independently accepted Step 10 `7a58aba3ee1edd7ed690f2e1f760da822fc7678e`.
This is implementation evidence, **not independent acceptance**. No Step 12,
merge, inbound Telegram, job, service, backoff or migration is included.

The scope is §22 item 11. The contract is §14.5.

- **Code:** `app/reporting/delivery.py` (lifecycle, allowlist, adapters) and
  `app/reporting/outbound.py` (channel adaptation, A-1 gate).
- **Configuration:** `app/config/settings.py` gains the delivery settings.
- **Vocabulary:** `app/database/models.py` gains
  `DeliveryErrorClass.RESPONSE_UNCONFIRMED`, an ORM vocabulary change only.
- **Logging:** `app/errors.py` allow-lists `channel`, `delivery_id`, `outcome`
  and `recipient_key`.
- **Redaction:** `app/redaction.py` now masks Telegram bot tokens. `httpx` logs
  the request URL, token included, at INFO. The step's own log test caught
  this before commit.

The five Step 10 advisory A-1 shapes are refused at the delivery boundary: the
raw row is scanned, then the final outbound parts. Nothing is sent. The Step 10
formatter and its golden files are unchanged.

Tests make no network calls. A deterministic `httpx.MockTransport` fake
records every outbound request, so security checks inspect the final payload.

```text
python -m pytest tests/unit/test_report_delivery.py
python -m pytest tests/integration/test_report_delivery_postgres.py -o addopts=-q -m integration
python -m pytest tests
python -m pytest tests/integration -o addopts=-q -m integration
python -m ruff check .
python -m pip check
```

Evidence is in `reports/PHASE6_STEP11_IMPLEMENTATION.md`.

**Independent review is required before Step 11 can be officially accepted.**

### 38.1 Step 11 mandatory remediation — P6S11-01, P6S11-02, P6S11-03

Astra's independent review of `0fc6105` failed on three defects. This
remediation is one commit that changes only `app/reporting/outbound.py`, its
tests and this documentation. `delivery.py`, the formatter, the golden files,
migrations and dependencies are unchanged.

- **P6S11-01, A-1 bypass.**
  - The gate scans every raw string (keys, values, `report_id`) as stored, and
    through each escape layer: JSON backslash and `\uXXXX` escapes, and HTML
    entities. It does this before the formatter can consume a delimiter.
  - Every quotation mark counts: ASCII, typographic, guillemets, low-9,
    fullwidth, primes.
  - A sensitive assignment is refused when the formatter cannot mask its value
    whole:
    - `=>`;
    - a typographic quote closing the name or opening the value;
    - a quote closing a name it did not open (new reason `unmatched_quote`);
    - a non-Bearer/Basic `Authorization` scheme.
- **P6S11-02, splitting not reversible.**
  - Nothing is stripped any more.
  - `…`-newline-`…` is the one reserved sequence. A literal copy in the report
    is escaped by writing the sequence again straight after its first `…`.
  - `outbound.reassemble()` gives back the formatter text exactly: final
    newlines, blank lines and literal ellipses included. No two texts share a
    split.
- **P6S11-03, false positives on public URLs.** URLs are parsed as
  `scheme://[userinfo@]host[:port]/...`.
  - A URL ends at whitespace, any quote, a backslash, a comma or a bracket, so
    it never runs into an adjacent field.
  - `host:port/path@x` is delivered.
  - A password holding a raw `/`, whose "port" is then not a port, is refused.
  - A password made only of digits before its `/` is syntactically a port, so
    it cannot be told apart. Ordinary userinfo is masked by the formatter.

**Independent re-acceptance is required.** Do not start Step 12.

### 38.2 Step 11 final security remediation — P6S11-R01

Astra's re-acceptance of `748a90f` accepted P6S11-02 and P6S11-03. It found
one remaining defect: at nine escape layers the decoder stopped at its
8-layer budget and reported "no credential", so encoded secret fragments
reached the request body.

- **The fix** changes only `app/reporting/outbound.py`, its tests and the docs.
- **Fixed point or refuse.** Decoding now runs one layer at a time and scans
  each layer. It succeeds only when decoding changes nothing.
- **Fail closed.** If a budget runs out while the text would still change,
  the string is refused with the new reason `encoding_budget_exhausted`. The
  budgets are 8 layers, 4,000,000 characters per string and 64,000,000 per
  row; a layer seen before also refuses.
- **The limit is still 8.** The budget was not raised: 8 layers are inspected,
  and 9 or more are refused.
- **Operational limit.** Benign text encoded more than 8 layers deep is refused
  too. It is never sent uninspected.

**Independent re-acceptance is required.** Do not start Step 12.

### 38.3 Step 11 final remediation — P6S11-R02

Astra's review of `0cd7f7f` found one remaining defect. A credential that
appears only after decoding was treated as formatter-masked, but the formatter
had seen the encoded original. Examples are `\u0070assword="…"`,
`&#112;assword="…"`, `password=&quot;…&quot;` and `password=\u0022…\u0022`.

- **Positive proof.** The raw pass records every value that a sensitive
  assignment holds only in a decoded layer. The proof pass then decodes the
  formatter's actual rendering (`display_text`, unchanged), layer by layer. In
  every layer, each sensitive assignment must hold `***` or be empty, and no
  recorded value piece may survive. Otherwise the report is refused as
  `encoded_credential_unverified`.
- **Final parts.** Final outbound parts get the same proof as sent
  (`outbound_credential`, one call site in `delivery.py`).
- **Decoding.** Backslash escapes are now read left to right, as JSON does, so
  a doubly escaped `\\uXXXX` decodes one layer at a time.
- **Unchanged.** R01's budgets and `MAX_ESCAPE_LAYERS = 8` are unchanged. The
  unencoded control `password="…"` is still masked and delivered.

**Independent re-acceptance is required.** Do not start Step 12.

### 38.4 Step 11 R02 quoted-value boundary remediation

Astra's review of `f9781d4` found that the proof stopped a value at `;`, `,`,
`}` or `]` even inside quotes. It also accepted any value that merely began
with the mask. So an encoded name followed by `";ENC_HEAD …"` passed, and its
fragments were sent.

- **One value parser (`outbound._value`),** using the formatter's own grammar,
  now drives both the proof and the recorded decoded values.
  - A quoted value runs to its real closing quote. An ASCII quote opened by
    `B` backslashes closes only at a run `R` with `R % 2(B+1) == B`, so an
    escaped quote never closes it. Punctuation, spaces, `:` and `@` inside
    are content.
  - An unquoted value runs to whitespace, the formatter's bare-value
    delimiters, or a JSON escape sequence. The formatter masks before it
    escapes a multi-line string.
- **Exact proof.** Only a complete value of exactly `***`, or empty, passes. An
  unclosed quote fails closed.
- **Unchanged.** Splitting, URL parsing, R01's budgets and
  `MAX_ESCAPE_LAYERS` are unchanged.

**Independent re-acceptance is required.** Do not start Step 12.

---

## 39. Phase 6 — Step 12: the research job and the report job

Parent: independently accepted Step 11 `bfbb4e8167ac1da3d57ff109dfef7d762a9ed70b`.
This is implementation evidence, **not independent acceptance**. It adds no
Step 13 service, no APScheduler, no trigger, no inbound Telegram, no delivery
composition, no migration and no dependency.

**The §6 public-surface gap and its approved resolution (§6.1).** Building a
Phase 5 report needs `aggregate_runs`, which §6 forbids in `app/scheduler/`.
The resolution is one thin public function, `build_evaluation_report`, in
`app/evaluation/report.py`.
- **What it does:** it orchestrates the accepted `tracking.evaluations` →
  `judge_suitability` → `aggregate_runs` → `build_payload` → `persist_report`.
- **Inputs:** only a query and `as_of`.
- **Refusals:** returned as safe codes, never message text.
- **Reuse:** opt-in, and only on Phase 5's own identity rule.

No Phase 5 algorithm changed.

- **Code:**
  - `app/scheduler/research_jobs.py`: the research and report jobs, §9.8.
    It is separate from `jobs.py` so the accepted Step 8 import test holds
    unchanged.
  - `app/evaluation/report.py`: the façade.
  - `app/database/models.py`: three new `JobErrorClass` codes, ORM
    vocabulary only.
- **Imports:** from Phase 5, the scheduler imports only
  `app.evaluation.report`. Tests walk every `app/scheduler/*.py` and
  `app/reporting/*.py` file to prove it.
- **TEST policy:** the research job is DEV/VALIDATION only. A report job with
  a `test` role is gated, and Phase 5's budget still applies. The tests cover
  default deny, allow with budget exhausted, and allow with budget available,
  followed by retrieval that does not consult.
- **Tests:** real Telegram is never called; delivery uses the Step 11 fake
  transport.

```text
python -m pytest tests/unit/test_scheduler_step12.py
python -m pytest tests/integration/test_scheduler_step12_postgres.py -o addopts=-q -m integration
python -m pytest tests
python -m pytest tests/integration -o addopts=-q -m integration
python -m ruff check .
python -m pip check
```

**Independent Step 12 acceptance is required.** Do not start Step 13.

---

## 40. Phase 6 — Step 13: the scheduler service, APScheduler and the boot hook

Parent: independently accepted Step 12 `ca3b5257ca375d4b836923a357e76d0f714e15a7`.
This is implementation evidence, **not independent acceptance**. It adds no
inbound Telegram, no live trading, no exchange authentication and no
migration.

- **Dependency (approved):** `APScheduler>=3.10,<4.0` in `pyproject.toml`;
  `APScheduler==3.11.3` and `tzlocal==5.4.4` in `requirements.lock.txt`.
- **Code:**
  - `app/scheduler/service.py`: configuration, APScheduler,
    `FireTimeExecutor`, the boot hook and the entry point.
  - `app/scheduler/pipeline.py`: the per-fire stages and the delivery job.
  - `app/config/settings.py`: the `SCHEDULER_*` fields.
  - `app/database/models.py`: `delivery_failed` and `delivery_unconfirmed`.
  - `app/errors.py`: Step 13 log fields.
- **Deployment:**
  - `docker-compose.yml`: the `scheduler` service.
  - `.env.example`: the new settings.
  - `pyproject.toml`: the `docker` marker, excluded by default.
- **Amended accepted test:** `tests/unit/test_deployment_config.py` now pins
  the service set `{postgres, api, scheduler}` instead of `{postgres, api}`,
  as §7 requires.
- **Tests:**
  - `tests/unit/test_scheduler_service.py`;
  - `tests/integration/test_scheduler_service_postgres.py`, with real child
    processes;
  - `tests/docker/test_scheduler_compose.py`, gated;
  - `tests/step13_support.py`.
- **In-memory vs persisted status:** pipeline stages report the runner's
  lowercase `RunOutcome`. Persisted attempts keep the uppercase
  `JobAttemptStatus`. Tests compare each in its own vocabulary.
- **No external network:** the fake venue and the fake Telegram transport
  only. The real Telegram smoke test of Step 11 is not repeated.

```text
python -m pytest tests/unit/test_scheduler_service.py
python -m pytest tests/integration/test_scheduler_service_postgres.py -o addopts=-q -m integration
python -m pytest tests/docker -o addopts=-q -m docker   # needs ATLAS_ALLOW_DOCKER_TESTS=1 and Docker
python -m pytest tests
python -m pytest tests/integration -o addopts=-q -m integration
python -m ruff check .
python -m pip check
```

**Independent Step 13 acceptance is required.**

### 40.1 Step 13 remediation (P6S13-01, P6S13-02)

The independent acceptance of `9c0fdba` failed with two defects. Both are
fixed in `app/scheduler/service.py` only, and each is contained at the point
it arises rather than redacted afterwards.

- **P6S13-01, the Settings boundary.**
  - `main()` now builds `Settings` (through `_load_settings`) inside the
    same refusal boundary as `SchedulerService`.
  - A parsing or validation error exits **2**. It logs only
    `scheduler.refused_to_start`, `stage=settings`, and an allow-listed
    `error_type`.
  - The `ValidationError` is never rendered, so its `input_value` cannot
    reach a log. No engine or APScheduler object is created.
  - A valid service that fails to start logs `scheduler.failed` by type and
    exits 1.
- **P6S13-02, the BaseException executor path.**
  - `run_with_fire_times` no longer re-raises `KeyboardInterrupt` /
    `SystemExit` into the thread pool. Like APScheduler's `run_job`, it
    returns an error event, and that event carries
    `ScheduledWorkError(<type>)` rather than the original exception.
  - `FireTimeExecutor._run_job_error` overrides APScheduler's `exc_info`
    logger. It releases the instance count and logs the type only.
  - The runner's own `BaseException` handling is unchanged: attempt
    `FAILED`, lock released, exception re-raised out of the work.

**New tests:**
- **Unit:**
  - the real `python -m app.scheduler.service` with a sitecustomize
    tripwire, 14 cases;
  - the direct executor path;
  - the executor `_run_job_error`;
  - a real `BackgroundScheduler` subprocess.
- **PostgreSQL:** a real `SchedulerService` whose Step 8 collection raises
  `KeyboardInterrupt` / `SystemExit` with a synthetic secret.
