# QA Handoff — Atlas AI, P2F-01 (signed zero in `ExactDecimal`)

Contract for the independent review: what changed, how to verify it, and
what it does **not** claim.

---

## 1. Scope

| Field | Value |
|---|---|
| Reviewed commit | `227e1bce1295a4082709537205955cd5c1c56ba0` — P2-01…P2-09 **PASS**, one remaining defect |
| Defect fixed | **P2F-01** (Medium) — a signed zero was accepted by the application, stored by PostgreSQL, and rejected by SQLite |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §8 |
| Purpose | Close P2F-01 only. No new functionality. |
| Out of scope | Phase 3, live trading (permanently), authenticated exchange access |

P2-01 through P2-09 were not reopened. The only production change is two
lines of behaviour in `ExactDecimal.validate` (`if value.is_zero(): return
value.copy_abs()`) plus comments; everything else is tests.

## 2. Reproduction, before the fix

The reviewer's own unmodified test reproduced it:

```powershell
$env:ATLAS_TEST_DATABASE_URL = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/atlas_test"
.venv/Scripts/python.exe -m pytest reports/evidence/phase2_final/test_decimal_zero.py -c pyproject.toml
```

```
FAILED reports/evidence/phase2_final/test_decimal_zero.py::test_signed_zero_preserves_database_numeric_comparison[sqlite]
FAILED reports/evidence/phase2_final/test_decimal_zero.py::test_valid_candle_with_signed_zero_volume_satisfies_constraints[sqlite]
```

Both `[postgresql]` variants passed, which is the defect: one input, two
engines, two answers.

## 3. Root cause

`Decimal("-0") == 0` is **true**, so the negative-value guard in
`ExactDecimal.validate` — `if value < 0: raise` — never saw it. Nothing
else looked at the sign. The value then reached the SQLite branch of
`process_bind_param`, where it is encoded as a zero-padded fixed-point
string so that lexicographic order equals numeric order:

```python
format(Decimal("-0").quantize(_QUANTUM), "039.18f")
# '-0000000000000000000.000000000000000000'
```

`format` keeps the minus sign, and in that text encoding a `-` sorts
*before* every digit. The stored value therefore compared **below** zero,
`CHECK (volume >= 0)` rejected the row, and the collection service turned a
perfectly valid candle into a failed run — while PostgreSQL, which has a
real `NUMERIC(38, 18)` and no text encoding, stored the same candle without
complaint. The declared numeric domain was engine-dependent again, which is
the class of defect P2-07 was meant to close: P2-07 unified the *rejection*
rules but left the *encoding* free to disagree.

## 4. The fix

`app/database/base.py` — `ExactDecimal.validate` now returns the
**canonical** form of an accepted value:

```python
if value.is_zero():
    return value.copy_abs()
return value
```

Four properties made this the right place for it:

1. **It is one value for both engines.** `validate` already runs before the
   dialect branch (that is the P2-07 contract), so PostgreSQL and SQLite now
   receive the identical `Decimal`. No canonicalisation lives in the SQLite
   branch, where it would re-create the split it is meant to remove.
2. **It covers direct callers.** `ExactDecimal.validate` is public and is
   called outside the bind path (the reviewer's test calls it directly); a
   fix inside `process_bind_param` would have left those callers seeing
   `Decimal("-0")`.
3. **`copy_abs` drops only the sign.** The exponent — and so the scale — is
   untouched, so `Decimal("-0.0")` becomes `Decimal("0.0")`: the same
   number, the same scale, no minus sign to leak into the text.
4. **It runs after the domain checks, not instead of them.** Non-finite
   values, excess scale, excess magnitude and negative non-zero values are
   still rejected with the same messages. An over-scaled zero such as
   `Decimal("-0E-30")` is still rejected rather than smoothed to zero —
   canonicalising a sign must not widen the declared scale.

What is *not* changed: valid non-zero values are returned with an identical
`as_tuple()`, so no stored price moves.

## 5. Files changed

| File | Change |
|---|---|
| `app/database/base.py` | `validate` canonicalises a zero via `copy_abs`; the policy docstring now states the signed-zero rule and why it lives here |
| `tests/unit/test_phase2_regressions.py` | New `P2F-01` section: **24 cases** — canonicalisation, scale preservation, negative non-zero still rejected, over-scaled zero still rejected, non-finite still rejected, non-zero unchanged, storage/retrieval, SQL `==`/`>=`/`<` against zero, ordering against `1e-18`, and the full collection-service path |
| `tests/integration/test_market_data_postgres.py` | New `P2F-01` section: **4 cases** on PostgreSQL 16.10 — stored as numeric zero (asserted against `volume::text` from the server), identical `==`/`>=`/`<` results, negative non-zero still refused, and the same end-to-end collection path |
| `reports/evidence/phase2_final_fix/` | This round's evidence, including `run_docker_acceptance.py` (adapted from the reviewer's runner; the differences are listed in its docstring) |

**No independent QA test was modified.** `git status --porcelain reports/`
shows the reviewer's files untouched; the only new path under `reports/` is
this round's own evidence directory.

One note on the reviewer's `reproduce_signed_zero.py`: it pins
`reports/phase2_final_snapshot` at `sys.path[0]`, so running it as a script
imports the **frozen copy of the tested commit**, not the working tree, and
it still reproduces the defect there. Evidence:
`06b_which_app_the_script_imports.txt` shows that import resolving to
`reports/phase2_final_snapshot/app/database/base.py`. Against the working
tree the same scenario passes — `06_p2f01_qa_test_passes.txt` prints the
resolved module path (`app/database/base.py`) next to `4 passed`.

## 6. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`. PostgreSQL
16.10 from `scripts/local_postgres.py` on loopback port 55432. Evidence:
`reports/evidence/phase2_final_fix/`, one numbered log per command, each
ending in its `EXIT=`.

```powershell
.venv/Scripts/python.exe -m pytest                                        # 01
$env:ATLAS_TEST_DATABASE_URL = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/atlas_test"
.venv/Scripts/python.exe -m pytest -m integration -rsx                    # 02
.venv/Scripts/python.exe -m pytest reports/qa_tests/test_independent.py `
  reports/evidence/phase2_final/test_release_edges.py `
  reports/evidence/phase2_final/test_additional_edges.py `
  reports/evidence/phase2_final/test_security_review.py `
  reports/evidence/phase2_final/test_logging_contract.py `
  reports/evidence/phase2_final/test_binary_boundaries.py `
  reports/evidence/phase2_final/test_exception_contract.py `
  reports/evidence/phase2_final/test_phase2_review.py `
  reports/evidence/phase2_final/test_decimal_zero.py -c pyproject.toml    # 03
.venv/Scripts/python.exe -m ruff check .                                  # 04
.venv/Scripts/python.exe -m pip check                                     # 05
.venv/Scripts/python.exe -m pytest tests/unit/test_qa_regressions.py (+7 Phase 1 modules)  # 07
.venv/Scripts/python.exe reports/evidence/phase2_final_fix/run_docker_acceptance.py        # 08
$env:ATLAS_ALLOW_NETWORK_TESTS = "1"; .venv/Scripts/python.exe -m pytest -m network        # 09
```

| Suite | Result | exit | Log |
|---|---|---:|---|
| Default project suite | **507 passed**, 45 deselected | 0 | `01_full_suite.txt` |
| PostgreSQL 16.10 integration | **37 passed, 1 skipped** | 0 | `02_postgres_integration.txt` |
| **Independent QA suites, unmodified** (incl. `test_decimal_zero.py`) | **120 passed, 3 skipped** — was 118 passed / **2 failed** / 3 skipped | 0 | `03_independent_qa.txt` |
| Phase 1 security, config and migration regressions (8 modules) | **305 passed** | 0 | `07_phase1_regressions.txt` |
| Live public exchange (`-m network`) | **7 passed** | 0 | `09_network.txt` |
| `ruff check .` | All checks passed! | 0 | `04_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `05_pip_check.txt` |
| New P2F-01 cases in isolation | **24 SQLite + 4 PostgreSQL passed** | 0 | see §5 |

**Executed 675 pytest cases: PASS 671, FAIL 0, SKIP 4, BLOCKED 0.**

The four skips, none counted as passing:

* 1 — `tests/integration/test_postgres.py:266`, restarting the test server,
  opt-in via `ATLAS_PG_ALLOW_RESTART=1`;
* 3 — the reviewer's own concurrency tests, which `pytest.skip` on their
  SQLite parameter (`Concurrency proof requires PostgreSQL`). Their
  PostgreSQL parameters executed and passed, and the same properties are
  asserted in `tests/integration/test_market_data_postgres.py`.

The 507 / 37 / 7 figures are the same 552 project cases partitioned by
marker: 507 default, 38 integration, 7 network.

### Docker build and Compose acceptance

`08_docker_acceptance_stdout.txt`, `docker-acceptance.json`, and one log per
gate. Built with `--no-cache` from the working tree, in a throwaway Compose
project on ephemeral loopback ports. **28 gates, all PASS**, including:

| Gate | Result |
|---|---|
| `docker build --no-cache` | **PASS**, 96s |
| `pip check` inside the image | **PASS** |
| Locked versions vs installed, under Linux/3.12 markers | **59 packages, 0 drift**; `uvloop` present, `winloop` absent |
| Container user | `atlas` (non-root) |
| `compose up --wait` | both services **healthy** |
| Migrations in the container | `upgrade head` → `check` → `downgrade base` → `upgrade head`, all exit 0 |
| `/health`, `/health/ready` | `status: ok` |
| `/info` | `dry_run_only: true`, `live_trading_supported: false` |
| Compose password in logs or responses | **0 occurrences** |
| Persistence across `compose restart` | row read back |
| **`docker-signed-zero`** (new gate) | a candle with `volume=Decimal("-0")` stored through the running container into real PostgreSQL and read back as `0E-18`, with `sign == 0`, matched by `volume >= 0` |
| PostgreSQL port binding | `127.0.0.1:51367` |
| Teardown | `compose down -v --remove-orphans`, exit 0 |

All infrastructure was disposable: the cluster is
`scripts/local_postgres.py` on 55432; the Compose stack and its volumes were
removed; the throwaway `.env` was written for the run and deleted in
`finally` (the repository tracks only `.env.example`); the image was removed
afterwards. The synthetic password exists nowhere else.

`ruff format --check` is recorded in `04_ruff.txt` for completeness and
reports 32 files it would reformat. It is **not** a configured gate for this
project (only `ruff check` is), and every one of those files was already in
that state before this change.

## 7. Remaining limitations

Unchanged from the previous handoff, with items 5 and 6 refined:

1. **The scheduler is still not wired up.** `collect_all` is ready;
   APScheduler is Phase 6.
2. **No HTTP endpoint exposes market data.** `series_health` is tested but
   not mounted.
3. **Detected gaps are not re-requested.** Recorded and left alone.
4. **One exchange per run.**
5. **`ExactDecimal` rejects negative non-zero values** — a guard for the
   SQLite encoding, not a general-purpose numeric type. A signed **zero** is
   now accepted and canonicalised to `+0`; that is the only sign the type
   changes.
6. **Excess decimal scale is rejected, not rounded** — including an
   over-scaled *zero* such as `Decimal("0E-30")`. Deliberate: the
   alternative is silently changing a caller's number.
7. **A conflicting duplicate drops the whole interval.** The holes are
   recorded, never filled.
8. **`PublicMarketDataClient` is an allow-list, not a sandbox.**
9. **CI has still never run.** Unchanged; cause undetermined, and
   `.github/workflows/probe.yml` waits to discriminate it. Every gate above
   was executed locally instead.
10. **`uvloop==0.22.1` is pinned but never installed here.** The marker
    keeps it off Windows; the image build proves it resolves on Linux.
11. Carried over from Phase 1: `/info` is unauthenticated, readiness proves
    connectivity rather than schema version, the lock file has no hashes,
    and free-text credential detection remains heuristic.

## 8. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `227e1bce1295a4082709537205955cd5c1c56ba0` |
| Review SHA | stated in the accompanying reply |

## 9. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/QA_REPORT*.md` / `.json` | All prior reviews | No |
| `reports/qa_tests/`, `reports/evidence/phase2_final/`, `reports/phase2_final_snapshot/` | The reviewer's tests, evidence and frozen snapshot of the tested commit — untouched | No |
| `reports/evidence/phase2_fix/`, `.../phase2_independent/`, earlier round directories | Previous rounds | No |
| `reports/evidence/phase2_final_fix/` | **This round's evidence** | New |

**Not merged. Phase 3 not started.** Independent verification comes first.
