"""Independent Phase 5 contract tests. Only disposable databases and synthetic evidence.

Existing QA tests remain byte-identical. These tests exercise public services,
including persistence boundaries; failures are assertions of the published contract.
"""
import copy
import itertools
import json
import uuid
from dataclasses import replace
from datetime import timedelta, timezone
from decimal import Decimal as D, localcontext, ROUND_FLOOR, ROUND_CEILING, Inexact

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func, update, delete, text, create_engine
from sqlalchemy.pool import StaticPool
from app.database.base import Base
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError

from test_phase3_review import db  # noqa: F401: original reviewer disposable fixture
from app.config import Settings
from app.main import create_app
from app.api.dependencies import get_db
from app.database.models import (AnalysisReport, SelectionDecision, ReportKind,
    SelectionDecisionKind, DecidedBy, Experiment, HypothesisEvaluation,
    OhlcvCandle, CollectionStatus, DataQualitySeverity)
from app.evaluation.aggregate import aggregate_runs, key_of, ComparabilityError, WindowOverlapError, ExclusionAccountingError
from app.evaluation.report import build_payload, persist_report, canonical_json, verify_report, ReportError, IncompleteProvenanceError
from app.evaluation.selection import (candidate_from_hash, rank_candidates, record_decision,
    consultation_budget, authorise_test_consultation, TestBudgetExceeded as BudgetError, SelectionError)
from app.evaluation.suitability import judge_suitability
from app.tracking.provenance import resolve_provenance
from app.tracking import repository as tracking
from app.research.service import evaluate_specification
from tests.phase5_helpers import (research_history, pairs_for, transient_experiment,
    add_collection_run, add_issue, AS_OF, PERIODS, CONFIG)
from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME, START, NOW


@pytest.fixture
def case(db):
    engine = db
    if db.dialect.name == "sqlite":
        engine = create_engine("sqlite://", connect_args={"check_same_thread":False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
    with Session(engine) as s:
        h = research_history(s)
        yield s, h
    if engine is not db: engine.dispose()


def pairs(s, h, role='validation'):
    return pairs_for(s, h['specification_hash'], role)


def candidate(s, h, role='validation'):
    return candidate_from_hash(s, h['specification_hash'], validation=aggregate_runs(pairs(s,h,role)))


def ranking(c, as_of=AS_OF):
    return rank_candidates([c], as_of=as_of, comparability_key=c.validation.comparability_key)


def payload(a, **kw):
    return build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF, filters={}, aggregates=[a], **kw)


def decision(s, c, **kw):
    return record_decision(s, ranking=ranking(c), candidate=c,
        decision=kw.pop('decision', SelectionDecisionKind.HELD), reason_code='qa_evidence', **kw)


def held_out(s, h):
    return evaluate_specification(s, draft=h['draft'], stored_hypothesis=h['hypothesis'],
        stored_specification=h['proposal'].stored, split_role='test', exchange=EXCHANGE,
        config=CONFIG, now=NOW)


def clone_eval(e, **changes):
    fields={col.key:copy.deepcopy(getattr(e,col.key)) for col in e.__table__.columns
            if col.key not in ('id','created_at')}
    fields['evaluation_id']=str(uuid.uuid4()); fields.update(changes)
    return HypothesisEvaluation(**fields)


def linked(s):
    run=add_collection_run(s)
    s.execute(update(OhlcvCandle).values(collection_run_id=run.id));s.commit()
    return run


@pytest.mark.parametrize('budget',[0,1,3])
def test_budget_persisted_lower_level_calls_and_both_write_doors(case,budget):
    s,h=case; settings=Settings(_env_file=None,max_test_consultations_per_specification=budget)
    assert consultation_budget(s,h['specification_hash'],settings=settings).used==0
    for n in range(budget):
        assert authorise_test_consultation(s,h['specification_hash'],settings=settings).used==n
        held_out(s,h);s.commit();s.expunge_all()
    c=candidate(s,h);p=payload(c.validation)
    assert consultation_budget(s,h['specification_hash'],settings=settings).used==budget
    with pytest.raises(BudgetError):
        persist_report(s,p,uses_test_evidence=True,specification_hash=h['specification_hash'],settings=settings)
    with pytest.raises(BudgetError):decision(s,c,uses_test_evidence=True,settings=settings)
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0
    assert s.scalar(select(func.count()).select_from(SelectionDecision))==0


@pytest.mark.parametrize('mutation',['development','rejected','invalid_data','missing_id','missing_row','wrong_hash','incomplete'])
def test_consultation_ledger_excludes_nonqualifying_rows(case,mutation):
    s,h=case;e=pairs(s,h)[0][1];changes={'split_role':'test'}
    if mutation=='development':changes['split_role']='development'
    if mutation=='rejected':changes['validation_status']='rejected'
    if mutation=='invalid_data':changes['verdict']='invalid_data'
    if mutation=='missing_id':changes['experiment_id']=None
    if mutation=='missing_row':changes['experiment_row_id']=None
    if mutation=='wrong_hash':changes['specification_hash']='f'*64
    if mutation=='incomplete':
        exp=transient_experiment(pairs(s,h)[0][0],status='invalid');s.add(exp);s.flush()
        changes.update(experiment_id=exp.experiment_id,experiment_row_id=exp.id)
    s.add(clone_eval(e,**changes));s.commit();s.expunge_all()
    assert consultation_budget(s,h['specification_hash']).used==0


@pytest.mark.parametrize('door',['implicit_report','wrong_hash_report','implicit_decision'])
def test_test_evidence_cannot_bypass_budget_at_persistence(case,door):
    s,h=case; c=candidate(s,h);r=ranking(c);held_out(s,h);s.commit()
    a=aggregate_runs(pairs(s,h,'test'))
    assert a.split_roles==('test',) and consultation_budget(s,h['specification_hash']).used==1
    with pytest.raises((BudgetError,SelectionError,ReportError)):
        if door=='implicit_report':persist_report(s,payload(a))
        elif door=='wrong_hash_report':persist_report(s,payload(a),uses_test_evidence=True,specification_hash='f'*64)
        else:
            record_decision(s,ranking=r,candidate=replace(c,validation=a),
                decision=SelectionDecisionKind.PROMOTED,reason_code='qa_test_dependent')
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0
    assert s.scalar(select(func.count()).select_from(SelectionDecision))==0


@pytest.mark.parametrize('criterion',['test','test_excess_return','development_compounded_excess_return'])
def test_forbidden_ranking_criteria(case,criterion):
    s,h=case;c=candidate(s,h)
    with pytest.raises(SelectionError):
        rank_candidates([c],as_of=AS_OF,comparability_key=c.validation.comparability_key,criterion=criterion)


@pytest.mark.parametrize('mode',['test_only','mixed','development_slot','missing_validation'])
def test_only_genuine_validation_can_rank(case,mode):
    s,h=case;c=candidate(s,h);dev=aggregate_runs(pairs(s,h,'development'))
    if mode in ('test_only','mixed'):
        held_out(s,h);t=aggregate_runs(pairs(s,h,'test'))
        bad=replace(c,validation=t) if mode=='test_only' else replace(c,development=t)
        with pytest.raises(SelectionError):ranking(bad)
    elif mode=='missing_validation':
        out=rank_candidates([replace(c,validation=None,development=dev)],as_of=AS_OF,comparability_key=c.validation.comparability_key)
        assert not out.ranked and len(out.unrankable)==1
    else:
        bad=candidate_from_hash(s,h['specification_hash'],validation=dev)
        try:out=ranking(bad)
        except SelectionError:return
        assert not out.ranked,'development evidence was ranked as validation'


@pytest.mark.parametrize('component',list(key_of.__annotations__)[:0]+[
    'specification_hash','exchange','symbol','timeframe','config_hash','dataset_lineage','fee_bps','slippage_bps','engine'])
def test_each_comparability_mismatch_refuses_without_write(case,component):
    s,h=case;exp,ev=pairs(s,h)[0];other=transient_experiment(exp)
    if component=='specification_hash':ev2=clone_eval(ev,specification_hash='e'*64)
    else:
        ev2=ev;field='dataset_parent_fingerprint' if component=='dataset_lineage' else component
        setattr(other,field,D('19') if component.endswith('_bps') else 'different')
    with pytest.raises(ComparabilityError):aggregate_runs([(exp,ev),(other,ev2)])
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0
    assert s.scalar(select(func.count()).select_from(SelectionDecision))==0


@pytest.mark.parametrize('version',['validator_version','compiler_version'])
def test_missing_optional_version_does_not_mask_two_different_stated_versions(case,version):
    s,h=case;exp,ev=pairs(s,h)[0]
    source=[(exp,None),(transient_experiment(exp),clone_eval(ev,**{version:'v1'})),
        (transient_experiment(exp),clone_eval(ev,**{version:'v2'}))]
    for order in itertools.permutations(source):
        with pytest.raises(ComparabilityError):aggregate_runs(list(order))


@pytest.mark.parametrize('mode',['adjacent','overlap','identical','reverse','gap','duplicate'])
def test_window_order_and_duplicate_accounting(case,mode):
    s,h=case;exp,ev=pairs(s,h)[0]
    offset={'adjacent':6,'overlap':2,'identical':0,'reverse':6,'gap':9,'duplicate':0}[mode]
    other=transient_experiment(exp,period_start=exp.period_start+timedelta(hours=offset),period_end=exp.period_end+timedelta(hours=offset))
    source=[(exp,ev),(exp if mode=='duplicate' else other,ev)]
    if mode=='reverse':source.reverse()
    if mode=='overlap':
        with pytest.raises(WindowOverlapError):aggregate_runs(source)
    else:
        a=aggregate_runs(source)
        assert a.candidate_count==a.included_count+a.excluded_count==2
        assert a.excluded_count==(1 if mode in ('identical','duplicate') else 0)
        assert a.as_dict()==aggregate_runs(list(reversed(source))).as_dict()


def test_one_shared_last_open_bar_is_an_overlap(case):
    s,h=case;exp,ev=pairs(s,h)[0]
    assert exp.period_end==ev.period_end
    other=transient_experiment(exp,period_start=exp.period_end-timedelta(hours=1),period_end=exp.period_end+timedelta(hours=5))
    with pytest.raises(WindowOverlapError):aggregate_runs([(exp,ev),(other,clone_eval(ev,period_start=exp.period_end-timedelta(hours=1),period_end=exp.period_end+timedelta(hours=5)))])


@pytest.mark.parametrize('prec,rounding',[(6,ROUND_FLOOR),(9,ROUND_CEILING),(28,ROUND_FLOOR),(60,ROUND_CEILING)])
def test_rank_order_and_payload_are_context_free(case,prec,rounding):
    s,h=case;base=candidate(s,h)
    low=replace(base,specification_hash='a'*64,validation=replace(base.validation,compounded_excess_return=D('0.1234567891111')))
    high=replace(base,specification_hash='b'*64,validation=replace(base.validation,compounded_excess_return=D('0.1234567892222')))
    args=dict(as_of=AS_OF,comparability_key=base.validation.comparability_key)
    ref=rank_candidates([low,high],**args)
    with localcontext() as ctx:
        ctx.prec=prec;ctx.rounding=rounding;ctx.capitals=0;ctx.Emin=-9;ctx.Emax=9;ctx.clear_flags()
        before=repr(ctx)
        again=rank_candidates([high,low],**args)
        assert again.ranked[0].candidate.specification_hash=='b'*64
        assert again.as_dict()==ref.as_dict()
        assert repr(ctx)==before,'ranking changed caller Decimal flags'


def test_ranking_does_not_trigger_callers_inexact_trap(case):
    s,h=case;c=candidate(s,h);c=replace(c,validation=replace(c.validation,compounded_excess_return=D('.123456789')))
    with localcontext() as ctx:
        ctx.prec=6;ctx.traps[Inexact]=True
        assert ranking(c).leader==c


def test_metric_hand_calculation_and_none_propagation(case):
    s,h=case;exp,ev=pairs(s,h)[0];source=[]
    for i,(total,bench,excess) in enumerate([('.1','.02','.08'),('-.1','.04','-.14')]):
        other=transient_experiment(exp,period_start=exp.period_start+timedelta(hours=6*i),period_end=exp.period_end+timedelta(hours=6*i),
            metrics={'total_return':total,'benchmark_return':bench,'excess_return':excess,'sharpe_ratio':None,'trades':2})
        source.append((other,ev))
    with localcontext() as ctx:
        ctx.prec=6;ctx.rounding=ROUND_CEILING;ctx.traps[Inexact]=True
        before=repr(ctx);a=aggregate_runs(source);assert repr(ctx)==before
    assert (a.compounded_total_return,a.compounded_benchmark_return,a.compounded_excess_return)==(D('-.01'),D('.0608'),D('-.0712'))
    assert (a.mean_excess_return,a.stdev_excess_return,a.sign_stability)==(D('-.03'),D('.11'),D('.5'))
    assert (a.first_half_excess_return,a.second_half_excess_return)==(D('.08'),D('-.14'))
    assert a.mean_sharpe_ratio is None and a.undefined_inputs['sharpe_ratio']==2


@pytest.mark.parametrize('status,severity,expected',[
    ('succeeded',None,'usable'),('partial',None,'imperfect'),('failed',None,'unusable'),
    ('succeeded','warning','imperfect'),('succeeded','rejected','unusable')])
def test_suitability_recorded_policy(case,status,severity,expected):
    s,h=case;add_collection_run(s,status=CollectionStatus(status))
    if severity:add_issue(s,severity=DataQualitySeverity(severity),open_time=PERIODS[1].start)
    out=judge_suitability(s,exchange=EXCHANGE,symbol=SYMBOL,timeframe=TIMEFRAME,window_start=PERIODS[1].start,window_end=PERIODS[1].end)
    assert out.judgement.value==expected
    assert not s.new and not s.dirty


def test_suitability_issue_at_exclusive_end_belongs_to_next_window(case):
    s,h=case;add_collection_run(s)
    add_issue(s,severity=DataQualitySeverity.REJECTED,open_time=PERIODS[1].end)
    out=judge_suitability(s,exchange=EXCHANGE,symbol=SYMBOL,timeframe=TIMEFRAME,window_start=PERIODS[1].start,window_end=PERIODS[1].end)
    assert out.judgement.value=='usable'


def test_suitability_window_not_covered_is_unusable(case):
    s,h=case;add_collection_run(s)
    out=judge_suitability(s,exchange=EXCHANGE,symbol=SYMBOL,timeframe=TIMEFRAME,window_start=START,window_end=START+timedelta(days=30))
    assert out.candles>0
    assert out.judgement.value=='unusable','a few hours of candles do not cover 30 days'


@pytest.mark.parametrize('mode',['complete','all_unlinked','partial_unlinked','missing_candle','missing_evaluation','missing_experiment'])
def test_provenance_completeness_matches_actual_links(case,mode):
    s,h=case;exp,ev=pairs(s,h)[0]
    if mode!='all_unlinked':linked(s)
    candle=s.scalars(select(OhlcvCandle).where(OhlcvCandle.open_time==exp.period_start)).one()
    if mode=='partial_unlinked':s.execute(update(OhlcvCandle).where(OhlcvCandle.id==candle.id).values(collection_run_id=None))
    if mode=='missing_candle':s.execute(delete(OhlcvCandle).where(OhlcvCandle.id==candle.id))
    s.commit();s.expire_all()
    kw={'evaluation_id':ev.evaluation_id}
    if mode=='missing_evaluation':kw={'evaluation_id':str(uuid.uuid4())}
    if mode=='missing_experiment':kw={'experiment_id':str(uuid.uuid4())}
    chain=resolve_provenance(s,**kw)
    assert chain.complete==(mode=='complete'),chain.as_dict()
    if mode!='complete':
        assert chain.missing
        with pytest.raises(IncompleteProvenanceError):payload(aggregate_runs(pairs(s,h)),provenance=[chain],require_complete_provenance=True)


def test_complete_provenance_must_cover_the_cited_aggregate(case):
    s,h=case;linked(s);dev=pairs(s,h,'development')[0]
    # Validation candles are explicitly unlinked; development remains complete.
    s.execute(update(OhlcvCandle).where(OhlcvCandle.open_time>=PERIODS[1].start).values(collection_run_id=None));s.commit()
    chain=resolve_provenance(s,evaluation_id=dev[1].evaluation_id);assert chain.complete
    with pytest.raises(IncompleteProvenanceError):
        persist_report(s,payload(aggregate_runs(pairs(s,h)),provenance=[chain],require_complete_provenance=True))


@pytest.mark.parametrize('mode',['metrics','citations','specification_hash','stale_count'])
def test_persisted_evidence_is_authoritative(case,mode):
    s,h=case;c=candidate(s,h)
    if mode=='stale_count':
        held_out(s,h);s.commit()
        row=decision(s,c)
        assert row.test_consultations==consultation_budget(s,h['specification_hash']).used
    elif mode=='metrics':
        forged=replace(c.validation,compounded_excess_return=D('999'))
        try:row=persist_report(s,payload(forged))
        except (ValueError,RuntimeError):return
        cited=pairs(s,h);actual=aggregate_runs(cited).as_dict()['statistics']['compounded_excess_return']
        assert row.payload['aggregates'][0]['statistics']['compounded_excess_return']==actual
    elif mode=='citations':
        p=payload(c.validation);wrong=pairs(s,h,'development')[0][0].experiment_id
        try:row=persist_report(s,p,cited_experiment_ids=[wrong])
        except (ValueError,RuntimeError):return
        assert row.cited_experiment_ids==row.payload['citations']['experiment_ids']
    else:
        try:row=decision(s,replace(c,specification_hash='e'*64))
        except (ValueError,RuntimeError,DBAPIError):return
        assert row.specification_hash==h['specification_hash']


def test_exclusions_cannot_omit_source_id_accounting(case):
    s,h=case;exp,ev=pairs(s,h)[0];other=transient_experiment(exp,status='invalid')
    a=aggregate_runs([(exp,ev),(other,ev)])
    assert a.excluded_count==1
    with pytest.raises(ExclusionAccountingError):
        replace(a,excluded_experiment_ids=(),exclusions=(replace(a.exclusions[0],experiment_ids=()),))


def test_canonical_report_timezone_and_null(case):
    s,h=case;a=aggregate_runs(pairs(s,h));p=payload(a)
    offset=AS_OF.astimezone(timezone(timedelta(hours=3)))
    other=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=offset,filters={},aggregates=[a])
    assert p.digest==other.digest and other.body['as_of'].endswith('+00:00')
    assert 'null' in canonical_json(p.body)


def test_mutated_report_payload_cannot_persist_float(case):
    s,h=case;p=payload(aggregate_runs(pairs(s,h)))
    p.body['aggregates'][0]['statistics']['compounded_excess_return']=0.25
    with pytest.raises(ReportError):persist_report(s,p)


@pytest.mark.parametrize('kind',['promoted','held','retired'])
@pytest.mark.parametrize('by,approver',[('system',None),('human',None),('human','qa-reviewer')])
def test_selection_decisions_and_optional_human_metadata(case,kind,by,approver):
    s,h=case;c=candidate(s,h)
    row=decision(s,c,decision=SelectionDecisionKind(kind),decided_by=DecidedBy(by),approver_id=approver,approved_at=AS_OF if approver else None)
    ident=row.id;s.commit();s.expunge_all();stored=s.get(SelectionDecision,ident)
    assert stored.report_id is None and stored.evidence['validation']['included_experiment_ids']==list(c.validation.included_experiment_ids)
    assert stored.candidates_compared==1 and stored.test_consultations==0
    assert stored.as_of==AS_OF and stored.decided_by==by and stored.approver_id==approver


@pytest.mark.parametrize('table,operation',[('report','update'),('report','delete'),('decision','update'),('decision','delete')])
def test_append_only_orm_both_engines(case,table,operation):
    s,h=case;c=candidate(s,h);row=persist_report(s,payload(c.validation)) if table=='report' else decision(s,c)
    s.commit()
    with pytest.raises((ValueError,RuntimeError)):
        if operation=='delete':s.delete(row)
        elif table=='report':row.report_hash='0'*64
        else:row.reason_code='edited'
        s.flush()
    s.rollback()


@pytest.mark.parametrize('path,expected',[
    ('/research/experiments?limit=0',422),('/research/experiments?limit=501',422),
    ('/research/evaluations?hypothesis_id=not-a-uuid',200),
    ('/research/reports/not-a-uuid',404),('/research/provenance?evaluation_id=not-a-uuid',200),
    ('/research/aggregates?specification_hash=none&split_role=test',422),
    ('/research/aggregates?specification_hash=none',409)])
def test_read_api_input_contract(case,path,expected):
    s,h=case;app=create_app(Settings(_env_file=None));app.dependency_overrides[get_db]=lambda:s
    client=TestClient(app);resp=client.get(path)
    assert resp.status_code==expected,resp.text
    schema=client.get('/openapi.json').json()['paths']
    assert all(set(methods)=={'get'} for route,methods in schema.items() if route.startswith('/research/'))
    assert client.get('/info').json()['dry_run_only'] is True
    assert client.post('/research/experiments',json={}).status_code==405


def test_api_does_not_silently_drop_invalid_evaluation_without_experiment(case):
    s,h=case;ev=pairs(s,h)[0][1]
    s.add(clone_eval(ev,verdict='invalid_data',experiment_id=None,experiment_row_id=None));s.commit()
    app=create_app(Settings(_env_file=None));app.dependency_overrides[get_db]=lambda:s
    resp=TestClient(app).get('/research/aggregates',params={'specification_hash':h['specification_hash']})
    assert resp.status_code in (200,409)
    if resp.status_code==200:
        body=resp.json()
        assert body['accounting']['candidate_count']==2,body
        assert body['accounting']['excluded_count']==1


def test_api_unusable_data_is_an_accounted_exclusion(case):
    s,h=case;add_collection_run(s,status=CollectionStatus.FAILED);s.commit()
    app=create_app(Settings(_env_file=None));app.dependency_overrides[get_db]=lambda:s
    resp=TestClient(app).get('/research/aggregates',params={'specification_hash':h['specification_hash']})
    assert resp.status_code in (200,409)
    if resp.status_code==200:
        body=resp.json();assert body['accounting']['included_count']==0,body
        assert body['accounting']['excluded_count']==1
