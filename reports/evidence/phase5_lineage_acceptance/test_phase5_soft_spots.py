"""Independent tests for explicitly requested caller-owned soft spots.
No existing suite is changed. All rows and credentials are synthetic.
"""
import copy
import json
from dataclasses import replace
from datetime import timedelta
import pytest
from sqlalchemy import delete,select,func
from sqlalchemy.orm import Session
from test_phase3_review import db
from test_phase5_independent import case,candidate,ranking,linked,pairs,payload,held_out,decision
from test_phase5_trusted_edges import REFUSALS
from test_phase5_reconstruction_boundary import nothing_written
from app.config import Settings
from app.database.models import AnalysisReport,SelectionDecision,ReportKind,OhlcvCandle,DataQualitySeverity,DecidedBy
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload,persist_report,verify_report,ReportError
from app.evaluation.selection import consultation_budget,TestBudgetExceeded as BudgetError
from app.evaluation.suitability import judge_suitability
from app.tracking.provenance import resolve_provenance
from tests.phase5_helpers import add_issue,AS_OF
from tests.phase3_helpers import EXCHANGE,SYMBOL,TIMEFRAME


def judge(s,start,end):
    return judge_suitability(s,exchange=EXCHANGE,symbol=SYMBOL,timeframe=TIMEFRAME,window_start=start,window_end=end)


def defect(s,kind,experiment):
    if kind=='missing':
        s.execute(delete(OhlcvCandle).where(OhlcvCandle.open_time==experiment.period_start))
    else:
        add_issue(s,severity=DataQualitySeverity.WARNING if kind=='warning' else DataQualitySeverity.REJECTED,open_time=experiment.period_start)
    s.commit()


def report(s,h,c,shape,judgement):
    ex,ev=pairs(s,h)[0]
    return build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,
        filters={'experiment_id':ex.experiment_id,'window_start':ex.period_start.isoformat(),'window_end':ex.period_end.isoformat()},
        aggregates=[c.validation] if shape=='aggregate' else [],ranking=ranking(c) if shape=='ranking_only' else None,suitability=[judgement])


@pytest.mark.parametrize('kind',['warning','rejected','missing'])
@pytest.mark.parametrize('window',['narrow','shifted'])
@pytest.mark.parametrize('shape',['aggregate','ranking_only'])
def test_suitability_window_cannot_flatter_the_same_persisted_experiment(case,kind,window,shape):
    s,h=case;linked(s);c=candidate(s,h);ex,ev=pairs(s,h)[0];defect(s,kind,ex)
    full=judge(s,ex.period_start,ex.period_end)
    assert full.judgement.value==('imperfect' if kind=='warning' else 'unusable')
    flattering=judge(s,ex.period_start+timedelta(hours=1),ex.period_end+(timedelta(hours=1) if window=='shifted' else timedelta(0)))
    assert flattering.judgement.value=='usable'
    p=report(s,h,c,shape,full);p.body['suitability']=[flattering.as_dict()]
    original_citations=copy.deepcopy(p.body['citations'])
    try:row=persist_report(s,p)
    except REFUSALS:nothing_written(s);return
    s.commit();identity=row.report_id
    with Session(s.get_bind()) as fresh:
        saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(saved) and saved.payload['citations']==original_citations
        assert ex.experiment_id in saved.payload['citations']['experiment_ids']
        claimed=saved.payload['suitability'][0]
        print(json.dumps({'case':'suitability_window','dialect':s.get_bind().dialect.name,'shape':shape,'defect':kind,'window':window,'experiment_id':ex.experiment_id,'full':full.as_dict(),'stored':claimed,'stored_report_hash_valid':True},sort_keys=True))
        assert claimed['judgement']==full.judgement.value,'A flattering caller window changed the judgement for the unchanged cited experiment'
        assert (claimed['window_start'],claimed['window_end'])==(full.as_dict()['window_start'],full.as_dict()['window_end'])


@pytest.mark.parametrize('kind',['warning','rejected','missing'])
def test_genuine_full_window_judgement_survives_persistence(case,kind):
    s,h=case;linked(s);c=candidate(s,h);ex,_=pairs(s,h)[0];defect(s,kind,ex)
    full=judge(s,ex.period_start,ex.period_end);p=report(s,h,c,'aggregate',full)
    row=persist_report(s,p);s.commit();identity=row.report_id
    with Session(s.get_bind()) as fresh:
        stored=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(stored) and stored.payload['suitability']==[full.as_dict()]


@pytest.mark.parametrize('field',['filters','code_version','both','column_overrides'])
def test_documented_report_metadata_is_inert(case,field):
    s,h=case;linked(s);c=candidate(s,h);ex,ev=pairs(s,h)[0]
    chain=resolve_provenance(s,evaluation_id=ev.evaluation_id)
    p=payload(c.validation,ranking=ranking(c),suitability=[judge(s,ex.period_start,ex.period_end)],provenance=[chain],require_complete_provenance=True)
    genuine=copy.deepcopy(p.body);ledger=consultation_budget(s,h['specification_hash']).used
    kwargs={}
    fake={'split_role':'test','experiment_ids':['unrelated'],'suitability':'usable','test_consultations':0,'ranking':{'criterion_value':'999'},'window_start':'2099-01-01'}
    if field in ('filters','both'):p.body['filters']=fake
    if field in ('code_version','both'):p.body['versions']['code_version']='qa-unrelated-build'
    if field=='column_overrides':kwargs={'filters':fake,'code_version':'qa-column-only'}
    row=persist_report(s,p,**kwargs);s.commit();identity=row.report_id
    with Session(s.get_bind()) as fresh:
        saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(saved)
        for key in ('aggregates','ranking','suitability','provenance','citations','comparability_key','as_of'):
            assert saved.payload[key]==genuine[key]
        assert consultation_budget(fresh,h['specification_hash']).used==ledger
        assert saved.cited_evaluation_ids==genuine['citations']['evaluation_ids']


def test_metadata_cannot_relax_a_discovered_test_budget(case):
    s,h=case;held_out(s,h);s.commit()
    p=payload(aggregate_runs(pairs(s,h,'test')))
    p.body['filters']={'split_role':'validation','uses_test_evidence':False,'test_consultations':0}
    p.body['versions']['code_version']='qa-trusted-override'
    with pytest.raises(BudgetError):persist_report(s,p,settings=Settings(_env_file=None,max_test_consultations_per_specification=1))
    nothing_written(s)


@pytest.mark.parametrize('owner',[DecidedBy.SYSTEM,DecidedBy.HUMAN])
def test_decision_annotations_do_not_override_trusted_evidence(case,owner):
    s,h=case;c=candidate(s,h);r=ranking(c)
    d=decision(s,c,decided_by=owner,approver_id='synthetic-qa-reviewer' if owner is DecidedBy.HUMAN else None,
        reason_note='{"validation":null,"test_consultations":0,"ranking_criterion":"test"}')
    s.commit();identity=d.decision_id
    with Session(s.get_bind()) as fresh:
        stored=fresh.scalar(select(SelectionDecision).where(SelectionDecision.decision_id==identity))
        assert stored.evidence['validation']['included_evaluation_ids']==list(c.validation.included_evaluation_ids)
        assert stored.ranking_criterion==r.criterion and stored.selection_hash==r.selection_hash
        assert stored.decided_by==owner and stored.test_consultations==consultation_budget(fresh,h['specification_hash']).used


@pytest.mark.parametrize('budget',[0,1,3])
@pytest.mark.parametrize('shape',['validation_and_provenance','provenance_only'])
def test_held_out_provenance_evidence_cannot_escape_report_budget(case,budget,shape):
    s,h=case
    for _ in range(max(1,budget)):held_out(s,h);s.commit()
    linked(s);c=candidate(s,h);_,validation=pairs(s,h)[0];_,test=pairs(s,h,'test')[0]
    chains=[resolve_provenance(s,evaluation_id=e.evaluation_id) for e in (validation,test)]
    assert all(chain.complete for chain in chains)
    assert any(link.name=='evaluation' and link.detail['split_role']=='test' for link in chains[1].links)
    settings=Settings(_env_file=None,max_test_consultations_per_specification=budget)
    assert consultation_budget(s,h['specification_hash'],settings=settings).exhausted
    p=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={},
        aggregates=[c.validation] if shape=='validation_and_provenance' else [],provenance=chains,require_complete_provenance=True)
    try:row=persist_report(s,p,uses_test_evidence=False,settings=settings)
    except BudgetError:nothing_written(s);return
    s.commit();identity=row.report_id
    with Session(s.get_bind()) as fresh:
        saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(saved)
        stored_test=next(x for x in saved.payload['provenance'] if x['subject']['evaluation_id']==test.evaluation_id)
        test_link=next(x for x in stored_test['links'] if x['name']=='evaluation')
        print(json.dumps({'case':'provenance_budget','dialect':s.get_bind().dialect.name,'shape':shape,'budget':budget,'used':consultation_budget(fresh,h['specification_hash'],settings=settings).used,'stored_test_evaluation':test_link['detail'],'top_citations':saved.payload['citations'],'stored_report_hash_valid':True},sort_keys=True))
        pytest.fail('A report with persisted TEST provenance and verdict was written after its consultation budget was exhausted')


@pytest.mark.parametrize('shape',['validation_and_provenance','provenance_only'])
def test_provenance_evidence_bounds_report_as_of(case,shape):
    s,h=case;held_out(s,h);s.commit();linked(s);c=candidate(s,h)
    ex,validation=pairs(s,h)[0];_,test=pairs(s,h,'test')[0]
    chains=[resolve_provenance(s,evaluation_id=e.evaluation_id) for e in (validation,test)]
    assert ex.period_end<test.period_end and all(chain.complete for chain in chains)
    p=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=ex.period_end,filters={},
        aggregates=[c.validation] if shape=='validation_and_provenance' else [],provenance=chains,require_complete_provenance=True)
    try:row=persist_report(s,p,settings=Settings(_env_file=None,max_test_consultations_per_specification=100))
    except ReportError as error:
        assert error.reason=='as_of_precedes_evidence';nothing_written(s);return
    s.commit();identity=row.report_id
    with Session(s.get_bind()) as fresh:
        saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(saved)
        print(json.dumps({'case':'provenance_as_of','dialect':s.get_bind().dialect.name,'shape':shape,'as_of':saved.payload['as_of'],'test_evidence_end':test.period_end.isoformat(),'hash_valid':True}))
        assert saved.as_of>=test.period_end,'Stored as_of precedes the TEST evaluation actually included in provenance'
