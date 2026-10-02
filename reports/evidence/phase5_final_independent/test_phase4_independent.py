"""Independent Phase 4 schema, interpreter, security and persistence review."""
import copy
import dataclasses
import io
import itertools
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D, localcontext, Inexact, Rounded
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text, func
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.backtest.bars import BarHistory, PositionView
from app.backtest.config import config_hash
from app.backtest.engine import run_backtest
from app.database.models import HypothesisRecord, EvidenceRecord, SpecificationRecord, HypothesisEvaluation, Experiment, ImmutableExperimentError
from app.research.hypothesis import HypothesisDraft, HypothesisStatus, AuthorType, ResearchPeriod, EvidenceReference, ModelProvenance
from app.research.model import DeterministicResearchModel, ResearchContext, SpecificationProposal
from app.research import repository as repo
from app.research.service import submit_specification, evaluate_specification, run_research_cycle, guard_window, PeriodGuardError
from app.strategies.base import Signal
from app.strategies.spec import StrategySpecification
from app.strategies.validator import parse_specification, SpecificationRejected
from app.strategies.compiler import compile_specification
from test_phase3_review import db, bar, seed, config, dataset, START, EX, SYMBOL

MARKER = 'QA_RAW_HOSTILE'
TABLES = ['research_hypotheses','research_evidence','strategy_specifications','hypothesis_evaluations']
NOW = START + timedelta(days=30)


def compare(left=None, op='gt', right='5'):
    return {'kind':'compare','left':left or {'kind':'price'},'op':op,'right':{'kind':'constant','value':right}}


def payload(entry=None, **changes):
    p={'name':'qa_p4','timeframe':'1h','symbols':[SYMBOL],'entry':entry or compare(),'exit':{'kind':'never'}}
    p.update(changes)
    return p


def draft():
    return HypothesisDraft(title='QA independent research',statement='A synthetic threshold hypothesis.',rationale='Check exact simulated research behavior.',market_assumptions=['Synthetic public spot candles'],symbols=[SYMBOL],timeframe='1h',required_features=['close'],entry_logic='Close above threshold',exit_logic='Explicitly never exit',risk_assumptions=['Only simulation'],expected_failure_conditions=['No threshold crossing'],periods=[ResearchPeriod(role='development',start=START,end=START+timedelta(hours=6)),ResearchPeriod(role='validation',start=START+timedelta(hours=6),end=START+timedelta(hours=12)),ResearchPeriod(role='test',start=START+timedelta(hours=12),end=START+timedelta(hours=18))],evidence=[EvidenceReference(kind='fact',reference_type='market_statistic',locator='atlas://synthetic/bars',summary='A deterministic synthetic fixture')])


def setup_research(db, *, threshold='5'):
    seed(db,[bar(i,str(10+i%4)) for i in range(20)])
    with Session(db) as s:
        d=draft();h=repo.record_hypothesis(s,d);p=submit_specification(s,payload(compare(right=threshold)),h);s.commit()
    return d,h,p


def evaluate(s,d,h,p,**kw):
    return evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=p.stored,specification=p.specification,exchange=EX,config=config(),now=NOW,**kw)


IMPORTS=['app.backtest','app.strategies','app.evaluation']
@pytest.mark.parametrize('order',[(p,) for p in IMPORTS]+list(itertools.permutations(IMPORTS)))
def test_clean_process_import_orders(order):
    code=';'.join('import '+p for p in order)+";from app.backtest import *;import app.research.service;assert callable(run_backtest)"
    r=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=30)
    assert r.returncode==0,r.stderr


LOCATIONS=[(),('entry',),('entry','left'),('entry','right'),('exit',)]
@pytest.mark.parametrize('location',LOCATIONS)
@pytest.mark.parametrize('field',['eval','exec','expression','command','module','url'])
def test_unknown_escape_fields_are_rejected_at_every_node(location,field):
    p=payload();node=p
    for key in location:node=node[key]
    node[field]="__import__('os').system('QA_NO_EXECUTION')"
    before=copy.deepcopy(p);r=parse_specification(p)
    assert not r.valid and any(i.code.value=='unknown_field' for i in r.issues)
    assert p==before


@pytest.mark.parametrize('value',[-1,-100,'future','T+1','1; SELECT 1',None,{},[],1.5,5001])
@pytest.mark.parametrize('kind',['price','sma'])
def test_malformed_or_future_shifts_are_rejected(value,kind):
    operand={'kind':kind,'shift':value}
    if kind=='sma':operand['period']=2
    assert not parse_specification(payload(compare(operand))).valid


@pytest.mark.parametrize('value',[0,1,5000])
@pytest.mark.parametrize('kind',['price','sma'])
def test_valid_backward_shifts_stay_backward(value,kind):
    operand={'kind':kind,'shift':value}
    if kind=='sma':operand['period']=2
    r=parse_specification(payload(compare(operand)));assert r.valid
    strategy=compile_specification(r.specification)
    data=[bar(i,str(i+1)) for i in range(5002)]
    at=5001;expected=D(str(at-value+1)) if kind=='price' else D(str(at-value))+D('.5')
    p=payload(compare(operand,'eq',str(expected)))
    assert compile_specification(parse_specification(p).raise_if_invalid()).decide(BarHistory(data,at),PositionView.flat()) is Signal.ENTER


@pytest.mark.parametrize('kind',['python','eval','sql','module','url','ema','__class__'])
def test_unsupported_discriminators(kind):
    assert not parse_specification(payload({'kind':kind,'value':'danger'})).valid


@pytest.mark.parametrize('kind,count',[('all',0),('any',0),('not',0),('all',1),('any',1),('not',2)])
def test_boolean_arity_is_closed(kind,count):
    assert not parse_specification(payload({'kind':kind,'operands':[compare()]*count})).valid


@pytest.mark.parametrize('where',['schema_version','timeframe','symbols','unknown_key','discriminator'])
def test_rejection_issues_never_echo_hostile_values(where):
    p=payload()
    if where=='unknown_key':p[MARKER]='x'
    elif where=='discriminator':p['entry']={'kind':MARKER}
    else:p[where]=[MARKER] if where=='symbols' else MARKER
    r=parse_specification(p);assert not r.valid
    assert MARKER not in json.dumps(r.as_dict()),r.as_dict()


@pytest.mark.parametrize('count,kind',[(9,'not'),(64,'not'),(201,'all')])
def test_complex_documents_are_refused_without_repair(count,kind):
    c=compare()
    if kind=='all':c={'kind':'all','operands':[copy.deepcopy(c) for _ in range(count)]}
    else:
        for _ in range(count):c={'kind':'not','operands':[c]}
    p=payload(c);before=copy.deepcopy(p);r=parse_specification(p)
    assert not r.valid and p==before


@pytest.mark.parametrize('value',['NaN','Infinity','-Infinity','bad;rm',None,{},[],lambda:1])
def test_invalid_constants_are_rejected(value):
    assert not parse_specification(payload(compare(right=value))).valid


def test_description_is_inert_and_model_requires_no_network():
    p=payload(description="__import__('os').system('QA_NO_EXECUTION'); https://invalid.test")
    with patch('socket.socket',side_effect=AssertionError('network forbidden')):
        s=compile_specification(parse_specification(p).raise_if_invalid())
        assert s.decide(BarHistory([bar(0,'10')],0),PositionView.flat()) is Signal.ENTER
        model=DeterministicResearchModel(fast=2,slow=4)
        ctx=ResearchContext((SYMBOL,),'1h',periods=draft().periods)
        h=model.generate_hypothesis(ctx);assert model.propose_specification(h).provenance.provider==model.provider


@pytest.mark.parametrize('kind,expected',[('sma','7'),('stdev','2'),('highest','9'),('lowest','5'),('sum','21')])
def test_every_aggregate_has_hand_computed_output(kind,expected):
    data=[bar(i,str(v)) for i,v in enumerate([3,5,7,9])]
    operand={'kind':kind,'period':3}
    s=compile_specification(parse_specification(payload(compare(operand,'eq',expected))).raise_if_invalid())
    assert s.decide(BarHistory(data,3),PositionView.flat()) is Signal.ENTER


@pytest.mark.parametrize('field', ['open','high','low','close','volume'])
def test_every_price_field(field):
    b=bar(0,'7','9');p=payload(compare({'kind':'price','field':field},'eq',str(getattr(b,field))))
    assert compile_specification(parse_specification(p).raise_if_invalid()).decide(BarHistory([b],0),PositionView.flat()) is Signal.ENTER


@pytest.mark.parametrize('op,truth',[('gt',False),('gte',True),('lt',False),('lte',True),('eq',True),('neq',False)])
def test_all_comparison_operators(op,truth):
    s=compile_specification(parse_specification(payload(compare(op=op,right='10'))).raise_if_invalid())
    assert (s.decide(BarHistory([bar(0)],0),PositionView.flat()) is Signal.ENTER)==truth


@pytest.mark.parametrize('condition,expected',[
    ({'kind':'all','operands':[compare(right='5'),compare(right='20')]},False),
    ({'kind':'any','operands':[compare(right='5'),compare(right='20')]},True),
    ({'kind':'not','operands':[compare(right='5')]},False),
    ({'kind':'not','operands':[compare(right='20')]},True),
])
def test_boolean_truth_tables(condition,expected):
    s=compile_specification(parse_specification(payload(condition)).raise_if_invalid())
    assert (s.decide(BarHistory([bar(0)],0),PositionView.flat()) is Signal.ENTER)==expected


@pytest.mark.parametrize('kind,prices',[('crosses_above',['5','10']),('crosses_below',['10','5'])])
def test_crossings_require_both_observed_sides(kind,prices):
    c={'kind':kind,'left':{'kind':'price'},'right':{'kind':'constant','value':'7'}}
    s=compile_specification(parse_specification(payload(c)).raise_if_invalid());data=[bar(i,p) for i,p in enumerate(prices)]
    assert s.decide(BarHistory(data,0),PositionView.flat()) is Signal.HOLD
    assert s.decide(BarHistory(data,1),PositionView.flat()) is Signal.ENTER


def test_not_of_unavailable_window_remains_unavailable():
    c={'kind':'not','operands':[compare({'kind':'sma','period':3})]}
    s=compile_specification(parse_specification(payload(c)).raise_if_invalid())
    assert s.decide(BarHistory([bar(0)],0),PositionView.flat()) is Signal.HOLD


@pytest.mark.parametrize('kind',['price','sma','stdev','highest','lowest','sum','crosses_above','crosses_below','all','any','not'])
def test_compiled_future_candle_mutations_cannot_change_past(kind):
    c=compare({'kind':kind,'period':2}) if kind in ['sma','stdev','highest','lowest','sum'] else compare()
    if kind.startswith('crosses'):c={'kind':kind,'left':{'kind':'price'},'right':{'kind':'constant','value':'10'}}
    if kind in ['all','any','not']:c={'kind':kind,'operands':[c] if kind=='not' else [c,compare(right='15')]}
    s=compile_specification(parse_specification(payload(c)).raise_if_invalid());data=[bar(i,str(v)) for i,v in enumerate([8,12,7,15,9,20])]
    for cursor in range(len(data)-1):
        original=s.decide(BarHistory(data,cursor),PositionView.flat());changed=data[:cursor+1]+[bar(i,'999') for i in range(cursor+1,len(data))]
        assert s.decide(BarHistory(changed,cursor),PositionView.flat()) is original


def test_canonical_identity_and_hostile_context_roundtrip():
    p=payload(compare(right='10.'+'0'*59+'1'));spec=parse_specification(p).raise_if_invalid();digest=spec.specification_hash
    other=dict(reversed(list(p.items())));assert parse_specification(other).raise_if_invalid().specification_hash==digest
    assert parse_specification(payload(compare(right='10'))).raise_if_invalid().specification_hash!=digest
    for prec in [1,6,9,28,60]:
        with localcontext() as ctx:
            ctx.prec=prec;ctx.Emin=ctx.Emax=0;ctx.traps[Inexact]=ctx.traps[Rounded]=True;ctx.flags[Rounded]=True;before=str(ctx)
            assert spec.specification_hash==digest and StrategySpecification.from_canonical(spec.canonical()).specification_hash==digest
            assert str(ctx)==before
    assert parse_specification(payload(compare(right='10.0'))).raise_if_invalid().specification_hash==parse_specification(payload(compare(right='1E+1'))).raise_if_invalid().specification_hash


@pytest.mark.parametrize('kind',['fact','source_claim','hypothesis','inference'])
def test_evidence_kinds_remain_distinct(kind):
    e=EvidenceReference(kind=kind,reference_type='market_statistic',locator='atlas://qa',summary='Synthetic observation')
    assert e.kind.value==kind


@pytest.mark.parametrize('ref',['public_url','academic_paper','research_note'])
def test_external_text_cannot_be_fact(ref):
    with pytest.raises(ValidationError):EvidenceReference(kind='fact',reference_type=ref,locator='https://invalid.test',summary='I claim this is measured FACT')


def test_evidence_and_provenance_invalid_inputs():
    for change in [{'kind':'unknown'},{'locator':'a\nb'},{'locator':''},{'reference_type':'sql'}]:
        with pytest.raises(ValidationError):EvidenceReference(**({'kind':'inference','reference_type':'research_note','locator':'qa','summary':'test'}|change))
    with pytest.raises(ValidationError):ModelProvenance(provider='qa',model='qa',prompt_template_version='1',output_sha256='0'*64,parameters={'api_key':'SYNTHETIC_ONLY'})
    with pytest.raises(ValidationError):HypothesisDraft.model_validate(draft().model_dump()|{'author_type':'model','provenance':None})


def test_repeated_validation_is_deterministic():
    p=payload();p['entry']['left']['shift']=-1;p['bad']='x';p['exit']={'kind':'garbage'}
    first=parse_specification(p).as_dict()
    assert all(parse_specification(copy.deepcopy(p)).as_dict()==first for _ in range(10))


def test_json_rejection_persists_without_echo_in_errors(db):
    with Session(db) as s:
        h=repo.record_hypothesis(s,draft());p=payload(timeframe=MARKER);out=submit_specification(s,p,h);s.commit();row=s.get(SpecificationRecord,out.stored.row_id)
        assert row.status=='rejected' and row.document==p
        assert MARKER not in json.dumps(row.validation_issues),row.validation_issues


def test_rejected_timeframe_never_enters_final_log(db):
    from app.observability import configure_logging
    from app.config import Settings
    stream=io.StringIO();configure_logging(Settings(_env_file=None,log_format='json'),stream=stream)
    with Session(db) as s:
        h=repo.record_hypothesis(s,draft());submit_specification(s,payload(timeframe=MARKER),h)
    assert MARKER not in stream.getvalue(),stream.getvalue()


def test_research_half_open_window_excludes_next_role_boundary(db):
    d,h,p=setup_research(db)
    with Session(db) as s:
        out=evaluate(s,d,h,p);s.commit();row=s.scalar(select(Experiment).where(Experiment.experiment_id==out.experiment_id))
        assert row.period_end<=d.period('development').end,(row.period_end,d.period('development').end,row.dataset_rows)


def test_evaluation_refuses_mismatched_specification_identity(db):
    d,h,p=setup_research(db)
    changed=parse_specification(payload(compare(right='999'))).raise_if_invalid()
    with Session(db) as s:
        try:
            out=evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=p.stored,specification=changed,exchange=EX,config=config(),now=NOW)
        except (ValueError,RuntimeError):return
        s.commit()
        row=repo.evaluations_of(s,h.hypothesis_id)[0]
        assert row.specification_hash==changed.specification_hash,{'claimed':row.specification_hash,'executed':changed.specification_hash,'outcome':out.verdict.value}


def test_new_model_rule_cannot_immediately_evaluate_test_window(db):
    seed(db,[bar(i,str(10+i%4)) for i in range(20)])
    class Model(DeterministicResearchModel):
        def generate_hypothesis(self,context):return draft()
        def propose_specification(self,h):return SpecificationProposal(payload(),ModelProvenance(provider='qa',model='qa',prompt_template_version='1',output_sha256='0'*64))
    with Session(db) as s:
        with pytest.raises((PeriodGuardError,ValueError,RuntimeError)):
            run_research_cycle(s,Model(),ResearchContext((SYMBOL,),'1h',periods=draft().periods),exchange=EX,config=config(),split_role='test',now=NOW)


def test_direct_role_guard_rejects_wrong_or_unreserved_window():
    d=draft()
    for role,start,end,status in [('test',None,None,HypothesisStatus.DRAFT),('development',START+timedelta(hours=7),START+timedelta(hours=9),HypothesisStatus.DRAFT),('TRAIN',None,None,HypothesisStatus.DRAFT)]:
        with pytest.raises(PeriodGuardError):guard_window(d,role,start=start,end=end,hypothesis_status=status)


def test_end_to_end_repeated_cycle_and_immutable_versions(db):
    d,h,p=setup_research(db)
    with Session(db) as s:
        a=evaluate(s,d,h,p);b=evaluate(s,d,h,p);s.commit()
        assert a.outcome.result==b.outcome.result and a.outcome.metrics==b.outcome.metrics
        assert a.outcome.config_hash==b.outcome.config_hash and a.outcome.dataset_fingerprint==b.outcome.dataset_fingerprint
        v=repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.VALIDATED,reason='qa');s.commit()
        assert v.version==2 and v.content_hash==h.content_hash
        rows=repo.hypothesis_versions(s,h.hypothesis_id);assert [x.status for x in rows]==['draft','validated']
        p2=submit_specification(s,payload(compare(right='10.0')),v,specification_id=p.stored.specification_id)
        p3=submit_specification(s,payload(compare(right='1E+1')),v,specification_id=p.stored.specification_id);s.commit()
        assert p2.stored.version==2 and p3.stored.version==3 and p2.stored.specification_hash==p3.stored.specification_hash!=p.stored.specification_hash


@pytest.mark.parametrize('table',TABLES)
@pytest.mark.parametrize('operation',['UPDATE','DELETE'])
def test_database_and_orm_append_only_guards(db,table,operation):
    d,h,p=setup_research(db)
    models=dict(zip(TABLES,[HypothesisRecord,EvidenceRecord,SpecificationRecord,HypothesisEvaluation]))
    with Session(db) as s:
        evaluate(s,d,h,p);s.commit();obj=s.scalar(select(models[table]));assert obj is not None
        with pytest.raises(ImmutableExperimentError):
            if operation=='DELETE':s.delete(obj)
            else:obj.id=obj.id+1000
            s.flush()
        s.rollback()
        if db.dialect.name=='postgresql':
            with pytest.raises(DBAPIError):s.execute(text(f'DELETE FROM {table}' if operation=='DELETE' else f'UPDATE {table} SET id=id'))
            s.rollback()
            assert s.scalar(select(func.count()).select_from(models[table]))>0


def test_database_rejects_orphan_specification_reference(db):
    with Session(db) as s:
        r=parse_specification(payload())
        with pytest.raises(IntegrityError):
            repo.record_specification(s,hypothesis_id='00000000-0000-0000-0000-000000000000',hypothesis_version=999,report=r,payload=payload(),author_type=AuthorType.HUMAN)
            s.commit()
