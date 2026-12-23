# Phase 5 — Experiment tracking and cross-run evaluation

**The scope contract, implemented and then repaired.** This file was
written and committed **before any implementation** (`2040618`),
deliberately, so that the acceptance criteria were recorded by someone who
could not yet see whether they were convenient. Nothing in §1-§17 was
weakened to make the code pass.

The first implementation (`09ee0a4`) failed independent review on eleven
defect groups, P5-01 … P5-11. Four of them were one architectural mistake,
and §21 is the honest account of it: the phase verified its evidence when it
was *built* and trusted it when it was *persisted*. The repair is a single
boundary, `app/evaluation/trusted.py`, described in §21.1. §20 keeps the
lessons from the first round; §21 adds this one.

Every open question from the scope-discovery pass has been decided by the
approver; §19 records the decisions rather than the questions.

Research and simulation only. Phase 5 adds **no** network access, no
credential, no order path, and no delivery channel.

Baseline: Phase 4 accepted at `f5dd75017ea5c7f81b85f3f8c15bed435da2e04f`
(implementation `15a195c6876ddfbf6e9f28a7872ac22cd47672ce`), independent
result **PASS**.

---

## 1. What Phase 5 is

**Phase 5 turns individual runs into comparable, aggregated,
provenance-complete evidence — and governs how that evidence is selected.**

It owns eleven things, and nothing else:

| # | Responsibility |
|---|---|
| 1 | a queryable experiment/evaluation registry |
| 2 | cross-run aggregation |
| 3 | walk-forward consistency analysis |
| 4 | comparability enforcement |
| 5 | selection discipline |
| 6 | test-consultation accounting |
| 7 | data-suitability judgement |
| 8 | provenance resolution |
| 9 | deterministic report payload generation |
| 10 | append-only selection decisions |
| 11 | a read-only research/report query surface |

It does **not** rebuild the per-run tracking that Phases 3 and 4 already
deliver. `experiments`, `simulated_orders`, `simulated_trades`,
`research_hypotheses`, `strategy_specifications` and
`hypothesis_evaluations` remain **the source records**. Phase 5 reads them
and writes only its own two tables.

## 2. Why Phase 5 exists

Because per-run correctness does not compose into per-programme honesty.

Phase 3 removed look-ahead from a single backtest: `BarHistory` cannot see
the next bar, and `next_bar_open` is the only execution convention. Phase 4
removed lifecycle abuse from a single rule: one hypothesis, one
specification hash, one test window, gated by `require_frozen_for_test` and
a persisted-record trust rule that took three review rounds to get right.

Neither has any concept of *the second rule*, and none of *the twentieth*.
The moment results are compared, the dominant failure mode changes:

> Picking the best of N held-out results is test-set reuse, however clean
> each individual run was.

A leaderboard is therefore not a presentation concern. It is a statistical
claim, and it is where research honesty is won or lost. That is the gap this
phase fills, and it is why *selection* is a separate module from
*aggregation* rather than a sort at the end of one.

There is a second, plainer reason: the system currently has no read surface
over its own results at all. `app/api/routes/` exposes `/health`,
`/health/ready` and `/info`. Every result so far has been read by tests and
smoke scripts. "Experiment tracking" is that missing surface.

## 3. Inputs — the source records

Phase 5 reads these and treats them as authoritative. It needs no schema
change to any of them; Phase 3 §9 arranged that deliberately.

| From | Records / fields | Used as |
|---|---|---|
| Phase 1 | `Settings`, `UtcDateTime`, structlog + `_redact_sensitive`, `SAFE_DIAGNOSTIC_FIELDS`, Alembic | configuration, tz-safe comparison, safe diagnostics |
| Phase 2 | `collection_runs` (`status` ∈ `succeeded`/`partial`/`failed`), `data_quality_issues` (`kind`, `severity` ∈ `rejected`/`warning`, `open_time`, `collection_run_id`), `ohlcv_candles.collection_run_id` | the provenance chain; the sole evidence for suitability |
| Phase 3 | `experiments` (`experiment_id`, `config_hash`, `dataset_fingerprint`, `dataset_parent_fingerprint`, `split_role`, `split_index`, `engine`, `code_version`, `status`, `metrics`, `period_start/end`, `requested_start/end`), `simulated_orders`, `simulated_trades`, `compute_metrics`, `splits.py`, `run_walk_forward`, `DETERMINISTIC_CONTEXT`, `canonical_decimal_text` | the units of evidence and the comparability keys |
| Phase 4 | `research_hypotheses`, `strategy_specifications`, `hypothesis_evaluations` (`specification_hash`, `split_role`, `verdict`, `validation_status`, `experiment_id`, `experiment_row_id`, `period_start/end`, `metrics`), the four verdicts, `IN_SAMPLE_ROLES`, `EVALUATED_VERDICTS`, `qualifying_evaluations`, `load_verified_hypothesis`, `load_accepted_specification` | the research-level records to aggregate, and the trust rules to reuse verbatim |

Stored metric numbers are **canonical exact text**, not floats
(`MetricSet.as_dict` uses `canonical_decimal_text`). Phase 5 parses them
back to `Decimal` and never through `float`.

## 4. Outputs

1. **Registry queries** — filter and fetch experiments and evaluations by
   hypothesis, specification hash, symbol, timeframe, role, verdict,
   period, config hash, dataset fingerprint.
2. **Aggregates** — per-window metric series, dispersion, sign stability,
   decay, benchmark-relative figures, with exclusions accounted.
3. **A suitability judgement** per series/window: `USABLE` / `IMPERFECT` /
   `UNUSABLE`, justified by cited Phase 2 rows.
4. **A ranking/selection result** carrying its own selection metadata.
5. **An append-only selection decision** (`promoted` / `held` / `retired`)
   with decision provenance.
6. **A deterministic report payload** with a `report_hash` and an explicit
   `as_of`. Content only.
7. **A provenance chain** for any cited number, or an explicit refusal.
8. **A read-only API and/or CLI**, plus `scripts/evaluation_smoke.py` in the
   established in-container style.

## 5. Architecture

```
        ┌── Phase 2 records ──┐  ┌── Phase 3 runs ──┐  ┌── Phase 4 research ──┐
        │ collection_runs     │  │ experiments      │  │ hypotheses           │
        │ data_quality_issues │  │ orders / trades  │  │ specifications       │
        │ ohlcv_candles       │  │ metrics (text)   │  │ evaluations          │
        └──────────┬──────────┘  └────────┬─────────┘  └──────────┬───────────┘
                   └──────────────┬───────┴───────────────────────┘
                                  v
                     app/tracking          READ ONLY
                 repository.py · provenance.py
                                  v
                     app/evaluation        PURE FUNCTIONS
        suitability.py → aggregate.py → selection.py → report.py
                                  v
             ┌────────────────────┴────────────────────┐
             v                                         v
   analysis_reports · selection_decisions      read-only API / CLI
        (append-only, Phase 5's own)      (loopback default, redacted)
             │
             └──►  Phase 6 cites report_id over Telegram — not this phase
```

### Module responsibilities

| Module | Responsibility | Writes? |
|---|---|---|
| `app/tracking/repository.py` | read-only query layer over experiments + evaluations; `held_out_consultations()` is the derived TEST ledger | no |
| `app/tracking/provenance.py` | number → run → request chain resolution | no |
| `app/evaluation/suitability.py` | three-valued judgement from recorded Phase 2 evidence | no |
| `app/evaluation/aggregate.py` | cross-run and per-window statistics, exclusion accounting | no |
| `app/evaluation/selection.py` | `authorise_test_consultation()`, `consultation_budget()`, `candidate_from_hash()`, `rank_candidates()`, `record_decision()` | decision rows only |
| `app/evaluation/report.py` | canonical payload assembly + `report_hash` | report rows only |
| `app/evaluation/trusted.py` | **the trusted-evidence boundary** (§21.1): loads cited rows, verifies identity and ownership, recomputes aggregates, derives roles and hashes, enforces the budget | nothing |
| `app/api/routes/research.py` | read-only endpoints | no |
| `scripts/evaluation_smoke.py` | the end-to-end in-container check | its own rows |

`app/reporting` and `app/scheduler` stay empty until Phase 6.

### Three design commitments

1. **The middle of the pipeline is pure.** `suitability → aggregate →
   selection → report` take rows and return values: no session, no clock,
   no I/O, no network. That is what makes determinism testable, and it is
   the shape that made the Phase 4 compiler auditable.
2. **Aggregation and selection are separate modules.** "What happened" and
   "what we chose" are different claims with different failure modes, and
   conflating them is exactly how multiple-comparisons risk hides.
3. **One trusted-identity rule, inherited.** Everything is resolved from
   persisted rows; a caller-supplied handle is never authoritative for
   identity, status or metrics. Three QA rounds established that
   (P4-03 → P4F-01 → P4FA-01), and the cheapest way not to relearn it is to
   apply it at the boundary of the new layer from the first commit.

## 6. Comparability

Two runs may be aggregated only when they answer the same question. The
**comparability key** is:

| Component | Source | Why |
|---|---|---|
| `specification_hash` | evaluation / experiment parameters | a different rule is a different claim |
| `exchange` | experiment | venues differ in liquidity and data |
| `symbol` | experiment | one symbol per experiment (Phase 3 §10.2) |
| `timeframe` | experiment | bar size changes every metric |
| `config_hash` | experiment | covers initial capital, `fee_bps`, `slippage_bps`, `min_order_quote`, position fraction and precisions — so the fee and slippage assumptions of §7 of the approval are inside the key by construction |
| `dataset_lineage_root` | `dataset_parent_fingerprint or dataset_fingerprint` | walk-forward windows of one dataset share a parent; windows from different parents are not one series |
| `validator_version`, `compiler_version` | evaluation | the same document under a different validator is not verified the same way. **Optional components**, judged over the whole group: every *stated* value is collected, zero or one distinct value is compatible, two or more is a mismatch. Never pairwise against a reference row - that was P5-05 (§21.2) |
| `engine` | experiment | `BacktestEngine` is a Protocol; two engines are two measurements |

`fee_bps` and `slippage_bps` are **also reported alongside** every aggregate
in human-readable form, because a reviewer should not have to invert a hash
to see them.

`code_version` is **advisory, not part of the key**: it is nullable by
design ("null when it could not be determined, never a guess"), and
including a nullable field would fragment every group into singletons. It is
reported with the aggregate instead.

**A mismatch is a refusal, not a warning.** `aggregate()` raises with reason
code `comparability_mismatch`, names the disagreeing components (never the
values a caller supplied), and writes nothing. Deterministic: the same set
of rows always refuses or always aggregates.

## 7. Aggregation — "what happened"

Computed per comparability group, over windows ordered by `split_index` then
`period_start`:

| Aggregate | Definition |
|---|---|
| window series | the per-window metric values, in window order, as canonical text |
| compounded return | `∏(1 + rᵢ) − 1` over windows, in `DETERMINISTIC_CONTEXT` — returns compound, they do not average |
| mean / dispersion | arithmetic mean and population standard deviation of the per-window series, Decimal only |
| sign stability | `count(excess_return > 0) / n`, reported as an exact fraction and as canonical text |
| decay | first-half vs second-half aggregate, both reported; **no trend test, no p-value** |
| benchmark-relative | per-window `excess_return` from Phase 3's stored benchmark, never recomputed here |
| inclusion accounting | `included_count`, and `excluded` as a list of `{reason, count, experiment_ids}` |

### Undefined values propagate

Phase 3 returns `None` for `sharpe_ratio` when the standard deviation is
zero or fewer than two returns exist — it is undefined, and reporting `0`
would read as "mediocre" rather than "not applicable". Phase 5 keeps that:

* any aggregate whose inputs contain `None` is itself `None`, with
  `undefined_inputs: n` recorded beside it;
* `None` never becomes `0`, is never dropped silently, and never
  participates in a ranking comparison;
* this is the same lesson as P4-06 (unavailable is not false), applied to
  numbers instead of booleans.

### Exclusions must be stated

An aggregate cannot be constructed without its exclusion accounting — the
fields are required by the constructor, not filled in later, and
`candidate_count == included_count + excluded_count` is asserted at
construction. Every aggregate carries:

| Field | |
|---|---|
| `candidate_count` | every run the query matched, before any filtering |
| `included_count` | those that entered the numbers |
| `excluded_count` | the rest |
| `exclusions` | `[{reason, count, experiment_ids, evaluation_ids}]`, sorted by reason then id — deterministically grouped |
| `included_experiment_ids`, `included_evaluation_ids` | cited |
| `excluded_experiment_ids`, `excluded_evaluation_ids` | cited |

Fixed reason vocabulary: `experiment_not_completed`, `verdict_invalid_data`,
`evaluation_not_accepted`, `suitability_unusable`, `window_outside_request`,
`metrics_absent`, `duplicate_window`.

`duplicate_window` is the one that is not a defect: re-running an experiment
is explicitly allowed, so two rows may cover the *same* window. Exactly one
is kept - the smallest `experiment_id`, a deterministic choice independent of
insertion order - and the repeat is excluded, counted and reasoned. Keeping
both would compound one window's return twice; refusing the pair outright
would make an aggregate impossible in any database where a job ran twice
(§20.4).

**Silent exclusion is prohibited.** If the accounting does not balance, the
aggregate is invalid and construction fails with `exclusions_unaccounted`
rather than returning a number that quietly omits runs. Dropping
`INVALID_DATA` or `PARTIAL` runs flatters the result; stating them costs
six fields and makes the flattery visible.

And the accounting is checked **by reason and by id**, not only by total
(P5-08). Every exclusion must identify its items with the id kind its reason
implies - an excluded experiment by its `experiment_id`, an evaluation that
has no experiment by its own - and the roll-ups must be the union of the
parts in both directions. A count with no identified items is a number, not
an account.

An evaluation with **no experiment** is a legitimate input, passed as
`(None, evaluation)`: `INVALID_DATA` is a verdict, so a query that matched
it accounts for it under `experiment_absent` rather than filtering it away
before the aggregate can see it.

## 8. Data suitability

`suitability.py` classifies, from **recorded Phase 2 evidence only**:

| Judgement | Rule (no numeric thresholds — approved policy) |
|---|---|
| `UNUSABLE` | a relevant `collection_runs` row has status `failed`; **or** at least one relevant `data_quality_issues` row has severity `rejected`; **or** the dataset cannot support the requested analysis (no covering rows at all, or the window is not covered) |
| `IMPERFECT` | a relevant `warning`-severity issue and/or a `partial` collection run exists, and no relevant `rejected` issue exists |
| `USABLE` | the relevant collection succeeded and there is no relevant `warning` or `rejected` issue |

"Relevant" means: same `(exchange, symbol, timeframe)`, and — for an issue
carrying an `open_time` — falling inside the **half-open** window
`[start, end)`. An issue at exactly `end` belongs to the next window, which
is the same convention P4-02 established for research periods; reading the
window as closed pulled the next window's problem into this one (P5-07).
An issue with no `open_time` is relevant to the whole series.

**Coverage is also checked.** `expected_intervals()` counts how many candles
a fully covered window contains - exact arithmetic on the timeframe, not a
tolerance - and a window the stored candles do not cover is `UNUSABLE` with
cause `insufficient_coverage`. P5-07 was that this only asked whether *any*
candle existed, so a thirty-day request over twenty hours of data was called
usable. `expected_candles` is reported beside `candles`, so a reader sees
the gap rather than having to trust the verdict.

There is deliberately **no threshold and no fraction** anywhere in this
module. A judgement is a function of recorded severities and statuses, so
two reviewers reading the same rows must reach the same judgement.

Three rules bound this module, and they are the point of it:

1. **It classifies; it does not mutate.** No fetch, no backfill, no repair.
   A gap stays a gap (Phase 2's rule, unchanged).
2. **It reads only what was recorded.** It never infers a missing issue from
   the absence of a candle, and it never treats "no evidence" as "no
   problem" — an unresolvable window is `UNUSABLE`, not `USABLE`.
3. **Outage vs delisting is `UNKNOWN`, not guessed.** Phase 2 §5.8 left the
   question here, and the honest answer is that a gap's *cause* is usually
   not in the record. So the judgement carries a separate `cause` field:

   | `cause` | When |
   |---|---|
   | `collection_failure` | a relevant run is `failed` |
   | `rejected_data` | a relevant `rejected` issue exists |
   | `incomplete_collection` | a relevant `partial` run or `warning` issue exists |
   | `insufficient_coverage` | the window is not covered by stored candles |
   | `none` | nothing is wrong |
   | **`UNKNOWN`** | something is wrong but persisted evidence does not say what — including every "is this gap an outage or a delisting?" case |

   `UNKNOWN` is a first-class answer. Inventing `delisting` from the shape of
   a gap would be fabricating a fact about a venue, which is the same class
   of error as fabricating a price.

Every judgement cites the `collection_runs` and `data_quality_issues` rows
it rests on, so a reader can disagree with the classification without
re-querying the database.

## 9. Selection discipline — "what we chose, and why"

### Ranking uses in-sample evidence only

| Rule | |
|---|---|
| **Default ranking criterion** | **validation `compounded_excess_return`** |
| Development metrics | reportable as *diagnostics*; **never** the default criterion, and never a silent fallback |
| TEST metrics | **never** selectable as a ranking criterion, through the API, the CLI or the Python service |
| No validation evidence | the candidate is `UNRANKABLE` with a reason — not ranked on development instead |
| Enforcement | `test` as a criterion is refused with `test_metrics_as_criterion` before anything is computed or written |

The fallback rule is the one worth stating twice: a candidate with no valid
validation evidence is **`UNRANKABLE`**. Substituting development evidence
would rank a rule on the data it was shaped against, which is the whole
failure this phase exists to prevent — and it would do so invisibly,
because the output column would look identical.

**The role is read from the rows, not from the argument.**
`candidate_from_hash(..., validation=x)` names a *slot*; it does not make
`x` validation evidence. P5-03 was that the ranking believed the name, so a
development aggregate passed in that argument was ranked as though it had
been checked out of sample. `guard_ranking_evidence()` now requires the
criterion evidence's `split_roles` - which `aggregate_runs` derives from
`hypothesis_evaluations.split_role` - to be exactly `{validation}`, and the
persistence boundary recomputes the aggregate from the record so a
hand-forged field cannot survive a write either.

TEST is for final held-out reporting. That separation is the whole content
of the phrase "selection discipline".

### Every ranking or selection result carries

* `candidates_compared` — how many rules were in the comparison;
* per-specification `test_consultations` — how many times each has already
  been looked at out of sample;
* `exclusions` — with reasons and counts (§7);
* the `comparability_key` it was computed under;
* an explicit `as_of`;
* `cited_experiment_ids` and `cited_evaluation_ids`;
* `ranking_criterion` — the named in-sample metric, spelled out;
* `selection_hash`.

A ranking that cannot state its comparison count is not a ranking; it is an
opinion with a table next to it.

### Deterministic total order

Ties broken explicitly, ending in a content-derived key so the order cannot
depend on row insertion order, `dict` iteration or locale — and implemented as a
**comparator**, not an arithmetic sort key, because `-(value)` is a
context-sensitive operation: at `prec=6` two values differing in the tenth
digit rounded to the same key and the order flipped, and with the `Inexact`
trap armed the caller's own trap fired inside a sort (P5-04). Rich
comparison on `Decimal` is exact and touches no flags, so the comparator
compares and never computes:

1. validation `compounded_excess_return`, descending
2. validation `sign_stability`, descending
3. `included_count`, descending
4. `specification_hash`, ascending (stable lexical order on the hex digest)
5. earliest `experiment_id`, ascending (stable identifier)

Equivalent persisted input must produce an identical order, every time, on
both engines.

Candidates carrying `None` for the criterion, or lacking qualifying
validation evidence entirely, are **not ranked**: they are listed separately
as `unrankable` with a reason code, never sorted as if `None` were a value
and never quietly re-ranked on another role's evidence.

### Decisions

`promoted` / `held` / `retired`, written to `selection_decisions` with
decision provenance (§12). A decision cites the evidence it rests on; it
does not restate the numbers, because a decision row that carries its own
copy of the numbers becomes a second source of truth.

## 10. Test-consultation accounting

### What a consultation is

A **qualifying** test-window evaluation of one specification hash: a
`hypothesis_evaluations` row with `split_role = 'test'`,
`validation_status = 'accepted'`, a verdict in `EVALUATED_VERDICTS` (i.e.
not `INVALID_DATA`), citing an experiment that exists, completed, and whose
stored `strategy_parameters["specification_hash"]` is that same hash.

That definition is deliberately the Phase 4 `qualifying_evaluations` shape
applied to the test role: a row that proves an examination happened, checked
against a second, independently written record. Attempts, refusals and
`INVALID_DATA` rows are **not** consultations — nothing was looked at.

**The count is derived, never stored.** `hypothesis_evaluations` already is
the ledger; there is **no second counter table**. A stored counter would be
a second truth that could drift, and deriving it means the audit and the
enforcement read the same rows.

This is also what closes the bypass. A direct low-level Phase 4 call is not
a supported Phase 5 path — but any test evaluation it creates lands in the
same ledger, so the next Phase 5 report, ranking or decision that depends on
that evidence sees the count and refuses. Phase 5 owns the policy boundary
**without** Phase 4 having to call into Phase 5, and accepted Phase 4 code
is not modified to depend on a later phase.

### The budget

```
MAX_TEST_CONSULTATIONS_PER_SPECIFICATION = 1        # default, configurable
```

Settings field `max_test_consultations_per_specification`, env var
`MAX_TEST_CONSULTATIONS_PER_SPECIFICATION`, `int`, `ge=0`, default **1**.
This is the one place Phase 5 breaks the `area_`-prefix convention of
`app/config/settings.py`, so that the environment variable matches the
approved name exactly.

### Where it is checked

Before any row is written, at all three doors:

| Door | Check |
|---|---|
| authorising a test-window evaluation | `authorise_test_consultation(session, specification_hash)` → refuse when the derived count is already `>= budget` |
| generating a TEST-dependent report | refuse the report; do not silently omit the figure |
| ranking or selecting on evidence that includes TEST | refuse the selection |
| writing a `promoted`/`held`/`retired` decision based on that evidence | refuse the decision |

Every supported Phase 5 path — Python service, CLI and API — routes through
`authorise_test_consultation`, and the refusal happens **before** an
`analysis_reports` or `selection_decisions` row is written.

Refusal raises `TestBudgetExceeded` with the stable code
`test_budget_exceeded`, before `Experiment`, `HypothesisEvaluation`,
`analysis_reports` or `selection_decisions` gains a row. A refusal message
names the hash prefix, the budget and the count — **never** caller-supplied
text (the P4-01 rule).

### Reason codes

Fixed, stable, safe strings — the whole set, so a reviewer can enumerate them:

`test_budget_exceeded`, `comparability_mismatch`, `window_overlap`,
`incomplete_provenance`, `suitability_unusable`, `no_qualifying_evidence`,
`test_metrics_as_criterion`, `exclusions_unaccounted`,
`metric_undefined`, `as_of_precedes_evidence`.

## 11. Determinism and the reporting contract

> Same persisted rows + same query + same explicit `as_of`
> ⇒ byte-identical payload and identical `report_hash`.

### The payload

```
{
  "schema_version": "1.0",
  "report_kind": "walk_forward_summary" | "selection_ranking" | ... ,
  "as_of": "2026-01-01T00:00:00+00:00",
  "filters": { ...the exact query, canonicalised... },
  "comparability_key": { ...§6... },
  "suitability": { "judgement": "...", "citations": [...] },
  "aggregates": { ...canonical decimal text, nulls preserved... },
  "exclusions": [ { "reason": "...", "count": n, "experiment_ids": [...] } ],
  "citations": {
    "experiment_ids": [...], "evaluation_ids": [...],
    "config_hashes": [...], "dataset_fingerprints": [...],
    "collection_run_ids": [...]
  },
  "versions": { "aggregator_version": "1.0.0", "validator_version": "...",
                "compiler_version": "...", "code_version": null },
  "disclaimer": "historical simulation, not a prediction"
}
```

### The hash

`report_hash = SHA-256(canonical_json(payload))`, where canonical JSON is:
keys sorted, `separators=(",", ":")`, UTF-8, every `Decimal` as
`canonical_decimal_text`, every timestamp RFC 3339 with an explicit
`+00:00`, no floats anywhere, `null` preserved as `null`.

As implemented, `canonical_json` walks the structure explicitly for floats
**and** passes `allow_nan=False` with a raising `default`. Both are needed:
`default` is only consulted for types JSON does *not* know, and it knows
`float`, so a float slipped past it silently (P5-09).

Two further rules the first implementation was missing:

* **All contract timestamps normalise to UTC.** `utc_text()` renders every
  instant as RFC 3339 `+00:00`, so the same moment expressed `+03:00`
  produces the same bytes and the same identity. An offset is presentation,
  and presentation must not enter a hash.
* **The body is revalidated at the write.** `ReportPayload` is a frozen
  dataclass, but `frozen` protects the *reference*, not the dictionary
  behind it - a caller can mutate `body` after validation, and P5-09 was
  exactly that. `persist_report` therefore deep-copies the body, re-runs the
  float check and the canonical encoding, and recomputes the hash from the
  bytes it is about to store.

`generated_at` is stored **on the row, outside the hashed payload**. Wall
clock must not enter identity; `as_of` is the only time the payload commits
to, and it is supplied by the caller.

### Rules carried from Phase 3

* `Decimal` only, inside `DETERMINISTIC_CONTEXT`; never `float`, never
  `normalize()`;
* unaffected by the caller's ambient decimal context — the P3R hostile-context
  battery (prec 6/9/28/60, tight `Emin`/`Emax`, `capitals=0`,
  `ROUND_CEILING`, traps on) applies to aggregation and hashing unchanged,
  and must not mutate the caller's context either;
* no `dict`-order, locale or platform dependence;
* every aggregate cites the records needed to rebuild it, so a reviewer can
  recompute rather than trust;
* **immutable once written**: a changed input produces a *new* report, never
  an edit. Regeneration with identical inputs yields an identical
  `report_hash` and is recorded as its own row with its own `generated_at`,
  so the audit shows when a figure was produced as well as what it was.
* `as_of` must not precede the evidence it cites
  (`as_of_precedes_evidence`), across **every section that carries
  evidence** - aggregates, and the windows a ranking's candidates cite.
  P5-10 was a ranking-only report: its evidence arrived through the
  candidates, the gate inspected an empty aggregates argument, and the
  report was free to claim an `as_of` a day before the windows it ranked.
  The check now runs in `rank_candidates` as well, because a ranking is
  itself a dated claim. A report must also state the dataset fingerprints it
  read, so a later backfill produces a different report rather than silently
  changing this one.

## 12. Persistence

Two new tables. Everything derivable stays derived — no stored aggregate
truth for convenience, no stored consultation counters, no denormalised
metric copies.

### `analysis_reports` (append-only)

| Column | Notes |
|---|---|
| `id` | surrogate PK |
| `report_id` | UUID, **unique** — citable before the serial id is known |
| `report_kind`, `schema_version` | fixed vocabularies |
| `as_of` | `UtcDateTime`, required |
| `filters`, `comparability_key`, `payload` | JSON; `payload` is exactly what was hashed |
| `report_hash` | 64 chars, **indexed, not unique** (regeneration is allowed and audited; `verify_report()` re-hashes a stored payload on demand, and the read API returns `hash_verified` beside every report) |
| `aggregator_version` | the code contract that produced it |
| `code_version` | nullable, advisory |
| `cited_experiment_ids`, `cited_evaluation_ids` | JSON arrays |
| `simulated` | `bool`, default `true`, stored rather than assumed |
| `generated_at` | outside the hash |

No retention, archival or pruning exists in Phase 5, by decision: reports
are append-only and immutable, and deciding when evidence may be deleted is
a policy question this phase does not answer (§17).

### `selection_decisions` (append-only)

| Column | Notes |
|---|---|
| `id`, `decision_id` | surrogate PK; UUID unique |
| `hypothesis_id`, `hypothesis_version` | composite FK → `research_hypotheses(hypothesis_id, version)`, `RESTRICT` |
| `specification_id`, `specification_version` | composite FK → `strategy_specifications(specification_id, version)`, `RESTRICT` |
| `specification_hash` | the rule the decision is about |
| `decision` | `promoted` / `held` / `retired`, CHECK-constrained |
| `decided_by` | `system` / `human`, CHECK-constrained |
| `approver_id` | nullable |
| `approved_at` | nullable `UtcDateTime` |
| `reason_code` | fixed vocabulary |
| `reason_note` | free text, stored and **never interpreted** |
| `report_id` | **optional** FK → `analysis_reports.report_id` |
| `evidence` | JSON: the cited evaluation/experiment rows — **mandatory** |
| `candidates_compared`, `test_consultations` | integers, as at decision time |
| `comparability_key` | JSON |
| `as_of`, `decided_at`, `selection_hash` | |

One consistency CHECK, which is **not** an approval gate: `approver_id`
non-null implies `decided_by = 'human'`, and `decided_by = 'system'`
implies `approver_id IS NULL`. A missing approver never invalidates
anything — a system decision is a first-class decision.

**A decision must be reconstructable from source rows alone.** `evidence`
cites the persisted evaluation and experiment rows; `report_id` is optional
and is a convenience pointer, never the meaning. A reader who distrusts
every derived artefact in the database must still be able to rebuild why a
rule was promoted, from the rows the decision names.

### Conventions, all inherited

* append-only: ORM guard plus a PostgreSQL trigger reusing
  `atlas_reject_experiment_mutation()`, as Phases 3 and 4 do;
* **pre-insert reference checks in the service** (`verify_reference`), so
  SQLite and PostgreSQL refuse the same orphan. PostgreSQL's composite
  `RESTRICT` keys are a second layer, not the only one - P5-11 was that
  SQLite, which enforces foreign keys only under `PRAGMA foreign_keys=ON`,
  happily stored a decision citing a version that did not exist;
* composite foreign keys to `(id, version)` pairs with `ondelete=RESTRICT`,
  and an application-level pre-insert reference check raising an
  `IntegrityError` subclass, so SQLite (which enforces FKs only under
  `PRAGMA foreign_keys=ON`) behaves identically;
* one migration, via `op.batch_alter_table` so a single code path serves
  both engines and `alembic check` stays clean on both;
* **no change to any accepted table.**

## 13. Read-only interface

| Route (as built) | Returns |
|---|---|
| `GET /research/experiments` | filtered experiment rows |
| `GET /research/evaluations` | filtered evaluation rows |
| `GET /research/aggregates` | a computed aggregate (not persisted by the GET) |
| `GET /research/suitability` | a three-valued judgement with its citations |
| `GET /research/provenance` | a provenance chain, or an explicit refusal |
| `GET /research/budget/{specification_hash}` | the derived TEST ledger reading |
| `GET /research/reports` · `GET /research/reports/{report_id}` | stored payloads, each with `hash_verified` |
| `GET /research/selections` | decisions |

Nine routes, **all `GET`** - asserted by a test and by a Docker gate, which
also check that `POST`/`PUT`/`PATCH`/`DELETE` return 405. Two details worth
stating because they are easy to get wrong:

* `/research/aggregates` refuses `split_role=test` by pattern. An
  unauthenticated read of the held-out figure would be a way to spend the
  consultation budget without the budget noticing; the held-out number is
  available through a report, which goes through
  `authorise_test_consultation`.
* No route serves a stored specification `document`, so a rejected hostile
  payload cannot leave through the API even though it is (deliberately) kept
  in the audit column.

Constraints:

* **no mutation** of Phase 2/3/4 records through any route;
* never exposed: secrets, connection URLs, a rejected specification's raw
  `document`, or any free-text model output. Structured validator issue
  codes and paths are safe and may be exposed;
* loopback default, `safe_dump()` semantics, the existing redaction
  pipeline, and the documented carry-over limitation that `/info` and these
  routes are unauthenticated;
* a CLI may expose the same reads; the smoke script exercises them in the
  container.

## 14. Security and simulation-only boundaries

Inherited, unchanged, and re-asserted by tests: no `create_order`,
`cancel_order`, `withdraw`, `transfer_out` or `set_leverage` anywhere under
`app.`; no exchange-credential field in `Settings`;
`dry_run_only: Literal[True]`; no model output executed; rejected payloads
confined to the audit column they are stored in.

New to this phase:

1. **Phase 5 is a reader.** It writes only `analysis_reports` and
   `selection_decisions`. A write attempt against an accepted table is
   refused by the ORM guard and, on PostgreSQL, by trigger — and a test
   proves it rather than assuming it.
2. **A read API is an exfiltration surface**, and is treated as one (§13).
3. **No network.** Aggregation reads the database. Nothing in Phase 5
   fetches, opens or resolves a URL — including `EvidenceReference.locator`,
   which remains text.
4. **No LLM.** No model summarises, ranks, or phrases anything in this
   phase. Every number comes from `compute_metrics` or from arithmetic
   defined in §7.

## 15. Statistical honesty

The approval requires each of these to be addressed explicitly. They are the
substance of the phase, so each gets its control, not just a mention.

| Risk | Control |
|---|---|
| **Multiple comparisons** | every ranking states `candidates_compared`; selection uses in-sample evidence only; the comparison count is stored on the decision |
| **Test-set reuse** | the derived consultation count and the budget of §10, checked at three doors before any write |
| **Test consultation budgets** | default 1 per specification hash, configurable, auditable from persisted rows alone |
| **Validation-vs-test selection** | ranking criterion restricted to development/validation; naming `test` as a criterion is refused |
| **Silent exclusion bias** | exclusions are a required field with a fixed reason vocabulary; an aggregate cannot exist without them |
| **Overlapping windows** | windows must be disjoint and chronological (`period_end ≤ next period_start`, half-open, the P4-02 convention); overlap is refused with `window_overlap` |
| **As-of / data-revision leakage** | explicit `as_of`, cited dataset fingerprints, immutability; a backfill produces a different report rather than changing this one |
| **Survivorship bias** | the same exclusion accounting, plus retired rules stay in `selection_decisions` — a rule that failed is still in the record |
| **Aggregation of incompatible runs** | the comparability key of §6 and a deterministic refusal |
| **Undefined metrics (`Sharpe = None`)** | `None` propagates with `undefined_inputs`, never becomes `0`, never enters a comparison; unrankable candidates are listed, not sorted |
| **Deterministic ranking tie-breaks** | the total order of §9, ending in a content-derived key |

And the sentence that governs every output:

> A ranking is a description of what already happened on recorded data. It
> is **not** a prediction of future performance, and no Phase 5 payload may
> be phrased as one. `SUPPORTED_IN_SAMPLE` says "in sample" in its name for
> the same reason.

## 16. Acceptance criteria

The fourteen from the scope-discovery pass, refined with the approval's
decisions. All are falsifiable, all must be demonstrated on **both** engines,
and SKIP is never counted as PASS.

| # | Criterion |
|---|---|
| 1 | Two identical report requests produce identical bytes and identical `report_hash`, in one process, across a fresh process, on SQLite and PostgreSQL, and under the P3R hostile decimal-context battery — without mutating the caller's context |
| 2 | An aggregate recomputed from its cited rows equals the stored aggregate exactly |
| 3 | A comparability mismatch (any key component) is refused with `comparability_mismatch` and **nothing is written** |
| 4 | Every aggregate states `included_count` and its exclusions; constructing one without exclusion accounting is impossible |
| 5 | Ranking by a TEST metric is impossible through any interface; a request naming it is refused with `test_metrics_as_criterion` |
| 6 | Exceeding the test budget is refused with `test_budget_exceeded` before any experiment, evaluation, report or decision row exists; the count is derived from persisted rows only |
| 7 | Overlapping, non-chronological or warm-up-deficient windows are refused with `window_overlap`, not silently combined |
| 8 | `None` metrics propagate as undefined, never become `0`, never rank; `undefined_inputs` is reported |
| 9 | The provenance resolver returns a complete chain or refuses with `incomplete_provenance`; it never guesses a link |
| 10 | Suitability is three-valued, derived only from recorded Phase 2 evidence, and fetches/repairs nothing |
| 11 | Phase 5 writes to no accepted Phase 2/3/4 table; attempts are refused by ORM guard and PostgreSQL trigger |
| 12 | No trading surface, no credential field, no network call in the phase; `/info` still reports `dry_run_only: true` |
| 13 | Ranking is a documented total order; identical inputs give identical order, including ties |
| 14 | Full regression: every Phase 1–4 independent QA suite passes unchanged (each on its own disposable database), the PostgreSQL migration chain is clean up → check → down → up, and a clean `--no-cache` Docker build passes all prior gates plus the Phase 5 gates |
| 15 | `selection_decisions` records `decided_by` and an optional approver; a `system` decision with no approver is valid |
| 16 | No delivery-channel logic exists anywhere in Phase 5 (no Telegram, no scheduler, no notification code path) |
| 17 | Both new tables are append-only, and their composite references are enforced by FK on PostgreSQL and by pre-insert check on both engines |

**Where each criterion is proved.** `tests/unit/test_phase5_acceptance.py`
(67 cases) names every criterion in its test names and also covers the
approval's cases A-J; `tests/integration/test_phase5_postgres.py` (9 cases)
covers what only the server can prove; `reports/evidence/phase5/run_postgres_checks.py`
(26 gates) covers the migration chain, data survival, atomic rollback and
restart; the Docker runner adds the in-container gates. `scripts/evaluation_smoke.py`
is the end-to-end deployment check.

## 17. Explicitly deferred

| Deferred | To |
|---|---|
| Telegram delivery, message formatting, read-only bot commands | Phase 6 |
| Scheduling, APScheduler, notification channels, deployment | Phase 6 |
| External LLM adapter; LLM-written report prose | later, with its own review |
| Parameter optimisation, grid/random search | out of scope by design — it is the overfitting engine this phase polices |
| Automated hypothesis-generation loops | later |
| Browser / news / web research ingestion, any untrusted external content | out of scope; Phase 5 reads only persisted Atlas records |
| Gap backfilling | later; Phase 5 *judges* gaps, it does not fetch them |
| Multi-symbol portfolio optimisation and cross-sectional ranking | needs a shared cash model (Phase 3 §10.2) |
| Freqtrade cross-check adapter behind the `BacktestEngine` Protocol | later |
| **A mandatory human-approval gate** | deferred unless later specified; the *fields* exist now, the *requirement* does not |
| Statistical correction for multiple comparisons (p-values, FDR, deflated Sharpe) | not in this phase: Phase 5 **accounts** for comparisons, it does not **correct** for them |

## 18. Known limitations

1. **Accounting is not correction.** Recording `candidates_compared` makes
   selection pressure visible; it does not adjust for it. A number that
   survived twenty comparisons is still reported at face value, with the
   twenty beside it.
2. **The budget governs the machine, not the researcher.** A human who reads
   a test result and re-specifies is invisible to code. Phase 4 already
   forces a new hash with no in-sample history in that case; the human part
   remains unenforceable, and this document says so rather than implying
   otherwise.
3. **Descriptive statistics only.** Dispersion, sign stability and decay are
   descriptions. No inference, no confidence interval, no significance
   claim.
4. **Benchmarks are per-experiment.** Cross-run benchmark comparison is only
   as comparable as the windows are; the comparability key constrains this
   but cannot make two different periods equivalent.
5. **`code_version` is advisory** and frequently null, so aggregates cannot
   guarantee one code version produced them.
6. **Suitability thresholds are policy**, proposed in §8 and open in §19.
7. **One symbol per experiment** (Phase 3 §10.2) — so "portfolio" results
   cannot be produced honestly in this phase, and none will be.
8. **Reports are immutable, and therefore accumulate.** Regeneration appends
   a row. Retention is not addressed here.
9. Carried over: CI has never run; `/info` and the new read routes are
   unauthenticated; the lock file has no hashes; immutability is
   trigger-enforced on PostgreSQL only; evidence is recorded, not verified.

## 19. Decisions taken at approval

The scope-discovery pass left seven questions. All are now decided; they are
recorded here because the reasoning matters more than the outcome.

| # | Question | Decision |
|---|---|---|
| 1 | Where is the test budget enforced? | **Phase 5 owns the policy boundary.** Accepted Phase 4 code is *not* modified to depend on Phase 5. `authorise_test_consultation()` guards every supported Phase 5 path, and because the count is derived from the shared ledger, a low-level Phase 4 call cannot silently bypass selection discipline — its evaluation still counts, and the next Phase 5 use of that evidence refuses |
| 2 | Suitability thresholds? | **No numeric thresholds.** Classification follows persisted severity and status only (§8), and an unrepresented cause is `UNKNOWN` |
| 3 | May a decision cite only a report? | **No.** `evidence` (source rows) is mandatory; `report_id` is optional. A decision must be reconstructable without trusting a derived report |
| 4 | `app/browser` | **Out of scope for Phase 5**, and now marked *unassigned* in `architecture.md` §6 rather than silently attributed to Phase 4 |
| 5 | The "HUMAN REVIEW" box | Phase 5 adds **audit metadata only** (`decided_by`, optional `approver_id`, optional `approved_at`). A mandatory approval workflow is **deferred** unless later specified |
| 6 | Report retention | **Not implemented in Phase 5.** Reports are append-only and immutable; retention, archival and pruning are deferred |
| 7 | Default ranking criterion | **Validation `compounded_excess_return`**, with the tie-break chain of §9. Development is diagnostic only; TEST is never selectable |

Two things remain genuinely open, and neither blocks implementation:

* **Multiple-comparison correction** (§17) — Phase 5 accounts for
  comparisons; correcting for them statistically is a later, separate
  decision.
* **Retention** (§18.8) — reports accumulate; the policy question is
  deferred, not answered.

---

**Nothing in this phase is implemented. No migration exists. Not merged.
Phase 6 not started.** This document is the contract to review first.

## 20. What the implementation taught us

Three things the contract did not anticipate. Each is a decision, recorded
here rather than left in a commit message.

### 1. An absence is not a disagreement

`validator_version` and `compiler_version` are part of the comparability key,
but they exist only when a research evaluation cites a run. A bare Phase 3
run of the same rule has neither. Treating `None` as a *different* value
refused aggregates that were plainly comparable - most visibly, a completed
run beside one that produced no metrics, which is exactly the pair the
exclusion accounting exists to report.

So those two components are **optional**: `None` on either side is
compatible with any value, and two *stated* versions that differ are still
refused. The group's reported key carries the stated version when any member
states one, so a payload is never less informative than the rows behind it.
Every other component remains an exact match.

This is the same shape as the decision not to put `code_version` in the key
at all: a nullable field that fragments a group into singletons makes the
gate useless rather than strict.

### 2. `experiments.split_role` is not the research role

Phase 3's `experiments.split_role` is the **walk-forward window role** of a
rolling split, and it is `null` for a run the research layer drove. The
research role - development, validation, test, full - lives on
`hypothesis_evaluations.split_role`.

Two columns, two vocabularies, similar names. Selecting windows on the
experiment's column found nothing and would have reported an empty aggregate
as a valid answer. Every Phase 5 read groups by the **evaluation's** role and
falls back to the experiment's only when no evaluation cites the run;
`WindowPoint.split_role` follows the same rule, so a reported window is
never mislabelled.

### 3. A public function must not be called `test_*`

`test_consultation_budget()` and `test_consultations()` were collected by
pytest as test cases in every module that imported them, and failed on a
missing `session` fixture. They are now `consultation_budget()` and
`held_out_consultations()`.

It looks like a naming nit and is not: an API name that makes the test runner
invent failing tests is a defect in the API, and the failure it produces
points at the importing module rather than at the definition, which is the
worst place to look.

### 4. A repeated window is a repeat, not an overlap

The first container run of `scripts/evaluation_smoke.py` was refused twice by
Phase 5's own gates, and both refusals were correct - which is the best
outcome a first run can have.

The first was a comparability mismatch: the script aggregated *every*
development evaluation in the database, and by then the container held two
different rules. An aggregate is defined per comparability group, so the
script now chooses the rule before gathering windows.

The second was subtler. The same rule had been evaluated twice on the same
development window (a smoke script had run twice), and `_check_windows` read
that as an overlap. But Phase 3 says plainly that "re-running an experiment
is always allowed - it creates a new row", so identical windows are a
*repeat*, and refusing them would make Phase 5 unusable on any database
where a job ran twice. Compounding both copies, on the other hand, would
square that window's contribution.

So an exact repeat is now an accounted exclusion (`duplicate_window`), one
copy is kept by a deterministic rule, and genuinely overlapping *distinct*
windows are still refused. The distinction is worth the paragraph: "the same
window twice" and "two windows sharing a bar" look identical in a timestamp
comparison and mean completely different things.

---

**Implemented, not merged. Phase 6 not started.** The scope contract above
was committed before the code, and nothing in it was relaxed to fit what was
built.

## 21. The remediation round — P5-01 … P5-11

Eleven defect groups, and they are not eleven unrelated slips. Four are one
architectural mistake, three are window-boundary arithmetic, two are the
encoding contract, and two are checks that existed on one engine or in one
section only. The table first, then the part worth reading.

| # | Defect | Root cause | Fixed in |
|---|---|---|---|
| P5-01 | The held-out budget was optional at persistence, and the stored count could be stale | The check was triggered by a *flag* and aimed at a *caller-supplied hash*, and the count was whatever the candidate remembered | `report.py`, `selection.py`, `trusted.py` |
| P5-02 | Forged metrics, mismatched citations and mis-paired evidence could be persisted | A derived object was verified when built and trusted when written | `trusted.py`, `report.py`, `selection.py` |
| P5-03 | Development evidence ranked under the name `validation` | The role was inferred from the argument it arrived in | `selection.py`, `trusted.py` |
| P5-04 | Ranking order changed with the decimal context, and could fire the caller's `Inexact` trap | `-(value)` in a sort key is a context-sensitive *operation* | `selection.py` |
| P5-05 | A first row stating no version masked two rows stating different ones | Optional components were compared pairwise against a reference row | `aggregate.py` |
| P5-06 | Provenance said "complete" with candles missing, or with a chain belonging to another result | "Some" was read as "all", and coverage of the cited ids was never checked | `provenance.py`, `report.py` |
| P5-07 | An issue at the window's exclusive end counted against it; an uncovered window was called usable | The window was read as closed, and coverage was `candles > 0` | `suitability.py`, `provenance.py` |
| P5-08 | The API dropped evidence before counting it, and an exclusion could lose its ids | The query filtered first and accounted second; the constructor checked arithmetic only | `routes/research.py`, `aggregate.py` |
| P5-09 | `+03:00` and UTC produced different identities; a float written after the build was stored | `isoformat()` preserves the offset; `json.dumps(default=...)` never sees a float | `report.py` |
| P5-10 | A ranking-only report could claim an `as_of` before its own evidence | The gate inspected only the aggregates argument | `report.py`, `selection.py` |
| P5-11 | SQLite stored an orphan decision that PostgreSQL refused | The composite reference check existed only as a database constraint | `trusted.py`, `selection.py` |

### 21.1 The one architectural fix

P5-01, P5-02, P5-03 and P5-11 are the same sentence: **a derived object was
trusted at the moment it was persisted, having only been checked at the
moment it was built.** Anything a caller could construct, a caller could
therefore record — a metric of 999 beside genuine citations, a citation
column naming other runs, a specification hash belonging to another rule, a
consultation count captured before the held-out window was used.

Phase 4 learned the identity version of this lesson three times (P4-03 →
P4F-01 → P4FA-01) and wrote it down: *a handle is how a run is requested; it
is never what a run is recorded as.* Phase 5 inherited the rule for
identities and then broke it for **derived values**, which is the form the
mistake takes once the handles themselves are safe. That is the honest
summary: the rule was known, written down, and applied one level too
shallow.

`app/evaluation/trusted.py` is now the only way evidence becomes a row:

1. take the **ids** the payload or candidate cites;
2. load the persisted experiment and evaluation rows, refusing any citation
   that names a row which does not exist;
3. verify **ownership** — an evaluation vouches only for the experiment it
   cites — and identity: hypothesis version, specification version, the
   specification belongs to that hypothesis, and its hash is the stored hash;
4. **recompute** the aggregate from those rows and require it to equal the
   one being written, so a number's provenance is its derivation rather than
   its author;
5. derive the evidence's **roles and hashes** from the rows and enforce the
   held-out budget on what the evidence *is*;
6. re-read the consultation ledger **inside the transaction**;
7. only then allow the write.

Two consequences worth stating because they are easy to get wrong:

* **Aggregation stays permissive.** `aggregate_runs` is a pure function over
  the rows it is handed and does *not* check ownership — synthetic rows are a
  legitimate input to a pure function, and the reviewer's own matrices rely
  on that. Persistence is where a claim about the record is made, so
  persistence is where the record decides.
* **`uses_test_evidence` survives, demoted.** It is honoured as an explicit
  declaration — an explicit spend is still a spend — but it is no longer how
  the check is triggered. A flag that can be forgotten is not a control.

### 21.2 Order-independence, twice

Two defects were the same failure of *symmetry*: the answer depended on which
row came first.

* **P5-05.** Optional version components were compared pairwise against
  `keys[0]`. When that row stated nothing, every other row compared
  compatible with it, and a group containing `v1` *and* `v2` was accepted;
  put a stated version first and the same group was refused. Now every stated
  value in the group is collected and more than one distinct value is a
  mismatch — a function of the set, so ordering cannot change it.
* **P5-04.** The sort key negated a `Decimal`, which rounds in the ambient
  context. The fix is a comparator over exact comparisons. The general rule:
  **a sort key must not contain arithmetic**, because a key is computed under
  whatever context the caller happens to have.

### 21.3 Half-open, everywhere

P5-07 and part of P5-06 were window arithmetic. The system's convention is
`[start, end)` — P4-02 established it for research periods — and three places
still read a window as closed: issue relevance in suitability, the candle
count behind coverage, and the candle set behind provenance. One of them was
load-bearing in a surprising way: reading the experiment's window as closed
counted one extra candle, so a *missing* candle still looked like a complete
set, which is how a chain with a hole in it reported `complete=true`.

The rows settle what `period_end` means: a six-bar window records
`period_end` one interval past its last bar, and exactly `dataset_rows`
candles fall inside the half-open range. Measuring beat assuming.

### 21.4 What did not change

Nothing in §1-§17 was relaxed. No independent QA test was modified. The
policy the contract states is the policy the code now enforces — TEST never
ranks, development never substitutes for validation, a candidate without
validation evidence is `UNRANKABLE`, `validation compounded_excess_return`
remains the criterion, and the tie-break chain is unchanged. Two of my own
tests changed, both because they encoded the defective behaviour: one
asserted a provenance reason set that the finer link semantics made more
specific, and one built an ORM clone in a way the append-only guard rightly
refused.

## 22. The trusted-evidence round — P5F-01 … P5F-08

Eight defects, and unlike §21 they are not four groups: they are **one**
defect found in eight places. §21 built `trusted.py` and routed the *aggregate*
section of a report through it. P5F-01 … P5F-08 are every other section that
was left holding a caller's object — the ranking, the citations, the `as_of`,
the provenance, the hypothesis version, and the window arithmetic beside them.

| # | Defect | Root cause | Fixed in |
|---|---|---|---|
| P5F-01 | Held-out evidence hid by omitting the evaluation, or by moving to another section | Role discovery started from the caller's citation list, so the reverse link the database holds was never read | `trusted.py`, `report.py` |
| P5F-02 | A ranking metric of `999`, and top-level citations disagreeing with the verified aggregate | The ranking section was never recomputed, and citations were compared against the payload rather than rebuilt from the evidence used | `trusted.py`, `report.py` |
| P5F-03 | `record_decision` stored a caller's ranking metadata, and development evidence in the validation slot | The candidate was verified; the ranking's criterion, count, `as_of` and `selection_hash` were copied | `trusted.py`, `selection.py` |
| P5F-04 | A stale complete-provenance reading was trusted, and a ranking-only report escaped coverage entirely | The chain was resolved once at build time; the coverage test used `and` over two sets and looked only at the aggregates argument | `trusted.py`, `report.py` |
| P5F-05 | The API asked for one candle beyond the window, making a covered window unusable | `period_end + timeframe_delta` on an already half-open period | `routes/research.py` |
| P5F-06 | The same instant as UTC and as `+03:00` produced two ranking identities | `isoformat()` on `Ranking.as_of` and on the `selection_hash` inputs, plus aggregate, suitability and provenance timestamps | `config.py`, `selection.py`, `aggregate.py`, `suitability.py`, `provenance.py`, `repository.py` |
| P5F-07 | `as_of` could be pushed below the evidence after the payload was built | The bound was checked at build time against a cached value | `report.py`, `trusted.py` |
| P5F-08 | A decision could cite hypothesis v2 while its specification was derived from v1 | Only `hypothesis_id` was compared; the version half of the stored relationship was not | `trusted.py` |

### 22.1 The authoritative write boundary

The rule `trusted.py` now states in its own docstring, and the only rule it
supports:

> **Persisted rows are authoritative. A derived caller object — an
> `Aggregate`, a `Candidate`, a `Ranking`, a `ReportPayload`, a
> `ProvenanceChain` — is a transport object only.**

A transport object says what a caller would like recorded. It does not become
authoritative by having passed a builder function, because a builder proves
something about an object *at the moment it was built*, and afterwards a
payload can be edited, a database link can be dropped, and a ledger can
advance. §21 accepted that argument for metrics and then left five other
sections of the same report resting on it.

There are now exactly two entry points, one per write, and both rebuild
before they let anything through.

**`reconstruct_report`** — called by `persist_report` before any report row:

1. recompute every aggregate from the rows its own accounting cites;
2. recompute the **ranking** section: each entry's aggregates are rebuilt,
   each candidate's identity is resolved from the specification record, and
   the ranking is computed again from those trusted candidates — so the
   criterion value, the order, `candidates_compared` and `selection_hash` are
   all derived, never read;
3. widen the evidence with the evaluations the **record** attaches to the
   cited experiments, whether or not they were cited (P5F-01);
4. rebuild the citations from the evidence the sections actually used, and
   refuse any disagreement with the payload (P5F-02);
5. take the latest evidence instant from those rows and require `as_of` not
   to precede it (P5F-07);
6. re-resolve every provenance chain against current rows and require each
   cited row to be covered by a chain that still resolves (P5F-04);
7. enforce the held-out budget on the derived roles, re-reading the ledger
   inside the transaction.

**`reconstruct_decision`** — called by `record_decision` before any decision
row: recompute the candidate's aggregates, enforce the budget, require
genuine validation-role evidence on the production path, rebuild the ranking
from trusted candidates, require the chosen candidate to be a member of it,
and take criterion, `candidates_compared`, `as_of` and `selection_hash` from
the reconstruction.

Nothing is written that was not rebuilt. Where the payload is the artefact —
a report body is hashed, so its bytes are the record — the reconstruction is
required to *equal* the payload rather than silently replacing it: a report
that disagrees with the record is refused, not quietly corrected.

### 22.2 The one field allowed to move, and why

A candidate's `test_consultations` is the single value exempt from the
equality check, and the exemption is narrow and deliberate. It is a *reading*
of the consultation ledger rather than a derivation from evidence, and the
ledger legitimately advances between building a ranking and filing a decision
from it. P5-01 already settled what happens then: the count **stored** is
re-read inside the write transaction. Comparing the transport object's older
reading would therefore refuse an honest decision — and did, in
`test_p5_01_a_stale_consultation_count_is_not_stored`, when this round first
compared every field. Every other field is compared; this one is dropped from
the comparison and recomputed for the row.

### 22.3 Canonical UTC, in one function

`canonical_utc_text` now lives beside `canonical_decimal_text` in
`app/backtest/config.py`, because they are the same rule: *an identity must
not depend on how its inputs were spelled.* Every timestamp that enters a
hashed payload or an identity goes through it — the report's `as_of`, the
ranking's `as_of` and its `selection_hash` inputs, aggregate window bounds,
suitability window bounds, provenance timestamps, and the tracking
repository's payload filter.

A naive datetime is read **as UTC**, not converted from the host's local
zone. `astimezone` on a naive value assumes local time, which would make a
hash depend on the machine that computed it; SQLite hands back naive
datetimes, so that path is real rather than defensive.

The rule for new code is one line: **never call `isoformat()` on a timestamp
that takes part in an identity.** Error messages may spell a time however
reads best; payloads may not.

### 22.4 Persistence-time provenance

`require_complete_provenance` is no longer a claim about the past. A payload
that carries provenance has every chain re-resolved from current rows at
persistence, and every cited experiment and evaluation must be covered by a
chain that still resolves. Two consequences worth stating: a chain that was
complete when it was read but whose candle-to-collection-run link has since
been dropped now refuses the write, and a complete chain belonging to another
result has never satisfied this report — the coverage test is over the ids the
report actually cites, including a ranking-only report's candidates, which the
old `and` between two set differences let through whenever either set happened
to be covered.

### 22.5 The version half of a relationship

`(hypothesis_id, hypothesis_version)` is stored on the specification row, so
the relationship is a fact about the record and both halves are compared
against it. Checking the id alone accepted a reference to the right hypothesis
at the wrong version: specification v1 is derived from hypothesis v1, and once
v2 exists, a decision could claim v2's reasoning while citing v1's rule.

### 22.6 What this round did not change

No accepted Phase 1–4 behaviour was reopened. The independent QA suites were
run unmodified. One accepted expectation constrained the fix rather than the
other way round: held-out evidence offered in the validation slot must raise
`TestBudgetExceeded`, not a role error, so the budget check runs **before**
the role check in `reconstruct_decision` — the order is load-bearing and is
commented as such.

## 23. The reconstruction round — P5A-01 … P5A-06

§22 built two entry points that rebuild an artefact before it is written.
This round is about what "the artefact" means. Five of the six defects are
the same shape as §22's, one level further in: a *part* of a report or a
decision that the reconstruction did not reach. The sixth is not a boundary
defect at all — it is a deployment script that was filing a claim the record
could not confirm, and the boundary was right to refuse it.

| # | Defect | Root cause | Fixed in |
|---|---|---|---|
| P5A-01 | A held-out experiment in the development slot, with its evaluation handle removed, carried no role on the decision path | Discovery on the decision path still started from the *citations*; only the report path started from the experiments | `trusted.py` |
| P5A-02 | One rule's metrics could be ranked under another real, accepted rule's hash | The hash resolved and the metrics recomputed — separately. Nothing compared the evidence's own specification hash with the candidate's | `trusted.py` |
| P5A-03 | A transport candidate stripped of its validation evidence still received the ranked candidate's decision metadata | Membership in the ranking was tested by specification hash, and a hash names a rule rather than an evidence set | `trusted.py`, `selection.py` |
| P5A-04 | Suitability verdicts, the comparability key, the config/dataset/collection citations and provenance link detail were caller-owned | The reconstruction covered the metrics and the ids, and stopped there. A correct `report_hash` over a tampered source claim is a correct hash of a false claim | `trusted.py`, `report.py` |
| P5A-05 | An exclusion could be justified by a window one bar too long | `_require_unusable` added `timeframe_delta` — the persistence-side twin of the API bug fixed as P5F-05 | `trusted.py` |
| P5A-06 | `scripts/evaluation_smoke.py` could not file a decision | The script ranked under `key_of(runs[0])`, a Phase 3 experiment's comparability key with no Phase 4 specification identity, while the candidate was built from its own validation aggregate | `scripts/evaluation_smoke.py`, `tests/integration/test_smoke_sequence.py` |

### 23.1 Derived, or explicitly caller-owned — the whole policy

The rule from §22 is unchanged. What this round adds is that it is now
*complete*, and that completeness is written down rather than assumed. Every
evidence-bearing field in both write paths is derived from persisted rows.
The exceptions are enumerated in code, with a reason each, in
`CALLER_OWNED_REPORT_FIELDS` and `CALLER_OWNED_DECISION_FIELDS`:

**A report carries four caller-owned values.** `filters` and `report_kind`
say which question was asked; `as_of` is the instant the report commits to,
bounded below by the evidence it cites; `versions.code_version` is the build
that produced it. None of them is a claim about rows, so there is nothing in
the record to compare them with. Everything else — the aggregates, the whole
ranking section, the suitability verdicts, the comparability key, the
config-hash, dataset-fingerprint and collection-run citations, the provenance
chains and their link detail, the experiment and evaluation ids — is rebuilt
by `rebuild_report_body`, which reassembles the canonical payload through
`build_payload` from trusted parts and requires the submitted body to equal
it byte for byte.

**A decision carries eight**, and every one records a judgement or an act
rather than a fact about rows: what was decided, the reason code and note,
by whom, the approver and approval time, the report cited (verified to exist)
and the explicit `uses_test_evidence` declaration. The evidence dict, the
comparison count, the criterion, the `as_of`, the selection hash and the
consultation count all come from the reconstruction.

The test to apply to any new field is the one the review asked for: *can this
be derived from persisted Atlas records?* If yes, derive it. If no, validate
it explicitly and name it in one of those two dictionaries.

### 23.2 Discovery starts from experiments, not citations

P5A-01 is worth stating plainly because it is the second time the same
mistake appeared in a different slot. §22 fixed hidden held-out evidence on
the **report** path by reverse-resolving the evaluations the record attaches
to each cited experiment. The **decision** path kept verifying only what the
caller cited — so moving the held-out experiment into
`Candidate.development` and dropping its evaluation id hid the role again.

An aggregate that reports a run must name that run: the experiment ids are
the handles a caller cannot omit while still making a claim. So discovery on
both paths now starts there, walks to the evaluations through the database,
and takes the roles, the specification hashes and the budget from those rows.
The budget is then enforced before any row exists, at every budget value.

### 23.3 A hash names a rule; it does not name an evidence set

P5A-02 and P5A-03 are two halves of one confusion. A `specification_hash`
identifies *which rule* a number is about. It does not identify *which
evidence* was used, and it does not make two candidates the same candidate.

* P5A-02: the evidence's own specification hash, read off the persisted
  evaluation rows, must equal the candidate's. A real, accepted rule paired
  with another rule's metrics is refused — cross-rule attribution is not a
  bookkeeping slip, it is a false statement about which rule performed.
* P5A-03: after `rebuild_ranking`, the ranked candidate is *located* and the
  transport candidate must equal it field for field, with only the ledger
  reading exempt. The decision is then written from the rebuilt ranked
  candidate, so `candidate=replace(real, validation=None)` cannot collect the
  real candidate's audit trail.

### 23.4 One window definition, now everywhere

`[start, end)` was already the contract, and the API was corrected in
P5F-05. `_require_unusable` — the persistence-side check that an exclusion
claiming "Phase 2 says this is unusable" is telling the truth — still added
one timeframe to the end. Both sides now pass `period_end` exactly, and both
sides are permanently covered: `test_api_judges_actual_half_open_window_without_extra_bar`
for the read path and `test_persisted_exclusion_uses_same_half_open_window_as_api`
for the write path.

### 23.5 The script was wrong, not the boundary

P5A-06 is the one defect in this round that is not a trust boundary failure,
and the temptation it creates is worth naming: the fastest way to make
`evaluation_smoke.py` exit 0 would have been to relax the ranking
reconstruction. That would have deleted the check that P5F-03 exists to
provide.

The script filed a ranking under `key_of(runs[0])`. That is the comparability
key of a Phase 3 experiment, which carries no Phase 4 specification identity,
while the candidate it ranked was built from its own validation aggregate.
The reconstruction rebuilt the ranking from the candidate's evidence, the two
keys disagreed, and the decision was refused — correctly. The script now
derives the key from the same trusted evidence the candidate is built from.

Nothing caught this because the three deployment scripts had never been run
*in sequence against a real database* by the test suite. That gap is now
closed permanently by `tests/integration/test_smoke_sequence.py`, which runs
`backtest_smoke.py`, `research_smoke.py` and `evaluation_smoke.py` in order
on a freshly migrated disposable PostgreSQL database and requires each to
exit 0.

## 24. The trust-boundary round — P5B-01 … P5B-03

Three defects, and two of them were written down as soft spots in
`docs/QA_HANDOFF.md` §15.6 by the round that shipped them. Naming a weakness
is not the same as closing it; the reviewer read the list and attacked the
list.

| # | Defect | Root cause | Fixed in |
|---|---|---|---|
| P5B-01 | A caller could narrow or shift a suitability window to drop a bad first bar from a run the report cites | Suitability was re-judged from the window the *payload stated*, so the answer was trustworthy for a question the caller chose | `trusted.py` |
| P5B-02 | Held-out evidence reachable only through provenance escaped the budget and the `as_of` bound | Provenance was re-resolved for *coverage* but its rows never entered the evidence accumulator - it was treated as descriptive JSON | `trusted.py`, `report.py` |
| P5B-03 | A reconstructed integer counter could be persisted as a JSON boolean | The payload was compared with the reconstruction using Python `dict ==`, and in Python `True == 1` | `trusted.py`, `report.py` |

### 24.1 P5B-01 — the window belongs to the run, not to the question

Suitability answers "what does Phase 2 say about this window". §23 made the
*answer* derived: the verdict is always re-judged from the record. It left the
*question* caller-owned, and that was enough. Given an experiment over
`[06:00, 12:00)` whose first bar carries a REJECTED issue, a caller could
attach a judgement of `[07:00, 12:00)` — honestly computed, correctly hashed,
and describing a window from which the problem had been excised — to a report
that cites that very experiment.

The rule, as corrected in §25.1: **a suitability claim attached to a cited
experiment must use that experiment's exact persisted window.** This round
first allowed a broader window; §25.1 says why that was wrong and narrowed it
to equality. Everything below about *narrowing* stands unchanged.

Narrowing is the only direction that can flatter, which is why the rule is
asymmetric rather than an equality. Suitability turns UNUSABLE or IMPERFECT
because of something *present* in the window — a rejected or warning issue, a
failed or partial run — or because candles do not cover it. Widening can only
find more reasons to doubt, and it raises the expected candle count, so a
wider window is if anything harder to call usable. This matters practically:
`scripts/evaluation_smoke.py` legitimately judges the whole collected range at
once, and a strict equality rule refused it — the project's own smoke
regression caught that within minutes of the first attempt.

A claim that does not overlap any cited experiment is a different question
about the same series and is left alone. That is the distinction the review
asked to be explicit, and it is now structural:

* **free-standing query** — `GET /research/aggregates`, `judge_suitability`
  called directly, any window: unconstrained, because it claims nothing about
  a stored run;
* **attached claim** — a judgement inside a report that cites experiments on
  that series: may not describe less of any of them than the record does.

### 24.2 P5B-02 — provenance is evidence, not decoration

A provenance chain names an experiment and an evaluation and carries that
evaluation's split role, specification hash and period boundaries. Those are
precisely the inputs the held-out budget, the specification identity and the
`as_of` bound are computed from. §22 re-resolved the chains to check they
still held, and then threw the rows away.

So a report could rest on held-out evidence through provenance alone — no
held-out aggregate, no held-out ranking, no held-out id in the citation
lists — and spend nothing against a budget that was already exhausted, while
claiming an `as_of` earlier than the held-out window it cited.

`provenance_sources` now takes the ids out of every chain subject and every
resolved link, **loads those rows from the database**, discovers their reverse
relationships, and folds them into the same accumulator the aggregates and the
ranking feed. The budget, the specification identity, the latest evidence
instant and the top-level citations are all computed over that union.

The order of checks in `persist_report` is load-bearing and is commented as
such: the budget and the `as_of` bound are evaluated *before* the body,
citation and provenance comparisons, because a budget breach is a budget
breach whatever else is wrong with a payload, and the accepted contract
promises `TestBudgetExceeded` for it rather than some other refusal.

### 24.3 P5B-03 — `True == 1`, and what that cost

`reconstruct_report` rebuilt the canonical body and `persist_report` required
the payload to equal it. The comparison was `dict !=`. In Python `True == 1`
and `False == 0`, so flipping `candidate_count` from `1` to `true` left the
two dictionaries equal — and the caller's body, the one with the boolean, was
what got stored and hashed. The report verified against its own payload
perfectly. It just said `true` where the record says `1`.

Two changes, either of which would have been sufficient; both are in place
because the second is the architecture the review asked for:

1. the comparison is now `typed_equal`, which compares canonical JSON text
   rather than Python objects, so `1` and `true` are different values;
2. **what gets written is the reconstruction, not the argument.** Once the two
   are required to agree as typed JSON, persisting the rebuilt body rather
   than the caller's removes the whole class of defect where a value that
   compares equal is not the value the record produced.

### 24.4 The final classification — derived, or inert

Every field in a persisted report is now one of exactly two things.

**A. Derived from persisted records** — rebuilt by `rebuild_report_body` and
persisted from the reconstruction: `aggregates`, `ranking` (and every value
inside it, including all integer counters), `suitability`, `provenance`,
`citations`, `comparability_key`, `schema_version`, `versions.aggregator_version`,
`versions.schema_version`, `disclaimer`, and the `cited_experiment_ids` /
`cited_evaluation_ids` columns.

**B. Caller-owned inert metadata** — four values, each carried through because
nothing in the record can produce it, and each provably unable to affect the
record's own conclusions:

| Field | Why it cannot affect anything |
|---|---|
| `filters` | A description of the query asked. Never parsed, never read by any guard; the aggregates are recomputed from their own accounting ids, so a mislabelled filter cannot change a metric, a role, a budget or an `as_of` |
| `report_kind` | Validated against the `ReportKind` enum; selects no code path in the trust boundary |
| `as_of` | Caller-chosen but **bounded**: refused when it precedes the latest evidence instant of the union, and required to equal the payload's own stated value |
| ~~`versions.code_version`~~ | **Reclassified in §25.2**: it is a provenance claim, not metadata, and is now derived by the system |

`tests/…/test_phase5_soft_spots.py::test_documented_report_metadata_is_inert`
is the independent proof of the second column: it writes hostile values into
`filters` and `code_version` — a `split_role` of `test`, a
`test_consultations` of 0, unrelated experiment ids, a `criterion_value` of
999 — and asserts that every derived section, the citation columns and the
consultation ledger are unchanged.

There is no third category. A field that could be derived and was not is a
defect, and the four above are the complete list of what remains.

## 25. Two contract alignments

Both of these correct §24, and both corrections are narrowings: a rule that
was *defensible* was not the rule the approved contract states.

### 25.1 Exact windows, not merely non-flattering ones

§24.1 allowed an experiment-bound suitability claim to be **broader** than the
run it describes, on the argument that widening cannot flatter a verdict. The
argument is sound and the conclusion was still wrong, which is worth keeping
on the record.

Widening cannot *hide* a defect, because suitability fires on what is present
in a window. What it can do is **misattribute** one. A REJECTED issue an hour
outside the run becomes part of the verdict attached to metrics that were
produced without it — the report then says "the data behind these numbers was
unusable" about data that was not behind those numbers. A claim that is right
about the series and wrong about the run is still wrong about the run, and a
reader cannot tell the difference from the stored payload.

So the rule is equality:

    trusted_start = persisted experiment.period_start
    trusted_end   = persisted experiment.period_end

A suitability judgement that overlaps a cited experiment must use exactly
those bounds; narrower, wider and shifted are all refused. The two paths stay
distinct, and the distinction is now asserted directly in
`tests/unit/test_phase5_contract_alignment.py`:

| Path | Window |
|---|---|
| `judge_suitability(...)` called directly, or `GET /research/aggregates` | any window at all - it is a question about a series, not a claim about a stored run |
| A judgement inside a report that cites experiments on that series | exactly that experiment's persisted window |

`scripts/evaluation_smoke.py` moved with the rule rather than against it. Its
free-standing probe still spans every collected candle, because it claims
nothing; the judgements it *attaches to the report* are now one per cited
development run, each using that run's own window.

### 25.2 `code_version` is provenance, and provenance is not caller metadata

§24.4 listed `versions.code_version` as caller-owned inert metadata. It is
not metadata. It is a **provenance claim**: it says which build turned these
rows into these numbers, and a reader uses it to decide whether two reports
are comparable and which code to go and read. A caller-supplied provenance
claim is not provenance at all.

It is now derived, from the same source the Phase 3 experiment record has
always used - `ATLAS_CODE_VERSION` if a build stamped one, else the git
revision, else `None`, because a made-up version would make two different
builds look identical. Both the hashed payload and the indexed column carry
it, so they cannot make two different provenance claims. `build_payload`
stamps it regardless of the argument it is handed, and `persist_report`
derives the column rather than taking the `code_version=` keyword.

A spoofed value is **replaced, not refused**: the reconstruction carries the
true build, and that is what gets persisted. The comparison therefore excludes
this one field, because comparing a value the system substitutes would turn a
substitution into a rejection.

The caller-owned list is down to three, and `filters` is the only free-text
one left:

| Field | Why it cannot affect anything |
|---|---|
| `filters` | A description of the query asked. Never parsed, never read by any guard; every number is recomputed from its own accounting ids |
| `report_kind` | Validated against the `ReportKind` enum; selects no code path in the trust boundary |
| `as_of` | Caller-chosen but bounded: refused when it precedes the latest evidence instant of the union, and required to equal the payload's stated value |

## 26. The citation-union round — P5C-01

One defect, and it is the exact failure mode §24.2 created while fixing
another. P5B-02 made provenance rows count towards the held-out budget, the
specification identity and `latest_evidence_at`. It did not put them in the
citation union the *payload* is checked against. So the guards saw one
evidence set and the citation check saw another, and a **valid** report —
validation aggregate, complete validation provenance, complete held-out
provenance, budget remaining — was refused with `citations_disagree`.

The shape of that mistake is worth naming, because it is the third time this
phase has produced it: a fix that adds a source to one derivation and not to
the others leaves two code paths disagreeing about what the evidence *is*.

### 26.1 One accumulator, one union, five lists

There is now exactly one authoritative union per report. It collects every
trusted source discovered from the aggregates, the ranking, the ranking
candidates, the explicit citations and the provenance chains — and for a
chain, the persisted rows behind its subject and its resolved links, not the
JSON it carries.

Everything downstream reads from that one accumulator:

| Derived from the union | How |
|---|---|
| held-out budget | roles read off the loaded evaluation rows |
| specification identity | hashes read off the same rows |
| `latest_evidence_at` | the periods of those rows |
| `citations.experiment_ids` | the union's experiment ids, sorted |
| `citations.evaluation_ids` | the union's evaluation ids, sorted |
| `citations.config_hashes`, `dataset_fingerprints`, `collection_run_ids` | derived by `build_payload` from the same trusted parts the accumulator was filled from — the rebuilt aggregates, the rebuilt ranking, the re-judged suitability and the re-resolved provenance |

The accumulator keys by id, so the union is a set: duplicates collapse and the
lists are sorted, which makes them content-based rather than
insertion-ordered.

### 26.2 What a payload may and may not claim

A builder derives citations from the sections it was handed. It cannot see the
rows a provenance chain reaches, because reaching them requires the database.
So a correctly built payload is legitimately a **subset** of the union, and
the rule is asymmetric:

* a payload may cite **less** than the union — the union is what gets
  persisted, so nothing is hidden by citing less;
* a payload may never cite **more** — a citation naming a row the verified
  evidence does not rest on is still refused with `citations_disagree`.

This is what makes the same evidence produce the same citations whether or not
provenance is present, which was the review's requirement.

### 26.3 Builder and reconstruction, and which one is authoritative

`build_payload` is a transport builder. `reconstruct_report` produces the
authoritative body, and `persist_report` writes exactly that. The two id
lists, like `versions.code_version` before them, are therefore *derived and
substituted* rather than compared: comparing a value the record replaces would
turn a substitution into a refusal.

What is still compared, strictly and as typed JSON: every metric, the whole
ranking section, the suitability verdicts, the provenance, the comparability
key and the other three citation lists.

### 26.4 Order cannot change identity

A report's identity is what it rests on, so the evidence sections are ordered
by their own content rather than by the order a caller passed them:
`build_payload` sorts the aggregates, the suitability judgements and the
provenance chains by their canonical text, and collapses identical chains.
`ranking.ranked` is deliberately untouched — that order *is* the ranking, and
the tie-break chain already derives it.

The same evidence in normal order, reversed provenance order, reversed
aggregate order, or with a chain passed twice now yields the same citation
lists, the same canonical payload and the same `report_hash`. This was found
by the project's own new test rather than by a reviewer, which is the first
time this phase has caught an ordering leak before it shipped.

### 26.5 The held-out rows are named, not dropped

The fix persists more evidence, not less. For a report carrying validation
evidence and a held-out provenance chain, the held-out evaluation still counts
against the budget, still bounds `as_of`, and now also **appears in the stored
citations** — so a reader of the row can see the held-out window was involved.
Refusing the report, or quietly dropping the chain's rows from the union,
would both have hidden that.

## 27. The union-finalisation round — P5D-01 … P5D-03

Three defects, all in the same seam: §26 built one union, and then read it at
three different moments. The evidence set is allowed to grow during
reconstruction — reverse discovery is *supposed* to find rows a caller never
named — but a citation taken while it is still growing is a citation of
something that no longer exists by the time the row is written.

| # | Defect | Root cause | Fixed in |
|---|---|---|---|
| P5D-01 | The payload's citations and the indexed columns named different evidence | The citation snapshot was taken **before** reverse discovery; the body was built **after** it | `trusted.py` |
| P5D-02 | A ranking-only report cited no configuration and no dataset | Those identities were derived by walking the `aggregates` section, and a ranking-only report has none — though its candidates carry the very same evidence | `trusted.py` |
| P5D-03 | Reversing a caller's citation arrays changed the canonical bytes | Three of the five lists were still compared as sequences, though all five are sets | `trusted.py`, `report.py` |

### 27.1 The evidence lifecycle, and the one moment the union freezes

The order is now explicit in `reconstruct_report`, and it is the whole fix:

1. rebuild the aggregates and the ranking from persisted rows, collecting
   their evidence;
2. **capture the provenance coverage scope** — what the report's own sections
   rest on (§27.2 says why this is not a citation snapshot);
3. load the rows behind every provenance chain and fold them in;
4. run reverse discovery over every cited experiment, folding in the
   evaluations the record attaches;
5. **freeze one union.** From here nothing grows;
6. derive the body, the five citation lists, the indexed columns, the guards
   and the hash from that single frozen snapshot.

No earlier snapshot survives. `TrustedReport.citations` *is* the body's
citation block — the same object the columns are written from and the
membership guards are checked against — so the three cannot disagree by
construction rather than by care.

### 27.2 Coverage scope is not a citation snapshot

One value is still captured early, and it is worth naming so a reviewer does
not read it as the defect returning: the set of rows a provenance chain must
*explain*.

A chain covers its own subject by construction, and a row that reverse
discovery attaches afterwards was never claimed by the caller at all.
Requiring a chain for either would refuse an honest report — an aggregate
citing an experiment whose evaluation the record supplies would need
provenance for an evaluation the author never mentioned. So coverage is
checked against what the report's sections cite, while the citations, the
budget, the `as_of` bound and the hash all use the final frozen union.

### 27.3 Ranking-only reports name their configuration

A ranked candidate is evidence. Its experiment rows carry the `config_hash`
and the `dataset_fingerprint` that produced the numbers being ranked, and a
ranking-only report has no `aggregates` section for the builder to walk — so
those two lists came out empty, and the report ranked a rule without naming
the configuration it ran under.

They are now taken from the trusted rows themselves, which is where they
always were. No fake aggregate and no fake provenance is required to populate
them.

### 27.4 All five lists are sets

`experiment_ids`, `evaluation_ids`, `config_hashes`, `dataset_fingerprints`
and `collection_run_ids` are trusted sets, not caller-defined sequences. Every
one is deduplicated, sorted and type-correct (run ids stay integers), and none
is compared in the caller's order. What *is* checked, for all five, is
membership: a payload may cite less than the union — a builder cannot see what
a chain reaches or what discovery finds — and may never cite more.

`ranking.ranked` remains untouched. That order is the ranking.

### 27.5 The build stamp, and a cache that could go stale

The review flagged a low-severity edge as non-blocking, and the independent
suite tests it, so it is fixed rather than documented: `trusted_code_version`
used to fall back to the Phase 3 helper, which memoises. If
`ATLAS_CODE_VERSION` was set when that helper first ran and later removed, the
memo still held the old stamp — so the fallback returned a build that was no
longer claimed instead of the revision actually checked out. The environment
is read on every call now, and the git fallback has its own cache that an
environment variable cannot poison.

## 28. The lineage round — P5E-01

One defect, and it is the last corner of the citation union that was still
reachable only through a section a report need not have.

A ranking is evidence. The candles behind that evidence were stored by
collection runs the record can name, and those run ids are how a reader gets
from a ranked number back to the data collection that produced it. But run
ids only ever entered a report through its **provenance** section, and a
ranking-only report has none — so it cited its experiments, its evaluations,
its configuration and its dataset, and then went silent about where the data
came from.

### 28.1 The rule

For every trusted experiment in the frozen union, the collection runs that
stored candles **inside that experiment's own half-open window, on that
experiment's own series**:

```
exchange == experiment.exchange
symbol   == experiment.symbol
timeframe == experiment.timeframe
open_time >= experiment.period_start
open_time <  experiment.period_end
```

then the non-null `collection_run_id` of those candles, sorted and
deduplicated. Nothing else qualifies:

* another market, another symbol or another timeframe is a different series
  and cannot have produced this evidence;
* a run whose candles lie outside the window — including one that starts at
  the exclusive end, which belongs to the next window — did not contribute;
* a caller-supplied run id is a transport hint and is refused if the record
  does not support it;
* when no candle in the window carries a run at all, the answer is **empty**.
  An invented id would be worse than an admitted gap: it would point a reader
  at a collection that never happened.

A report does not need a provenance section to obtain lineage citations. The
ranking is enough to ask the question.

### 28.2 One definition of "the candles behind a window"

`app.tracking.provenance` already resolved exactly this scope when it walked a
chain, and two subtly different versions of that query would be two different
answers to *which data produced this number*. So the query was factored out
rather than copied: `candles_in_window` is now the single definition, used by
`_candle_links` for provenance and by `collection_runs_for_window` for
citations. A report and its own provenance chain cannot disagree about which
runs are involved, because they are reading the same rows through the same
filter.

`trusted_collection_runs_for_evidence` in `trusted.py` is the evaluation-side
entry point: it takes the trusted experiment rows and returns the union of
their runs.

### 28.3 Where it sits in the lifecycle

The freeze order from §27 is unchanged, with lineage as the last discovery
before the union closes:

1. rebuild the aggregates and the ranking from persisted rows;
2. capture the provenance coverage scope (§27.2, unchanged);
3. fold in the rows behind every provenance chain;
4. run reverse discovery — **once**, over every cited experiment;
5. **derive the candle lineage** of those experiments;
6. freeze one union;
7. derive the body, the five citation lists, the indexed columns, the guards
   and the hash from it.

Step 4 is now literally once. `provenance_sources` used to run its own reverse
discovery pass, which was harmless but made the freeze boundary harder to
audit — and an independent test that traces the boundary rightly objected. One
discovery, in one place, before one freeze.
