# QA Handoff — Atlas AI Phase 3, P3A-01 (lossless canonical configuration identity)

Contract for the independent review: what changed, how to verify it, and
what it does **not** claim.

---

## 1. Scope

| Field | Value |
|---|---|
| Reviewed commit | `3cf97a4cdeed1d6832a895484e126f306ca57b13` — **FAIL**, one defect |
| Defect | **P3A-01** — canonicalisation silently rounded an accepted configuration value, colliding config hashes and breaking replay |
| Accepted in that review, not reopened | P3-02, P3-03, P3-04, P3R-01, P3R-02, P3R-03, migrations, infrastructure |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §8 |
| Out of scope | Phase 4; live trading (permanently); Phase 1 and Phase 2 |

Reproduced first, with the reviewer's test file unmodified: **3 failed, 92
passed** (`reports/evidence/phase3_accepted_fix/00_reproduction.txt`). The
three are the two required by §1 of the brief plus its PostgreSQL parameter.
All three now pass; the file is **95 passed, 0 failed**.

## 2. Root cause

The P3R-03 fix replaced `str(Decimal)` with
`format(value.normalize(), "f")` inside the deterministic context.
`normalize()` is **arithmetic**: it rounds to the context's precision before
returning. At `prec=60` an accepted `min_order_quote` of
`Decimal("10." + "0"*59 + "1")` — 10 + 10⁻⁶⁰, 62 significant digits, and a
value both `BacktestConfig` and `Settings` accept — canonicalised to `"10"`.

Three consequences, all reproduced:

1. **Colliding identity.** `config_hash` for the threshold `10` and for
   `10 + 10⁻⁶⁰` was byte-identical, although the two make the simulator
   decide differently (`FILLED` vs `SKIPPED_MIN_NOTIONAL`, an exact
   comparison in `app/backtest/execution.py`).
2. **Lossy storage.** The experiment's stored `config` held `"10"`, not the
   value the run actually used.
3. **Broken replay.** `BacktestConfig.from_canonical(stored.config)` rebuilt
   the *wrong* configuration, so replaying the stored experiment produced
   FILLED where the original produced SKIPPED_MIN_NOTIONAL — the
   reproducibility claim the whole phase rests on.

My error, and a plain one: I fixed a *spelling* problem with an operation
that changes *values*.

## 3. Implementation, and why it is lossless

`canonical_decimal_text()` in `app/backtest/config.py` now performs **no
Decimal arithmetic at all**. It reads the value's own exact representation
with `as_tuple()` — a property of the object, not of any context — and
rewrites it as text:

| Element | Rule |
|---|---|
| **sign** | `-` only for a negative **non-zero** value |
| **coefficient digits** | taken verbatim from the tuple |
| **trailing zeros** | dropped by raising the exponent one per digit. Exact by construction: `d0 × 10^e` *is* `d × 10^(e+1)`, so `10`, `10.0` and `1E+1` become one string and nothing is rounded away |
| **leading zeros** | none, except the single `0` before the point when `|value| < 1` (`1E-8` → `0.00000001`) |
| **signed zero** | every spelling — `0`, `-0`, `0.0`, `-0.0`, `0E-12`, `-0E+5` — is `"0"`; zero has no sign as a number, and the sign was the only thing that could differ |
| **notation** | always fixed-point, never scientific: an exponent marker is what made the previous spelling `capitals`-dependent, so there is none to get wrong |

**Why it cannot round.** The only operations are `as_tuple()`, list/`str`
manipulation and concatenation. No `+`, `*`, `/`, `quantize`, `normalize` or
`+value` appears, so precision, rounding, `Emin`/`Emax`, traps and flags have
nothing to act on. The property is asserted directly:
`Decimal(canonical_decimal_text(v)) == v` for every value in the regression
matrix, including the 62-digit threshold and
`99999999999999999999.999999999999999999`.

**Determinism across versions.** `Decimal.as_tuple()` and string slicing are
specified language behaviour, not CPython implementation detail, so the
output is identical on 3.11 (host) and 3.12 (image) — exercised on both, see
§5 and §6.

**No context side effects.** The function never enters a context manager, so
it cannot raise a flag or trip a trap, and the caller's context is trivially
unchanged. Asserted anyway (prec, rounding, Emin, Emax, capitals, clamp,
flags **and** traps compared before and after) under eleven hostile contexts.

**What was not done**, per the brief: precision was not raised to a larger
arbitrary number, and no new rejection was introduced — the configuration
domain is unchanged and the reviewer's value is still accepted.

## 4. Files changed

| File | Change |
|---|---|
| `app/backtest/config.py` | `canonical_decimal_text()` rewritten on `as_tuple()`; the docstring records each canonicalisation rule and why `normalize()` was wrong |
| `tests/unit/test_phase3_regressions.py` | **+61 cases**: the equivalence/distinctness matrix, signed zero, round-trip, nested strategy parameters, eleven hostile contexts, the two-threshold decision, and store → reload → replay |
| `docs/phase-3.md` | the canonical-form rules as a table; review history; one new limitation |

No other production file changed. `canonical()`, `from_canonical()`,
`config_hash()`, the engine, the dataset policy and the migrations are
untouched.

**No independent QA test was modified.** `git status --porcelain reports/`
shows the reviewer's files untouched; the only new path under `reports/` is
this round's evidence.

## 5. Behavioural identity — the exact case from §3 of the brief

Verified in `test_p3a_01_*` and re-verified inside Docker:

| Claim | Result |
|---|---|
| A = `Decimal("10")`, B = `Decimal("10." + "0"*59 + "1")` are numerically distinct | ✅ `B > A` |
| `canonical(A) != canonical(B)` | ✅ `"10"` vs a 63-character fixed-point string |
| `config_hash(A) != config_hash(B)` | ✅ |
| A produces FILLED | ✅ notional 10 meets a threshold of 10 |
| B produces SKIPPED_MIN_NOTIONAL | ✅ |
| Persist B, reload the stored canonical config, reconstruct, replay | ✅ still SKIPPED_MIN_NOTIONAL, same `config_hash` |
| The persisted configuration does not become A | ✅ `Decimal(stored["min_order_quote"]) == B` |

## 6. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9 (host), Python 3.12 (image),
PostgreSQL 16.10 on loopback 55432. Evidence:
`reports/evidence/phase3_accepted_fix/`, one numbered log per command, each
ending in its `EXIT=`.

| Suite | Result | exit | Log |
|---|---|---:|---|
| **The reviewer's determinism file**, unmodified | **95 passed** — was 92 passed / **3 failed** | 0 | `01_final_determinism.txt` |
| **All Phase 3 independent suites** (7 files) | **247 passed, 2 skipped** | 0 | `02_phase3_independent_all.txt` |
| Default project suite | **877 passed**, 72 deselected | 0 | `03_full_suite.txt` |
| PostgreSQL 16.10 integration | **64 passed, 1 skipped** | 0 | `04_postgres_integration.txt` |
| Live public exchange (`-m network`) | **7 passed** | 0 | `05_network.txt` |
| `ruff check .` | All checks passed! | 0 | `06_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `07_pip_check.txt` |
| Phase 1 independent suites, unmodified | **74 passed** | 0 | `08_phase1_independent.txt` |
| Phase 2 independent suites, unmodified | **80 passed, 3 skipped** | 0 | `09_phase2_independent.txt` |
| Migration chain on PostgreSQL | upgrade → check → downgrade → upgrade, all ok | 0 | `10_migration_chain.txt` |
| Docker build + Compose acceptance | **42 gate rows, all PASS** | 0 | `11_docker_acceptance_stdout.txt` |

**Project suite: 949 pytest cases executed — PASS 948, FAIL 0, SKIP 1,
BLOCKED 0.** (877 default + 65 integration + 7 network.) The one skip is
`tests/integration/test_postgres.py:266`, the opt-in server restart; it is
**not** counted as a pass. This round added **61** permanent cases.

Skips outside the project suite, none counted as passing: 2 in the
reviewer's Phase 3 suites (its own SQLite-dialect skips) and 3 in the
reviewer's Phase 2 suite.

One note on running the reviewer's `test_migration_backfill.py`: it shells
out to `python -m alembic`, which reads **`DATABASE_URL`**, not
`ATLAS_TEST_DATABASE_URL`. With only the latter exported it fails to
authenticate against the default DSN. Exporting both against the same
disposable cluster runs it green (2 passed) — an invocation detail, not a
product change, and recorded in the log header.

### Docker

Built `--no-cache` from the working tree, throwaway Compose project,
ephemeral loopback ports; stack and volumes removed, `.env` deleted in
`finally`, all images removed afterwards. Every earlier gate still passes
(build, `pip check`, lock-vs-installed under Linux markers, non-root user,
healthy services, migrations up/check/down/up, `/health`, `/info`
`dry_run_only: true` + `live_trading_supported: false`, no secret in logs,
persistence across restart, Phase 2 collector, deterministic backtest twice,
immutability trigger, no order-placement surface and no freqtrade, the
P3-01..04 gate and the P3R decimal gate). One gate was added —
**`docker-p3a-replay`** — which inside the container reports:

```
P3A-01 ok: canonical text is exact, 63 characters
P3A-01 ok: identical under 5 hostile contexts, caller context intact
P3A-01 ok: distinct thresholds -> distinct config hashes
P3A-01 ok: the threshold changes the order decision
P3A-01 ok: persisted config replays skipped_min_notional
```

Log: `docker-p3a-replay.log`.

## 7. Known limitations

1. Spot, long-only, one position per symbol; one symbol per experiment.
2. Candle-granularity fills only — no stop/limit orders, no partial fills.
3. A single taker fee rate; slippage is a fixed proportional assumption.
4. Benchmark is buy-and-hold on the same symbol, not an index.
5. No optimisation, no parameter search, no AI-generated strategies.
6. Immutability is trigger-enforced on PostgreSQL only; SQLite has the ORM
   guard.
7. Walk-forward is supported, not automated.
8. The duration check assumes fixed-length timeframes — the set this project
   supports.
9. Quality issues with no `open_time` are not matched by the range query.
10. **CI has still never run.** Unchanged; cause undetermined. Every gate
    above was executed locally.
11. Carried over from Phase 1: `/info` is unauthenticated, readiness proves
    connectivity rather than schema version, the lock file has no hashes,
    and free-text credential detection remains heuristic.
12. Determinism is asserted across ambient decimal contexts, engines,
    repeated runs and both Python versions in use. It is not a claim about a
    different `decimal` implementation.
13. **The canonical form is fixed-point, so its length follows the
    exponent.** `Decimal("1E+100000")` would render as a 100 001-character
    string. The fields that drive the simulation are bounded by `Settings`;
    `min_order_quote` deliberately has only a non-negative bound, because
    the reviewer's accepted value depends on that. Recorded rather than
    capped — inventing a precision limit here is exactly what P3A-01
    punished.
14. **`ExactDecimal`/`SignedExactDecimal` bind through `localcontext()`**
    (accepted Phase 1/2 code, out of scope). Reading is unaffected; writing
    a candle under an extreme ambient `Emax` would raise from the type
    itself.

## 8. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `3cf97a4cdeed1d6832a895484e126f306ca57b13` |
| Review SHA | stated in the accompanying reply |

## 9. Independent QA instructions

```powershell
git checkout fix/phase1-qa-remediation
git log -1 --format=%H
git diff --stat 3cf97a4cdeed1d6832a895484e126f306ca57b13 HEAD   # one production file

.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
$env:DATABASE_URL = $env:ATLAS_TEST_DATABASE_URL     # test_migration_backfill.py shells out to alembic
.venv/Scripts/python.exe -m pytest -m integration -rs
.venv/Scripts/python.exe -m pytest reports/evidence/phase3_accepted/test_final_determinism.py -c pyproject.toml -rs
.venv/Scripts/python.exe scripts/local_postgres.py destroy
```

Worth attacking specifically:

1. **Losslessness.** Any accepted Decimal, however many digits or however
   extreme the exponent: assert `Decimal(canonical(v)) == v`. A
   counter-example would mean the string rendering is wrong, since no
   arithmetic is involved.
2. **Equivalence vs distinctness.** Values that are equal must canonicalise
   identically (`10`/`10.0`/`1E+1`, every zero); values that differ by one
   unit in the last place, at any scale, must not.
3. **Context independence.** The eleven contexts in the regression matrix
   plus your own; check that no flag is raised and no trap fires as a side
   effect.
4. **Replay.** Persist a configuration with an awkward threshold, reload,
   reconstruct, replay, and compare the order status *and* the hash — on
   both engines and in the image.
5. **Non-regression.** P3R-01/02/03, gap verdicts, fingerprints, stored
   decimal loading, execution timing, walk-forward warm-up, metric context
   independence, look-ahead, accounting and immutability all still pass in
   `02_phase3_independent_all.txt`; re-run them rather than taking that log
   on trust.

**Not merged. Phase 4 not started.** Independent verification comes first.
