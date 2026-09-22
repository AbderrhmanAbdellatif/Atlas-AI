"""Independent final-union and documented section-scoped provenance probes."""
import copy
import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select,update,func
from sqlalchemy.orm import Session
from test_phase3_review import db
from test_phase5_independent import case,pairs,candidate,ranking,linked,held_out,clone_eval
from app.config import Settings
from app.database.models import AnalysisReport,Experiment,HypothesisEvaluation,OhlcvCandle,ReportKind
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload,persist_report,canonical_json,report_hash,verify_report,ReportError,IncompleteProvenanceError
from app.evaluation.selection import consultation_budget,TestBudgetExceeded as BudgetError
from app.evaluation.trusted import reconstruct_report,TrustedEvidenceError
from app.research.service import evaluate_specification,submit_specification
from app.tracking.provenance import resolve_provenance
from tests.phase5_helpers import CONFIG,AS_OF,add_collection_run
from tests.phase3_helpers import EXCHANGE,NOW
from tests.phase4_helpers import threshold_payload

GENEROUS=Settings(_env_file=None,max_test_consultations_per_specification=100)
KEYS=['experiment_ids','evaluation_ids','config_hashes','dataset_fingerprints','collection_run_ids']

def fresh(s,row):
    identity=row.report_id;s.commit()
    with Session(s.get_bind()) as other:
        saved=other.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(saved)
        assert saved.cited_experiment_ids==saved.payload['citations']['experiment_ids']
        assert saved.cited_evaluation_ids==saved.payload['citations']['evaluation_ids']
        return copy.deepcopy(saved.payload),saved.report_hash

@pytest.mark.parametrize('field',KEYS)
def test_ranking_only_complete_five_lists_from_persisted_rows(case,field):
    s,h=case;run=linked(s);ex,ev=pairs(s,h)[0]
    p=build_payload(kind=ReportKind.SELECTION_RANKING,as_of=AS_OF,filters={},ranking=ranking(candidate(s,h)))
    trusted=reconstruct_report(s,p.body)
    assert trusted.evidence.specification_hashes==frozenset([h['specification_hash']])
    assert trusted.evidence.roles==frozenset(['validation'])
    assert trusted.latest_evidence_at==ev.period_end
    assert not p.body['aggregates'] and not p.body['provenance']
    saved,_=fresh(s,persist_report(s,p))
    expected=dict(experiment_ids=[ex.experiment_id],evaluation_ids=[ev.evaluation_id],config_hashes=[ex.config_hash],dataset_fingerprints=[ex.dataset_fingerprint],collection_run_ids=[run.id])
    assert resolve_provenance(s,evaluation_id=ev.evaluation_id).complete
    print('RANKING_FIVE',json.dumps({'dialect':s.get_bind().dialect.name,'field':field,'expected':expected[field],'actual':saved['citations'][field]}))
    assert saved['citations'][field]==expected[field]

def three_sources(s,h):
    rows=[];chains=[]
    for n,role in enumerate(['development','validation','test']):
        result=evaluate_specification(s,draft=h['draft'],stored_hypothesis=h['hypothesis'],stored_specification=h['proposal'].stored,split_role=role,exchange=EXCHANGE,config=replace(CONFIG,fee_bps=Decimal(11+n)),now=NOW)
        s.commit()
        ex=s.scalar(select(Experiment).where(Experiment.experiment_id==result.experiment_id))
        ev=s.scalar(select(HypothesisEvaluation).where(HypothesisEvaluation.evaluation_id==result.evaluation_id))
        run=add_collection_run(s)
        s.execute(update(OhlcvCandle).where(OhlcvCandle.open_time>=ex.period_start,OhlcvCandle.open_time<ex.period_end).values(collection_run_id=run.id));s.commit()
        rows.append((ex,ev));chains.append(resolve_provenance(s,evaluation_id=ev.evaluation_id))
    assert all(c.complete for c in chains)
    p=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={},aggregates=[aggregate_runs([r]) for r in rows],provenance=chains,require_complete_provenance=True)
    trusted=reconstruct_report(s,p.body)
    assert all(len(trusted.citations[k])==3 for k in KEYS)
    return p,trusted

@pytest.mark.parametrize('field',KEYS)
@pytest.mark.parametrize('variation',['original','reverse','rotate','duplicates'])
def test_each_transport_list_is_a_set_without_changing_report_identity(case,field,variation):
    s,h=case;p,trusted=three_sources(s,h)
    values=list(trusted.citations[field])
    p.body['citations']=copy.deepcopy(trusted.citations)
    p.body['citations'][field]=values if variation=='original' else list(reversed(values)) if variation=='reverse' else values[1:]+values[:1] if variation=='rotate' else values+list(reversed(values))
    saved,digest=fresh(s,persist_report(s,p,settings=GENEROUS))
    assert canonical_json(saved)==canonical_json(trusted.body)
    assert digest==report_hash(trusted.body)
    for k in KEYS:assert saved['citations'][k]==sorted(set(trusted.citations[k]))
    assert all(type(x) is int for x in saved['citations']['collection_run_ids'])

@pytest.mark.parametrize('field',KEYS)
def test_extra_untrusted_value_is_refused_for_each_citation_list(case,field):
    s,h=case;p,trusted=three_sources(s,h)
    p.body['citations']=copy.deepcopy(trusted.citations)
    p.body['citations'][field].append(999999999 if field=='collection_run_ids' else 'untrusted-QA-citation')
    with pytest.raises(TrustedEvidenceError) as err:persist_report(s,p,settings=GENEROUS)
    assert err.value.reason=='citations_disagree'
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0

def experiment_chain_report(s,ex,as_of=AS_OF):
    chain=resolve_provenance(s,experiment_id=ex.experiment_id);assert chain.complete
    return build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=as_of,filters={},aggregates=[aggregate_runs([(ex,None)])],provenance=[chain],require_complete_provenance=True)

@pytest.mark.parametrize('role',['validation','test'])
def test_section_scope_is_distinct_from_reverse_discovered_guard_evidence(case,role):
    s,h=case
    if role=='test':held_out(s,h);s.commit()
    linked(s);ex,ev=pairs(s,h,role)[0];p=experiment_chain_report(s,ex)
    trusted=reconstruct_report(s,p.body)
    assert trusted.provenance_scope==((ex.experiment_id,),())
    assert ev.evaluation_id in trusted.citations['evaluation_ids']
    assert role in trusted.evidence.roles
    saved,_=fresh(s,persist_report(s,p,settings=GENEROUS))
    subjects=[chain['subject'] for chain in saved['provenance']]
    assert all(chain['complete'] for chain in saved['provenance'])
    assert all(not subject.get('evaluation_id') for subject in subjects)
    assert ev.evaluation_id in saved['citations']['evaluation_ids']
    assert consultation_budget(s,h['specification_hash'],settings=GENEROUS).used==(1 if role=='test' else 0)
    print('COVERAGE_SCOPE',json.dumps({'role':role,'scope':trusted.provenance_scope,'chain_subjects':subjects,'final_citations':saved['citations'],'explicit_scope_field_in_payload':'provenance_scope' in saved}))

@pytest.mark.parametrize('mode',['permitted','budget','early_as_of'])
def test_reverse_discovered_test_row_with_later_end_still_binds_guards(case,mode):
    s,h=case;linked(s);ex,ev=pairs(s,h)[0]
    # Adversarial persisted row, not claimed to be emitted by the Phase 4 service.
    later=clone_eval(ev,split_role='test',period_end=AS_OF+timedelta(hours=1));s.add(later);s.commit()
    p=experiment_chain_report(s,ex,as_of=AS_OF if mode=='early_as_of' else AS_OF+timedelta(hours=2))
    trusted=reconstruct_report(s,p.body)
    assert trusted.provenance_scope==((ex.experiment_id,),())
    assert 'test' in trusted.evidence.roles and trusted.latest_evidence_at==later.period_end
    assert later.evaluation_id in trusted.citations['evaluation_ids']
    assert consultation_budget(s,h['specification_hash'],settings=GENEROUS).used==1
    if mode=='budget':
        with pytest.raises(BudgetError):persist_report(s,p,settings=Settings(_env_file=None,max_test_consultations_per_specification=1))
    elif mode=='early_as_of':
        with pytest.raises(ReportError) as err:persist_report(s,p,settings=GENEROUS)
        assert err.value.reason=='as_of_precedes_evidence'
    else:
        saved,_=fresh(s,persist_report(s,p,settings=GENEROUS))
        assert later.evaluation_id in saved['citations']['evaluation_ids']
        assert all(not c['subject'].get('evaluation_id') for c in saved['provenance'])
    if mode!='permitted':assert s.scalar(select(func.count()).select_from(AnalysisReport))==0

def test_explicit_evaluation_subject_cannot_omit_its_chain(case):
    s,h=case;linked(s);ex,ev=pairs(s,h)[0]
    p=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={},aggregates=[aggregate_runs([(ex,ev)])],provenance=[resolve_provenance(s,evaluation_id=ev.evaluation_id)],require_complete_provenance=True)
    p.body['provenance']=[resolve_provenance(s,experiment_id=ex.experiment_id).as_dict()]
    with pytest.raises(IncompleteProvenanceError):persist_report(s,p)
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0

@pytest.mark.parametrize('identity',['other_specification','other_version'])
def test_directly_inserted_foreign_row_is_visible_in_final_accounting(case,identity):
    s,h=case;linked(s);ex,ev=pairs(s,h)[0]
    other=submit_specification(s,threshold_payload(name='qa_other_identity'),h['hypothesis'],specification_id=h['proposal'].stored.specification_id if identity=='other_version' else None).stored
    s.commit();assert other.accepted and other.specification_hash!=h['specification_hash']
    foreign=clone_eval(ev,specification_id=other.specification_id,specification_version=other.version,specification_hash=other.specification_hash)
    s.add(foreign);s.commit()
    p=experiment_chain_report(s,ex);trusted=reconstruct_report(s,p.body)
    assert trusted.evidence.specification_hashes==frozenset([ev.specification_hash,foreign.specification_hash])
    saved,_=fresh(s,persist_report(s,p))
    assert foreign.evaluation_id in saved['citations']['evaluation_ids']
    print('FOREIGN_DATABASE_ROW',json.dumps({'dialect':s.get_bind().dialect.name,'identity':identity,'injected_directly':True,'original_specification':ev.specification_hash,'foreign_specification':foreign.specification_hash,'scope':trusted.provenance_scope,'foreign_id':foreign.evaluation_id,'final_ids':saved['citations']['evaluation_ids'],'chain_subjects':[c['subject'] for c in saved['provenance']]}))

def test_final_freeze_follows_discovery_and_drives_write_guards_and_hash(case,monkeypatch):
    import app.evaluation.trusted as module
    import app.evaluation.report as writer
    s,h=case;held_out(s,h);s.commit();linked(s);ex,ev=pairs(s,h,'test')[0]
    p=experiment_chain_report(s,ex);events=[];observed={}
    original_discover=module.discover_related_evidence;original_body=module.rebuild_report_body;original_guard=writer.enforce_held_out_budget
    def discover(*a,**kw):
        result=original_discover(*a,**kw);events.append('discovery-complete');observed['discovered']=result;return result
    def body(*a,**kw):
        assert events[-1]=='discovery-complete'
        assert ev.evaluation_id in kw['union'].evaluation_ids
        assert ev.evaluation_id in [e.evaluation_id for e in kw['evidence'].evaluations]
        events.append('body-from-final');result=original_body(*a,**kw);observed['body']=copy.deepcopy(result);return result
    def guard(session,evidence,**kw):
        assert events[-1]=='body-from-final'
        assert evidence.roles==observed['discovered'].roles
        assert evidence.specification_hashes==observed['discovered'].specification_hashes
        events.append('guard-from-final');return original_guard(session,evidence,**kw)
    monkeypatch.setattr(module,'discover_related_evidence',discover);monkeypatch.setattr(module,'rebuild_report_body',body);monkeypatch.setattr(writer,'enforce_held_out_budget',guard)
    saved,digest=fresh(s,persist_report(s,p,settings=GENEROUS))
    assert events==['discovery-complete','body-from-final','guard-from-final']
    assert canonical_json(saved)==canonical_json(observed['body']) and digest==report_hash(observed['body'])
    print('FREEZE_ORDER',json.dumps({'events':events,'evaluation_id':ev.evaluation_id,'citations':saved['citations']}))

def test_environment_sequence_cannot_inherit_phase3_cache():
    code="""import os,json
from app.backtest.repository import code_version
from app.evaluation.report import trusted_code_version
os.environ['ATLAS_CODE_VERSION']='QA_PHASE3_POISON';code_version.cache_clear();assert code_version()=='QA_PHASE3_POISON'
os.environ.pop('ATLAS_CODE_VERSION');fallback=trusted_code_version();assert fallback!='QA_PHASE3_POISON'
values=[fallback]
for stamp in ['QA_NEW_A','QA_NEW_B',None]:
 if stamp is None:os.environ.pop('ATLAS_CODE_VERSION')
 else:os.environ['ATLAS_CODE_VERSION']=stamp
 actual=trusted_code_version();values.append(actual);assert actual==(stamp if stamp is not None else fallback)
print(json.dumps({'A_B_C_D':values,'phase3_cached_value':code_version()}))
"""
    p=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,env=os.environ.copy())
    assert p.returncode==0,p.stdout+p.stderr
    print('VERSION_SEQUENCE',p.stdout.strip())
