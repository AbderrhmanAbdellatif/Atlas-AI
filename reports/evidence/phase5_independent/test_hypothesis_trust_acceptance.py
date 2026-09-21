"""Independent persisted-handle checks through the actual research service."""
import dataclasses
import io
from contextlib import ExitStack
from unittest.mock import patch

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import Experiment, HypothesisEvaluation
from app.observability import configure_logging, get_logger
from app.research import repository as repo
from app.research import service
from app.research.hypothesis import HypothesisStatus
from test_phase3_review import db
from test_phase4_independent import draft, evaluate, setup_research, payload

MARKER = 'QA_HYPOTHESIS_UNTRUSTED'


def counts(session):
    return (
        session.scalar(select(func.count()).select_from(Experiment)),
        session.scalar(select(func.count()).select_from(HypothesisEvaluation)),
        session.scalar(select(func.count()).select_from(HypothesisEvaluation).where(HypothesisEvaluation.split_role == 'test')),
    )


def lifecycle(db):
    d, h1, p = setup_research(db)
    with Session(db) as s:
        prior = evaluate(s, d, h1, p)
        assert prior.outcome.status.value == 'completed'
        h2 = repo.transition_hypothesis(s, h1.hypothesis_id, to=HypothesisStatus.VALIDATED, reason='QA validated')
        h3 = repo.transition_hypothesis(s, h1.hypothesis_id, to=HypothesisStatus.ARCHIVED, reason='QA archived')
        s.commit()
    return d, h1, h2, h3, p


def reject_before_execution(db, d, supplied, p, role, error_type):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format='json'), force=True, stream=stream)
    messages = []
    with Session(db) as s:
        before = counts(s)
        for _ in range(2):
            with ExitStack() as stack:
                spies = {name: stack.enter_context(patch.object(service, name, wraps=getattr(service, name))) for name in ['guard_window', 'load_dataset', 'compile_specification', 'run_experiment']}
                with pytest.raises(error_type) as caught:
                    evaluate(s, d, supplied, p, split_role=role)
                messages.append(str(caught.value))
                if error_type is service.HypothesisIdentityError or error_type is service.SpecificationIdentityError:
                    assert spies['guard_window'].call_count == 0
                for name in ['load_dataset', 'compile_specification', 'run_experiment']:
                    assert spies[name].call_count == 0
                assert counts(s) == before
                assert MARKER not in str(caught.value)
                get_logger('qa.hypothesis').info('qa_rejection_observed', component='research', status='rejected')
            s.rollback()
        assert messages[0] == messages[1]
    with Session(db) as s:
        assert counts(s) == before
    assert 'qa_rejection_observed' in stream.getvalue()
    assert MARKER not in stream.getvalue()


@pytest.mark.parametrize('role', ['development', 'test'])
@pytest.mark.parametrize('case', ['row_id', 'sibling_row_id', 'hypothesis_id', 'version', 'content_hash', 'status', 'missing_record', 'mixed_v2_v3'])
def test_every_hypothesis_handle_mismatch_is_safe_atomic_and_early(db, role, case):
    d, h1, h2, h3, p = lifecycle(db)
    changes = {
        'row_id': {'row_id': 999999},
        'sibling_row_id': {'row_id': h3.row_id},
        'hypothesis_id': {'hypothesis_id': MARKER},
        'version': {'version': 999999},
        'content_hash': {'content_hash': MARKER},
        'status': {'status': HypothesisStatus.DRAFT},
        'missing_record': {'row_id': 999999, 'hypothesis_id': MARKER, 'version': 999999},
        'mixed_v2_v3': {'version': h3.version},
    }
    reject_before_execution(db, d, dataclasses.replace(h2, **changes[case]), p, role, service.HypothesisIdentityError)


@pytest.mark.parametrize('persisted', list(HypothesisStatus))
@pytest.mark.parametrize('role', ['development', 'test'])
def test_spoofed_status_is_rejected_for_every_persisted_lifecycle_state(db, persisted, role):
    d, h, p = setup_research(db)
    with Session(db) as s:
        evaluate(s, d, h, p)
        if persisted in {HypothesisStatus.VALIDATED, HypothesisStatus.TESTED}:
            h = repo.transition_hypothesis(s, h.hypothesis_id, to=HypothesisStatus.VALIDATED, reason='QA')
        if persisted not in {HypothesisStatus.DRAFT, HypothesisStatus.VALIDATED}:
            h = repo.transition_hypothesis(s, h.hypothesis_id, to=persisted, reason='QA')
        s.commit()
        assert repo.hypothesis_version(s, h.hypothesis_id, h.version).status == persisted.value
    wrong = HypothesisStatus.DRAFT if persisted is HypothesisStatus.VALIDATED else HypothesisStatus.VALIDATED
    reject_before_execution(db, d, dataclasses.replace(h, status=wrong), p, role, service.HypothesisIdentityError)


@pytest.mark.parametrize('version,role,allowed', [(2,'test',True), (3,'test',False), (1,'test',False), (1,'development',True), (1,'validation',True)])
def test_honest_old_versions_use_their_persisted_status_and_identity(db, version, role, allowed):
    d, h1, h2, h3, p = lifecycle(db)
    handle = {1:h1, 2:h2, 3:h3}[version]
    with Session(db) as s:
        record = service.load_verified_hypothesis(s, handle)
        assert (record.id, record.hypothesis_id, record.version, record.content_hash, record.status) == (handle.row_id, handle.hypothesis_id, handle.version, handle.content_hash, handle.status.value)
        assert repo.latest_hypothesis(s, handle.hypothesis_id).version == 3
    if not allowed:
        reject_before_execution(db, d, handle, p, role, service.PeriodGuardError)
        return
    with Session(db) as s:
        with patch.object(service, 'guard_window', wraps=service.guard_window) as guard, patch.object(service, 'require_frozen_for_test', wraps=service.require_frozen_for_test) as eligibility:
            result = evaluate(s, d, handle, p, split_role=role)
        assert guard.call_args.kwargs['hypothesis_status'].value == record.status
        assert eligibility.call_args.kwargs['hypothesis_status'].value == record.status
        s.commit()
    with Session(db) as s:
        ev = s.scalar(select(HypothesisEvaluation).where(HypothesisEvaluation.evaluation_id == result.evaluation_id))
        ex = s.scalar(select(Experiment).where(Experiment.experiment_id == result.experiment_id))
        assert (ev.hypothesis_id, ev.hypothesis_version) == (result.hypothesis_id, result.hypothesis_version) == (record.hypothesis_id, version)
        assert ex.strategy_parameters['specification_hash'] == ev.specification_hash == result.specification_hash == p.stored.specification_hash
        assert (ev.specification_id, ev.specification_version) == (result.specification_id, result.specification_version) == (p.stored.specification_id, p.stored.version)
        assert [r.status for r in repo.hypothesis_versions(s, h1.hypothesis_id)] == ['draft', 'validated', 'archived']


@pytest.mark.parametrize('case', ['unrelated_hypothesis', 'wrong_specification', 'both_wrong'])
def test_both_handles_and_cross_object_ownership_are_checked_before_execution(db, case):
    d, h1, h2, h3, p = lifecycle(db)
    with Session(db) as s:
        other = repo.record_hypothesis(s, draft())
        other_p = service.submit_specification(s, payload(), other)
        other = repo.transition_hypothesis(s, other.hypothesis_id, to=HypothesisStatus.VALIDATED, reason='QA')
        s.commit()
    if case == 'unrelated_hypothesis':
        reject_before_execution(db, d, other, p, 'test', service.SpecificationIdentityError)
    elif case == 'wrong_specification':
        # Both handles truthfully name real records, but the records have different owners.
        reject_before_execution(db, d, h2, other_p, 'test', service.SpecificationIdentityError)
    else:
        wrong_p = dataclasses.replace(p, stored=dataclasses.replace(p.stored, specification_hash=MARKER))
        reject_before_execution(db, d, dataclasses.replace(h2, content_hash=MARKER), wrong_p, 'test', service.HypothesisIdentityError)
