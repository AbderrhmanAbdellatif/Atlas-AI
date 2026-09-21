"""The research lifecycle: hypothesis → specification → validation → backtest → evaluation.

Every arrow in that chain is a persisted row, and the only thing that
crosses from research into the simulator is a specification the validator
accepted and the compiler turned into a Phase 3 strategy. The model never
touches the engine, the portfolio or the database; this module is the only
place the two halves meet.

Two guards live here rather than further down, because they are about
*research process* rather than about data:

* **The period guard.** A hypothesis declares development, validation and
  test windows. Running a role outside its declared window is refused
  (:class:`PeriodGuardError`), and the test window additionally requires a
  hypothesis that has already been VALIDATED - so a strategy cannot be
  shaped against the data reserved for judging it.
* **The frozen-specification rule.** A test-period evaluation may only use a
  specification version that already exists and was accepted; you cannot
  propose a new specification and immediately judge it on the test window.

One rule governs both, and it is worth stating on its own: **after the
accepted record has been loaded and verified, the record is the identity.**
The caller's handles are how a run is *requested*; they are never what a run
is *recorded as*. Defect P4F-01 was exactly that gap - execution already
came from the stored row, while the metadata was still written from the
caller's handle, so a wrong hash in the handle produced an evaluation
attributed to a rule that never ran.

The rule applies to **both** handles. P4FA-01 was the same gap on the
hypothesis side: the lifecycle guard read `stored_hypothesis.status`, so a
handle claiming VALIDATED let a persisted DRAFT or ARCHIVED hypothesis reach
the test window. Every evaluation therefore begins by loading the persisted
`HypothesisRecord` and the persisted `SpecificationRecord`, checking that
each handle describes the row it names, and then reading identity, status
and lifecycle eligibility from the rows alone.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.backtest.config import BacktestConfig
from app.backtest.dataset import DataQualityPolicy, InvalidDatasetError, load_dataset
from app.backtest.service import ExperimentOutcome, config_from_settings, run_experiment
from app.collectors.timeframes import timeframe_delta
from app.config import Settings, get_settings
from app.database.models import (
    ExperimentStatus,
    HypothesisRecord,
    ResearchVerdict,
    SpecificationRecord,
)
from app.evaluation.research import ResearchOutcome, judge
from app.observability import get_logger
from app.research import repository
from app.research.hypothesis import (
    AuthorType,
    HypothesisDraft,
    HypothesisStatus,
    ResearchPeriod,
)
from app.research.model import ResearchContext, ResearchModel
from app.strategies.compiler import COMPILER_VERSION, compile_specification
from app.strategies.spec import StrategySpecification
from app.strategies.validator import (
    SpecificationRejected,
    ValidationReport,
    parse_specification,
)

logger = get_logger(__name__)

#: Roles a run may claim. ``full`` exists for a run that deliberately uses
#: the whole series and says so, rather than pretending to be out-of-sample.
SPLIT_ROLES = ("development", "validation", "test", "full")

#: The windows a rule may be examined on *before* the test window. Both are
#: in-sample: development is where a rule is shaped, validation is where it
#: is checked while still allowed to change. ``full`` is deliberately absent
#: - a run over the whole series includes the test window, so counting it as
#: prior in-sample work would defeat the guard it is meant to satisfy.
IN_SAMPLE_ROLES = frozenset({"development", "validation"})

#: The verdicts that mean "this rule was actually evaluated". Everything
#: except INVALID_DATA, which is the verdict for a window the data-quality
#: policy refused or an experiment that did not complete - nothing was
#: examined, so nothing was learned.
#:
#: This is an allow-list on purpose: a verdict added later must be
#: considered here deliberately rather than inherited by omission. And
#: performance is **not** part of it. INSUFFICIENT_DATA and NOT_SUPPORTED
#: both qualify: "we looked and it did not work" is exactly the in-sample
#: result the test window exists to follow up. Requiring
#: SUPPORTED_IN_SAMPLE would make the guard a profitability filter, which is
#: not what it is for.
EVALUATED_VERDICTS = frozenset(
    {
        ResearchVerdict.SUPPORTED_IN_SAMPLE.value,
        ResearchVerdict.NOT_SUPPORTED.value,
        ResearchVerdict.INSUFFICIENT_DATA.value,
    }
)


class PeriodGuardError(ValueError):
    """A run tried to use a window it is not entitled to.

    Refused rather than clamped: silently narrowing a request would produce
    a result whose period nobody chose.
    """


class ResearchBoundaryError(RuntimeError):
    """A research artefact was asked to do something outside its remit."""


class SpecificationIdentityError(ValueError):
    """The specification to execute is not the accepted stored one.

    Evaluation used to take the stored record *and* a specification object,
    and trust both: it recorded the record's hash while executing whatever
    object it was handed, so a caller could claim hash A and run rules B
    (defect P4-03). There is now exactly one source of truth - the stored
    document - and any disagreement is refused here rather than resolved
    silently.

    Also raised when a caller's :class:`~app.research.repository.StoredSpecification`
    handle disagrees with the row its ``row_id`` names (defect P4F-01). The
    handle is a request, not a claim to be recorded: a mismatch means the
    caller and the database do not mean the same rule, and guessing which
    one is right is not this layer's business.
    """


class HypothesisIdentityError(SpecificationIdentityError):
    """The hypothesis handle does not describe its persisted row.

    A subclass, deliberately: callers (and the accepted independent tests)
    catch :class:`SpecificationIdentityError` to mean "the research handles
    do not describe the stored records", and that contract should not change
    because the disagreement is on the hypothesis rather than the
    specification. The distinct name is for reading a traceback, not for a
    different kind of failure.

    Raised for defect P4FA-01: a handle claiming VALIDATED for a persisted
    DRAFT, and a handle mixing one version's status with another version's
    number. Both used to reach the test window.
    """


class LifecycleError(ValueError):
    """A lifecycle step was skipped.

    Raised when the test window is asked for a specification that has not
    been examined out of sample first (defect P4-04). Schema validity is not
    a licence to use the held-out data.
    """


@dataclass(frozen=True, slots=True)
class ProposalResult:
    """What came back from asking a model for a specification."""

    accepted: bool
    report: ValidationReport
    stored: repository.StoredSpecification
    payload: dict[str, Any]

    @property
    def specification(self) -> StrategySpecification | None:
        return self.report.specification


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """One completed evaluation, as the caller sees it."""

    evaluation_id: str
    hypothesis_id: str
    hypothesis_version: int
    #: All three come from the verified stored record, never from the
    #: caller's handle (P4F-01), and are the same values the evaluation row
    #: and the experiment carry.
    specification_id: str
    specification_version: int
    specification_hash: str
    split_role: str
    verdict: ResearchVerdict
    outcome: ExperimentOutcome | None
    research: ResearchOutcome
    experiment_id: str | None


# --- step 1: the hypothesis -----------------------------------------------


def draft_hypothesis(
    session: Session,
    model: ResearchModel,
    context: ResearchContext,
    *,
    hypothesis_id: str | None = None,
) -> tuple[HypothesisDraft, repository.StoredHypothesis]:
    """Ask a research model for a hypothesis and store it as DRAFT.

    The model's output is validated by the ``HypothesisDraft`` schema before
    it is stored - a malformed or over-long field is a refusal, not a
    truncation - and its provenance (provider, model, prompt version, output
    hash) is written with it.
    """
    draft = model.generate_hypothesis(context)
    if draft.author_type is AuthorType.MODEL and draft.provenance is None:  # pragma: no cover
        raise ResearchBoundaryError("a model-authored hypothesis must carry provenance")
    stored = repository.record_hypothesis(session, draft, hypothesis_id=hypothesis_id)
    return draft, stored


def record_human_hypothesis(
    session: Session, draft: HypothesisDraft, *, hypothesis_id: str | None = None
) -> repository.StoredHypothesis:
    """The same path for a human-authored hypothesis. No model involved."""
    return repository.record_hypothesis(session, draft, hypothesis_id=hypothesis_id)


# --- step 2 and 3: the specification, and its validation -------------------


def propose_specification(
    session: Session,
    model: ResearchModel,
    draft: HypothesisDraft,
    stored_hypothesis: repository.StoredHypothesis,
    *,
    specification_id: str | None = None,
) -> ProposalResult:
    """Ask the model for a specification, validate it, and store the outcome.

    The payload goes through :func:`parse_specification` as an untrusted
    ``dict``. Whatever the verdict, a row is written: an accepted
    specification with its hash, or a rejected one with its issues and the
    document as received.
    """
    proposal = model.propose_specification(draft)
    report = parse_specification(proposal.payload)
    stored = repository.record_specification(
        session,
        hypothesis_id=stored_hypothesis.hypothesis_id,
        hypothesis_version=stored_hypothesis.version,
        report=report,
        payload=proposal.payload,
        author_type=AuthorType.MODEL,
        provenance=proposal.provenance.model_dump(mode="json"),
        compiler_version=COMPILER_VERSION if report.valid else None,
        specification_id=specification_id,
    )
    if not report.valid:
        logger.warning(
            "specification_rejected",
            component="research",
            event_type="specification_rejected",
            reason=report.issues[0].code.value if report.issues else "unknown",
            timeframe=draft.timeframe,
        )
    return ProposalResult(
        accepted=report.valid, report=report, stored=stored, payload=proposal.payload
    )


def submit_specification(
    session: Session,
    payload: dict[str, Any],
    stored_hypothesis: repository.StoredHypothesis,
    *,
    author_type: AuthorType = AuthorType.HUMAN,
    specification_id: str | None = None,
) -> ProposalResult:
    """Validate and store a specification from any source, model or human."""
    report = parse_specification(payload)
    stored = repository.record_specification(
        session,
        hypothesis_id=stored_hypothesis.hypothesis_id,
        hypothesis_version=stored_hypothesis.version,
        report=report,
        payload=payload,
        author_type=author_type,
        compiler_version=COMPILER_VERSION if report.valid else None,
        specification_id=specification_id,
    )
    return ProposalResult(
        accepted=report.valid, report=report, stored=stored, payload=payload
    )


# --- the period guard ------------------------------------------------------


def query_bounds(
    window_start: datetime | None, window_end: datetime | None, timeframe: str
) -> tuple[datetime | None, datetime | None]:
    """Convert a research window **[start, end)** into Phase 3 bounds.

    Phase 3's ``load_dataset`` selects ``open_time <= end`` - a *closed*
    range, and rightly so: it is asking for candles, and the candle opening
    at ``end`` is a candle. Research windows are half-open, because the
    instant that ends the development period is the instant that begins
    validation, and one candle cannot belong to both. Passing the window's
    end straight through therefore pulled the first candle of the *next*
    role into the current evaluation (defect P4-02).

    The conversion is one interval: the last candle a role may use is the one
    opening at ``end - timeframe``. Nothing about the Phase 3 contract
    changes - the adaptation lives here, in the layer that knows the window
    is half-open.
    """
    if window_end is None:
        return window_start, None
    return window_start, window_end - timeframe_delta(timeframe)


def period_for(draft: HypothesisDraft, role: str) -> ResearchPeriod | None:
    if role == "full":
        return None
    period = draft.period(role)
    if period is None:
        raise PeriodGuardError(
            f"the hypothesis declares no {role} period; a run cannot claim a "
            "window that was never reserved"
        )
    return period


def guard_window(
    draft: HypothesisDraft,
    role: str,
    *,
    start: datetime | None,
    end: datetime | None,
    hypothesis_status: HypothesisStatus,
) -> tuple[datetime | None, datetime | None]:
    """Refuse a run whose window is not the one its role reserved.

    ``role="test"`` additionally requires a VALIDATED hypothesis. That is
    the anti-overfitting rule with teeth: the test window is unreachable
    until the hypothesis has been through validation, so strategy
    construction cannot quietly consult it.

    ``hypothesis_status`` must be the **persisted** status - the one
    :func:`load_verified_hypothesis` read from the row. It used to be taken
    from the caller's handle, which made the check advisory (P4FA-01).
    """
    if role not in SPLIT_ROLES:
        raise PeriodGuardError(f"unknown split role {role!r}; expected one of {SPLIT_ROLES}")

    period = period_for(draft, role)
    if period is None:
        return start, end

    if role == "test" and hypothesis_status is not HypothesisStatus.VALIDATED:
        raise PeriodGuardError(
            "the test period is reserved for a VALIDATED hypothesis; current "
            f"status is {hypothesis_status.value}. Validate on the development "
            "and validation windows first."
        )

    window_start = start or period.start
    window_end = end or period.end
    if not period.contains(window_start, window_end):
        raise PeriodGuardError(
            f"[{window_start.isoformat()}, {window_end.isoformat()}] is outside the "
            f"declared {role} period [{period.start.isoformat()}, {period.end.isoformat()}]"
        )
    return window_start, window_end


# --- step 4 and 5: the backtest, and the verdict ---------------------------


def load_verified_hypothesis(
    session: Session, stored_hypothesis: repository.StoredHypothesis
) -> HypothesisRecord:
    """The persisted hypothesis version, or a refusal. The trusted source.

    A :class:`~app.research.repository.StoredHypothesis` is a handle: it says
    *which* hypothesis version a caller means. It is not evidence about that
    version. The lifecycle guard nevertheless read ``handle.status``, so two
    spoofs reached the test window (P4FA-01):

    * a persisted DRAFT hypothesis with a handle claiming VALIDATED; and
    * a persisted lifecycle DRAFT v1 → VALIDATED v2 → ARCHIVED v3, with a
      handle carrying v2's VALIDATED status and v3's version number - each
      field true of *some* row, the pair true of none.

    So the row is loaded and the handle is checked against it: it must exist,
    and its ``row_id``, ``hypothesis_id``, ``version``, ``content_hash`` and
    ``status`` must all agree with the record. Any disagreement is refused
    here, before a window is computed, before a dataset is loaded and before
    an experiment exists.

    What this is **not**: a "latest version only" rule. The lookup is by the
    version the caller named, so an earlier version stays evaluable when it
    is referenced correctly - a VALIDATED v2 is still a legitimate frozen
    version after v3 archives the hypothesis, and §7 of docs/phase-4.md is
    explicit that a status change appends a version rather than replacing
    one. What is refused is a claim about a version that the version itself
    does not support.

    Only field *names* appear in the refusal. The claimed values came from
    the caller, and a refusal that repeats its input is the mistake P4-01
    was about.
    """
    record = repository.hypothesis_version(
        session, stored_hypothesis.hypothesis_id, stored_hypothesis.version
    )
    if record is None:
        raise HypothesisIdentityError(
            "the hypothesis handle names a version that does not exist "
            f"(v{stored_hypothesis.version})"
        )
    disagreements = sorted(
        name
        for name, claimed, actual in (
            ("row_id", stored_hypothesis.row_id, record.id),
            ("hypothesis_id", stored_hypothesis.hypothesis_id, record.hypothesis_id),
            ("version", stored_hypothesis.version, record.version),
            ("content_hash", stored_hypothesis.content_hash, record.content_hash),
            ("status", stored_hypothesis.status.value, record.status),
        )
        if claimed != actual
    )
    if disagreements:
        raise HypothesisIdentityError(
            "the hypothesis handle does not describe hypothesis row "
            f"{record.id} (v{record.version}, {record.status}): it disagrees "
            f"on {', '.join(disagreements)}"
        )
    return record


def load_accepted_specification(
    session: Session,
    stored_specification: repository.StoredSpecification,
    stored_hypothesis: repository.StoredHypothesis,
    *,
    expected: StrategySpecification | None = None,
) -> tuple[StrategySpecification, SpecificationRecord]:
    """The one trusted source of the rules: the stored record itself.

    Checks, in order, and refusing rather than repairing:

    * the record exists;
    * the caller's handle describes *that* record - its ``specification_id``,
      ``version``, ``specification_hash`` and ``accepted`` flag must all
      agree with the row, because everything downstream is recorded from the
      row and a handle that means something else is a mistake, not a
      preference (P4F-01);
    * its status is ``accepted`` - a refused document is never executed;
    * it belongs to this hypothesis **and** this hypothesis version;
    * its stored document still validates and still hashes to the stored
      ``specification_hash``;
    * if the caller also supplied a specification object, that object's hash
      matches the stored one.

    The document is re-validated on the way out for the same reason
    :func:`replay_specification` does it: a stored row is still input, and a
    replay must not execute something the current validator would refuse.
    """
    record = session.get(SpecificationRecord, stored_specification.row_id)
    if record is None:
        raise SpecificationIdentityError(
            f"specification row {stored_specification.row_id} does not exist"
        )
    if record.status != "accepted":
        raise SpecificationIdentityError(
            f"specification {record.specification_id} v{record.version} was "
            f"{record.status}, and a refused document is never executed"
        )
    # The handle must describe the row it points at. Only the field *names*
    # that disagree are reported: the claimed values came from the caller,
    # and a refusal that repeats its input is the mistake P4-01 was about.
    disagreements = sorted(
        name
        for name, claimed, actual in (
            ("specification_id", stored_specification.specification_id, record.specification_id),
            ("version", stored_specification.version, record.version),
            (
                "specification_hash",
                stored_specification.specification_hash,
                record.specification_hash,
            ),
            ("accepted", stored_specification.accepted, record.status == "accepted"),
        )
        if claimed != actual
    )
    if disagreements:
        raise SpecificationIdentityError(
            "the specification handle does not describe specification row "
            f"{record.id} ({record.specification_id} v{record.version}, "
            f"{record.specification_hash[:12]}): it disagrees on "
            f"{', '.join(disagreements)}"
        )
    if record.hypothesis_id != stored_hypothesis.hypothesis_id:
        raise SpecificationIdentityError(
            "the specification belongs to a different hypothesis"
        )
    if record.hypothesis_version != stored_hypothesis.version:
        # A different *version number* is normal and legitimate: a status
        # transition appends a version, so a specification accepted against
        # the DRAFT is evaluated under the VALIDATED one. What must not
        # differ is the hypothesis *content* - a rule accepted for one
        # statement may not be reported as evidence about a reworded one. The
        # content hash is the thing to compare, and a status change carries it
        # forward unchanged.
        accepted_for = repository.hypothesis_version(
            session, record.hypothesis_id, record.hypothesis_version
        )
        evaluating = repository.hypothesis_version(
            session, stored_hypothesis.hypothesis_id, stored_hypothesis.version
        )
        if accepted_for is None or evaluating is None:
            raise SpecificationIdentityError(
                "the specification cites a hypothesis version that does not exist"
            )
        if accepted_for.content_hash != evaluating.content_hash:
            raise SpecificationIdentityError(
                "the specification was accepted for a different statement of "
                f"this hypothesis (version {record.hypothesis_version}); "
                "re-propose it against the current wording"
            )

    report = parse_specification(dict(record.document))
    if not report.valid or report.specification is None:
        raise SpecificationIdentityError(
            f"the stored document for {record.specification_hash[:12]} no longer validates"
        )
    specification = report.specification
    if specification.specification_hash != record.specification_hash:
        raise SpecificationIdentityError(
            "the stored document does not hash to its recorded specification_hash"
        )
    if expected is not None and expected.specification_hash != record.specification_hash:
        raise SpecificationIdentityError(
            "the supplied specification is not the accepted stored one: "
            f"stored {record.specification_hash[:12]}, supplied "
            f"{expected.specification_hash[:12]}"
        )
    return specification, record


def require_frozen_for_test(
    session: Session,
    record: SpecificationRecord,
    *,
    split_role: str,
    hypothesis_status: HypothesisStatus,
) -> None:
    """The test window is for rules that have already been examined.

    Two conditions, both documented in docs/phase-4.md §11:

    * the hypothesis is VALIDATED **as persisted** - enforced by the period
      guard from the row :func:`load_verified_hypothesis` read, and checked
      again here so this function is safe to call on its own; and
    * this exact specification **hash** already carries at least one
      *qualifying* prior evaluation on an in-sample window.

    The second is the one P4-04 was missing. Without it a single cycle could
    invent a rule, validate its schema and judge it on the held-out data in
    one breath - which is exactly the loop out-of-sample data exists to
    prevent. Schema validity is not evidence of anything.

    **What qualifies** (defect P4F-02 was that this was never defined, so
    "a row exists" stood in for it):

    #. ``split_role`` is one of :data:`IN_SAMPLE_ROLES` - and note ``full``
       is not one, because a full-series run includes the test window;
    #. ``validation_status`` is ``accepted``;
    #. the verdict is in :data:`EVALUATED_VERDICTS`, i.e. anything except
       INVALID_DATA;
    #. the row cites an experiment - both ``experiment_id`` and
       ``experiment_row_id`` - and that experiment's own id agrees;
    #. that experiment completed; and
    #. that experiment ran this specification hash, checked against the
       parameters the engine wrote rather than against the research row.

    What deliberately does **not** qualify as a requirement: profitability.
    NOT_SUPPORTED and INSUFFICIENT_DATA both unlock the test window, because
    the question is whether the rule was honestly examined in sample, not
    whether it did well. A rule that failed in sample is exactly the kind of
    thing a researcher may legitimately want a held-out verdict on.
    """
    if split_role != "test":
        return
    if hypothesis_status is not HypothesisStatus.VALIDATED:
        raise LifecycleError(
            "the test window requires a VALIDATED hypothesis; "
            f"this one is {hypothesis_status.value}"
        )
    qualifying = repository.qualifying_evaluations(
        session,
        record.specification_hash,
        roles=IN_SAMPLE_ROLES,
        verdicts=EVALUATED_VERDICTS,
    )
    if not qualifying:
        raise LifecycleError(
            "the test window is reserved for a specification that has already "
            "been evaluated on the development or validation window; this one "
            f"({record.specification_hash[:12]}) has no prior in-sample "
            "evaluation that qualifies - a refused row, a row with no "
            "completed experiment, or a row whose experiment ran different "
            "rules does not count. Examine the frozen rule in sample first."
        )


def evaluate_specification(
    session: Session,
    *,
    draft: HypothesisDraft,
    stored_hypothesis: repository.StoredHypothesis,
    stored_specification: repository.StoredSpecification,
    specification: StrategySpecification | None = None,
    split_role: str = "development",
    exchange: str | None = None,
    symbol: str | None = None,
    config: BacktestConfig | None = None,
    policy: DataQualityPolicy | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> EvaluationResult:
    """Compile, run through Phase 3, judge the result, and record it.

    The strategy handed to the engine is a :class:`CompiledStrategy`, so the
    experiment's ``config_hash`` covers the specification document itself -
    the same rules on the same data give the same experiment identity, which
    is what §9 of the brief means by reproducible.
    """
    settings = settings or get_settings()
    config = config or config_from_settings(settings)
    exchange = exchange or settings.exchange_id
    now = now or datetime.now(tz=UTC)

    # Both handles are checked against their rows before anything else, and
    # from here on the *rows* are this run's identity: nothing below reads an
    # identity or status field off a handle again (P4F-01, P4FA-01). The
    # names are separate from the evaluation row written at the end, because
    # reusing one name for both is how the two got mixed up.
    hypothesis = load_verified_hypothesis(session, stored_hypothesis)
    persisted_status = HypothesisStatus(hypothesis.status)

    # The rules come from the stored record, never from the argument. The
    # argument, when given, is only cross-checked against it (P4-03).
    specification, accepted = load_accepted_specification(
        session, stored_specification, stored_hypothesis, expected=specification
    )
    symbol = symbol or specification.symbols[0]

    window_start, window_end = guard_window(
        draft,
        split_role,
        start=start,
        end=end,
        hypothesis_status=persisted_status,
    )
    require_frozen_for_test(
        session,
        accepted,
        split_role=split_role,
        hypothesis_status=persisted_status,
    )

    # A research window is [start, end); Phase 3 selects a closed range.
    query_start, query_end = query_bounds(window_start, window_end, specification.timeframe)

    strategy = compile_specification(specification)
    evaluation_id = str(uuid.uuid4())

    # The data-quality verdict is wanted *as a verdict*, so the dataset is
    # loaded here rather than only inside the experiment: an INVALID_DATA
    # research outcome needs the reason, not just "no result".
    quality = "ok"
    try:
        load_dataset(
            session,
            exchange,
            symbol,
            specification.timeframe,
            start=query_start,
            end=query_end,
            policy=policy,
            warmup_bars=strategy.warmup_bars,
            now=now,
        )
    except InvalidDatasetError as exc:
        quality = exc.reason

    outcome = run_experiment(
        session,
        strategy,
        exchange=exchange,
        symbol=symbol,
        timeframe=specification.timeframe,
        config=config,
        policy=policy,
        start=query_start,
        end=query_end,
        now=now,
        settings=settings,
    )

    research = judge(outcome, split_role=split_role, data_quality=quality)
    numbers = research.stored_numbers()

    evaluation = repository.record_evaluation(
        session,
        evaluation_id=evaluation_id,
        # The verified rows, not the handles (P4F-01, P4FA-01).
        hypothesis_id=hypothesis.hypothesis_id,
        hypothesis_version=hypothesis.version,
        # These are the same
        # three values the experiment's parameters carry, because both come
        # from the document that was compiled.
        specification_id=accepted.specification_id,
        specification_version=accepted.version,
        specification_hash=accepted.specification_hash,
        validator_version=strategy.validator_version,
        compiler_version=strategy.compiler_version,
        split_role=split_role,
        verdict=research.verdict.value,
        data_quality_verdict=research.data_quality,
        validation_status="accepted",
        experiment_id=outcome.experiment_id,
        experiment_row_id=outcome.stored_id,
        config_hash=outcome.config_hash,
        dataset_fingerprint=outcome.dataset_fingerprint,
        # The declared research window, half-open, as the hypothesis wrote
        # it. The experiment row records the closed bounds actually queried;
        # the two are different questions and stay separate.
        period_start=window_start,
        period_end=window_end,
        metrics=outcome.metrics.as_dict() if outcome.metrics else None,
        numbers=numbers,
        trades=research.trades,
    )

    logger.info(
        "hypothesis_evaluated",
        component="research",
        event_type="hypothesis_evaluated",
        experiment_id=outcome.experiment_id,
        # From the verified record, so a log line cannot describe a run by an
        # identity the run did not have (P4F-01).
        specification_hash=accepted.specification_hash,
        specification_version=accepted.version,
        symbol=symbol,
        timeframe=specification.timeframe,
        status=research.verdict.value,
        trades=research.trades,
    )
    return EvaluationResult(
        evaluation_id=evaluation.evaluation_id,
        hypothesis_id=hypothesis.hypothesis_id,
        hypothesis_version=hypothesis.version,
        specification_id=accepted.specification_id,
        specification_version=accepted.version,
        specification_hash=accepted.specification_hash,
        split_role=split_role,
        verdict=research.verdict,
        outcome=outcome,
        research=research,
        experiment_id=outcome.experiment_id,
    )


# --- the whole chain, for a caller that wants it in one call ---------------


@dataclass(frozen=True, slots=True)
class ResearchRun:
    """Everything one pass through the lifecycle produced."""

    draft: HypothesisDraft
    hypothesis: repository.StoredHypothesis
    proposal: ProposalResult
    evaluation: EvaluationResult | None


def run_research_cycle(
    session: Session,
    model: ResearchModel,
    context: ResearchContext,
    *,
    exchange: str | None = None,
    config: BacktestConfig | None = None,
    policy: DataQualityPolicy | None = None,
    split_role: str = "development",
    start: datetime | None = None,
    end: datetime | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> ResearchRun:
    """Hypothesis → specification → validation → backtest → evaluation.

    Each step persists before the next begins, so a run that stops halfway -
    because the model produced an invalid specification, say - leaves a
    record of exactly how far it got.
    """
    if split_role == "test":
        # Refused before anything is written: a cycle that invents a rule
        # cannot also judge it on the held-out window (P4-04). Run it on
        # development or validation, then evaluate the frozen specification
        # on the test window in a separate call.
        raise LifecycleError(
            "run_research_cycle may not evaluate on the test window: the "
            "specification it proposes is new. Evaluate it on development or "
            "validation first, then call evaluate_specification with "
            "split_role='test'."
        )

    draft, stored_hypothesis = draft_hypothesis(session, model, context)
    proposal = propose_specification(session, model, draft, stored_hypothesis)

    if not proposal.accepted or proposal.specification is None:
        repository.transition_hypothesis(
            session,
            stored_hypothesis.hypothesis_id,
            to=HypothesisStatus.REJECTED,
            reason=(
                "specification rejected: "
                + (proposal.report.issues[0].code.value if proposal.report.issues else "unknown")
            ),
        )
        return ResearchRun(
            draft=draft, hypothesis=stored_hypothesis, proposal=proposal, evaluation=None
        )

    validated = repository.transition_hypothesis(
        session,
        stored_hypothesis.hypothesis_id,
        to=HypothesisStatus.VALIDATED,
        reason="specification accepted by the validator",
    )

    evaluation = evaluate_specification(
        session,
        draft=draft,
        stored_hypothesis=validated,
        stored_specification=proposal.stored,
        split_role=split_role,
        exchange=exchange,
        config=config,
        policy=policy,
        start=start,
        end=end,
        now=now,
        settings=settings,
    )

    repository.transition_hypothesis(
        session,
        stored_hypothesis.hypothesis_id,
        to=HypothesisStatus.TESTED,
        reason=f"evaluated on the {split_role} window: {evaluation.verdict.value}",
    )
    return ResearchRun(
        draft=draft, hypothesis=validated, proposal=proposal, evaluation=evaluation
    )


def replay_specification(
    session: Session, record: SpecificationRecord
) -> StrategySpecification:
    """Rebuild a stored specification, through the validator again.

    A stored document is still untrusted input: it may have been written by
    an older version of the schema, or by something other than this code.
    Re-validating on the way out costs nothing and means a replay cannot
    execute a document the current validator would refuse.
    """
    report = parse_specification(dict(record.document))
    try:
        return report.raise_if_invalid()
    except SpecificationRejected as exc:  # pragma: no cover - defensive
        raise ResearchBoundaryError(
            f"stored specification {record.specification_hash[:12]} no longer validates"
        ) from exc


def hypothesis_status(record: HypothesisRecord) -> HypothesisStatus:
    return HypothesisStatus(record.status)


def experiment_was_completed(outcome: ExperimentOutcome) -> bool:
    return outcome.status is ExperimentStatus.COMPLETED


def as_decimal(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))
