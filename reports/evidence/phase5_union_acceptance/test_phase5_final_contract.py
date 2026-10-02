"""Independent final-contract probes; all evidence is synthetic and DBs disposable."""
import copy
from dataclasses import replace
from datetime import timedelta
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_phase3_review import db
from test_phase5_independent import case,candidate,ranking,linked,pairs,payload,held_out,decision
from test_phase5_soft_spots import judge
from test_phase5_trusted_edges import REFUSALS
from test_phase5_reconstruction_boundary import nothing_written
from app.config import Settings
from app.database.models import AnalysisReport,SelectionDecision,ReportKind,DataQualitySeverity
from app.evaluation.report import build_payload,persist_report,canonical_json,report_hash,verify_report,trusted_code_version
from app.evaluation.selection import consultation_budget,TestBudgetExceeded as BudgetError
from app.evaluation.trusted import reconstruct_report
from app.tracking.provenance import resolve_provenance
from tests.phase5_helpers import AS_OF,add_issue

@pytest.mark.parametrize('start_delta,end_delta',[(1,0),(0,-1),(-1,0),(0,1),(1,1)])
def test_exact_window_on_both_engines(case,start_delta,end_delta):
 s,h=case;linked(s);c=candidate(s,h);ex,_=pairs(s,h)[0]
 full=judge(s,ex.period_start,ex.period_end)
 p=payload(c.validation,suitability=[full]);p.body['suitability']=[judge(s,ex.period_start+timedelta(hours=start_delta),ex.period_end+timedelta(hours=end_delta)).as_dict()]
 try:row=persist_report(s,p)
 except REFUSALS:nothing_written(s);return
 assert row.payload['suitability']==[full.as_dict()]

@pytest.mark.parametrize('severity',[DataQualitySeverity.WARNING,DataQualitySeverity.REJECTED])
@pytest.mark.parametrize('boundary',['first','last','outside_start','outside_end'])
def test_boundary_issues_belong_only_to_exact_run(case,severity,boundary):
 s,h=case;linked(s);c=candidate(s,h);ex,_=pairs(s,h)[0]
 times={'first':ex.period_start,'last':ex.period_end-timedelta(hours=1),'outside_start':ex.period_start-timedelta(hours=1),'outside_end':ex.period_end}
 add_issue(s,severity=severity,open_time=times[boundary]);s.commit()
 full=judge(s,ex.period_start,ex.period_end)
 expected='usable' if boundary.startswith('outside') else 'imperfect' if severity==DataQualitySeverity.WARNING else 'unusable'
 assert full.judgement.value==expected
 row=persist_report(s,payload(c.validation,suitability=[full]));s.commit()
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==row.report_id));assert verify_report(saved);assert saved.payload['suitability']==[full.as_dict()]

@pytest.mark.parametrize('door',['builder','argument','body'])
def test_code_version_is_derived_at_each_door(case,door,monkeypatch):
 s,h=case;c=candidate(s,h);monkeypatch.setenv('ATLAS_CODE_VERSION','QA_TRUSTED_RUNTIME_BUILD')
 p=payload(c.validation,code_version='QA_SPOOF_BUILD' if door=='builder' else None)
 if door=='body':p.body['versions']['code_version']='QA_SPOOF_BODY'
 row=persist_report(s,p,code_version='QA_SPOOF_COLUMN' if door=='argument' else None);s.commit()
 assert trusted_code_version()=='QA_TRUSTED_RUNTIME_BUILD'
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==row.report_id))
  assert saved.code_version==saved.payload['versions']['code_version']=='QA_TRUSTED_RUNTIME_BUILD';assert verify_report(saved);assert 'QA_SPOOF' not in canonical_json(saved.payload)

@pytest.mark.parametrize('used',[0,1])
def test_test_consultations_retains_integer_json(case,used):
 s,h=case
 if used:held_out(s,h);s.commit()
 c=candidate(s,h);p=payload(c.validation,ranking=ranking(c));trusted=copy.deepcopy(p.body)
 entry=p.body['ranking']['ranked'][0];assert type(entry['test_consultations']) is int and entry['test_consultations']==used
 entry['test_consultations']=bool(used)
 try:row=persist_report(s,p)
 except REFUSALS:nothing_written(s);return
 s.commit()
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==row.report_id))
  assert type(saved.payload['ranking']['ranked'][0]['test_consultations']) is int
  assert canonical_json(saved.payload)==canonical_json(trusted) and saved.report_hash==report_hash(trusted)

@pytest.mark.parametrize('used',[0,1])
def test_decision_consultation_mutation_is_rebound(case,used):
 s,h=case
 if used:held_out(s,h);s.commit()
 c=candidate(s,h);row=decision(s,replace(c,test_consultations=bool(used)));s.commit()
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(SelectionDecision).where(SelectionDecision.decision_id==row.decision_id));assert type(saved.test_consultations) is int and saved.test_consultations==used

@pytest.mark.parametrize('shape',['validation_plus_test','provenance_only'])
@pytest.mark.parametrize('citation_mode',['builder','complete_union'])
def test_valid_provenance_report_can_persist_complete_trusted_union(case,shape,citation_mode):
 s,h=case;held_out(s,h);s.commit();linked(s);c=candidate(s,h)
 ex,val=pairs(s,h)[0];tx,test=pairs(s,h,'test')[0]
 chains=[resolve_provenance(s,evaluation_id=e.evaluation_id) for e in (val,test)]
 assert all(x.complete for x in chains)
 p=build_payload(kind=ReportKind.PROVENANCE if shape=='provenance_only' else ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={},aggregates=[] if shape=='provenance_only' else [c.validation],provenance=chains,require_complete_provenance=True)
 expected_ex=sorted([ex.experiment_id,tx.experiment_id]);expected_ev=sorted([val.evaluation_id,test.evaluation_id])
 trusted=reconstruct_report(s,p.body)
 assert trusted.citations['experiment_ids']==expected_ex and trusted.citations['evaluation_ids']==expected_ev
 assert 'test' in trusted.evidence.roles and h['specification_hash'] in trusted.evidence.specification_hashes
 assert trusted.latest_evidence_at==test.period_end
 if citation_mode=='complete_union':p.body['citations'].update(experiment_ids=expected_ex,evaluation_ids=expected_ev)
 settings=Settings(_env_file=None,max_test_consultations_per_specification=100)
 assert not consultation_budget(s,h['specification_hash'],settings=settings).exhausted
 row=persist_report(s,p,settings=settings);s.commit()
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==row.report_id))
  assert saved.cited_experiment_ids==saved.payload['citations']['experiment_ids']==expected_ex
  assert saved.cited_evaluation_ids==saved.payload['citations']['evaluation_ids']==expected_ev
  assert verify_report(saved)

def test_complete_provenance_with_all_sources_in_aggregates_is_valid(case):
 from app.evaluation.aggregate import aggregate_runs
 s,h=case;held_out(s,h);s.commit();linked(s)
 rows=[pairs(s,h)[0],pairs(s,h,'test')[0]]
 chains=[resolve_provenance(s,evaluation_id=ev.evaluation_id) for ex,ev in rows]
 p=build_payload(kind=ReportKind.PROVENANCE,as_of=AS_OF,filters={},aggregates=[aggregate_runs([pair]) for pair in rows],provenance=chains,require_complete_provenance=True)
 row=persist_report(s,p,settings=Settings(_env_file=None,max_test_consultations_per_specification=100));s.commit();assert verify_report(row)
 assert len(row.cited_evaluation_ids)==2

def test_standalone_suitability_still_accepts_arbitrary_windows(case):
 s,h=case;ex,_=pairs(s,h)[0]
 for start,end in [(ex.period_start+timedelta(hours=1),ex.period_end),(ex.period_start-timedelta(days=5),ex.period_end),(ex.period_start+timedelta(days=30),ex.period_end+timedelta(days=31))]:
  result=judge(s,start,end);assert result.judgement.value in ('usable','imperfect','unusable')
