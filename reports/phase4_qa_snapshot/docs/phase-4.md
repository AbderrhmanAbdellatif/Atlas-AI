# Phase 4 — Research hypotheses and strategy specification

Research and simulation only. Nothing in this phase can place, cancel or
route an order, nothing in it needs an exchange account, and **no model
output is ever executed**.

Baseline: Phase 3 accepted at commit
`a1f593d131112942cb0364d771431eb99c6a8b40` (independent result PASS).
Phase 1-3 behaviour is unchanged apart from two import-graph repairs
described in §12.

---

## 1. The chain, and what may cross each arrow

```
Research model (or a human)
        |  text + a JSON document, both untrusted
        v
ResearchHypothesis ............ research metadata, never an instruction
        |  a proposed specification
        v
StrategySpecification ......... a closed, typed data structure
        |  parse + validate (structured refusals)
        v
Validator ..................... the only gate; nothing bypasses it
        |  an accepted specification
        v
Compiler ...................... rules -> a Phase 3 Strategy, no code generation
        |  a Strategy object
        v
Phase 3 backtester ............ unchanged; a research strategy gets no special path
        |  an experiment
        v
Evaluation .................... a verdict about a past simulation
```

Each arrow is a persisted row. The model appears only at the top: it
proposes, and everything below treats what it produced as input to be
checked.

## 2. Trust boundaries

| Boundary | What crosses it | What cannot |
|---|---|---|
| model → hypothesis | title, prose, evidence references, periods | anything not in the `HypothesisDraft` schema; a model-authored draft without provenance |
| model → specification | a JSON document | code, expressions, paths, URLs, SQL, callables - there is no field for them |
| specification → compiler | a document the validator accepted | an unvalidated document (the compiler re-validates rather than trusting its caller) |
| compiler → engine | a `Strategy` object | a session, an exchange client, a clock, a network handle |
| research → database | append-only rows through `app/research/repository.py` | an UPDATE or DELETE (ORM guard + PostgreSQL trigger) |

A research model never receives a `Session`, an engine, a portfolio or a
credential, and is never called during a backtest - which is what makes a
replayed experiment meaningful.

## 3. The specification language

`app/strategies/spec.py`. Pydantic models with `extra="forbid"`, frozen, and
discriminated on `kind`.

**Operands** — `price` (OHLCV field, optional `shift` bars back),
`constant` (exact `Decimal`), and windows: `sma`, `stdev`, `highest`,
`lowest`, `sum`, each with `period`, `source` and `shift`.

**Conditions** — `compare` (`gt`, `gte`, `lt`, `lte`, `eq`, `neq`),
`crosses_above` / `crosses_below`, the boolean `all` / `any` / `not`, and
`never`.

**The specification** — `schema_version`, `name`, `version`, `timeframe`,
`symbols`, `entry`, `exit`, optional `warmup_bars`, a `position_sizing`
*reference* (`config_default`) and a `description`.

Two deliberate omissions. There is no expression string, so there is nothing
to parse and nothing to `eval`. And there is no money in it: capital, fees,
slippage and sizing stay in `BacktestConfig`, because those are the
experiment's assumptions rather than the hypothesis's.

`SMA(20)` is `{"kind": "sma", "period": 20}`; `close > SMA(20)` is a
`compare`; `SMA(20) crosses above SMA(50)` is a `crosses_above`.

**Identity.** `canonical()` produces one JSON document - keys sorted,
decimals in the lossless P3A-01 canonical form - and its SHA-256 is
`specification_hash`. Equivalent documents (different field order, an
omitted default, `10` vs `10.0`) hash the same; any change to the rules
hashes differently.

**Lookback.** Each node reports what it needs; a crossing adds the extra bar
it compares against. `effective_warmup` is `max(declared, required)`, so an
under-declared warm-up cannot let a rule trade on a half-formed indicator.

## 4. The validator

`app/strategies/validator.py`, version `1.0.0`, stored on every record.

`parse_specification(payload)` takes an untrusted `dict` and returns a
`ValidationReport`: `valid`, the validator version, and structured
`ValidationIssue(code, path, detail)` entries. Codes:
`schema_invalid`, `unknown_field`, `unsupported_indicator`,
`invalid_parameter`, `impossible_lookback`, `unsupported_timeframe`,
`future_data`, `ambiguous_timing`, `malformed_expression`,
`arbitrary_code`, `too_complex`, `unsupported_schema_version`.

It refuses: unknown fields, unknown node kinds, bad parameters, an
unsupported timeframe or schema version, an entry rule of `never`, a series
crossing itself, a comparison between two constants, a `highest`/`lowest`
over one bar, more than 200 nodes or 8 levels of nesting, and a declared
warm-up below what the rules need.

Two rules about its behaviour. It never *repairs* a document - a repaired
hypothesis is a different hypothesis. And its `detail` never echoes the
offending value, so a hostile payload cannot smuggle text into a log through
an error message.

Future data is unexpressible rather than filtered: `shift` is non-negative
by schema, so "two bars ago" exists and "next bar" does not.

## 5. The compiler

`app/strategies/compiler.py`, version `1.0.0`.

`compile_specification(spec)` re-validates and returns a `CompiledStrategy`
satisfying the Phase 3 `Strategy` protocol. It walks the tree and evaluates
it; there is no code generation, no template, no import and nothing to
execute.

* `parameters()` returns the canonical document, its hash, and the validator
  and compiler versions - so Phase 3's `config_hash` covers the rules
  themselves, and two experiments differ in identity exactly when their
  rules differ.
* Every operand reads through the `BarHistory` the engine supplies, which
  refuses any bar after the current one.
* Insufficient history yields *unavailable*, not zero: a condition whose
  window is incomplete is false, never a comparison against a default.
* All arithmetic runs in the Phase 3 deterministic decimal context.
* A crossing the rules could not have observed - because the window was
  still filling - is not reported. A strategy may not claim a change it
  never saw.

## 6. Evidence semantics

`EvidenceReference(kind, reference_type, locator, summary, metadata)`.

`kind` is the epistemic status: **FACT** (measured in this system),
**SOURCE_CLAIM** (an external source asserts it), **HYPOTHESIS** (a
conjecture, explicitly not support for itself), **INFERENCE** (a conclusion
drawn from other entries, including by a model).

The schema enforces the part it can: a FACT must cite a
`market_statistic` or an `atlas_experiment`. A research note, a URL or a
paper can be a SOURCE_CLAIM but never a FACT - §7 of the brief, in the type
system. The deterministic model files its own conjecture as a HYPOTHESIS and
the measured observations it was handed as FACTs.

A `locator` is text. This system never fetches, opens or executes one.

## 7. Versioning and the lifecycle

Statuses: DRAFT → VALIDATED → TESTED → ARCHIVED, with REJECTED reachable
from DRAFT, VALIDATED and TESTED. Transitions are written out in
`ALLOWED_TRANSITIONS`; an illegal move is refused before a row is written.

**Nothing is edited.** A status change *appends* a hypothesis version
carrying the same `content_hash`; a changed rule writes a new specification
version with a new hash. Immutability is enforced by an ORM guard and, on
PostgreSQL, by a trigger on all four research tables (migration
`b17a83531441` reuses the Phase 3 guard function). SQLite has the ORM guard
only, as in Phase 3.

Rejected model output is stored too, with its payload and the validator's
issues: "the model produced something invalid" is a research finding.

## 8. The LLM boundary

`ResearchModel` is a `Protocol` with `generate_hypothesis(context)` and
`propose_specification(hypothesis)`. Phase 4 ships
`DeterministicResearchModel`, which derives both from its inputs - so the
tests, the smoke script and the Docker gate need no provider, no key and no
network, and **Phase 4 works with no external LLM at all**.

An external adapter, when one is added, must: sit behind this protocol;
never receive a credential (the settings layer holds it as a `SecretStr` and
nothing copies it out); never be called during a backtest; return structured
output that goes through the validator before persistence; and record
provider, model, `prompt_template_version` and the SHA-256 of the raw
output. `ModelProvenance` refuses any parameter whose name looks like a
credential.

## 9. Reproducibility

Every evaluation row carries: hypothesis id and version, specification id,
version and hash, validator version, compiler version, the Phase 3
experiment id, its `config_hash`, the dataset fingerprint, the split role
and the window. That is enough to rebuild the run without trusting the
table's numbers - and the same specification, dataset and config produce the
same experiment identity and the same metrics, asserted on both engines and
inside the image.

## 10. Evaluation and verdicts

`app/evaluation/research.py`:

| Verdict | When |
|---|---|
| `INVALID_DATA` | the data-quality policy refused the window, or the experiment did not complete |
| `INSUFFICIENT_DATA` | no closed trade, or no benchmark - the hypothesis was not exercised |
| `SUPPORTED_IN_SAMPLE` | excess return over the benchmark is strictly positive, net of fees and slippage |
| `NOT_SUPPORTED` | it is not |

A benchmark is *required* for support: a positive return in a rising market
says nothing. "In sample" is in the name because that is what it is. Every
stored payload carries the disclaimer that this is a historical simulation
and not a prediction.

## 11. Anti-overfitting

A hypothesis declares non-overlapping development, validation and test
windows. `guard_window()` refuses a run whose window is not the one its role
reserved, and the **test window additionally requires a VALIDATED
hypothesis** - so a strategy cannot be shaped against the data reserved for
judging it. No optimisation or parameter search exists in this phase.

## 12. Two import-graph repairs to accepted code

Found while building Phase 4, and reproducible at the accepted Phase 3
commit: `import app.strategies` and `import app.evaluation` both failed on a
clean interpreter with a circular-import error. `app/backtest/__init__.py`
eagerly imported the whole API, so importing *any* submodule pulled in the
engine, the service layer, the metrics module and the baselines.

* `app/backtest/__init__.py` now re-exports lazily (PEP 562 `__getattr__`).
  `from app.backtest import run_backtest` still works; importing a submodule
  is now just a submodule import.
* Three annotation-only imports moved under `TYPE_CHECKING`
  (`execution.py`, `strategies/base.py`, `strategies/baselines.py`,
  `evaluation/research.py`), and the benchmark strategy is imported inside
  the function that uses it.

No behaviour changed; only the import graph did. The full Phase 1-3 suites
and every prior independent QA suite were re-run to confirm it (§14).

## 13. Security model

The research layer has no path to real execution. There is no code
execution, no `eval`, no `exec`, no shell, no model-generated SQL, no
model-supplied filesystem path, no authenticated exchange API, no order
placement, no withdrawal and no transfer - and, crucially, **no schema field
in which a model could express any of them**. Model output is untrusted
input at every step.

Verified in the image as well as on the host: no module under `app.` exposes
`create_order`, `cancel_order`, `withdraw`, `transfer_out` or `set_leverage`;
`Settings` has no exchange-credential field; hostile documents are refused
with structured issues; `freqtrade` is not installed.

## 14. Known limitations

1. **The DSL is small on purpose**: SMA, stdev, highest, lowest, sum,
   comparisons, crossings and booleans. No EMA, RSI or MACD - adding one is
   a code change with its own tests, not a payload change.
2. **One position, long only, spot only** - inherited from Phase 3.
3. **A specification names symbols, but an experiment runs one symbol.**
4. **No optimisation, no parameter search, no automatic hypothesis
   generation loop.** The deterministic model is a fixture, not a researcher.
5. **No external LLM adapter ships in this phase.** The seam exists and is
   documented; nothing is claimed about a provider that is not there.
6. **The period guard is about windows, not about knowledge.** It stops a
   run from using the test window; it cannot stop a human from reading it.
7. **Verdicts are in-sample labels on one window.** They are not evidence
   the effect persists, and `SUPPORTED_IN_SAMPLE` says so in its name.
8. **Immutability is trigger-enforced on PostgreSQL only**; SQLite relies on
   the ORM guard.
9. **Evidence is recorded, not verified.** A URL is stored as text; nothing
   fetches it, and nothing checks that a paper says what a summary claims.
10. **`description` is free text.** It is stored and never interpreted - the
    compiler does not read it - but it is the one field where arbitrary
    prose (including code-shaped prose) can be kept, by design.
11. Carried over: CI has never run; `/info` is unauthenticated; the lock
    file has no hashes.
