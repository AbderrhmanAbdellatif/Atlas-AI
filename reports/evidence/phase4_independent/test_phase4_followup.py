"""Focused follow-up, independent of the original fixtures' log configuration."""
import io
import json
import os
from pathlib import Path
from unittest.mock import patch
import pytest
from sqlalchemy import text,inspect,select,func
from sqlalchemy.exc import DBAPIError,IntegrityError
from sqlalchemy.orm import Session
from alembic import command
from alembic.config import Config
from app.observability import configure_logging
from app.config import Settings
from app.database.models import SpecificationRecord,Experiment
from app.research import repository as repo
from app.research.model import DeterministicResearchModel,ResearchContext,SpecificationProposal
from app.research.service import submit_specification,propose_specification,evaluate_specification
from app.research.hypothesis import ModelProvenance,AuthorType
from app.strategies.validator import parse_specification
from test_phase3_review import db,seed,bar,experiment,config
from test_phase4_independent import draft,payload,setup_research,evaluate,EX,SYMBOL,NOW,MARKER


def test_force_isolated_rejected_timeframe_log(db):
    stream=io.StringIO()
    configure_logging(Settings(_env_file=None,log_format='json'),force=True,stream=stream)
    with Session(db) as s:
        h=repo.record_hypothesis(s,draft());submit_specification(s,payload(timeframe=MARKER),h)
    output=stream.getvalue()
    assert 'specification_recorded' in output
    assert MARKER not in output,output


def test_default_model_proposes_the_rule_its_hypothesis_describes():
    model=DeterministicResearchModel();context=ResearchContext((SYMBOL,),'1h',periods=draft().periods)
    h=model.generate_hypothesis(context);p=model.propose_specification(h)
    assert h.provenance.parameters==p.provenance.parameters,{'hypothesis':h.provenance.parameters,'specification':p.provenance.parameters,'statement':h.statement}


@pytest.mark.parametrize('attack',[{'entry':{'kind':'eval','code':'QA_NO_EXEC'}},{'entry':{'kind':'compare','left':{'kind':'price','shift':-1},'op':'gt','right':{'kind':'constant','value':'1'}}},{'unreviewed':{'deep':{'command':'QA_NO_EXEC'}}}])
def test_hostile_model_output_passes_the_same_gate(db,attack):
    class Model(DeterministicResearchModel):
        def propose_specification(self,h):return SpecificationProposal(payload(**attack),ModelProvenance(provider='qa',model='qa',prompt_template_version='1',output_sha256='0'*64))
    with Session(db) as s:
        h=repo.record_hypothesis(s,draft())
        with patch('app.strategies.compiler.compile_specification',side_effect=AssertionError('must not compile rejected proposal')):
            result=propose_specification(s,Model(),draft(),h)
        s.commit();assert not result.accepted
        assert s.get(SpecificationRecord,result.stored.row_id).status=='rejected'
        assert s.scalar(select(func.count()).select_from(Experiment))==0


def test_rejected_record_cannot_be_evaluated_as_accepted(db):
    d,h,p=setup_research(db)
    with Session(db) as s:
        rejected=submit_specification(s,{'name':'invalid'},h)
        try:
            result=evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=rejected.stored,specification=p.specification,exchange=EX,config=config(),now=NOW)
        except (ValueError,RuntimeError):return
        s.commit()
        assert False,{'rejected_record_used':rejected.stored.specification_id,'evaluation_hash':result.specification_hash,'verdict':result.verdict.value}


def test_duplicate_hypothesis_identity_rejected(db):
    with Session(db) as s:
        h=repo.record_hypothesis(s,draft());s.commit()
        with pytest.raises(IntegrityError):repo.record_hypothesis(s,draft(),hypothesis_id=h.hypothesis_id)
        s.rollback();assert len(repo.hypothesis_versions(s,h.hypothesis_id))==1


@pytest.fixture
def pg_only():
    # Fixture requests only the PostgreSQL parameter; no SQLite inference.
    from sqlalchemy import create_engine
    url=os.environ['ATLAS_TEST_DATABASE_URL'];assert os.environ['DATABASE_URL']==url
    engine=create_engine(url);cfg=Config(str(Path.cwd()/'alembic.ini'));cfg.set_main_option('sqlalchemy.url',url)
    command.downgrade(cfg,'base');command.upgrade(cfg,'9f2c41d7ba85')
    yield engine,cfg
    command.upgrade(cfg,'head');engine.dispose()


def test_phase4_migration_preserves_phase3_data_and_restores_triggers(pg_only):
    engine,cfg=pg_only
    seed(engine,[bar(i,str(10+i)) for i in range(5)])
    with Session(engine) as s:
        out=experiment(s);s.commit();identifier=out.experiment_id
    with engine.connect() as c:before=c.execute(text('SELECT * FROM experiments ORDER BY id')).all()
    for _ in range(2):
        command.upgrade(cfg,'head');command.check(cfg)
        assert {'research_hypotheses','strategy_specifications','research_evidence','hypothesis_evaluations'}<=set(inspect(engine).get_table_names())
        with engine.connect() as c:
            n=c.execute(text("SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgname IN ('research_hypotheses_immutable','research_evidence_immutable','strategy_specifications_immutable','hypothesis_evaluations_immutable')")).scalar_one();assert n==4
        command.downgrade(cfg,'9f2c41d7ba85')
        assert 'research_hypotheses' not in inspect(engine).get_table_names()
        with engine.connect() as c:assert c.execute(text('SELECT * FROM experiments ORDER BY id')).all()==before


def test_phase4_failed_migration_rolls_back_atomically(pg_only):
    engine,cfg=pg_only
    with engine.begin() as c:c.execute(text('CREATE TABLE strategy_specifications (id integer PRIMARY KEY)'))
    with pytest.raises(DBAPIError):command.upgrade(cfg,'head')
    assert 'research_hypotheses' not in inspect(engine).get_table_names()
    with engine.connect() as c:assert c.execute(text('SELECT version_num FROM alembic_version')).scalar_one()=='9f2c41d7ba85'
    with engine.begin() as c:c.execute(text('DROP TABLE strategy_specifications'))
    command.upgrade(cfg,'head')
