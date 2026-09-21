# Phase 5 — Experiment tracking and cross-run evaluation

**The scope contract, now implemented.** This file was written and
committed **before any implementation** (`852a7a8`), deliberately, so that
the acceptance criteria were recorded by someone who could not yet see
whether they were convenient. Nothing in §1-§17 was weakened to make the
code pass; where the implementation taught us something the contract did not
anticipate, it is recorded in §20.

Every open question from the scope-discovery pass has been decided by the
approver; §19 records the decisions rather than the questions.

Research and simulation only. Phase 5 adds **no** network access, no
credential, no order path, and no delivery channel.

Baseline: Phase 4 accepted at `9b013221b95f0406115dec3cdf0937abc459308f`
(implementation `594c27325fb9c7a6b097e0193c6637c469c65f13`), independent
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
| `validator_version`, `compiler_version` | evaluation | the same document under a different validator is not verified the same way. **Optional components**: they exist only when a research evaluation cites the run, so `None` on either side is compatible with any value while two *stated* versions that differ are refused (§20.1) |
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

## 8. Data suitability

`suitability.py` classifies, from **recorded Phase 2 evidence only**:

| Judgement | Rule (no numeric thresholds — approved policy) |
|---|---|
| `UNUSABLE` | a relevant `collection_runs` row has status `failed`; **or** at least one relevant `data_quality_issues` row has severity `rejected`; **or** the dataset cannot support the requested analysis (no covering rows at all, or the window is not covered) |
| `IMPERFECT` | a relevant `warning`-severity issue and/or a `partial` collection run exists, and no relevant `rejected` issue exists |
| `USABLE` | the relevant collection succeeded and there is no relevant `warning` or `rejected` issue |

"Relevant" means: same `(exchange, symbol, timeframe)`, and — for an issue
carrying an `open_time` — falling inside the half-open window under
analysis. An issue with no `open_time` is relevant to the whole series.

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
depend on row insertion order, `dict` iteration or locale:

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

As implemented, `canonical_json` passes `allow_nan=False` and a `default`
handler that **raises** on any value JSON cannot represent exactly - so a
float does not get silently serialised, it stops the report. `build_payload`
also scans the assembled body for floats before hashing, because the check
that matters is the one that runs before a row exists.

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
* `as_of` must not precede the evidence it cites (`as_of_precedes_evidence`),
  and a report must state the dataset fingerprints it read, so a later
  backfill or correction produces a different report rather than silently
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

