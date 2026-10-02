"""Independent acceptance additions; original Phase 4 tests remain byte-identical."""
import dataclasses
import io
import json
import os
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import Experiment, HypothesisEvaluation, SpecificationRecord
from app.observability import configure_logging
from app.research import repository as repo
from app.research.hypothesis import HypothesisDraft, HypothesisStatus
from app.research.model import DeterministicResearchModel, ResearchContext
from app.research.service import LifecycleError, SpecificationIdentityError, evaluate_specification, query_bounds, submit_specification
from app.strategies import compiler
from app.strategies.base import Signal
from app.strategies.spec import StrategySpecification
from app.strategies.validator import SpecificationRejected, parse_specification
from app.backtest.bars import BarHistory, PositionView
from app.backtest.dataset import load_dataset
from test_phase3_review import db, bar, config
from test_phase4_independent import draft, payload, compare, setup_research, evaluate, EX, SYMBOL, NOW

MARKER='QA_P4F_HOSTILE_PAYLOAD'


@pytest.mark.parametrize('attack',[
    {'schema_version':MARKER}, {'timeframe':MARKER}, {'symbols':[MARKER]},
    {MARKER:{'exec':"__import__('os').system('QA_NO_EXEC')"}},
    {'entry':{'kind':MARKER}},
    {'entry':{'kind':'compare','left':{'kind':'price',MARKER:MARKER},'op':'gt','right':{'kind':'constant','value':'1'}}},
    {'entry':{'kind':'compare','left':{'kind':'price'},'op':'gt','right':{'kind':'constant','value':"exec('"+MARKER+"')"}}},
])
def test_hostile_rejection_safe_in_all_diagnostic_channels(db,attack):
    raw=payload()|attack
    stream=io.StringIO();configure_logging(Settings(_env_file=None,log_format='json'),force=True,stream=stream)
    report=parse_specification(raw)
    assert not report.valid and MARKER not in json.dumps(report.as_dict())
    with pytest.raises(SpecificationRejected) as error:report.raise_if_invalid()
    assert MARKER not in str(error.value)
    with Session(db) as s:
        h=repo.record_hypothesis(s,draft());p=submit_specification(s,raw,h);s.commit()
        record=s.get(SpecificationRecord,p.stored.row_id)
        assert record.document==raw
        assert MARKER not in json.dumps(record.validation_issues)
    emitted=stream.getvalue();assert 'specification_recorded' in emitted and MARKER not in emitted


@pytest.mark.parametrize('role',['development','validation'])
def test_adjacent_roles_dataset_and_metadata_half_open(db,role):
    d,h,p=setup_research(db);period=d.period(role)
    with Session(db) as s:
        start,end=query_bounds(period.start,period.end,'1h')
        data=load_dataset(s,EX,SYMBOL,'1h',start=start,end=end,now=NOW)
        assert len(data.bars)==6
        assert data.bars[0].open_time==period.start
        assert all(period.start<=b.open_time<period.end for b in data.bars)
        out=evaluate(s,d,h,p,split_role=role);s.commit()
        ex=s.scalar(select(Experiment).where(Experiment.experiment_id==out.experiment_id))
        ev=repo.evaluations_of(s,h.hypothesis_id)[0]
        assert ex.dataset_rows==6 and ex.period_start==period.start and ex.period_end==period.end
        assert ev.period_start==period.start and ev.period_end==period.end


def test_reload_fresh_session_executes_persisted_document(db):
    d,h,p=setup_research(db)
    with Session(db) as s:
        record=s.get(SpecificationRecord,p.stored.row_id)
        out=evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=p.stored,exchange=EX,config=config(),now=NOW)
        s.commit()
        ex=s.scalar(select(Experiment).where(Experiment.experiment_id==out.experiment_id))
        assert ex.strategy_parameters['specification']==record.document
        assert ex.strategy_parameters['specification_hash']==out.specification_hash==record.specification_hash


def test_wrong_hash_in_handle_never_corrupts_evaluation_identity(db):
    d,h,p=setup_research(db)
    wrong=dataclasses.replace(p.stored,specification_hash='0'*64)
    with Session(db) as s:
        try:
            out=evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=wrong,exchange=EX,config=config(),now=NOW)
        except SpecificationIdentityError:
            assert s.scalar(select(func.count()).select_from(Experiment))==0
            return
        s.commit()
        ex=s.scalar(select(Experiment).where(Experiment.experiment_id==out.experiment_id));ev=repo.evaluations_of(s,h.hypothesis_id)[0]
        assert ev.specification_hash==ex.strategy_parameters['specification_hash']==out.specification_hash,{'recorded':ev.specification_hash,'executed':ex.strategy_parameters['specification_hash'],'returned':out.specification_hash}


def test_existing_but_conflicting_handle_version_cannot_misattribute_run(db):
    d,h,p=setup_research(db)
    with Session(db) as s:
        other=submit_specification(s,payload(compare(right='999')),h,specification_id=p.stored.specification_id);s.commit()
        wrong=dataclasses.replace(p.stored,version=other.stored.version,specification_hash=other.stored.specification_hash)
        try:
            out=evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=wrong,exchange=EX,config=config(),now=NOW)
        except SpecificationIdentityError:return
        s.commit()
        ex=s.scalar(select(Experiment).where(Experiment.experiment_id==out.experiment_id));ev=repo.evaluations_of(s,h.hypothesis_id)[0]
        assert ev.specification_hash==ex.strategy_parameters['specification_hash'],{'cited_version':ev.specification_version,'cited_hash':ev.specification_hash,'executed_hash':ex.strategy_parameters['specification_hash']}


@pytest.mark.parametrize('wrong',['hypothesis_id','version'])
def test_wrong_hypothesis_identity_or_version_is_rejected(db,wrong):
    d,h,p=setup_research(db)
    altered=dataclasses.replace(h,**({wrong:str(uuid.uuid4())} if wrong=='hypothesis_id' else {wrong:999}))
    with Session(db) as s:
        with pytest.raises(SpecificationIdentityError):
            evaluate_specification(s,draft=d,stored_hypothesis=altered,stored_specification=p.stored,exchange=EX,config=config(),now=NOW)
        assert s.scalar(select(func.count()).select_from(Experiment))==0


@pytest.mark.parametrize('role',['development','validation'])
def test_same_hash_valid_prior_in_sample_opens_test(db,role):
    d,h,p=setup_research(db)
    with Session(db) as s:
        h=repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.VALIDATED,reason='qa');s.commit()
        evaluate(s,d,h,p,split_role=role);s.commit()
    with Session(db) as s:
        out=evaluate(s,d,h,p,split_role='test');s.commit()
        assert out.split_role=='test' and out.specification_hash==p.stored.specification_hash


@pytest.mark.parametrize('changed',[False,True])
def test_versioned_rule_requires_its_own_hash_history(db,changed):
    d,h,p=setup_research(db)
    with Session(db) as s:
        h=repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.VALIDATED,reason='qa')
        evaluate(s,d,h,p);s.commit()
        new=submit_specification(s,payload(compare(right='999' if changed else '5')),h,specification_id=p.stored.specification_id);s.commit()
        if changed:
            with pytest.raises(LifecycleError):evaluate(s,d,h,new,split_role='test')
        else:
            out=evaluate(s,d,h,new,split_role='test');s.commit();assert out.specification_hash==p.stored.specification_hash


def test_rejected_prior_evaluation_does_not_unlock_test(db):
    d,h,p=setup_research(db)
    with Session(db) as s:
        h=repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.VALIDATED,reason='qa')
        prior=repo.record_evaluation(s,hypothesis_id=h.hypothesis_id,hypothesis_version=h.version,specification_id=p.stored.specification_id,specification_version=p.stored.version,specification_hash=p.stored.specification_hash,validator_version='1.0.0',compiler_version='1.0.0',split_role='development',verdict='invalid_data',data_quality_verdict='invalid',validation_status='rejected')
        s.commit();assert prior.validation_status=='rejected' and prior.experiment_id is None
        with pytest.raises(LifecycleError):evaluate(s,d,h,p,split_role='test')


@pytest.mark.parametrize('target',['specification_hypothesis_version','evaluation_hypothesis_version','evaluation_specification_version'])
def test_composite_fk_and_application_checks(db,target):
    d,h,p=setup_research(db)
    table=SpecificationRecord.__table__ if target.startswith('specification_') else HypothesisEvaluation.__table__
    foreign=next(f for f in inspect(db).get_foreign_keys(table.name) if f['name']==target)
    assert len(foreign['constrained_columns'])==2 and foreign['options']['ondelete']=='RESTRICT'
    with Session(db) as s:
        out=evaluate(s,d,h,p);s.commit()
        row=s.execute(select(table)).mappings().first();values=dict(row);values.pop('id')
        if table is SpecificationRecord.__table__:
            values['specification_id']=str(uuid.uuid4());values['hypothesis_version']=999
            with pytest.raises(IntegrityError):repo.record_specification(s,hypothesis_id=h.hypothesis_id,hypothesis_version=999,report=p.report,payload=p.payload,author_type=d.author_type)
        else:
            values['evaluation_id']=str(uuid.uuid4());values['hypothesis_version' if target=='evaluation_hypothesis_version' else 'specification_version']=999
            args={k:values[k] for k in ['hypothesis_id','hypothesis_version','specification_id','specification_version','specification_hash','validator_version','compiler_version','split_role','verdict','data_quality_verdict','validation_status']}
            with pytest.raises(IntegrityError):repo.record_evaluation(s,**args)
        s.rollback()
        if db.dialect.name=='postgresql':
            with pytest.raises(IntegrityError) as caught:s.execute(table.insert().values(**values))
            assert caught.value.orig.sqlstate=='23503'
            s.rollback()


T=compare(right='5');F=compare(right='999');U=compare(left={'kind':'sma','period':3})
@pytest.mark.parametrize('tree,expected',[
    ({'kind':'not','operands':[U]},'U'),
    ({'kind':'all','operands':[T,U]},'U'),({'kind':'all','operands':[F,U]},False),
    ({'kind':'any','operands':[T,U]},True),({'kind':'any','operands':[F,U]},'U'),
    ({'kind':'all','operands':[U,T]},'U'),({'kind':'all','operands':[U,F]},False),
    ({'kind':'any','operands':[U,T]},True),({'kind':'any','operands':[U,F]},'U'),
    ({'kind':'not','operands':[{'kind':'not','operands':[U]}]},'U'),
])
def test_kleene_matrix(tree,expected):
    spec=parse_specification(payload(tree)).raise_if_invalid()
    value=compiler._evaluate(spec.entry,BarHistory([bar(0,'10')],0))
    assert value is (compiler.UNAVAILABLE if expected=='U' else expected)


def test_unknown_bool_refused():
    with pytest.raises(TypeError):bool(compiler.UNAVAILABLE)


@pytest.mark.parametrize('open_position',[False,True])
@pytest.mark.parametrize('value',[compiler.UNAVAILABLE,False,None,0,1,True])
def test_decide_only_literal_true(open_position,value):
    spec=parse_specification(payload()).raise_if_invalid();strategy=compiler.compile_specification(spec)
    class Position:is_open=open_position
    with patch('app.strategies.compiler._evaluate',return_value=value):
        result=strategy.decide(BarHistory([bar(0)],0),Position())
    assert result is ((Signal.EXIT if open_position else Signal.ENTER) if value is True else Signal.HOLD)


def test_default_model_parameters_survive_persist_and_reload(db):
    model=DeterministicResearchModel();d=model.generate_hypothesis(ResearchContext((SYMBOL,),'1h',periods=draft().periods))
    with Session(db) as s:h=repo.record_hypothesis(s,d);s.commit()
    with Session(db) as s:loaded=HypothesisDraft.model_validate(repo.hypothesis_version(s,h.hypothesis_id,h.version).content)
    proposal=DeterministicResearchModel().propose_specification(loaded)
    assert proposal.provenance.parameters==loaded.provenance.parameters==d.provenance.parameters
    assert proposal.payload['entry']['left']['period']==d.provenance.parameters['fast']
    assert proposal.payload['entry']['right']['period']==d.provenance.parameters['slow']


def test_new_migration_preserves_populated_research_tables():
    url=os.environ['ATLAS_TEST_DATABASE_URL'];assert os.environ['DATABASE_URL']==url
    engine=create_engine(url);cfg=Config(str(Path.cwd()/'alembic.ini'));cfg.set_main_option('sqlalchemy.url',url)
    command.downgrade(cfg,'base');command.upgrade(cfg,'b17a83531441')
    d,h,p=setup_research(engine)
    with Session(engine) as s:evaluate(s,d,h,p);s.commit()
    names=['research_hypotheses','strategy_specifications','research_evidence','hypothesis_evaluations']
    def rows():
        with engine.connect() as c:return {name:c.execute(text('SELECT * FROM '+name+' ORDER BY id')).all() for name in names}
    before=rows()
    for _ in range(2):
        command.upgrade(cfg,'head');command.check(cfg);assert rows()==before
        with engine.connect() as c:
            assert c.scalar(text("SELECT count(*) FROM pg_constraint WHERE conname IN ('specification_hypothesis_version','evaluation_hypothesis_version','evaluation_specification_version')"))==3
        command.downgrade(cfg,'b17a83531441');assert rows()==before
    command.upgrade(cfg,'head');engine.dispose()
