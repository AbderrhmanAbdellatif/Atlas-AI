# QA Handoff — Atlas AI Phase 3 (backtesting and strategy research)

Contract for the independent review: what changed, how to verify it, and
what it does **not** claim.

---

## 1. Scope and baseline

| Field | Value |
|---|---|
| Accepted baseline | `3941250cf2ec178d3a2c8798797ee4a48256ce87` — Phase 2 accepted, 711 PASS / 0 FAIL / 0 BLOCKED |
| Baseline verification | `HEAD` was **byte-identical** to that commit before implementation: `git diff --stat 3941250… HEAD` was empty (`reports/evidence/phase3/00_baseline_freeze.txt`) |
| Pre-Phase-3 test inventory | 552 cases (507 default, 38 integration, 7 network) — all preserved, none modified |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §10 |
| Purpose | Phase 3: deterministic backtesting, strategy contract, baselines, metrics, experiment persistence, walk-forward support |
| Out of scope | Phase 4; live trading (permanently); authenticated exchange access |

No Phase 1 or Phase 2 behaviour was changed. The edits to existing files are
additive: six new settings fields, three new models, one new migration, one
new column type, and nine names added to the logging allow-list (§4).

## 2. Architecture decision, documented before implementation

The brief asked for a choice between adopting **Freqtrade** as the engine and
an **Atlas-native** simulator with a future Freqtrade adapter. We chose the
Atlas-native simulator. Full reasoning and the trade-offs given up are in
**docs/phase-3.md §1**; the decisive one is the security boundary: Freqtrade
is a live trading bot, so installing it puts `create_order`, `cancel_order`
and exchange authentication in the image, where only configuration separates
Atlas from a live order. Phase 3 §13 requires that no such path exist at all.
Second: Freqtrade computes in float, and Phase 2's accepted contract is exact
`NUMERIC(38, 18)`.

The option is kept open rather than closed: `BacktestEngine` is a `Protocol`,
the simulator is one implementation (`engine_id = "atlas-native-v1"`), and
every experiment records the engine that produced it, so a Freqtrade adapter
can be added later behind that seam for cross-checking. docs/architecture.md
§8 records the amendment to the original diagram.

## 3. What was built

| Module | Responsibility |
|---|---|
| `app/backtest/bars.py` | `Bar`, `PositionView`, and `BarHistory` — the look-ahead boundary |
| `app/backtest/dataset.py` | canonical dataset loading, the data-quality policy, SHA-256 dataset identity |
| `app/backtest/splits.py` | chronological train/validation/test and rolling walk-forward windows |
| `app/backtest/config.py` | `BacktestConfig` (capital, fees, slippage, sizing, precision, convention) + config hashing; fixes the decimal context and rounding directions |
| `app/backtest/portfolio.py` | cash and one long position, exact `Decimal`; cannot go negative, cannot short |
| `app/backtest/execution.py` | signal → fill, or a **recorded refusal** with a status |
| `app/backtest/engine.py` | `BacktestEngine` protocol + the deterministic simulator |
| `app/backtest/repository.py` | insert-only experiment persistence |
| `app/backtest/service.py` | orchestration; the only module holding a `Session` |
| `app/strategies/base.py` | `Signal`, the `Strategy` protocol |
| `app/strategies/baselines.py` | `BuyAndHold`, `MovingAverageCrossover`, `NoTrade` (fixtures, not recommendations) |
| `app/evaluation/metrics.py` | the metric set, defined in docs/phase-3.md §8 |
| `scripts/backtest_smoke.py` | deployment check: two identical runs inside the image |

Database: `experiments`, `simulated_orders`, `simulated_trades` in migration
`687b325adec0`, plus `SignedExactDecimal` for signed PnL (§4).

The execution model, data-quality policy, strategy contract, look-ahead
protections, metric definitions, walk-forward design and known limitations
are all in **docs/phase-3.md** (§3-§10) rather than restated here.

## 4. Three decisions a reviewer should look at first

**(a) `SignedExactDecimal` — a new column type.** A realised PnL is signed,
and `ExactDecimal` deliberately rejects negatives: its zero-padded SQLite
text only orders non-negative values, which is exactly what P2F-01 was about.
Storing a magnitude plus a direction column would have avoided the new type
and introduced a sign convention waiting to be misread. Instead the sign is
kept and the ordering is fixed: on SQLite the value is stored **offset by
10^20** and zero-padded to 40 characters, so the stored text is always
non-negative and lexicographic order still equals numeric order *through
zero*. PostgreSQL stores the real signed `NUMERIC(38, 18)`. Ordering and
`< 0` / `> 0` comparisons are asserted in SQL on both engines
(`tests/unit/test_signed_decimal.py`, and the PostgreSQL half in
`tests/integration/test_backtest_postgres.py`).

**(b) Immutability is enforced twice, and the asymmetry is stated.** A
PostgreSQL trigger rejects `UPDATE` and `DELETE` on all three tables — so a
`psql` session or a future non-Python writer is covered — and an ORM
`before_update`/`before_delete` guard raises `ImmutableExperimentError` for
anything going through the models. **SQLite has only the ORM guard**;
docs/phase-3.md §7 says so rather than implying parity. Re-running the same
configuration is explicitly allowed and creates a *new* row with the same
`config_hash` and `dataset_fingerprint`, which is what makes reproducibility
checkable instead of unrepeatable.

**(c) Nine names were added to the Phase 1 logging allow-list.** The Phase 1
guard `test_every_field_the_application_logs_is_on_the_allow_list` failed on
the first full run against the new modules — the guard working as designed.
Rather than weaken it, `SAFE_DIAGNOSTIC_FIELDS` in `app/errors.py` gained
`experiment_id`, `strategy`, `symbol`, `timeframe`, `status`, `reason`,
`bars`, `trades`, `orders`, each with the reason it cannot carry a secret
(generated UUID, code constant, validated configuration value, enum member,
integer count). Free-text fields — exception messages, detail strings — are
still not on the list and still are not logged.

## 5. The mandatory acceptance criteria (brief §10)

One test per bullet, named after it, in `tests/unit/test_phase3_acceptance.py`:

| Criterion | Test prefix | Result |
|---|---|---|
| strategy at T cannot access T+1 | `test_acceptance_1_*` | 2 cases, PASS |
| incomplete candles cannot be used | `test_acceptance_2_*` | 2 cases, PASS |
| changing a future candle cannot change an earlier decision | `test_acceptance_3_*` | 2 cases, PASS |
| repeated runs with identical inputs are identical | `test_acceptance_4_*` | 2 cases, PASS |
| fees affect results correctly | `test_acceptance_5_*` | 2 cases, PASS |
| slippage affects results correctly | `test_acceptance_6_*` | 2 cases, PASS |
| missing-data policy is enforced | `test_acceptance_7_*` | 2 cases, PASS |
| timezone handling remains UTC | `test_acceptance_8_*` | 4 cases, PASS |
| dataset ordering does not change results | `test_acceptance_9_*` | 3 cases, PASS |

Criterion 3 is asserted both in memory and through the database, and it also
checks that the change *did* reach the final result, so the test cannot pass
vacuously. Criterion 7 additionally asserts that the missing hour is still
missing afterwards — nothing is ever fabricated to fill a gap.

## 6. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`. PostgreSQL 16.10
from `scripts/local_postgres.py` on loopback port 55432. Evidence:
`reports/evidence/phase3/`, one numbered log per command, each ending in its
`EXIT=`.

```powershell
.venv/Scripts/python.exe -m pytest                                    # 01
$env:ATLAS_TEST_DATABASE_URL = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/atlas_test"
.venv/Scripts/python.exe -m pytest -m integration -rsx                # 02
$env:ATLAS_ALLOW_NETWORK_TESTS = "1"; .venv/Scripts/python.exe -m pytest -m network -rs   # 03
.venv/Scripts/python.exe -m ruff check .                              # 04
.venv/Scripts/python.exe -m pip check                                 # 05
.venv/Scripts/python.exe -m pytest <Phase 1 modules>                  # 06
.venv/Scripts/python.exe -m pytest <Phase 2 modules>                  # 07
.venv/Scripts/python.exe -m pytest <Phase 3 unit modules>             # 08
.venv/Scripts/python.exe reports/evidence/phase3/run_docker_acceptance.py  # 09
.venv/Scripts/python.exe -m pytest tests/integration/test_backtest_postgres.py -m integration  # 10
alembic upgrade head / check / downgrade base / upgrade head          # 11
.venv/Scripts/python.exe scripts/backtest_smoke.py --json             # 12
```

| Suite | Result | exit | Log |
|---|---|---:|---|
| Default project suite | **689 passed**, 66 deselected | 0 | `01_full_suite.txt` |
| PostgreSQL 16.10 integration | **58 passed, 1 skipped** | 0 | `02_postgres_integration.txt` |
| Live public exchange (`-m network`) | **7 passed** | 0 | `03_network.txt` |
| `ruff check .` | All checks passed! | 0 | `04_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `05_pip_check.txt` |
| Phase 1 regressions (10 modules) | **323 passed** | 0 | `06_phase1_regressions.txt` |
| Phase 2 regressions (5 modules) | **175 passed** | 0 | `07_phase2_regressions.txt` |
| Phase 3 unit suites (9 modules) | **182 passed** | 0 | `08_phase3_unit.txt` |
| Phase 3 PostgreSQL suite | **21 passed** | 0 | `10_phase3_postgres.txt` |
| Migration chain on PostgreSQL | upgrade → check → downgrade → upgrade, all ok | 0 | `11_migration_chain.txt` |
| Deterministic backtest smoke | 6/6 checks PASS | 0 | `12_backtest_smoke.txt` |

**Executed 755 pytest cases: PASS 754, FAIL 0, SKIP 1, BLOCKED 0.**

The one skip is `tests/integration/test_postgres.py:266` (restarting the test
server), opt-in via `ATLAS_PG_ALLOW_RESTART=1`. It is **not** counted as a
pass. The 689 / 58+1 / 7 figures partition the same 755 cases by marker;
Phase 3 added **203** of them (182 unit + 21 PostgreSQL).

### Docker build and Compose acceptance

`09_docker_acceptance_stdout.txt`, `docker-acceptance.json`, one log per
gate. Built `--no-cache` from the working tree, in a throwaway Compose
project on ephemeral loopback ports. **36 gate rows, all PASS**, including
every Phase 2 gate plus five new ones:

| Gate | Result |
|---|---|
| `docker build --no-cache` | **PASS** |
| `pip check` in the image / locked vs installed under Linux markers | **PASS** / 59 packages, 0 drift |
| Container user | `atlas` (non-root) |
| `compose up --wait` | both services **healthy** |
| Migrations in the container | `upgrade head` → `check` → `downgrade base` → `upgrade head`, all exit 0 |
| `/health`, `/health/ready`, `/info` | ok / ok / `dry_run_only: true`, `live_trading_supported: false` |
| Compose password in logs or responses | **0 occurrences** |
| Persistence across `compose restart` | row read back |
| **`docker-phase2-collector`** (new) | Phase 2 regression *inside the image*: 5 candles stored through the collector repository, exact decimals read back, signed-zero volume still stored as `0` |
| **`docker-phase3-backtest`** (new) | `scripts/backtest_smoke.py` — 6/6 checks PASS against containerised PostgreSQL |
| **`docker-phase3-deterministic`** (new) | run a second time: same `config_hash` and same `dataset_fingerprint` |
| **`docker-phase3-immutability`** (new) | an `UPDATE experiments …` issued inside the container is refused by the trigger |
| **`docker-phase3-simulation-only`** (new) | no module under `app.` exposes `create_order`, `cancel_order`, `withdraw` or `transfer_out`; `freqtrade` is **not installed** |
| Teardown | `compose down -v --remove-orphans`, exit 0 |

All infrastructure was disposable: the cluster is `scripts/local_postgres.py`
on 55432, the Compose stack and its volumes were removed, the throwaway
`.env` was written for the run and deleted in `finally`, and both images were
removed afterwards. No user database was touched.

## 7. Independent QA instructions (for Astra Codex)

```powershell
git fetch --all
git checkout fix/phase1-qa-remediation
git log -1 --format=%H            # must equal the SHA in section 10
git diff --stat 3941250cf2ec178d3a2c8798797ee4a48256ce87 HEAD   # the Phase 3 change set

python -m venv .venv ; .venv/Scripts/pip install -r requirements.lock.txt
.venv/Scripts/python.exe -m pytest                       # default markers
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check

.venv/Scripts/python.exe scripts/local_postgres.py init
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
.venv/Scripts/python.exe -m pytest -m integration -rs
.venv/Scripts/python.exe scripts/local_postgres.py destroy   # disposable

$env:ATLAS_ALLOW_NETWORK_TESTS = "1"
.venv/Scripts/python.exe -m pytest -m network -rs        # public endpoints only
```

Please target these claims specifically — each is meant to be falsifiable:

1. **Look-ahead.** Try to reach bar T+1 from a strategy by any route:
   `history[i+1]`, a negative index, a slice, `closes(n)` with a large `n`,
   `bars()`, iteration, or `len()`. Then check the persisted
   `simulated_orders`: `execution_bar_open_time > signal_bar_open_time` is
   also a CHECK constraint, so try to insert a same-bar fill in raw SQL.
2. **Determinism.** Run the same config twice and diff orders, trades, the
   equity curve and every metric. Then run it on SQLite and on PostgreSQL
   and diff across engines (we assert this, please try to break it).
3. **The data-quality policy.** Delete one candle from a stored series and
   confirm the experiment is INVALID with `missing_intervals` and that
   nothing was inserted to fill the hole. Try an unclosed candle, a stale
   open-ended range, a recorded `rejected` quality issue, and a series
   shorter than the strategy's warm-up.
4. **Immutability.** `UPDATE`/`DELETE` on `experiments`,
   `simulated_orders`, `simulated_trades` from raw SQL on PostgreSQL, and
   through the ORM on SQLite. Confirm a re-run still creates a second row.
5. **Signed decimals.** Store PnL values around zero and at the range
   boundaries; check `ORDER BY pnl_quote`, `< 0` and `> 0` in SQL on both
   engines, and that every digit survives a round trip.
6. **The simulation-only boundary.** Grep the whole tree and the built image
   for order placement, credentials, leverage or withdrawal paths;
   `pip freeze` inside the image (there is no `freqtrade`, no exchange key
   field anywhere in `Settings`).
7. **Metrics.** Re-derive `total_return`, `max_drawdown`, `exposure`,
   `turnover` and `fees_paid` by hand from the stored orders for one
   experiment, and check `sharpe_ratio` is `null` (not 0) when the equity
   curve is flat.
8. **Arithmetic.** Look for any `float` in the money path
   (`app/backtest/**`, `app/evaluation/**`). There should be none.

Reference values for the smoke dataset are in
`reports/evidence/phase3/12_backtest_smoke.txt`, including the dataset
fingerprint and config hash.

## 8. Known limitations

Repeated from docs/phase-3.md §10 so a reviewer does not have to find them:

1. **Spot, long-only, one position per symbol.** No shorting, no leverage,
   no futures — enforced by the absence of the code.
2. **One symbol per experiment.** The schema allows more; the engine does not.
3. **Candle-granularity fills only.** No stop/limit orders, no partial
   fills, no intrabar path — it is unknowable from OHLCV.
4. **A single taker fee rate**; no maker/taker split, no tiers.
5. **Slippage is a fixed proportional rate** — a modelling assumption, not a
   measurement of depth or spread.
6. **Benchmark is buy-and-hold on the same symbol**, not an index.
7. **No optimisation, no parameter search, no AI-generated strategies.** The
   baselines are fixtures; none is an investment recommendation.
8. **Immutability is trigger-enforced on PostgreSQL only**; SQLite relies on
   the ORM guard.
9. **`code_version`** records `ATLAS_CODE_VERSION` or the git SHA when
   available and `null` otherwise — never a guess.
10. **Walk-forward is supported, not automated.** Windows are produced and
    recorded; nothing selects between them yet.
11. **CI has still never run.** Unchanged since Phase 1; cause undetermined,
    `.github/workflows/probe.yml` waits to discriminate it. Every gate above
    was executed locally instead.
12. Carried over: `/info` is unauthenticated, readiness proves connectivity
    rather than schema version, the lock file has no hashes, and free-text
    credential detection remains heuristic.

## 9. What this phase does **not** claim

* No backtest metric here is a prediction. Every stored metric payload
  carries that sentence in the row itself.
* The baselines are not expected to be profitable and were not selected for
  their results.
* The look-ahead boundary stops mistakes, not sabotage: as with
  `PublicMarketDataClient` in Phase 2, Python has no real privacy, so code
  that deliberately reaches for `history._bars` can defeat it.
* A passing backtest says nothing about execution in a live market, which
  this system does not do and will not do.

## 10. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `3941250cf2ec178d3a2c8798797ee4a48256ce87` |
| Review SHA | stated in the accompanying reply |

## 11. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/QA_REPORT*.md` / `.json` | All prior reviews, including the Phase 2 acceptance | No |
| `reports/qa_tests/`, `reports/evidence/phase2_*`, `reports/phase2_*_snapshot/` | The reviewer's own tests and snapshots — untouched | No |
| `reports/evidence/phase3/` | **This phase's evidence**, including `run_docker_acceptance.py` | New |

**Not merged. Phase 4 not started.** Independent verification comes first.
