"""Verify the precise fixed trust boundary across a real server restart."""
import dataclasses
import json
import os
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database.session import get_engine
from app.research import repository as repo, service
from app.research.hypothesis import HypothesisDraft, HypothesisStatus
from test_hypothesis_trust_acceptance import lifecycle, counts
from test_phase4_independent import TABLES, EX, NOW, config


def table_state(engine):
    with engine.connect() as connection:
        rows = {table: [dict(r) for r in connection.execute(text(f'SELECT * FROM {table} ORDER BY id')).mappings()] for table in TABLES}
    return json.loads(json.dumps(rows, default=str, sort_keys=True))


def run(phase):
    engine = get_engine()
    path = Path(os.getenv('ATLAS_QA_RESEARCH_STATE', '/tmp/qa-hypothesis-state.json'))
    if phase == 'seed':
        d, h1, h2, h3, p = lifecycle(engine)
        saved = {'hypothesis_id': h1.hypothesis_id, 'specification_id': p.stored.specification_id}
    else:
        saved = json.loads(path.read_text())
        assert table_state(engine) == saved['records']
    with Session(engine) as s:
        hr = [repo.hypothesis_version(s, saved['hypothesis_id'], version) for version in (1, 2, 3)]
        assert [r.status for r in hr] == ['draft', 'validated', 'archived']
        assert len({r.content_hash for r in hr}) == 1
        handles = [repo.StoredHypothesis(r.id, r.hypothesis_id, r.version, HypothesisStatus(r.status), r.content_hash) for r in hr]
        sr = repo.latest_specification(s, saved['specification_id'])
        specification = repo.StoredSpecification(sr.id, sr.specification_id, sr.version, sr.specification_hash, True)
        d = HypothesisDraft.model_validate(hr[0].content)
        args = dict(draft=d, stored_specification=specification, split_role='test', exchange=EX, config=config(), now=NOW)
        before = counts(s)
        for spoof in [dataclasses.replace(handles[0], status=HypothesisStatus.VALIDATED), dataclasses.replace(handles[1], version=3)]:
            try:
                service.evaluate_specification(s, stored_hypothesis=spoof, **args)
            except service.HypothesisIdentityError:
                pass
            else:
                raise AssertionError('Spoof executed TEST')
            assert counts(s) == before
            s.rollback()
        trusted = service.load_verified_hypothesis(s, handles[2])
        assert trusted.status == 'archived'
        try:
            service.evaluate_specification(s, stored_hypothesis=handles[2], **args)
        except service.PeriodGuardError:
            pass
        else:
            raise AssertionError('Honest ARCHIVED version executed TEST')
        assert counts(s) == before
        s.rollback()
        result = service.evaluate_specification(s, stored_hypothesis=handles[1], **args)
        assert result.hypothesis_version == 2 and result.hypothesis_id == saved['hypothesis_id']
        assert result.outcome.status.value == 'completed'
        s.commit()
        assert counts(s) == tuple(n+1 for n in before)
        canonical_result = json.loads(json.dumps(dataclasses.asdict(result.outcome.result), default=str, sort_keys=True))
        if phase == 'seed':
            saved.update(result=canonical_result, config_hash=result.outcome.config_hash, dataset_fingerprint=result.outcome.dataset_fingerprint)
        else:
            assert canonical_result == saved['result']
            assert result.outcome.config_hash == saved['config_hash']
            assert result.outcome.dataset_fingerprint == saved['dataset_fingerprint']
    if phase == 'seed':
        saved['records'] = table_state(engine)
        path.write_text(json.dumps(saved, indent=2, sort_keys=True))
    print(json.dumps({'phase':phase, 'trusted_hypothesis_lookup':'PASS', 'draft_and_mixed_spoofs':'REJECTED', 'honest_archived':'LIFECYCLE_REJECTED', 'rejections_inserted_no_experiment_or_evaluation':True, 'honest_validated_version':2, 'status_history_intact':True, 'replay_identical':phase=='verify'}))
