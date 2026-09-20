# QA Handoff — Atlas AI Phase 3 remediation (P3-01 … P3-04)

Contract for the independent review: what changed, how to verify it, and
what it does **not** claim.

---

## 1. Scope

| Field | Value |
|---|---|
| Reviewed commit | `56ed4a5f74b67cf129227875798163713cbc651b` — **FAIL**, four reproducible defects |
| Accepted baseline underneath | `3941250cf2ec178d3a2c8798797ee4a48256ce87` (Phase 2, 711 PASS) |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §9 |
| Purpose | Fix P3-01…P3-04. No new Phase 3 features. |
| Out of scope | Phase 4; live trading (permanently); redesigning Phase 1 or Phase 2 |

All four defects were reproduced first, with the reviewer's own tests
unmodified, in a **clean worktree checked out at the tested commit**:
**11 failed, 62 passed, 2 skipped**
(`reports/evidence/phase3_fix/00_reproduction.txt`) — 2 for P3-01, 1 for
P3-02, 4 for P3-03 (both engines, ENTER and EXIT) and 4 for P3-04
(both engines, `conflict_first` and `conflict_last`). All 11 now pass; the
suite is **73 passed, 2 skipped**, and no independent QA test was altered.

A 12th case failed in our own working tree only -
`test_supported_exchange_surface_and_installed_runtime_are_simulation_only` -
and not in that clean checkout. §3 explains why (an empty `freqtrade/`
scaffold directory), which is also why the reviewer's report correctly
states Freqtrade is not installed.

## 2. Root cause and fix, defect by defect

### P3-01 — decisions and metrics moved with the caller's decimal context (High)

**Cause.** `localcontext()` *copies the caller's context* and overrides only
what you set. Every Phase 3 block that did `with localcontext() as ctx:
ctx.prec = 60` therefore still inherited the caller's **rounding**, and two
places had no managed context at all: `MovingAverageCrossover._mean`
(`sum()` and `/` both round to the current precision) and the annualisation
factor in `compute_metrics`, which was computed before the `with` block was
entered. Under a caller's `prec=28` an SMA erased a difference in the 18th
decimal that `prec=60` kept — ENTER under one ambient context, HOLD under
the other — and volatility/Sharpe differed in the 10th decimal.

**Fix.** One **complete** context, declared once:

```python
DETERMINISTIC_CONTEXT = Context(prec=60, rounding=ROUND_HALF_EVEN,
                                Emin=-999_999, Emax=999_999, flags=[], traps=[...])

@contextmanager
def deterministic() -> Iterator[Context]:
    with localcontext(DETERMINISTIC_CONTEXT) as context:
        yield context
```

`deterministic()` replaced every `localcontext(); prec = …` in
`app/backtest/{config,engine,execution,portfolio}.py`,
`app/evaluation/metrics.py` and `app/strategies/baselines.py`, and now wraps
the strategy means, the comparison between them, the annualisation factor,
`bars_per_year`, the per-bar returns, the standard deviation, the drawdown
scan and both quantisers. Because `localcontext(ctx)` installs a *copy*,
flags raised inside do not leak out and the caller's context is restored —
asserted in both directions.

**The documented final rounding is unchanged**: every quantisation names its
own rounding explicitly (ROUND_HALF_UP for quote amounts and metrics,
ROUND_DOWN for quantities), so only intermediate arithmetic was affected.

**One more leak, found by the new regression tests rather than by the
report:** in `execution.py` the affordability check read
`quantize_quote(notional + fee)` — the *addition* happens in the ambient
context before `quantize_quote` gets a chance to fix it, and under `prec=6`
that turned an affordable order into `SKIPPED_INSUFFICIENT_CASH`. Fixed the
same way. It is called out here because it means the two reviewer tests
(prec 28/60 and 6/60) were necessary but not sufficient; the permanent tests
sweep six ambient contexts including three rounding modes.

### P3-02 — walk-forward windows bypassed warm-up (Medium)

**Cause.** `run_experiment(dataset=…)` skipped validation entirely,
reasoning that the parent dataset had already been validated. Parent
validity is not window validity: a two-bar window handed to a strategy
needing three bars of warm-up plus two usable bars was simulated anyway and
returned COMPLETED with HOLD throughout — a result reporting that nothing
happened, from a window in which nothing *could* happen.

**Fix.** The length rule is now one function,
`require_simulation_window(bars, warmup_bars=…, policy=…)` in
`app/backtest/dataset.py`, used by `load_dataset` *and* applied in
`run_experiment` to **every** dataset that reaches the engine, including one
passed in directly. A short window is INVALID with reason
`insufficient_warmup`, is not simulated, and is still recorded — "we could
not evaluate this window" is a result.

### P3-03 — a mistimed candle allowed a fill before the signal closed (High)

**Cause.** Nothing checked that a candle's duration matched its timeframe.
A stored "1h" candle closing two hours later satisfied both the database
constraint (`close_time > open_time`) and the loader's only timing check
(`close_time <= now`), so the bar after it opened *inside* the signal
candle, and ENTER and EXIT both filled at a price that existed before the
signal candle had closed. `execution_bar_open_time > signal_bar_open_time`
cannot detect this — the execution bar does open later.

**Fix, in three independent layers:**

1. **Dataset validation** — every supported timeframe is a fixed span, so
   `close_time - open_time` has exactly one correct value; a row that
   disagrees is refused as `inconsistent_candle_duration`.
2. **A runtime execution guard** — `execute()` now carries the signal bar's
   close time on the `OrderIntent` and refuses any fill where
   `execution_bar.open_time < signal_bar_close_time`, for both sides,
   recorded as `REJECTED_SIGNAL_NOT_CLOSED` with no fill price.
3. **The database** — `simulated_orders.signal_bar_close_time` (new column,
   migration `9f2c41d7ba85`) with
   `CHECK (execution_bar_open_time IS NULL OR execution_bar_open_time >=
   signal_bar_close_time)` and `CHECK (signal_bar_close_time >
   signal_bar_open_time)`. The guarantee is now checkable from the row
   itself instead of inferred from two open times.

The migration adds the column nullable, backfills it from the experiment's
own timeframe, then makes it NOT NULL — a backfill from data already in the
row, not an invented value. It drops and recreates the immutability trigger
around the backfill, because the table is append-only for the application,
not for its own migrations.

### P3-04 — a rejected conflict at a requested boundary was dropped (High)

**Cause.** The quality-issue query used the first and last **surviving**
candle as its range. When Phase 2 rejects a conflicting duplicate at the
first or last interval the caller asked for, that interval has no stored
row — so the derived range began after, or ended before, the exact interval
the REJECTED issue was recorded against, and the evidence fell out of the
query. The collector said PARTIAL with a recorded rejection; the backtest
said COMPLETED.

**Fix.** The issue query (rejections *and* warnings) now runs over the
**requested** range, with boundary semantics stated explicitly: **closed on
both ends**, `[lower, upper]`, matched against the issue's `open_time`;
where the caller left a bound open the corresponding actual bound is used.
`requested_start`/`requested_end` remain separate from the actual
`period_start`/`period_end` — both are stored on the experiment — and gap
detection and staleness still use the *actual* span, so asking for more
history than exists is still not an error. REJECTED blocks by default;
WARNING is recorded and does not invalidate. A PARTIAL collection with a
tolerated internal gap and no rejection still completes.

## 3. Files changed

| File | Change |
|---|---|
| `app/backtest/config.py` | `DETERMINISTIC_CONTEXT` + `deterministic()`; both quantisers use it (P3-01) |
| `app/strategies/baselines.py` | SMA means and their comparison in the declared context (P3-01) |
| `app/evaluation/metrics.py` | every metric, including `bars_per_year` and the annualiser, inside it (P3-01) |
| `app/backtest/portfolio.py`, `app/backtest/engine.py` | `deterministic()` in place of the ambient-copying `localcontext()` (P3-01) |
| `app/backtest/execution.py` | same, plus the affordability addition (P3-01); `OrderIntent.signal_bar_close_time`, `REJECTED_SIGNAL_NOT_CLOSED` and the runtime guard (P3-03) |
| `app/backtest/dataset.py` | `require_simulation_window` (P3-02); candle-duration validation (P3-03); requested-range quality bounds with closed semantics (P3-04) |
| `app/backtest/service.py` | window check applied to every dataset that reaches the engine, INVALID recorded (P3-02) |
| `app/backtest/repository.py` | persists `signal_bar_close_time` (P3-03) |
| `app/database/models.py` | `SimulatedOrder.signal_bar_close_time` + two CHECK constraints (P3-03) |
| `app/database/migrations/versions/9f2c41d7ba85_*.py` | **new revision**: column, backfill, constraints, trigger handling (P3-03) |
| `tests/unit/test_phase3_regressions.py` | **new**: 53 permanent cases, one group per defect |
| `tests/integration/test_backtest_postgres.py` | +6 PostgreSQL cases (server constraint, stretched candle, terminal conflicts, short window) |
| `docs/phase-3.md` | execution model, policy table, decimal determinism, §11 review history |
| `freqtrade/` (empty scaffold) | **removed** — see below |

**No independent QA test was modified.** `git status --porcelain reports/`
shows the reviewer's files untouched; the only new path under `reports/` is
this round's evidence.

**One non-defect cleanup.** While reproducing, the reviewer's
`test_supported_exchange_surface_and_installed_runtime_are_simulation_only`
also failed in the working tree — not because Freqtrade is installed, but
because an **empty** `freqtrade/` directory (Phase 0 scaffold, untracked,
zero files) made `importlib.util.find_spec("freqtrade")` return a
namespace-package spec. The reviewer's snapshot has no such directory, which
is why their report correctly states Freqtrade is not installed. The empty
directory was deleted; nothing was installed or uninstalled.

## 4. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`. PostgreSQL 16.10
from `scripts/local_postgres.py` on loopback port 55432. Evidence:
`reports/evidence/phase3_fix/`, one numbered log per command, each ending in
its `EXIT=`.

| Suite | Result | exit | Log |
|---|---|---:|---|
| **Independent Phase 3 QA, unmodified** (review + follow-up + collection boundary) | **73 passed, 2 skipped** — was 62 passed / **11 failed** / 2 skipped at the tested commit | 0 | `01_independent_phase3.txt` |
| Default project suite | **742 passed**, 72 deselected | 0 | `02_full_suite.txt` |
| PostgreSQL 16.10 integration | **64 passed, 1 skipped** | 0 | `03_postgres_integration.txt` |
| Live public exchange (`-m network`) | **7 passed** | 0 | `04_network.txt` |
| `ruff check .` | All checks passed! | 0 | `05_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `06_pip_check.txt` |
| Phase 1 independent suites, unmodified | **74 passed** | 0 | `07_phase1_independent.txt` |
| Phase 2 independent suites, unmodified | **80 passed, 3 skipped** | 0 | `08_phase2_independent.txt` |
| Migration chain on PostgreSQL (both Phase 3 revisions) | upgrade → check → downgrade → upgrade, all ok | 0 | `09_migration_chain.txt` |
| Docker build + Compose acceptance | **38 gate rows, all PASS** | 0 | `10_docker_acceptance_stdout.txt` |

**Project suite: 814 pytest cases executed — PASS 813, FAIL 0, SKIP 1,
BLOCKED 0.** The one skip is `tests/integration/test_postgres.py:266`
(restarting the test server), opt-in via `ATLAS_PG_ALLOW_RESTART=1`; it is
not counted as a pass. The 742 / 64 / 7 figures partition those 814 cases by
marker. This round added **59** of them (53 unit + 6 PostgreSQL).

Skips outside the project suite, none counted as passing: 2 in the
reviewer's Phase 3 suite (its own documented SQLite-dialect skips: SQL
trigger parity and a concurrency proof) and 3 in the reviewer's Phase 2
suite (its SQLite concurrency guards).

### Docker and Compose

Built `--no-cache` from the working tree, throwaway Compose project,
ephemeral loopback ports. Every previous gate still passes, and one gate was
added — **`docker-phase3-remediation`** — which, inside the running
container against containerised PostgreSQL:

* runs the same backtest under ambient `prec` 6, 9, 28 and 60 and asserts
  orders, trades, final equity and **all metrics** are identical (P3-01);
* runs a walk-forward whose windows are shorter than the strategy's warm-up
  and asserts all 12 are INVALID with `insufficient_warmup` (P3-02);
* stretches a stored candle to two hours on a 1h series, asserts the run is
  INVALID with `inconsistent_candle_duration`, and restores the row (P3-03);
* inserts an order whose execution bar opens before its signal bar closed
  and asserts **the server** refuses it (P3-03).

Log: `docker-phase3-remediation.log`. Also still passing in-container: the
Phase 2 collector regression, the deterministic backtest run twice with
matching hashes, the immutability trigger, and the "no order-placement
surface, no freqtrade" check.

Infrastructure was disposable throughout: the cluster is
`scripts/local_postgres.py` on 55432, the Compose stack and volumes were
removed, the throwaway `.env` was deleted in `finally`, and both images were
removed. No user database was touched.

## 5. Independent QA instructions

```powershell
git checkout fix/phase1-qa-remediation
git log -1 --format=%H                                   # the SHA in section 9
git diff --stat 56ed4a5f74b67cf129227875798163713cbc651b HEAD

.venv/Scripts/python.exe -m pytest                       # default markers
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
.venv/Scripts/python.exe -m pytest -m integration -rs
.venv/Scripts/python.exe -m pytest `
  reports/evidence/phase3_independent/test_phase3_review.py `
  reports/evidence/phase3_independent/test_phase3_followup.py `
  reports/evidence/phase3_independent/test_phase3_collection_boundary.py -c pyproject.toml -rs
.venv/Scripts/python.exe scripts/local_postgres.py destroy
```

Please attack these specifically:

1. **P3-01.** Sweep ambient contexts beyond the six we test — other
   rounding modes, `Emin`/`Emax`, `traps`, `flags`, `prec=1` — and diff
   orders, trades, equity and every metric. Also check the reverse: that a
   run leaves the caller's context untouched.
2. **P3-02.** Hand `run_experiment` a dataset directly (that is the bypass
   that failed) at every length around `warmup + min_bars`, and confirm
   sufficient windows still complete — the fix must not make every
   walk-forward INVALID.
3. **P3-03.** Stretch or shrink a stored candle by any amount, on any
   supported timeframe, at the first/middle/last interval; try to construct
   a `Dataset` by hand and run the engine on it (bypassing the loader) and
   confirm the runtime guard refuses the fill; then try to insert an early
   fill directly in SQL on PostgreSQL.
4. **P3-04.** Put a REJECTED issue at the first, last and outside the
   requested range; try open-ended ranges on both sides; confirm WARNING
   still completes and that a PARTIAL collection with a tolerated gap is not
   rejected indiscriminately.
5. **Regression.** Re-run the Phase 1 and Phase 2 independent suites and the
   accepted metric examples — the deterministic-context change touches every
   number in the engine, so any drift in the hand-computed examples
   (profit/loss/open/sequential) would show there.

## 6. What changed that a reviewer might not expect

* **A new column and migration.** `signal_bar_close_time` was added rather
  than inferring the rule from open times. It is a second revision
  (`9f2c41d7ba85`), not an edit of `687b325adec0`, so an already-migrated
  database upgrades cleanly.
* **`ROUND_HALF_EVEN` for intermediates.** The declared context needs *a*
  rounding mode; intermediates are carried at 60 digits and every reported
  or stored number is quantised with its own explicit mode, so the
  documented behaviour is unchanged. Asserted by
  `test_p3_01_the_documented_final_rounding_is_unchanged`.
* **A new order status.** `REJECTED_SIGNAL_NOT_CLOSED` appears in
  `simulated_orders.status`. No existing status changed meaning.

## 7. Known limitations

Unchanged from docs/phase-3.md §10, plus two the fixes introduce:

1. Spot, long-only, one position per symbol; one symbol per experiment.
2. Candle-granularity fills only — no stop/limit orders, no partial fills.
3. A single taker fee rate; slippage is a fixed proportional assumption.
4. Benchmark is buy-and-hold on the same symbol, not an index.
5. No optimisation, no parameter search, no AI-generated strategies.
6. Immutability is trigger-enforced on PostgreSQL only; SQLite has the ORM
   guard.
7. Walk-forward is supported, not automated.
8. **The duration check assumes fixed-length timeframes** — exactly the set
   this project supports. A calendar-month timeframe would need different
   arithmetic and remains unsupported.
9. **Quality issues with no `open_time`** (series-level records) are not
   matched by the range query, which compares `open_time`. Stated as a
   boundary of the P3-04 fix rather than a claim that it is right for every
   future issue kind.
10. **CI has still never run.** Unchanged; cause undetermined. Every gate
    above was executed locally.
11. Carried over from Phase 1: `/info` is unauthenticated, readiness proves
    connectivity rather than schema version, the lock file has no hashes,
    and free-text credential detection remains heuristic.

## 8. What this phase still does not claim

* No metric here is a prediction; every stored metric payload says so.
* The baselines are fixtures, not recommendations.
* The look-ahead boundary stops mistakes, not sabotage — code that reaches
  for `history._bars` can defeat it, as with `PublicMarketDataClient`.
* Determinism is now asserted across ambient decimal contexts, engines
  (SQLite/PostgreSQL) and repeated runs. It is **not** a claim about a
  different Python build, a different `decimal` implementation, or a future
  second engine; cross-engine agreement will be a test when an adapter
  exists.

## 9. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `56ed4a5f74b67cf129227875798163713cbc651b` |
| Review SHA | stated in the accompanying reply |

## 10. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/QA_REPORT_PHASE3.md` / `.json` | The Phase 3 review being answered | No |
| `reports/evidence/phase3_independent/`, `reports/phase3_snapshot/` | The reviewer's tests and snapshot — untouched | No |
| `reports/evidence/phase3/` | The first Phase 3 submission's evidence | No |
| `reports/evidence/phase3_fix/` | **This round's evidence** | New |

**Not merged. Phase 4 not started.** Independent verification comes first.
