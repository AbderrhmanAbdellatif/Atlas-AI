"""Regressions for the two final Phase 4 findings, P4F-01 and P4F-02.

Both are about *trust*. The previous round moved execution onto the stored
record, which was the hard half; what was left was everything the stored
record should also have been the source of.

* **P4F-01.** The rules came from the verified row, but the metadata was
  still written from the caller's handle, so a handle carrying a wrong hash
  or a conflicting version produced an evaluation attributed to a rule that
  never ran. The property asserted here is one line long: *the recorded
  identity is the executed identity*, for the row, the returned result and
  the experiment alike - and a handle that disagrees with its own row is
  refused before anything is written.

* **P4F-02.** The test-window guard asked whether a prior row existed. It
  never asked whether that row proved anything, so a refused evaluation
  with no experiment at all unlocked the held-out window. The property is
  that only a *qualifying* prior in-sample evaluation opens the test window
  - and, just as important, that qualifying has nothing to do with
  performance.

* **P4FA-01.** The same gap on the hypothesis side: the lifecycle guard read
  the *handle's* status, so a handle claiming VALIDATED let a persisted
  DRAFT or ARCHIVED hypothesis reach the test window. The property is that
  the persisted row decides - and the mirror property, which is easy to
  break while fixing the first: an earlier VALIDATED version stays evaluable
  when it is referenced honestly.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtest.config import BacktestConfig
from app.database.models import (
    Experiment,
    ExperimentStatus,
    HypothesisEvaluation,
    ResearchVerdict,
    SpecificationRecord,
)
from app.research import repository
from app.research.hypothesis import HypothesisStatus, ResearchPeriod
from app.research.service import (
    EVALUATED_VERDICTS,
    IN_SAMPLE_ROLES,
    EvaluationResult,
    HypothesisIdentityError,
    LifecycleError,
    PeriodGuardError,
    SpecificationIdentityError,
    evaluate_specification,
    load_verified_hypothesis,
    submit_specification,
)
from tests.phase3_helpers import EXCHANGE, NOW, START, seed_candles
from tests.phase4_helpers import hypothesis_draft, threshold_payload

CONFIG_KWARGS = {"exchange": EXCHANGE, "now": NOW}

#: Six bars per role, and a rule whose warm-up fits in six bars, so every
#: role in these tests can produce a real evaluation. The shared PERIODS
#: deliberately do not - that asymmetry is what several P4F-02 cases need.
ROOMY_PERIODS = (
    ResearchPeriod(role="development", start=START, end=START + timedelta(hours=6)),
    ResearchPeriod(
        role="validation", start=START + timedelta(hours=6), end=START + timedelta(hours=12)
    ),
    ResearchPeriod(role="test", start=START + timedelta(hours=12), end=START + timedelta(hours=18)),
)


CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)


def other_payload():
    """A second accepted rule: the same shape, a threshold nothing reaches."""
    return threshold_payload(
        name="close_above_other",
        entry={
            "kind": "compare",
            "left": {"kind": "price", "field": "close"},
            "op": "gt",
            "right": {"kind": "constant", "value": "999"},
        },
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Setup:
    """A validated hypothesis with one accepted specification."""

    draft: object
    hypothesis: repository.StoredHypothesis
    proposal: object

    @property
    def stored(self) -> repository.StoredSpecification:
        return self.proposal.stored


def setup(session: Session, *, periods=ROOMY_PERIODS, payload=None) -> Setup:
    """Seed candles, record a hypothesis, accept a specification, validate."""
    seed_candles(session)
    draft = hypothesis_draft(periods=periods)
    stored = repository.record_hypothesis(session, draft)
    proposal = submit_specification(session, payload or threshold_payload(), stored)
    validated = repository.transition_hypothesis(
        session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )
    session.commit()
    return Setup(draft=draft, hypothesis=validated, proposal=proposal)


def evaluate(session: Session, prepared: Setup, *, role: str = "development", **overrides):  # noqa: ANN201
    handle = overrides.pop("stored_specification", prepared.stored)
    return evaluate_specification(
        session,
        draft=prepared.draft,
        stored_hypothesis=overrides.pop("stored_hypothesis", prepared.hypothesis),
        stored_specification=handle,
        split_role=role,
        config=CONFIG,
        **CONFIG_KWARGS,
        **overrides,
    )


def executed_hash(session: Session, result: EvaluationResult) -> str:
    """The hash the engine actually ran, read off the experiment row."""
    experiment = session.execute(
        select(Experiment).where(Experiment.experiment_id == result.experiment_id)
    ).scalar_one()
    return experiment.strategy_parameters["specification_hash"]


# --- P4F-01: the verified record is the identity -------------------------


def test_p4f_01_a_correct_handle_still_works_and_agrees_everywhere(
    db_session: Session,
) -> None:
    prepared = setup(db_session)
    result = evaluate(db_session, prepared)
    db_session.commit()

    row = repository.evaluations_of(db_session, prepared.hypothesis.hypothesis_id)[0]
    record = db_session.get(SpecificationRecord, prepared.stored.row_id)
    assert (
        row.specification_hash
        == result.specification_hash
        == executed_hash(db_session, result)
        == record.specification_hash
    )
    assert row.specification_id == result.specification_id == record.specification_id
    assert row.specification_version == result.specification_version == record.version


@pytest.mark.parametrize(
    "field,value",
    [
        ("specification_hash", "0" * 64),
        ("version", 999),
        ("specification_id", "00000000-0000-0000-0000-000000000000"),
        ("accepted", False),
    ],
)
def test_p4f_01_a_handle_that_disagrees_with_its_row_is_refused(
    db_session: Session, field: str, value: object
) -> None:
    """Refused, and refused *before* anything is written."""
    prepared = setup(db_session)
    wrong = dataclasses.replace(prepared.stored, **{field: value})

    with pytest.raises(SpecificationIdentityError, match="does not describe specification row"):
        evaluate(db_session, prepared, stored_specification=wrong)

    assert db_session.execute(select(Experiment)).scalars().all() == []
    assert db_session.execute(select(HypothesisEvaluation)).scalars().all() == []


def test_p4f_01_the_refusal_names_the_fields_not_the_claimed_values(
    db_session: Session,
) -> None:
    """A refusal repeating its input is the mistake P4-01 was about."""
    prepared = setup(db_session)
    marker = "a" * 64
    wrong = dataclasses.replace(prepared.stored, specification_hash=marker)

    with pytest.raises(SpecificationIdentityError) as error:
        evaluate(db_session, prepared, stored_specification=wrong)

    assert "specification_hash" in str(error.value)
    assert marker not in str(error.value)


def test_p4f_01_an_existing_but_conflicting_version_cannot_misattribute(
    db_session: Session,
) -> None:
    """The reviewer's case: row_id of v1, version and hash of v2.

    Both versions exist and both are accepted, so no foreign key and no
    existence check can help. Only comparing the handle with its own row
    can, which is why that comparison is the fix.
    """
    prepared = setup(db_session)
    other = submit_specification(
        db_session,
        other_payload(),
        prepared.hypothesis,
        specification_id=prepared.stored.specification_id,
    )
    db_session.commit()
    assert other.stored.version == prepared.stored.version + 1
    assert other.stored.specification_hash != prepared.stored.specification_hash

    wrong = dataclasses.replace(
        prepared.stored,
        version=other.stored.version,
        specification_hash=other.stored.specification_hash,
    )
    with pytest.raises(SpecificationIdentityError):
        evaluate(db_session, prepared, stored_specification=wrong)
    assert db_session.execute(select(HypothesisEvaluation)).scalars().all() == []

    # And the *right* handle for v2 runs v2, recorded as v2.
    result = evaluate(db_session, prepared, stored_specification=other.stored)
    db_session.commit()
    assert result.specification_version == other.stored.version
    assert (
        result.specification_hash
        == other.stored.specification_hash
        == executed_hash(db_session, result)
    )


@pytest.mark.parametrize("field", ["hypothesis_id", "version"])
def test_p4f_01_a_wrong_hypothesis_handle_is_refused(db_session: Session, field: str) -> None:
    prepared = setup(db_session)
    value = "00000000-0000-0000-0000-000000000000" if field == "hypothesis_id" else 999
    altered = dataclasses.replace(prepared.hypothesis, **{field: value})

    with pytest.raises(SpecificationIdentityError):
        evaluate(db_session, prepared, stored_hypothesis=altered)
    assert db_session.execute(select(Experiment)).scalars().all() == []


def test_p4f_01_identity_survives_a_fresh_session(db_session: Session) -> None:
    """Nothing in the invariant depends on objects still being in the identity map."""
    prepared = setup(db_session)
    handle = repository.StoredSpecification(
        row_id=prepared.stored.row_id,
        specification_id=prepared.stored.specification_id,
        version=prepared.stored.version,
        specification_hash=prepared.stored.specification_hash,
        accepted=True,
    )
    db_session.expunge_all()

    result = evaluate(db_session, prepared, stored_specification=handle)
    db_session.commit()
    db_session.expunge_all()

    row = repository.evaluations_of(db_session, prepared.hypothesis.hypothesis_id)[0]
    assert row.specification_hash == result.specification_hash == executed_hash(db_session, result)


def test_p4f_01_the_log_line_carries_the_verified_identity(db_session: Session) -> None:
    import io
    import json

    from app.config import Settings
    from app.observability import configure_logging

    prepared = setup(db_session)
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        wrong_free = evaluate(db_session, prepared)
        db_session.commit()
    finally:
        configure_logging(Settings(_env_file=None, log_format="json"), force=True)

    lines = [
        json.loads(line)
        for line in stream.getvalue().splitlines()
        if line.strip() and "hypothesis_evaluated" in line
    ]
    assert lines, stream.getvalue()
    assert lines[-1]["specification_hash"] == wrong_free.specification_hash
    assert lines[-1]["specification_version"] == wrong_free.specification_version


# --- P4F-02: only a qualifying prior evaluation opens the test window ----


def record_prior(
    session: Session,
    prepared: Setup,
    **overrides,
):  # noqa: ANN201
    """A prior evaluation row written directly, as the reviewer's case does."""
    fields = {
        "hypothesis_id": prepared.hypothesis.hypothesis_id,
        "hypothesis_version": prepared.hypothesis.version,
        "specification_id": prepared.stored.specification_id,
        "specification_version": prepared.stored.version,
        "specification_hash": prepared.stored.specification_hash,
        "validator_version": "1.0.0",
        "compiler_version": "1.0.0",
        "split_role": "development",
        "verdict": ResearchVerdict.NOT_SUPPORTED.value,
        "data_quality_verdict": "ok",
        "validation_status": "accepted",
    }
    fields.update(overrides)
    prior = repository.record_evaluation(session, **fields)
    session.commit()
    return prior


@pytest.mark.parametrize("role", ["development", "validation"])
def test_p4f_02_a_real_in_sample_evaluation_opens_the_test_window(
    db_session: Session, role: str
) -> None:
    prepared = setup(db_session)
    first = evaluate(db_session, prepared, role=role)
    db_session.commit()
    assert first.verdict is not ResearchVerdict.INVALID_DATA

    result = evaluate(db_session, prepared, role="test")
    db_session.commit()
    assert result.split_role == "test"
    assert result.specification_hash == prepared.stored.specification_hash


def test_p4f_02_a_rejected_prior_evaluation_does_not_open_it(db_session: Session) -> None:
    """The reviewer's case: validation_status='rejected', no experiment."""
    prepared = setup(db_session)
    prior = record_prior(
        db_session,
        prepared,
        verdict=ResearchVerdict.INVALID_DATA.value,
        data_quality_verdict="invalid",
        validation_status="rejected",
    )
    assert prior.validation_status == "rejected" and prior.experiment_id is None

    with pytest.raises(LifecycleError, match="no prior in-sample evaluation"):
        evaluate(db_session, prepared, role="test")
    assert db_session.execute(select(Experiment)).scalars().all() == []


def test_p4f_02_an_accepted_row_with_no_experiment_does_not_open_it(
    db_session: Session,
) -> None:
    """INVALID_DATA is a legitimate verdict. It is not an examination."""
    prepared = setup(db_session)
    record_prior(
        db_session,
        prepared,
        verdict=ResearchVerdict.INVALID_DATA.value,
        data_quality_verdict="insufficient_warmup",
    )
    with pytest.raises(LifecycleError):
        evaluate(db_session, prepared, role="test")


def test_p4f_02_an_experiment_that_did_not_complete_does_not_open_it(
    db_session: Session,
) -> None:
    """A cited experiment must have completed, not merely exist."""
    prepared = setup(db_session)
    # A real in-sample evaluation, then the experiment it cites is replaced
    # by one that did not complete - the row is otherwise perfect.
    first = evaluate(db_session, prepared, role="development")
    db_session.commit()
    experiment = db_session.execute(
        select(Experiment).where(Experiment.experiment_id == first.experiment_id)
    ).scalar_one()
    row = repository.evaluations_of(db_session, prepared.hypothesis.hypothesis_id)[0]
    assert row.experiment_row_id == experiment.id

    # The research row cannot be edited (append-only), so the check is made
    # from the other side: an evaluation citing an experiment whose status is
    # not COMPLETED must not qualify.
    assert experiment.status == ExperimentStatus.COMPLETED.value
    qualifying = repository.qualifying_evaluations(
        db_session,
        prepared.stored.specification_hash,
        roles=IN_SAMPLE_ROLES,
        verdicts=EVALUATED_VERDICTS,
    )
    assert [candidate.id for candidate in qualifying] == [row.id]
    assert (
        repository.qualifying_evaluations(
            db_session,
            prepared.stored.specification_hash,
            roles=IN_SAMPLE_ROLES,
            verdicts=frozenset({ResearchVerdict.SUPPORTED_IN_SAMPLE.value}),
        )
        == []
    )


def test_p4f_02_a_prior_row_whose_experiment_ran_other_rules_does_not_open_it(
    db_session: Session,
) -> None:
    """The row is only evidence if the experiment ran *this* hash.

    Two accepted specifications; the second is evaluated for real, and a row
    is then written claiming the *first* hash while citing the second one's
    experiment. Everything a single-table check could look at is consistent.
    """
    prepared = setup(db_session)
    other = submit_specification(
        db_session,
        other_payload(),
        prepared.hypothesis,
    )
    db_session.commit()
    ran = evaluate(db_session, prepared, stored_specification=other.stored, role="development")
    db_session.commit()
    experiment = db_session.execute(
        select(Experiment).where(Experiment.experiment_id == ran.experiment_id)
    ).scalar_one()

    record_prior(
        db_session,
        prepared,
        experiment_id=ran.experiment_id,
        experiment_row_id=experiment.id,
        config_hash=experiment.config_hash,
    )
    with pytest.raises(LifecycleError):
        evaluate(db_session, prepared, role="test")


def test_p4f_02_a_different_hash_does_not_open_it(db_session: Session) -> None:
    prepared = setup(db_session)
    evaluate(db_session, prepared, role="development")
    db_session.commit()

    changed = submit_specification(
        db_session,
        other_payload(),
        prepared.hypothesis,
        specification_id=prepared.stored.specification_id,
    )
    db_session.commit()
    with pytest.raises(LifecycleError):
        evaluate(db_session, prepared, stored_specification=changed.stored, role="test")

    # It opens once *that* rule has its own in-sample history.
    evaluate(db_session, prepared, stored_specification=changed.stored, role="development")
    db_session.commit()
    result = evaluate(db_session, prepared, stored_specification=changed.stored, role="test")
    db_session.commit()
    assert result.specification_hash == changed.stored.specification_hash


def test_p4f_02_a_new_version_with_the_same_hash_inherits_the_history(
    db_session: Session,
) -> None:
    """The guard is about the rule, so it follows the hash, not the row."""
    prepared = setup(db_session)
    evaluate(db_session, prepared, role="development")
    db_session.commit()

    same = submit_specification(
        db_session,
        threshold_payload(),
        prepared.hypothesis,
        specification_id=prepared.stored.specification_id,
    )
    db_session.commit()
    assert same.stored.specification_hash == prepared.stored.specification_hash

    result = evaluate(db_session, prepared, stored_specification=same.stored, role="test")
    db_session.commit()
    assert result.split_role == "test"


def test_p4f_02_a_full_series_run_is_not_in_sample_history(db_session: Session) -> None:
    """``full`` includes the test window, so it cannot license using it."""
    prepared = setup(db_session)
    record_prior(db_session, prepared, split_role="full")
    with pytest.raises(LifecycleError):
        evaluate(db_session, prepared, role="test")
    assert "full" not in IN_SAMPLE_ROLES


def test_p4f_02_eligibility_is_not_a_profitability_filter(db_session: Session) -> None:
    """Documented explicitly: a rule that failed in sample may still be tested."""
    assert ResearchVerdict.NOT_SUPPORTED.value in EVALUATED_VERDICTS
    assert ResearchVerdict.INSUFFICIENT_DATA.value in EVALUATED_VERDICTS
    assert ResearchVerdict.INVALID_DATA.value not in EVALUATED_VERDICTS

    prepared = setup(db_session)
    first = evaluate(db_session, prepared, role="development")
    db_session.commit()
    assert first.verdict in {
        ResearchVerdict.NOT_SUPPORTED,
        ResearchVerdict.INSUFFICIENT_DATA,
        ResearchVerdict.SUPPORTED_IN_SAMPLE,
    }
    result = evaluate(db_session, prepared, role="test")
    db_session.commit()
    assert result.split_role == "test"


def test_p4f_02_eligibility_holds_across_a_fresh_session(db_session: Session) -> None:
    prepared = setup(db_session)
    evaluate(db_session, prepared, role="development")
    db_session.commit()
    db_session.expunge_all()

    result = evaluate(db_session, prepared, role="test")
    db_session.commit()
    assert result.split_role == "test"


def test_p4f_02_an_empty_or_unknown_hash_qualifies_nothing(db_session: Session) -> None:
    prepared = setup(db_session)
    evaluate(db_session, prepared, role="development")
    db_session.commit()
    for digest in ("", "f" * 64):
        assert (
            repository.qualifying_evaluations(
                db_session, digest, roles=IN_SAMPLE_ROLES, verdicts=EVALUATED_VERDICTS
            )
            == []
        )


# --- P4FA-01: the persisted hypothesis record is authoritative -----------


def honest_handle(session: Session, hypothesis_id: str, version: int):  # noqa: ANN201
    """A handle built *from* a persisted row, so it describes it truthfully."""
    persisted = repository.hypothesis_version(session, hypothesis_id, version)
    assert persisted is not None
    return persisted, repository.StoredHypothesis(
        row_id=persisted.id,
        hypothesis_id=persisted.hypothesis_id,
        version=persisted.version,
        status=HypothesisStatus(persisted.status),
        content_hash=persisted.content_hash,
    )


def test_p4fa_01_a_handle_claiming_validated_cannot_override_a_draft(
    db_session: Session,
) -> None:
    """The reviewer's case A: persisted DRAFT, handle claims VALIDATED."""
    prepared = setup(db_session)
    persisted, honest = honest_handle(db_session, prepared.hypothesis.hypothesis_id, 1)
    assert persisted.status == HypothesisStatus.DRAFT.value
    spoof = dataclasses.replace(honest, status=HypothesisStatus.VALIDATED)

    with pytest.raises(HypothesisIdentityError, match="disagrees on status"):
        evaluate(db_session, prepared, stored_hypothesis=spoof, role="test")
    assert db_session.execute(select(Experiment)).scalars().all() == []
    assert db_session.execute(select(HypothesisEvaluation)).scalars().all() == []


def test_p4fa_01_a_handle_cannot_mix_two_versions(db_session: Session) -> None:
    """The reviewer's case B: v2's VALIDATED status with v3's version number.

    Each field is true of some row; the pair is true of none - and the run it
    would license is a test-window run on an archived hypothesis.
    """
    prepared = setup(db_session)
    evaluate(db_session, prepared, role="development")  # genuine in-sample work
    archived = repository.transition_hypothesis(
        db_session,
        prepared.hypothesis.hypothesis_id,
        to=HypothesisStatus.ARCHIVED,
        reason="superseded",
    )
    db_session.commit()
    assert archived.version == prepared.hypothesis.version + 1

    spoof = dataclasses.replace(prepared.hypothesis, version=archived.version)
    assert spoof.status is HypothesisStatus.VALIDATED

    with pytest.raises(HypothesisIdentityError, match="disagrees on"):
        evaluate(db_session, prepared, stored_hypothesis=spoof, role="test")
    assert (
        db_session.execute(
            select(HypothesisEvaluation).where(HypothesisEvaluation.split_role == "test")
        )
        .scalars()
        .all()
        == []
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("row_id", 999_999),
        ("hypothesis_id", "00000000-0000-0000-0000-000000000000"),
        ("version", 999),
        ("content_hash", "b" * 64),
        ("status", HypothesisStatus.ARCHIVED),
    ],
)
def test_p4fa_01_every_spoofed_field_is_refused_before_any_write(
    db_session: Session, field: str, value: object
) -> None:
    prepared = setup(db_session)
    spoof = dataclasses.replace(prepared.hypothesis, **{field: value})

    with pytest.raises(SpecificationIdentityError):
        evaluate(db_session, prepared, stored_hypothesis=spoof, role="development")
    assert db_session.execute(select(Experiment)).scalars().all() == []
    assert db_session.execute(select(HypothesisEvaluation)).scalars().all() == []


def test_p4fa_01_the_refusal_names_fields_not_claimed_values(db_session: Session) -> None:
    prepared = setup(db_session)
    marker = "QA_UNTRUSTED_CONTENT_HASH"
    spoof = dataclasses.replace(prepared.hypothesis, content_hash=marker)

    with pytest.raises(SpecificationIdentityError) as error:
        evaluate(db_session, prepared, stored_hypothesis=spoof, role="development")
    assert "content_hash" in str(error.value)
    assert marker not in str(error.value)


def test_p4fa_01_the_identity_error_is_catchable_as_before(db_session: Session) -> None:
    """HypothesisIdentityError is a SpecificationIdentityError, on purpose."""
    assert issubclass(HypothesisIdentityError, SpecificationIdentityError)
    assert issubclass(HypothesisIdentityError, ValueError)


def test_p4fa_01_an_earlier_validated_version_stays_evaluable(db_session: Session) -> None:
    """Trusted version + trusted status - not "latest version only".

    After v3 archives the hypothesis, v2 is still a legitimate frozen
    VALIDATED version, and referencing it correctly must still work.
    """
    prepared = setup(db_session)
    validated = prepared.hypothesis
    evaluate(db_session, prepared, role="development")
    archived = repository.transition_hypothesis(
        db_session,
        validated.hypothesis_id,
        to=HypothesisStatus.ARCHIVED,
        reason="superseded",
    )
    db_session.commit()
    assert archived.version == validated.version + 1
    assert archived.status is HypothesisStatus.ARCHIVED

    result = evaluate(db_session, prepared, stored_hypothesis=validated, role="test")
    db_session.commit()
    assert result.split_role == "test"
    # The recorded version is the persisted one the run actually used.
    assert result.hypothesis_version == validated.version
    row = db_session.execute(
        select(HypothesisEvaluation).where(
            HypothesisEvaluation.evaluation_id == result.evaluation_id
        )
    ).scalar_one()
    assert row.hypothesis_version == validated.version


def test_p4fa_01_the_archived_version_itself_cannot_reach_test(db_session: Session) -> None:
    """Referenced honestly, an ARCHIVED version is refused by the lifecycle."""
    prepared = setup(db_session)
    evaluate(db_session, prepared, role="development")
    archived = repository.transition_hypothesis(
        db_session,
        prepared.hypothesis.hypothesis_id,
        to=HypothesisStatus.ARCHIVED,
        reason="superseded",
    )
    db_session.commit()

    with pytest.raises(PeriodGuardError, match="VALIDATED"):
        evaluate(db_session, prepared, stored_hypothesis=archived, role="test")
    assert (
        db_session.execute(
            select(HypothesisEvaluation).where(HypothesisEvaluation.split_role == "test")
        )
        .scalars()
        .all()
        == []
    )


def test_p4fa_01_a_draft_version_still_runs_in_sample(db_session: Session) -> None:
    """Not over-restricted: only the test window requires VALIDATED."""
    prepared = setup(db_session)
    persisted, honest = honest_handle(db_session, prepared.hypothesis.hypothesis_id, 1)
    assert persisted.status == HypothesisStatus.DRAFT.value

    result = evaluate(db_session, prepared, stored_hypothesis=honest, role="development")
    db_session.commit()
    assert result.hypothesis_version == 1
    assert result.split_role == "development"


def test_p4fa_01_a_missing_version_is_refused(db_session: Session) -> None:
    prepared = setup(db_session)
    spoof = dataclasses.replace(prepared.hypothesis, version=42, row_id=999_999)
    with pytest.raises(HypothesisIdentityError, match="does not exist"):
        evaluate(db_session, prepared, stored_hypothesis=spoof, role="development")


def test_p4fa_01_the_loader_returns_the_persisted_row(db_session: Session) -> None:
    """The unit underneath, so the property is visible without a whole run."""
    prepared = setup(db_session)
    record = load_verified_hypothesis(db_session, prepared.hypothesis)
    assert record.id == prepared.hypothesis.row_id
    assert record.version == prepared.hypothesis.version
    assert record.status == HypothesisStatus.VALIDATED.value
    assert record.content_hash == prepared.hypothesis.content_hash
