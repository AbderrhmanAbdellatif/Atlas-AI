# QA Handoff — Atlas AI Phase 3, final determinism remediation (P3R-01 … P3R-03)

Contract for the independent review: what changed, how to verify it, and
what it does **not** claim.

---

## 1. Scope

| Field | Value |
|---|---|
| Reviewed commit | `fc2c734787a4d1e017f3550a7ae82888cc3e1fa3` — **FAIL**, three remaining determinism defects |
| Verified PASS in that review, not reopened | P3-02 (warm-up per slice), P3-03 (candle timing), P3-04 (requested-range quality) |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §8 |
| Purpose | Complete P3-01: make every Decimal-derived **identity and policy verdict** context-independent |
| Out of scope | Phase 4; live trading (permanently); redesigning Phase 1 or Phase 2 |

Reproduced first, with the reviewer's tests unmodified: **6 failed, 71
passed** (`reports/evidence/phase3_final_fix/00_reproduction.txt`). All six
now pass; the two files are **77 passed, 0 failed**.

P3-02/03/04 were not touched. Their regression tests, and the reviewer's
own cases for them, still pass — evidence in §4.

## 2. Root cause and fix

The Phase 3 remediation fixed the *arithmetic* paths. These three are the
paths that derive an **identity** or a **verdict**, and each was still
reading `decimal.getcontext()` in a different way.

### P3R-01 — the gap verdict depended on ambient precision (High)

**Cause.** `app/backtest/dataset.py` computed
`Decimal(len(missing)) / Decimal(len(expected))` and compared it with
`policy.max_missing_fraction`. Division rounds to the *current* context's
precision, so one missing interval in three became `0.333333` under
`prec=6` — below a tolerance of `0.3333333`, and the dataset the policy
forbids was simulated instead of refused.

**Fix.** No division at all. `Decimal.as_integer_ratio()` gives the
tolerance's exact numerator and denominator, and the verdict becomes a
comparison between Python **ints**:

```python
numerator, denominator = tolerance.as_integer_ratio()
return missing * denominator > numerator * expected
```

Unbounded, exact, and unreachable by any decimal context — the "exact
comparison that avoids context-dependent division" option in the brief. The
percentage that appears in the error *message* is computed separately,
inside the declared context, and is explicitly not the thing compared: a
number that rounds must never be a policy input.

### P3R-02 — the fingerprint inherited exponent limits and traps (Medium)

**Cause.** `_canonical_decimal` used `with localcontext() as ctx: ctx.prec =
…` — a *partial copy* of the caller's context. `Emin`, `Emax`, `rounding`,
`traps` and `flags` all leaked in, so `value.quantize(...)` on a valid
stored price of `10000000000.000000000000000001` raised
`decimal.InvalidOperation` under a caller's `Emax=9`. Valid data became
unloadable because of a Python setting nobody recorded.

**Fix.** The complete project context: `with deterministic():`, which
installs a copy of `DETERMINISTIC_CONTEXT` (prec 60, `Emin=-999_999`,
`Emax=999_999`, fixed rounding, fixed traps, empty flags). The 18-decimal
canonical form and every fingerprint value are unchanged — the same stored
dataset still produces the same fingerprint, now under every caller
context — and the caller's context is restored on exit because
`localcontext(ctx)` installs a copy.

### P3R-03 — the config hash inherited `capitals` (Medium)

**Cause.** `BacktestConfig.canonical()` spelled its decimals with
`str(Decimal)`, whose exponent marker is `E` or `e` depending on the
context's `capitals` flag. The same `Decimal("1E+3")` therefore hashed two
ways, giving one configuration two identities. `config_hash` also passed
`default=str` to `json.dumps`, so any Decimal in a strategy's parameters had
the same problem.

**Fix.** One canonical spelling, `canonical_decimal_text()` in
`app/backtest/config.py`:

```python
with deterministic():
    if not value.is_finite():
        raise ValueError(...)          # NaN/Inf are not configuration values
    if value.is_zero():
        return "0"                     # 0, -0, 0.000 and 0E-12 agree
    return format(value.normalize(), "f")
```

* `normalize()` removes the exponent's freedom, so `1E+3`, `1000` and
  `1000.00` are one string — they are one number;
* `format(..., "f")` never emits an exponent, so no `E`/`e` and no
  `capitals` dependency;
* genuinely different values still differ (`10` vs `10.5`, `1E-8` vs
  `1E-9`);
* it is independent of precision, rounding, `Emax`/`Emin` and traps, and it
  does not mutate its argument (`Decimal` is immutable; `normalize` returns
  a new object).

Every Decimal entering an identity uses it: the six config fields, and
strategy parameters through a `_json_default` hook that replaces
`default=str`.

### §4 audit — the adjacent boundaries

Scoped exactly as instructed (fingerprint construction, config-hash
serialisation, quality ratios, and the helpers those paths call):

* **`Metrics.as_dict()`** spelled metric values with `str()` too, so a
  stored metrics payload could differ in text without any number differing.
  Now `canonical_decimal_text()`; the values are unchanged and still
  round-trip (`Decimal(text) == value`).
* **`config_from_settings` / `policy_from_settings`** round-tripped already
  exact Decimals through `str()`. Now passed straight through.
* **`DataQualityPolicy.__post_init__`** compares Decimals — comparison does
  not round, so it is context-free already.
* **`to_milliseconds`** in a fingerprint row is integer/float epoch
  arithmetic with no Decimal involved.
* **`ExactDecimal` / `SignedExactDecimal`** (Phase 1/2, accepted) still use
  `localcontext()` when *binding*. Reading is unaffected, so no Phase 3 path
  depends on it, and the reviewer explicitly scoped the accepted Phase 2
  precision behaviour out. Left unchanged and recorded as a limitation
  (§7.13) rather than quietly modified.

## 3. Files changed

| File | Change |
|---|---|
| `app/backtest/dataset.py` | `exceeds_missing_tolerance()` (exact integer verdict) and `_format_fraction()` for the message; the fingerprint canonicaliser uses `deterministic()` |
| `app/backtest/config.py` | `canonical_decimal_text()`; `canonical()` and `config_hash()` use it, including for strategy parameters |
| `app/evaluation/metrics.py` | the stored metrics payload uses the same canonical spelling |
| `app/backtest/service.py` | settings → config/policy without re-spelling Decimals |
| `tests/unit/test_phase3_regressions.py` | **+74 cases**: one group per P3R defect, swept over eight hostile contexts |
| `docs/phase-3.md` | the three identity paths documented; review history; two new limitations |

**No independent QA test was modified.** `git status --porcelain reports/`
shows the reviewer's files untouched; the only new path under `reports/` is
this round's evidence.

## 4. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`. PostgreSQL 16.10
from `scripts/local_postgres.py` on loopback port 55432. Evidence:
`reports/evidence/phase3_final_fix/`, one numbered log per command, each
ending in its `EXIT=`.

| Suite | Result | exit | Log |
|---|---|---:|---|
| **The six failing cases**, unmodified | **77 passed, 0 failed** — was 71 passed / **6 failed** | 0 | `01_remediation_acceptance.txt` |
| **All Phase 3 independent suites**, unmodified | **150 passed, 2 skipped** | 0 | `02_phase3_independent_all.txt` |
| Default project suite | **816 passed**, 72 deselected | 0 | `03_full_suite.txt` |
| PostgreSQL 16.10 integration | **64 passed, 1 skipped** | 0 | `04_postgres_integration.txt` |
| Live public exchange (`-m network`) | **7 passed** | 0 | `05_network.txt` |
| `ruff check .` | All checks passed! | 0 | `06_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `07_pip_check.txt` |
| Phase 1 independent suites, unmodified | **74 passed** | 0 | `08_phase1_independent.txt` |
| Phase 2 independent suites, unmodified | **80 passed, 3 skipped** | 0 | `09_phase2_independent.txt` |
| Migration chain on PostgreSQL | upgrade → check → downgrade → upgrade, all ok | 0 | `10_migration_chain.txt` |
| Docker build + Compose acceptance | **40 gate rows, all PASS** | 0 | `11_docker_acceptance_stdout.txt` |

**Project suite: 888 pytest cases executed — PASS 887, FAIL 0, SKIP 1,
BLOCKED 0.** (816 default + 65 integration + 7 network; the one skip is
`tests/integration/test_postgres.py:266`, the opt-in server restart, and it
is **not** counted as a pass.) This round added **74** permanent cases.

Skips outside the project suite, none counted as passing: 2 in the
reviewer's Phase 3 suites (its own SQLite-dialect skips: SQL trigger parity
and a concurrency proof) and 3 in the reviewer's Phase 2 suite.

Expected outcomes from the brief, all met:

| Expectation | Result |
|---|---|
| P3R-01 PASS | ✅ `test_gap_quality_verdict_is_independent_of_ambient_context` (both engines) |
| P3R-02 PASS | ✅ `test_valid_stored_prices_remain_loadable_under_another_decimal_context` (both engines), `test_fingerprint_and_service_independent_of_ambient_exponent_limit` |
| P3R-03 PASS | ✅ `test_configuration_hash_independent_of_decimal_capitals` |
| the original eleven remain PASS | ✅ in `02_phase3_independent_all.txt` |
| P3-02 / P3-03 / P3-04 remain PASS | ✅ same log, plus 59 of our own regression cases |

### Docker

Built `--no-cache` from the working tree, throwaway Compose project,
ephemeral loopback ports, stack and volumes removed, `.env` deleted in
`finally`, both images removed afterwards. Every earlier gate still passes;
one gate was added — **`docker-p3r-decimal`** — which, inside the running
container against containerised PostgreSQL, sweeps **eight** ambient
contexts (`prec` 6/9/28/60, `Emax=9, Emin=-9`, `capitals=0`,
`capitals=0 prec=1`, `prec=1 ROUND_CEILING`) and asserts:

```
P3R-01 ok: 1/3 vs 0.3333333 refused in every context
P3R-02 ok: one fingerprint across 8 contexts
P3R-03 ok: one config hash across 8 contexts
P3R end-to-end ok: completed 0dc801b91ce4 434b2d34c110
```

plus that the caller's context (prec, rounding, Emin, Emax, capitals, clamp,
flags **and** traps) is byte-identical before and after every call. Log:
`docker-p3r-decimal.log`.

## 5. Independent QA instructions

```powershell
git checkout fix/phase1-qa-remediation
git log -1 --format=%H                                   # the SHA in section 8
git diff --stat fc2c734787a4d1e017f3550a7ae82888cc3e1fa3 HEAD

.venv/Scripts/python.exe -m pytest                       # default markers
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
.venv/Scripts/python.exe -m pytest -m integration -rs
.venv/Scripts/python.exe -m pytest `
  reports/evidence/phase3_final/test_remediation_acceptance.py `
  reports/evidence/phase3_final/test_decimal_stored_path.py -c pyproject.toml -rs
.venv/Scripts/python.exe scripts/local_postgres.py destroy
```

Please attack these specifically:

1. **P3R-01.** Tolerances that are hard to represent (`1/3`, `0.1`,
   `1E-28`), ratios that land exactly on the boundary (equal must **not**
   exceed), very large interval counts, and `prec=1`. The verdict is integer
   arithmetic, so a counter-example would mean the ratio conversion is
   wrong, not the rounding.
2. **P3R-02.** Every corner of the documented domain
   (`1e-18`, `99999999999999999999.999999999999999999`, `0`) under
   `Emax`/`Emin` far tighter than the values, with `InvalidOperation`,
   `Inexact` and `Rounded` trapped. Confirm the fingerprint is unchanged and
   the caller's context (including flags) is untouched afterwards.
3. **P3R-03.** `capitals=0/1`, exotic spellings of the same number
   (`1E+3`, `1000.000`, `0E-12`), and a strategy whose `parameters()`
   returns Decimals. Confirm that genuinely different configurations still
   hash differently — the fix must not collapse distinct values.
4. **Non-regression.** The eleven original Phase 3 cases and the
   P3-02/03/04 cases; the hand-computed accounting examples
   (profit/loss/open/sequential) — the canonical-spelling change touches the
   stored metric payload, so any numeric drift would show there.
5. **The boundary we did not cross.** `ExactDecimal.process_bind_param`
   still uses `localcontext()` (accepted Phase 2 code). Storing a candle
   under an extreme ambient `Emax` can still raise from the type. We left it
   alone deliberately; if you judge it in scope, it is a Phase 2 change and
   should be reviewed as one.

## 6. What a reviewer might not expect

* **The gap verdict no longer computes a fraction at all.** The percentage
  in the error message is computed separately and only for humans.
* **Canonical spelling collapses representations, not values.**
  `Decimal("1000.00")` and `Decimal("1E+3")` now produce one `config_hash`,
  because they are one number. If a future requirement needs to distinguish
  the *scale* of a configuration value, it needs a separate field, not a
  different hash.
* **Stored metric text changed shape** (e.g. `0E-12` is now `0`). The
  numbers are identical and still round-trip; only the spelling is fixed.

## 7. Known limitations

1. Spot, long-only, one position per symbol; one symbol per experiment.
2. Candle-granularity fills only — no stop/limit orders, no partial fills.
3. A single taker fee rate; slippage is a fixed proportional assumption.
4. Benchmark is buy-and-hold on the same symbol, not an index.
5. No optimisation, no parameter search, no AI-generated strategies.
6. Immutability is trigger-enforced on PostgreSQL only; SQLite has the ORM
   guard.
7. Walk-forward is supported, not automated.
8. The duration check assumes fixed-length timeframes — exactly the set this
   project supports.
9. Quality issues with no `open_time` are not matched by the range query.
10. **CI has still never run.** Unchanged; cause undetermined. Every gate
    above was executed locally.
11. Carried over from Phase 1: `/info` is unauthenticated, readiness proves
    connectivity rather than schema version, the lock file has no hashes,
    and free-text credential detection remains heuristic.
12. **Determinism is asserted across ambient decimal contexts, engines and
    repeated runs.** It is not a claim about a different Python build or a
    different `decimal` implementation.
13. **`ExactDecimal`/`SignedExactDecimal` bind through `localcontext()`**
    (accepted Phase 1/2 code, out of scope here). Reading is unaffected;
    writing a candle under an extreme ambient `Emax` would raise from the
    type itself. Recorded rather than changed.

## 8. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `fc2c734787a4d1e017f3550a7ae82888cc3e1fa3` |
| Review SHA | stated in the accompanying reply |

## 9. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/QA_REPORT_PHASE3_FINAL.md` / `.json` | The review being answered | No |
| `reports/evidence/phase3_final/`, `reports/phase3_final_snapshot/` | The reviewer's tests and snapshot — untouched | No |
| `reports/evidence/phase3/`, `.../phase3_fix/`, `.../phase3_independent/` | Earlier Phase 3 rounds | No |
| `reports/evidence/phase3_final_fix/` | **This round's evidence** | New |

**Not merged. Phase 4 not started.** Independent verification comes first.
