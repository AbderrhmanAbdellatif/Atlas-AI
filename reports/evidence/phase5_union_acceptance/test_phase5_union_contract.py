"""Independent tests of the final one-union contract, never existing user DBs."""
import copy
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
import pytest
from sqlalchemy import select,update,func
from sqlalchemy.orm import Session
from test_phase3_review import db
from test_phase5_independent import case,candidate,ranking,linked,pairs,payload,held_out
from test_phase5_soft_spots import judge
from app.config import Settings
from app.database.models import AnalysisReport,OhlcvCandle,ReportKind
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload,persist_report,canonical_json,report_hash,verify_report,ReportError
from app.evaluation.selection import consultation_budget,TestBudgetExceeded as BudgetError
from app.evaluation.trusted import reconstruct_report
from app.tracking.provenance import resolve_provenance
from tests.phase5_helpers import AS_OF,add_collection_run

GENEROUS=Settings(_env_file=None,max_test_consultations_per_specification=100)

def sources(s,h):
 held_out(s,h);s.commit();first=linked(s);second=add_collection_run(s)
 val=pairs(s,h)[0];test=pairs(s,h,'test')[0]
 s.execute(update(OhlcvCandle).where(OhlcvCandle.open_time>=test[0].period_start,OhlcvCandle.open_time<test[0].period_end).values(collection_run_id=second.id));s.commit()
 chains=[resolve_provenance(s,evaluation_id=pair[1].evaluation_id) for pair in (val,test)]
 assert all(c.complete for c in chains)
 return [val,test],chains,sorted([first.id,second.id])

def make_report(rows,chains,kind='mixed',**kw):
 return build_payload(kind=ReportKind.PROVENANCE if kind=='only' else ReportKind.WALK_FORWARD_SUMMARY,as_of=kw.pop('as_of',AS_OF),filters={},aggregates=[] if kind=='only' else [aggregate_runs([rows[0]])],provenance=chains,require_complete_provenance=True,**kw)

@pytest.mark.parametrize('kind',['mixed','only'])
def test_p5c01_fresh_session_contains_complete_five_list_union(case,kind):
 s,h=case;rows,chains,run_ids=sources(s,h);p=make_report(rows,chains,kind)
 trusted=reconstruct_report(s,p.body);assert 'test' in trusted.evidence.roles
 assert trusted.evidence.specification_hashes==frozenset([h['specification_hash']])
 assert trusted.latest_evidence_at==rows[-1][1].period_end
 row=persist_report(s,p,settings=GENEROUS);s.commit();identity=row.report_id
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity));c=saved.payload['citations']
  assert c['experiment_ids']==saved.cited_experiment_ids==sorted(x.experiment_id for x,e in rows)
  assert c['evaluation_ids']==saved.cited_evaluation_ids==sorted(e.evaluation_id for x,e in rows)
  assert c['config_hashes']==sorted(set(x.config_hash for x,e in rows))
  assert c['dataset_fingerprints']==sorted(set(x.dataset_fingerprint for x,e in rows))
  assert c['collection_run_ids']==run_ids
  assert consultation_budget(fresh,h['specification_hash'],settings=GENEROUS).used==1
  rebuilt=reconstruct_report(fresh,saved.payload)
  assert canonical_json(saved.payload)==canonical_json(rebuilt.body)
  assert saved.report_hash==report_hash(rebuilt.body) and verify_report(saved)

@pytest.mark.parametrize('kind',['mixed','only'])
@pytest.mark.parametrize('guard',['budget','as_of'])
def test_same_full_union_keeps_budget_and_as_of_guards(case,kind,guard):
 s,h=case;rows,chains,_=sources(s,h)
 p=make_report(rows,chains,kind,as_of=rows[0][0].period_end if guard=='as_of' else AS_OF)
 if guard=='budget':
  with pytest.raises(BudgetError):persist_report(s,p,settings=Settings(_env_file=None,max_test_consultations_per_specification=1))
 else:
  with pytest.raises(ReportError) as exc:persist_report(s,p,settings=GENEROUS)
  assert exc.value.reason=='as_of_precedes_evidence'
 assert s.scalar(select(func.count()).select_from(AnalysisReport))==0

@pytest.mark.parametrize('variation',['aggregates','suitability','provenance','duplicate_chains','transport_ids','transport_all'])
def test_order_changes_preserve_full_canonical_report(case,variation):
 s,h=case;rows,chains,_=sources(s,h)
 aggregates=[aggregate_runs([r]) for r in rows];suitability=[judge(s,x.period_start,x.period_end) for x,e in rows]
 def build(a,j,p):return build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={},aggregates=a,suitability=j,provenance=p,require_complete_provenance=True)
 baseline=build(aggregates,suitability,chains);trusted=reconstruct_report(s,baseline.body).body
 a=list(reversed(aggregates)) if variation=='aggregates' else aggregates
 j=list(reversed(suitability)) if variation=='suitability' else suitability
 p=list(reversed(chains)) if variation=='provenance' else chains+chains if variation=='duplicate_chains' else chains
 changed=build(a,j,p)
 if variation.startswith('transport'):
  keys=['experiment_ids','evaluation_ids'] if variation=='transport_ids' else list(changed.body['citations'])
  for key in keys:changed.body['citations'][key]=list(reversed(changed.body['citations'][key]))
 else:assert canonical_json(changed.body)==canonical_json(baseline.body)
 row=persist_report(s,changed,settings=GENEROUS);s.commit()
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==row.report_id))
  assert canonical_json(saved.payload)==canonical_json(trusted)
  assert saved.report_hash==report_hash(trusted) and verify_report(saved)
  for values in saved.payload['citations'].values():assert values==sorted(set(values))
  assert len(saved.payload['provenance'])==2

@pytest.mark.parametrize('with_chain',[False,True])
def test_reverse_discovered_evaluations_have_identical_body_and_column_union(case,with_chain):
 s,h=case;linked(s);ex,ev=pairs(s,h)[0]
 p=payload(aggregate_runs([(ex,None)]),provenance=[resolve_provenance(s,experiment_id=ex.experiment_id)] if with_chain else [])
 trusted=reconstruct_report(s,p.body)
 assert ev.evaluation_id in [e.evaluation_id for e in trusted.evidence.evaluations]
 row=persist_report(s,p);s.commit()
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==row.report_id))
  print('UNION_WITNESS',json.dumps({'dialect':s.get_bind().dialect.name,'column':saved.cited_evaluation_ids,'body':saved.payload['citations']['evaluation_ids'],'trusted_ids':trusted.citations['evaluation_ids'],'guard_evidence':[e.evaluation_id for e in trusted.evidence.evaluations]}))
  assert saved.cited_evaluation_ids==saved.payload['citations']['evaluation_ids']==[ev.evaluation_id]
  assert verify_report(saved)

@pytest.mark.parametrize('field',['config_hashes','dataset_fingerprints'])
def test_ranking_only_report_cites_evidence_configuration_and_dataset(case,field):
 s,h=case;linked(s);c=candidate(s,h);ex,ev=pairs(s,h)[0]
 p=build_payload(kind=ReportKind.SELECTION_RANKING,as_of=AS_OF,filters={},ranking=ranking(c))
 row=persist_report(s,p);s.commit()
 with Session(s.get_bind()) as fresh:
  saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==row.report_id))
  expected=ex.config_hash if field=='config_hashes' else ex.dataset_fingerprint
  print('RANKING_CITATIONS',json.dumps({'field':field,'expected':expected,'actual':saved.payload['citations'][field]}))
  assert expected in saved.payload['citations'][field]
  assert verify_report(saved)

@pytest.mark.parametrize('mode',['set_after_import','replace_stamp','remove_stamp'])
def test_runtime_stamp_never_falls_back_to_a_stale_cached_environment(mode):
 script="""import os,json,subprocess
from app.backtest.repository import code_version
from app.evaluation.report import trusted_code_version
mode=MODE
os.environ.pop('ATLAS_CODE_VERSION',None)
if mode=='set_after_import':
 code_version();os.environ['ATLAS_CODE_VERSION']='QA_CURRENT_BUILD'
else:
 os.environ['ATLAS_CODE_VERSION']='QA_OLD_BUILD';assert code_version()=='QA_OLD_BUILD'
 if mode=='replace_stamp':os.environ['ATLAS_CODE_VERSION']='QA_CURRENT_BUILD'
 else:os.environ.pop('ATLAS_CODE_VERSION')
expected='QA_CURRENT_BUILD'
if mode=='remove_stamp':
 try:
  p=subprocess.run(['git','rev-parse','HEAD'],capture_output=True,text=True,check=False);expected=p.stdout.strip()[:64] or None if p.returncode==0 else None
 except OSError:expected=None
actual=trusted_code_version();print(json.dumps({'mode':mode,'expected':expected,'actual':actual}))
assert actual==expected
""".replace('MODE',repr(mode))
 child=subprocess.run([sys.executable,'-c',script],capture_output=True,text=True,cwd=Path.cwd(),env=os.environ.copy())
 assert child.returncode==0,child.stdout+child.stderr
