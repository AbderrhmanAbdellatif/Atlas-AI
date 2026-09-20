# QA Handoff — Atlas AI Phase 4 (research hypotheses and strategy specification)

Contract for the independent review: what changed, how to verify it, and
what it does **not** claim.

---

## 1. Scope and baseline

| Field | Value |
|---|---|
| Accepted baseline | `a1f593d131112942cb0364d771431eb99c6a8b40` — Phase 3 accepted, independent result **PASS** |
| Baseline verification | `HEAD` was **byte-identical** to it before implementation: `git diff --stat a1f593d… HEAD` empty (`reports/evidence/phase4/00_baseline_freeze.txt`) |
| Accepted inventory preserved | 949 cases (877 default, 65 integration, 7 network) — all still pass |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §10 |
| Purpose | Phase 4: hypotheses, a constrained specification DSL, a validator, a deterministic compiler, evidence, the LLM boundary, evaluations |
| Out of scope | Phase 5; live trading (permanently); authenticated exchange access |

Phase 1-3 behaviour is unchanged except for two **import-graph repairs** to
accepted code, described in §4 and required by this phase.

## 2. Architecture

```
Research model (or a human)
  -> ResearchHypothesis   (research metadata, versioned, never an instruction)
  -> StrategySpecification (a closed, typed JSON document)
  -> Validator            (the only gate; structured, storable refusals)
  -> Compiler             (walks the tree; generates no code)
  -> Phase 3 backtester   (unchanged)
  -> Evaluation           (a verdict about a past simulation)
```

The design is set out in **docs/phase-4.md**; the essentials:

* **The specification cannot express code.** It is a Pydantic schema with
  `extra="forbid"`: `price`, `constant`, `sma`, `stdev`, `highest`,
  `lowest`, `sum`; `compare`, `crosses_above/below`, `all/any/not`, `never`.
  There is no expression string, no callable, no path, no URL, no SQL field.
  That is a stronger guarantee than filtering such things out afterwards.
* **No future data is expressible.** `shift` counts bars backwards and is
  non-negative by schema, so "two bars ago" exists and "next bar" does not.
* **Identity is a hash of the canonical document**, with decimals in the
  lossless P3A-01 form. Equivalent documents hash the same; changed rules
  hash differently. The compiled strategy's `parameters()` *are* that
  document, so Phase 3's `config_hash` covers the rules.
* **Everything is append-only and versioned.** A status change writes a new
  hypothesis version; a changed rule writes a new specification version.
  ORM guard + PostgreSQL trigger on all four research tables.
* **Phase 4 works with no external LLM.** `DeterministicResearchModel`
  derives its output from its inputs, so tests, the smoke script and the
  Docker gate need no provider, key or network.

## 3. What was built

| Module | Responsibility |
|---|---|
| `app/strategies/spec.py` | the DSL, canonicalisation and `specification_hash` |
| `app/strategies/validator.py` | `parse_specification` / `validate_specification`, twelve structured issue codes, validator version |
| `app/strategies/compiler.py` | `CompiledStrategy` implementing the Phase 3 protocol; no code generation |
| `app/research/hypothesis.py` | `HypothesisDraft`, statuses and allowed transitions, `EvidenceReference`, `ResearchPeriod`, `ModelProvenance` |
| `app/research/model.py` | the `ResearchModel` protocol + `DeterministicResearchModel` |
| `app/research/repository.py` | insert-only persistence for hypotheses, evidence, specifications, evaluations |
| `app/research/service.py` | the lifecycle, the period guard, `run_research_cycle` |
| `app/evaluation/research.py` | the four research verdicts and the disclaimer |
| `app/database/models.py` + migration `b17a83531441` | four append-only tables with immutability triggers |
| `scripts/research_smoke.py` | the in-container end-to-end check |

## 4. Two repairs to accepted code (and why they were necessary)

Both reproduce **at the accepted Phase 3 commit** and were found by
importing the packages Phase 4 lives in:

```
python -c "import app.strategies"   # ImportError: partially initialized module
python -c "import app.evaluation"   # ImportError: partially initialized module
```

`app/backtest/__init__.py` imported its whole API eagerly, so importing any
submodule (`from app.backtest.config import deterministic`) pulled in the
engine, the service layer, the metrics module and the baselines — closing
cycles that only resolved when something else had been imported first.

1. `app/backtest/__init__.py` now re-exports **lazily** (PEP 562
   `__getattr__`) from one name→module table. `from app.backtest import
   run_backtest` still works; `dir()` and `__all__` are unchanged in content.
2. Four annotation-only imports moved under `TYPE_CHECKING`
   (`backtest/execution.py`, `strategies/base.py`, `strategies/baselines.py`,
   `evaluation/research.py`), and `app/backtest/service.py` imports the
   benchmark strategy inside the function that uses it, behind a named
   constant pinned by a test.

No behaviour changed. The evidence for that is §6: the full Phase 1-3 suites
and **every** prior independent QA suite were re-run.

## 5. The mandatory acceptance criteria (brief §14)

One test per bullet in `tests/unit/test_phase4_acceptance.py`:

| Criterion | Test prefix | Result |
|---|---|---|
| malformed model output is rejected | `test_acceptance_1_*` | 10 cases, PASS |
| unknown DSL operations are rejected | `test_acceptance_2_*` | 7 cases, PASS |
| arbitrary code strings cannot execute | `test_acceptance_3_*` | 10 cases, PASS |
| specification hashes are deterministic | `test_acceptance_4_*` | PASS |
| equivalent specifications canonicalize consistently | `test_acceptance_5_*` | PASS |
| different logic changes the hash | `test_acceptance_6_*` | PASS |
| the compiler is deterministic | `test_acceptance_7_*` | PASS |
| no future candle is visible | `test_acceptance_8_*` | 2 cases, PASS |
| a stored specification reproduces the same signals | `test_acceptance_9_*` | PASS |
| same specification + dataset + config → same experiment | `test_acceptance_10_*` | PASS |
| hypothesis versions are immutable | `test_acceptance_11_*` | 3 cases, PASS |
| model/provider metadata is preserved | `test_acceptance_12_*` | 2 cases, PASS |

## 6. Results — actual output

Windows-10-10.0.26200-SP0, Python 3.11.9 (host), Python 3.12 (image),
PostgreSQL 16.10 on loopback 55432. Evidence:
`reports/evidence/phase4/`, one numbered log per command, each ending in its
`EXIT=`.

| Suite | Result | exit | Log |
|---|---|---:|---|
| Default project suite | **1038 passed**, 92 deselected | 0 | `01_full_suite.txt` |
| PostgreSQL 16.10 integration | **84 passed, 1 skipped** | 0 | `02_postgres_integration.txt` |
| Live public exchange (`-m network`) | **7 passed** | 0 | `03_network.txt` |
| `ruff check .` | All checks passed! | 0 | `04_ruff.txt` |
| `pip check` | No broken requirements found. | 0 | `05_pip_check.txt` |
| Phase 4 unit suites (4 modules) | **161 passed** | 0 | `06_phase4_unit.txt` |
| Phase 4 PostgreSQL suite | **20 passed** | 0 | `07_phase4_postgres.txt` |
| **All prior independent QA suites** (Phase 1 + 2 + 3, 17 files, unmodified) | **401 passed, 5 skipped** | 0 | `08_all_prior_independent.txt` |
| Migration chain on PostgreSQL (6 revisions) | upgrade → check → downgrade → upgrade, all ok | 0 | `09_migration_chain.txt` |
| Research smoke (`scripts/research_smoke.py`) | 9/9 checks PASS | 0 | `10_research_smoke.txt` |
| Docker build + Compose acceptance | **46 gate rows, all PASS** | 0 | `11_docker_acceptance_stdout.txt` |

**Project suite: 1130 pytest cases executed — PASS 1129, FAIL 0, SKIP 1,
BLOCKED 0.** (1038 default + 85 integration + 7 network.) The one skip is
`tests/integration/test_postgres.py:266`, the opt-in server restart; it is
**not** counted as a pass. Phase 4 added **181** cases (161 unit + 20
PostgreSQL).

The 5 skips in the prior independent suites are their own documented
SQLite-dialect skips (concurrency proofs and SQL-trigger parity); none is
counted as a pass.

One housekeeping note: the reviewer's `test_migration_backfill.py` writes
its alembic logs *into its own evidence directory*, so running it overwrote
seven `.log` files under `reports/evidence/phase3_accepted/`. They were
restored with `git checkout -- reports/evidence/phase3_accepted/`, and
`git status --porcelain reports/evidence/phase3_accepted/` is clean. No
reviewer **test** was modified at any point.

### Docker

Built `--no-cache` from the working tree, throwaway Compose project,
ephemeral loopback ports; stack and volumes removed, `.env` deleted in
`finally`, images removed afterwards. Every earlier gate still passes, plus
two new ones:

**`docker-phase4-research`** runs `scripts/research_smoke.py --json` inside
the container against containerised PostgreSQL: candles available,
specification accepted, cycle evaluated, lifecycle versioned
(`draft → validated → tested`), malformed output rejected and recorded,
stored specification replays to the same hash and signals, evaluation
carries experiment id + config hash + dataset fingerprint + validator and
compiler versions, provenance preserved, simulation-only.

**`docker-phase4-boundary`** asserts in the image that no module under
`app.` exposes `create_order`, `cancel_order`, `withdraw`, `transfer_out` or
`set_leverage`; that `Settings` has no exchange-credential field; that three
hostile documents are refused with structured issues; that a model note
cannot be filed as a FACT; and that the research path runs with no external
LLM.

## 7. Falsification instructions for independent QA

```powershell
git checkout fix/phase1-qa-remediation
git log -1 --format=%H
git diff --stat a1f593d131112942cb0364d771431eb99c6a8b40 HEAD

.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m ruff check . ; .venv/Scripts/python.exe -m pip check
.venv/Scripts/python.exe scripts/local_postgres.py start
$env:ATLAS_TEST_DATABASE_URL = .venv/Scripts/python.exe scripts/local_postgres.py url
$env:DATABASE_URL = $env:ATLAS_TEST_DATABASE_URL   # the migration-backfill QA test shells out to alembic
.venv/Scripts/python.exe -m pytest -m integration -rs
.venv/Scripts/python.exe scripts/local_postgres.py destroy
```

Please attack these specifically — each is meant to be falsifiable:

1. **Try to make the DSL execute something.** Any payload: an expression
   string, a dotted import path, a URL, a shell command, SQL, a callable, a
   `__class__` trick, a deeply nested bomb, an enormous period. It must be
   refused with a structured issue, or stored inert as prose the compiler
   never reads.
2. **Try to see the future.** A negative `shift`, a window that reaches past
   the cursor, a slice, an iteration, `closes(10_000)`. Then change a later
   candle and check every earlier decision, order and fill is unchanged.
3. **Hashing.** Equivalent documents (field order, omitted defaults,
   `10`/`10.0`/`1E+1`) must hash the same; any rule change must not. Check
   that the experiment's `config_hash` moves with the specification.
4. **Replay.** Store a specification, reload it from the row, recompile, and
   diff decisions, orders and metrics against the original — on both engines
   and in the image.
5. **Immutability and versioning.** UPDATE/DELETE the four research tables
   through raw SQL on PostgreSQL and through the ORM on SQLite; confirm a
   status change appends a version and leaves version 1 untouched; confirm
   an illegal transition (TESTED → DRAFT) is refused.
6. **The period guard.** Ask for a window outside a declared role; ask for
   the test window with a DRAFT hypothesis; ask for a role the hypothesis
   never declared. All three must refuse rather than clamp.
7. **Evidence semantics.** Try to file a model note, a URL or a paper as a
   FACT. Try a multi-line locator. Check the deterministic model files its
   own conjecture as a HYPOTHESIS.
8. **Provenance.** Confirm provider, model, prompt template version and the
   output SHA-256 survive to the database, and that no credential-shaped key
   can be stored in it.
9. **The security boundary.** Grep the tree and the image for order
   placement, credentials, leverage or withdrawal paths; `pip freeze` inside
   the image.
10. **Non-regression.** Re-run every prior independent suite (they are
    unmodified in `reports/evidence/phase3_accepted/`) rather than trusting
    `08_all_prior_independent.txt`. The import-graph repair in §4 touches how
    every module loads, so this is the check that matters most.

## 8. Known limitations

Repeated from docs/phase-4.md §14 so a reviewer need not hunt for them:

1. **The DSL is deliberately small** — no EMA, RSI or MACD; adding one is a
   code change with tests, not a payload change.
2. One position, long only, spot only (inherited from Phase 3).
3. A specification names symbols; an experiment runs one symbol.
4. No optimisation, no parameter search, no automated research loop.
5. **No external LLM adapter ships in this phase.** The seam exists; nothing
   is claimed about a provider that is not there.
6. The period guard governs *windows*, not knowledge: it stops a run using
   the test window, not a human reading it.
7. Verdicts are in-sample labels on one window, not evidence of persistence.
8. Immutability is trigger-enforced on PostgreSQL only; SQLite has the ORM
   guard.
9. **Evidence is recorded, not verified**: a URL is text, never fetched.
10. `description` is free text — stored, never interpreted.
11. Carried over: CI has never run; `/info` is unauthenticated; readiness
    proves connectivity rather than schema version; the lock file has no
    hashes; `ExactDecimal` binds through `localcontext()` (accepted Phase
    1/2 behaviour).

## 9. What this phase does not claim

* No verdict is a prediction or a recommendation; every stored payload says
  so, and `SUPPORTED_IN_SAMPLE` says it in its name.
* The deterministic research model is a fixture. It is not doing research,
  and its hypotheses are not findings.
* The DSL boundary stops a model from *expressing* dangerous things; it is
  not a sandbox for code that already runs in this process.
* Nothing here says an external LLM would behave. That will need its own
  adapter, its own tests and its own review.

## 10. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `a1f593d131112942cb0364d771431eb99c6a8b40` |
| Review SHA | stated in the accompanying reply |

## 11. Evidence layout

| Path | Contents | New? |
|---|---|---|
| `reports/QA_REPORT*.md` / `.json` | All prior reviews | No |
| `reports/qa_tests/`, `reports/evidence/phase3_accepted/`, earlier round directories | The reviewer's tests and snapshots — untouched | No |
| `reports/evidence/phase4/` | **This phase's evidence**, including `run_docker_acceptance.py` | New |

**Not merged. Phase 5 not started.** Independent verification comes first.
