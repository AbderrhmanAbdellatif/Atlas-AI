"""Focused independent checks for final trusted identity and TEST eligibility."""
import dataclasses
import io
import json
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.backtest.service import run_experiment
from app.database.models import Experiment, HypothesisEvaluation, SpecificationRecord
from app.observability import configure_logging
from app.config import Settings
from app.research import repository as repo
from app.research.hypothesis import HypothesisStatus
from app.research.service import EVALUATED_VERDICTS, IN_SAMPLE_ROLES, LifecycleError, SpecificationIdentityError, evaluate_specification, submit_specification
from app.strategies.compiler import compile_specification
from test_phase3_review import db, bar, seed, config
from test_phase4_independent import draft, payload, compare, setup_research, evaluate, EX, SYMBOL, NOW


def validated(db):
    d,h,p=setup_research(db)
    with Session(db) as s:
        h=repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.VALIDATED,reason='QA');s.commit()
    return d,h,p


@pytest.mark.parametrize('field,value',[
    ('specification_hash','QA_UNTRUSTED_HASH'),('version',999),('specification_id','QA_UNTRUSTED_ID'),('accepted',False),('row_id',999999),
])
def test_each_inconsistent_specification_handle_rejected_before_write(db,field,value):
    d,h,p=validated(db);wrong=dataclasses.replace(p.stored,**{field:value})
    with Session(db) as s:
        with pytest.raises(SpecificationIdentityError) as caught:
            evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=wrong,exchange=EX,config=config(),now=NOW)
        assert 'QA_UNTRUSTED' not in str(caught.value)
        assert s.scalar(select(func.count()).select_from(Experiment))==0
        assert s.scalar(select(func.count()).select_from(HypothesisEvaluation))==0


def test_identity_and_safe_log_match_after_fresh_session_reload(db):
    d,h,p=validated(db)
    stream=io.StringIO();configure_logging(Settings(_env_file=None,log_format='json'),force=True,stream=stream)
    with Session(db) as s:
        out=evaluate(s,d,h,p);s.commit()
    with Session(db) as s:
        accepted=s.get(SpecificationRecord,p.stored.row_id)
        ev=s.scalar(select(HypothesisEvaluation).where(HypothesisEvaluation.evaluation_id==out.evaluation_id))
        ex=s.scalar(select(Experiment).where(Experiment.experiment_id==out.experiment_id))
        identity=(accepted.specification_id,accepted.version,accepted.specification_hash)
        assert (ev.specification_id,ev.specification_version,ev.specification_hash)==identity
        assert (out.specification_id,out.specification_version,out.specification_hash)==identity
        assert ex.strategy_parameters['specification_hash']==identity[2]
        assert ex.strategy_parameters['specification']==accepted.document
        persisted_h=repo.hypothesis_version(s,out.hypothesis_id,out.hypothesis_version)
        assert persisted_h.hypothesis_id==accepted.hypothesis_id==ev.hypothesis_id
        assert persisted_h.version==h.version==ev.hypothesis_version
        assert persisted_h.content_hash==repo.hypothesis_version(s,accepted.hypothesis_id,accepted.hypothesis_version).content_hash
    events=[json.loads(line) for line in stream.getvalue().splitlines() if line.startswith('{')]
    event=next(e for e in events if e.get('event_type')=='hypothesis_evaluated')
    assert event['specification_hash']==identity[2] and event['specification_version']==identity[1]
    assert 'document' not in event and 'specification' not in event


@pytest.mark.parametrize('case',['development','validation','not_supported','insufficient_data','rejected','invalid_data','null_id','null_row_id','wrong_experiment_id','different_hash','different_executed_hash','test','full','invalid_experiment'])
def test_test_eligibility_matrix_with_real_experiment(db,case):
    d,h,p=validated(db)
    eligible=case in {'development','validation','not_supported','insufficient_data'}
    with Session(db) as s:
        executing=p
        if case=='different_executed_hash':executing=submit_specification(s,payload(compare(right='999')),h)
        ex=run_experiment(s,compile_specification(executing.specification),exchange='qa-missing' if case=='invalid_experiment' else EX,symbol=SYMBOL,timeframe='1h',config=config(),start=d.period('development').start,end=d.period('development').end-timedelta(hours=1),now=NOW)
        args=dict(hypothesis_id=h.hypothesis_id,hypothesis_version=h.version,specification_id=p.stored.specification_id,specification_version=p.stored.version,specification_hash=p.stored.specification_hash,validator_version='1.0.0',compiler_version='1.0.0',split_role='validation' if case=='validation' else 'development',verdict='insufficient_data',data_quality_verdict='ok',validation_status='accepted',experiment_id=ex.experiment_id,experiment_row_id=ex.stored_id)
        if case in {'not_supported','insufficient_data','invalid_data'}:args['verdict']=case
        if case=='rejected':args['validation_status']='rejected'
        if case=='null_id':args['experiment_id']=None
        if case=='null_row_id':args['experiment_row_id']=None
        if case=='wrong_experiment_id':args['experiment_id']=str(uuid.uuid4())
        if case=='different_hash':args['specification_hash']='f'*64
        if case in {'test','full'}:args['split_role']=case
        row=repo.record_evaluation(s,**args);s.commit();saved_id=row.id
    with Session(db) as s:
        qualifying=repo.qualifying_evaluations(s,p.stored.specification_hash,roles=IN_SAMPLE_ROLES,verdicts=EVALUATED_VERDICTS)
        assert [q.id for q in qualifying]==([saved_id] if eligible else [])
        before=s.scalar(select(func.count()).select_from(Experiment))
        if eligible:
            out=evaluate(s,d,h,p,split_role='test');s.commit();assert out.specification_hash==p.stored.specification_hash
        else:
            with pytest.raises(LifecycleError):evaluate(s,d,h,p,split_role='test')
            assert s.scalar(select(func.count()).select_from(Experiment))==before


def test_real_unprofitable_in_sample_is_eligible(db):
    seed(db,[bar(i,'10') for i in range(20)])
    d=draft()
    with Session(db) as s:
        h=repo.record_hypothesis(s,d)
        p=submit_specification(s,payload(exit=compare(right='5')),h)
        h=repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.VALIDATED,reason='QA')
        prior=evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=p.stored,exchange=EX,config=config(fee_bps=Decimal('10')),now=NOW);s.commit()
        assert prior.verdict.value=='not_supported',prior.verdict
        assert prior.outcome.status.value=='completed'
    with Session(db) as s:
        out=evaluate(s,d,h,p,split_role='test');s.commit();assert out.split_role=='test'


@pytest.mark.parametrize('persisted_status',['draft','archived'])
def test_claimed_hypothesis_status_cannot_override_persisted_version(db,persisted_status):
    d,h,p=setup_research(db)
    with Session(db) as s:
        evaluate(s,d,h,p);s.commit()  # Genuine eligible development experiment.
        if persisted_status=='archived':
            validated_h=repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.VALIDATED,reason='QA')
            archived_h=repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.ARCHIVED,reason='QA')
            s.commit()
            supplied=dataclasses.replace(validated_h,version=archived_h.version)
        else:supplied=dataclasses.replace(h,status=HypothesisStatus.VALIDATED)
    with Session(db) as s:
        persisted=repo.hypothesis_version(s,supplied.hypothesis_id,supplied.version)
        assert persisted.status==persisted_status
        before=s.scalar(select(func.count()).select_from(Experiment))
        try:out=evaluate(s,d,supplied,p,split_role='test')
        except ValueError:
            assert s.scalar(select(func.count()).select_from(Experiment))==before
            return
        s.commit()
        assert False,{'persisted_status':persisted.status,'claimed_status':supplied.status.value,'test_experiment':out.experiment_id,'recorded_hypothesis_version':out.hypothesis_version,'persisted_hypothesis_version':persisted.version}
