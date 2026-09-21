# Phase 4 — Research hypotheses and strategy specification

Research and simulation only. Nothing in this phase can place, cancel or
route an order, nothing in it needs an exchange account, and **no model
output is ever executed**.

Baseline: Phase 3 accepted at commit
`a1f593d131112942cb0364d771431eb99c6a8b40` (independent result PASS).
Phase 1-3 behaviour is unchanged apart from two import-graph repairs
described in §12.

The first Phase 4 submission (`b386577a…`) failed independent review on
seven defects. They are fixed, and each one is described where it belongs -
§4 (diagnostics), §5 (three-valued logic), §7 (referential integrity), §9
(window arithmetic and specification identity), §11 (the test window) and
§8 (model self-consistency) - with the root causes collected in §15.

The second submission (`c2ae2b18…`) passed all seven, and failed on two
things those fixes had left half-done: the *metadata* of a run was still
written from the caller's handle rather than the record that ran (P4F-01),
and the test-window guard counted any prior row as a prior examination,
including a refused one (P4F-02). Both are fixed; §9 states the
authoritative identity rule and §11 the eligibility rule, and §16 collects
the reasoning.

The third submission (`d0521a50…`) left one instance of the same rule: the
identity rule had been applied to the *specification* handle and not to the
*hypothesis* handle, so a handle claiming VALIDATED let a persisted DRAFT or
ARCHIVED hypothesis reach the test window (P4FA-01). §9 now states the rule
for both handles, and §17 records the round.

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
hypothesis is a different hypothesis. And **nothing derived from the payload
reaches a diagnostic**, which is a stronger rule than it sounds and was
defect P4-01.

The first version wrote its own `detail` strings but passed Pydantic's
`msg` through for schema errors, and Pydantic quotes the offending value
("Input should be '1h', '4h' … got 'DROP TABLE …'"). The rule is now
structural rather than textual:

* `detail` comes from `_SAFE_DETAIL`, a fixed sentence per issue code. It is
  chosen by code, so there is no sanitising step to forget and no regex that
  could be evaded - the payload is never a candidate for the output.
* `path` is rebuilt from the error location one segment at a time, and a
  segment is emitted only if it is a **known schema name** (a declared field
  of a DSL model, or a union-member class name); anything else becomes
  `<unknown>`. Pydantic puts the *rejected key* in the path for an extra
  field, so this is where a payload would otherwise leak.
* The same applies to the two refusals the validator raises before Pydantic
  runs - an unsupported schema version and a non-`dict` document - which now
  name only the versions we support and the type we require.
* `app/research/repository.py` logs `specification.timeframe` **only when
  the document was accepted**; a rejected document is logged by id, hash and
  issue codes.

The rejected payload itself is still stored verbatim in the row's `document`
column. That is deliberate: the audit copy is data behind a JSON column,
never a format string, and losing it would lose the finding. What must not
happen is that value appearing in a log line, a message or a report.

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
* Insufficient history yields **UNAVAILABLE**, a third truth value - not
  zero, and not `False`. See below.
* All arithmetic runs in the Phase 3 deterministic decimal context.
* A crossing the rules could not have observed - because the window was
  still filling - is not reported. A strategy may not claim a change it
  never saw.

### Three-valued logic (P4-06)

"I cannot tell yet" is not "no". The first version returned a sentinel for
an incomplete window but let the boolean operators treat it as falsy, so
`not <unavailable>` became **true** and a `NOT` rule fired during warm-up on
evidence that did not exist.

`UNAVAILABLE` is now a proper third value with Kleene semantics:

| | operand(s) | result |
|---|---|---|
| `NOT` | U | U |
| `ALL` | any F | F |
| `ALL` | no F, any U | U |
| `ALL` | all T | T |
| `ANY` | any T | T |
| `ANY` | no T, any U | U |
| `ANY` | all F | F |

Read it as: an operator answers only when the missing operand could not have
changed the answer. `ALL` with a false operand is false whatever is missing;
`ANY` with a true operand is true whatever is missing; everything else with
something missing is unknown.

Two guards keep it that way. `_Unavailable.__bool__` **raises `TypeError`**,
so `if value:` on an unknown is a crash in a test rather than a silent false
in production - the defect could not have survived this. And `decide()`
acts only on `is True`: unknown never becomes a signal, for entries or
exits.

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

### Referential integrity (P4-05)

The research tables cite each other by `(id, version)` - a specification
cites a hypothesis version, an evaluation cites both. Those pairs had no
foreign key, so a row could cite a version that was never written and the
citation would be silently unverifiable.

Migration `d28f2cabc5e3` adds the three composite keys
(`specification_hypothesis_version`, `evaluation_hypothesis_version`,
`evaluation_specification_version`), all `ondelete=RESTRICT` because nothing
here is ever deleted. It uses `op.batch_alter_table`, so one code path
serves both engines - a plain `ALTER` on PostgreSQL, Alembic's copy-and-move
rebuild on SQLite, which cannot `ALTER` a constraint in. Declaring them on
both keeps `alembic check` clean on both.

SQLite still only *enforces* foreign keys under `PRAGMA foreign_keys=ON`, so
`repository.require_hypothesis_version()` and
`require_specification_version()` check the reference **before** the insert
and raise `OrphanReferenceError`, a subclass of SQLAlchemy's
`IntegrityError`. Caller code that catches `IntegrityError` therefore
behaves identically on both engines, and on PostgreSQL the server refuses
the same write even when the insert bypasses the repository.

## 8. The LLM boundary

`ResearchModel` is a `Protocol` with `generate_hypothesis(context)` and
`propose_specification(hypothesis)`. Phase 4 ships
`DeterministicResearchModel`, which derives both from its inputs - so the
tests, the smoke script and the Docker gate need no provider, no key and no
network, and **Phase 4 works with no external LLM at all**.

`propose_specification()` must propose the rule its hypothesis *describes*
(P4-07). The first version derived the periods from the hypothesis
`content_hash` when the model had no pinned periods, while
`generate_hypothesis()` had already written its own periods into
`provenance.parameters` - two independent derivations, so the default model
stated "SMA(3) crossing SMA(7)" and proposed SMA(5)/SMA(13). Every evaluation
of a default-model hypothesis was then evidence about a different rule than
the one on trial.

`_windows_of(hypothesis)` now resolves the periods in one order: the
model's pinned windows, else the periods **the hypothesis itself recorded**
in `provenance.parameters["fast"/"slow"]`, and only as a last resort - a
hypothesis from another source with no recorded parameters - the
`content_hash` derivation. The hypothesis is the source of truth about its
own claim.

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

### One source of truth for the rules (P4-03)

`evaluate_specification()` used to accept a `StrategySpecification` argument
*and* a stored record, compile the argument, and record the record's hash.
Those are two sources of truth for one run, and when they disagreed the
table said hash A while the engine ran rule B - the worst possible failure
for an audit trail, because nothing in the row looks wrong.

`load_accepted_specification()` is now the only way in, and the rules always
come from the stored document. It verifies, before anything is written,
that:

1. the specification row exists;
2. its `status` is `accepted` - a rejected document cannot be evaluated;
3. it belongs to this hypothesis. A different version *number* is fine (a
   status transition appends a version, so a specification accepted against
   the draft is evaluated under the validated one); a different hypothesis
   `content_hash` is refused, because a rule accepted for one statement may
   not be reported as evidence about a reworded one;
4. the stored document still re-validates and still hashes to the stored
   `specification_hash`.

The optional `specification=` argument survives only as a cross-check: if it
is given and does not match the stored record, the call raises
`SpecificationIdentityError` and nothing is written. What is recorded is
therefore what ran, by construction rather than by convention.

### The authoritative identity (P4F-01)

The rule above governed *execution*. It did not govern the *record*, and
that was the remaining defect: `evaluate_specification()` still wrote
`specification_id`, `specification_version` and `specification_hash` from
the caller's `StoredSpecification` handle. A handle carrying a wrong hash -
or the version and hash of a real sibling version, so every existence check
and foreign key is satisfied - produced an evaluation attributed to a rule
that never ran. Nothing in the row looks wrong, which is what makes it
worse than a crash.

The rule now reads, in full:

> **After the accepted record has been loaded and verified, the record is
> the identity.** A handle is how a run is *requested*; it is never what a
> run is *recorded as*.

Concretely:

* `load_accepted_specification()` first checks that the handle *describes
  the row its `row_id` names* - `specification_id`, `version`,
  `specification_hash` and the `accepted` flag must all agree - and raises
  `SpecificationIdentityError` if any disagrees. The refusal names the
  fields that disagree, never the values claimed, for the reason §4 gives.
* Everything downstream reads the record: the evaluation row, the returned
  `EvaluationResult` (which now carries `specification_id` and
  `specification_version` as well), the `hypothesis_evaluated` log line and
  replay metadata. There is no remaining read of an identity field from the
  handle after that point.
* The experiment's own `strategy_parameters["specification_hash"]` comes
  from the compiled document, so `recorded == returned == executed` is
  checked against two independently written records rather than one.

A handle is still part of the API - a caller has to say *which* row - so
the check is a comparison rather than a removal. The invariant the tests
assert is one line: **the recorded specification identity is the executed
specification identity, always.**

### The same rule for the hypothesis handle (P4FA-01)

The rule was written for the specification handle and applied only there.
The hypothesis handle carries a `status`, and the lifecycle guard read it -
so the anti-overfitting check in §11 was, in effect, asking the caller
whether the caller was allowed. Two spoofs followed:

* **A persisted DRAFT with a handle claiming VALIDATED.** The test window
  opened for a hypothesis that had never been validated.
* **A handle mixing two versions.** With the lifecycle DRAFT v1 →
  VALIDATED v2 → ARCHIVED v3, a handle carrying v2's VALIDATED status and
  v3's version number described no row that exists - every field is true of
  *some* version, the combination of none - and the test window opened for
  an archived hypothesis.

`load_verified_hypothesis()` is now the first thing `evaluate_specification`
does. It loads the `HypothesisRecord` for the version the caller named and
requires the handle to describe it: `row_id`, `hypothesis_id`, `version`,
`content_hash` and `status` must all agree, and a version that does not
exist is refused. The refusal names the disagreeing fields and never the
claimed values, and it happens before a window is computed, before a dataset
is loaded, and before any experiment or evaluation row exists. It raises
`HypothesisIdentityError`, a subclass of `SpecificationIdentityError` so
that existing callers catching "the handles do not describe the records"
keep working.

Everything that follows reads the **row**: the lifecycle guard
(`guard_window`), test eligibility (`require_frozen_for_test`), the recorded
`hypothesis_id` and `hypothesis_version`, and the returned result.

**This is not a "latest version only" rule**, and that distinction matters:

> The rule is *trusted persisted version + trusted persisted status*, not
> *current version only*.

The lookup is by the version the caller named, so an earlier version stays
evaluable when it is referenced honestly. After v3 archives a hypothesis,
v2 is still a legitimate frozen VALIDATED version and a test-window run
against it still works - and is recorded as v2, because that is the version
that ran. What is refused is a *claim about a version that the version
itself does not support*. Referenced honestly, the ARCHIVED v3 is refused
too, but by the lifecycle guard (`PeriodGuardError`) rather than by
identity: the handle is truthful, the status simply does not permit the test
window.

### Half-open windows (P4-02)

A research period is `[start, end)` - the convention everywhere else in the
system. The window arithmetic, however, passed `end` to a dataset loader
that selects candles **inclusively** by open time, so the first candle of
the next role was pulled into the previous one: the development run saw the
first validation bar, and validation saw the first test bar. Small, silent,
and exactly the kind of leak the role split exists to prevent.

`query_bounds(window_start, window_end, timeframe)` converts a declared
half-open window into the inclusive open-time bounds the loader wants, by
subtracting one `timeframe_delta` from the end. The evaluation row keeps
recording the **declared** half-open `period_start`/`period_end`, so the
stored window still reads as the role's contract; only the query is
adjusted. Both `load_dataset` and `run_experiment` receive the converted
bounds, so the dataset fingerprint and the experiment agree.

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
reserved. No optimisation or parameter search exists in this phase.

### The test window is reachable only once, and only last (P4-04)

Requiring a VALIDATED hypothesis was not enough, and `run_research_cycle()`
would happily be handed `split_role="test"` for a rule created seconds
earlier: the cycle proposed a specification and evaluated it straight
against the held-out data. A test window used first is not a test window.

Two rules now hold:

* `run_research_cycle()` raises `LifecycleError` for `split_role="test"`.
  A cycle *creates* a rule, and creation may only touch in-sample data. The
  test window is a separate, deliberate act on an existing rule.
* `require_frozen_for_test()` requires a prior **development or validation**
  evaluation of *the same `specification_hash`* before a test-window run is
  allowed. The question "has this rule already been examined in sample?" is
  about the rule, so it is asked by hash
  (`repository.evaluations_by_specification_hash`), not by row id - editing
  the rule produces a new hash and sends it back to in-sample.

Together: the exact rule that faces the test window is the exact rule that
was frozen after in-sample work, and it got there by an explicit call.

### What counts as prior in-sample work (P4F-02)

"Has this rule been evaluated in sample?" was answered by "is there a row
for this hash and role?". Those are different questions, and the gap was
the defect: a row with `validation_status='rejected'`, verdict
`invalid_data` and **no experiment at all** unlocked the held-out window.
Nothing had been examined; a record *of the attempt* was mistaken for a
record of a result.

Eligibility is now defined once, in `repository.qualifying_evaluations()`
with the policy in `app/research/service.py`. A prior evaluation unlocks the
test window only when all of these hold:

| Condition | Why |
|---|---|
| `split_role` ∈ `IN_SAMPLE_ROLES` (`development`, `validation`) | `full` covers the test window too, so it cannot license using it |
| the **persisted** hypothesis version is VALIDATED | a handle claiming VALIDATED for a persisted DRAFT or ARCHIVED row is refused first, by §9 (P4FA-01) |
| `validation_status == "accepted"` | a refused row is a record of a refusal |
| `verdict` ∈ `EVALUATED_VERDICTS` | everything except `INVALID_DATA`, which *is* "nothing was examined" |
| `experiment_id` and `experiment_row_id` both set, and the joined experiment's own `experiment_id` agrees | a dangling or mismatched citation is not an experiment |
| that experiment's status is `COMPLETED` | a run that failed examined nothing |
| that experiment's `strategy_parameters["specification_hash"]` equals this hash | the experiment must have run **this** rule |

The last one is why this is a function rather than a `WHERE` clause on the
research table: it compares two independently written records, so a row
cannot vouch for itself.

**What is deliberately not required: performance.** `NOT_SUPPORTED` and
`INSUFFICIENT_DATA` both qualify. The question is whether the rule was
honestly examined in sample, not whether it did well - a rule that failed
in sample is exactly the kind of thing a researcher may legitimately want a
held-out verdict on, and requiring `SUPPORTED_IN_SAMPLE` would quietly turn
the lifecycle guard into a profitability filter.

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

One addition from this round: refusing hostile input is not enough if the
refusal repeats it. A rejected payload is now confined to the audit column
it is stored in - never a message, a report entry or a log line (§4).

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
   the ORM guard. The composite foreign keys of §7 are *declared* on both
   engines but only *enforced* by SQLite under `PRAGMA foreign_keys=ON`,
   which is why the repository checks every reference before inserting.
9. **Evidence is recorded, not verified.** A URL is stored as text; nothing
   fetches it, and nothing checks that a paper says what a summary claims.
10. **`description` is free text.** It is stored and never interpreted - the
    compiler does not read it - but it is the one field where arbitrary
    prose (including code-shaped prose) can be kept, by design.
11. **Eligibility is checked at the moment the test window is requested.**
    It reads the rows that exist then; it is not a proof that the in-sample
    work was methodologically sound, only that it happened, completed, and
    ran this exact rule.
12. **A handle is still part of the API.** The check makes an inconsistent
    handle a refusal rather than a corruption, but a caller can still pass
    a *consistent* handle for the wrong rule or the wrong hypothesis
    version - that is a choice, not a corruption, and the recorded identity
    will correctly describe whatever ran.
13. **An earlier VALIDATED version stays evaluable by design.** If a
    researcher wants "only the newest version may be evaluated", that is a
    different policy and would need its own rule; the documented lifecycle
    appends versions rather than replacing them, so this one keeps every
    frozen VALIDATED version usable when referenced honestly.
14. Carried over: CI has never run; `/info` is unauthenticated; the lock
    file has no hashes.

## 15. The remediation round - root causes

The seven defects of the first submission, and the one-line reason each
existed. They are not seven unrelated slips; five of them are the same
mistake, which is worth stating plainly.

| # | Defect | Root cause | Fixed in |
|---|---|---|---|
| P4-01 | Hostile input echoed into diagnostics | The refusal path was ours, but the *message* was Pydantic's, and Pydantic quotes the input | `app/strategies/validator.py`, `app/research/repository.py` (§4) |
| P4-02 | Role windows overlapped by one bar | A half-open window was handed to an inclusive query | `app/research/service.py` (§9) |
| P4-03 | Recorded hash need not be the executed rule | Two sources of truth for one run | `app/research/service.py` (§9) |
| P4-04 | The test window was reachable immediately | The guard checked the *hypothesis status*, not whether the *rule* had been examined in sample | `app/research/service.py` (§11) |
| P4-05 | Research rows could cite versions that do not exist | `(id, version)` was an identity with no constraint behind it | `app/database/models.py`, migration `d28f2cabc5e3`, `app/research/repository.py` (§7) |
| P4-06 | Unknown collapsed to false | A sentinel that was falsy instead of a value the operators understood | `app/strategies/compiler.py` (§5) |
| P4-07 | Hypothesis and specification described different rules | Two independent derivations of one fact | `app/research/model.py` (§8) |

P4-02, P4-03, P4-05, P4-06 and P4-07 are one pattern: **a fact was derived
twice, or left underivable, instead of having one place it comes from.** Two
window conventions; two sources for the rules; an identity with no
constraint; a truth value that two layers disagreed about; two derivations
of a period. The fixes are correspondingly boring - one `query_bounds`, one
`load_accepted_specification`, one set of foreign keys, one Kleene table,
one `_windows_of`.

P4-01 and P4-04 are the other pattern: **a guard that was one step short.**
Diagnostics were ours except where they were not; the lifecycle gate asked
about the hypothesis when the thing at risk was the rule.

## 16. The final round - two defects, one sentence each

| # | Defect | Root cause | Fixed in |
|---|---|---|---|
| P4F-01 | Evaluation metadata could be attributed to a mismatching handle | The fix for P4-03 made *execution* read the stored record but left the *record-keeping* reading the caller's handle - one rule, applied to one of the two places it was needed | `app/research/service.py` (§9) |
| P4F-02 | A rejected prior evaluation unlocked the TEST window | "A row exists" stood in for "the rule was examined", because eligibility had never been written down | `app/research/service.py`, `app/research/repository.py` (§11) |

Both are the same shape as the five before them, one level further in:
**a property was enforced where it was first noticed rather than everywhere
it applies.** The remedy in each case was to write the rule down - the
identity rule in §9, the eligibility rule in §11 - and then make one
function the only place it is decided, so the next caller inherits it
instead of having to remember it.

Two supporting changes are worth naming because they touch accepted code:

* `EvaluationResult` gained `specification_id` and `specification_version`,
  so a caller can see the identity without re-reading the row. Additive;
  every existing field keeps its meaning.
* `SAFE_DIAGNOSTIC_FIELDS` in `app/errors.py` gained `specification_hash`
  and `specification_version`, because the evaluation log line now names
  the rule it ran. Both are read off a persisted record - a digest and an
  integer - and the document itself is still never logged.

## 17. P4FA-01 - the last instance of the same rule

| # | Defect | Root cause | Fixed in |
|---|---|---|---|
| P4FA-01 | A `StoredHypothesis` handle's claimed status and identity were trusted, so a persisted DRAFT or ARCHIVED hypothesis could reach the test window | The identity rule of §9 was applied to the specification handle and not to the hypothesis handle - the guard asked the caller about the caller | `app/research/service.py` (§9, §11) |

Three rounds, one lesson, stated as plainly as I can: **when a rule is
written for one input, it has to be applied to every input of that kind.**
P4F-01 was the rule missing from record-keeping; P4FA-01 was the rule
missing from the second handle. Both times execution was already correct,
which is exactly why neither looked like a bug from the inside.

What made the difference this time is that the fix has a single named
entry point - `load_verified_hypothesis()` beside
`load_accepted_specification()` - so "which inputs are verified?" is a
question the reader can answer by looking at the top of
`evaluate_specification()`, rather than by auditing every field read.

The one thing worth guarding against while fixing it: over-correcting into
"latest version only". A status change *appends* a version, so a
specification accepted against the draft is legitimately evaluated under the
validated one, and a VALIDATED version stays valid after the hypothesis is
archived. The fix therefore verifies the version the caller named rather
than replacing it with the newest.
