"""Preserve committed-row observations of already failing tests, on own SQLite."""
import json
import tempfile
from pathlib import Path
from datetime import timezone,timedelta
from dataclasses import replace
from sqlalchemy import create_engine,select
from sqlalchemy.orm import Session
from app.database.base import Base
from app.database.models import AnalysisReport,SelectionDecision,SelectionDecisionKind
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import persist_report,verify_report
from app.evaluation.selection import record_decision,consultation_budget
from tests.phase5_helpers import research_history,AS_OF
from test_phase5_independent import candidate,ranking,payload,held_out,pairs
from test_phase5_trusted_edges import report_for

out=Path(__file__).resolve().parent
state=Path(tempfile.mkdtemp(prefix='atlas-qa-p5-witness-'))
engine=create_engine('sqlite:///'+(state/'own.sqlite').as_posix())
Base.metadata.create_all(engine)
with Session(engine) as session:
    h=research_history(session);c=candidate(session,h)
    genuine=str(c.validation.compounded_excess_return)
    p=report_for(c)
    p.body['ranking']['ranked'][0]['criterion_value']='999'
    p.body['ranking']['ranked'][0]['validation']['statistics']['compounded_excess_return']='999'
    forged=persist_report(session,p);session.commit();forged_id=forged.report_id
    held_out(session,h);session.commit()
    used=consultation_budget(session,h['specification_hash']).used
    test_experiment,test_evaluation=pairs(session,h,'test')[0]
    concealed=persist_report(session,payload(aggregate_runs([(test_experiment,None)])),uses_test_evidence=False,specification_hash='f'*64)
    session.commit();concealed_id=concealed.report_id
    bad_decision=record_decision(session,ranking=replace(ranking(c),criterion='test_excess_return',candidates_compared=999,selection_hash='f'*64),candidate=c,decision=SelectionDecisionKind.HELD,reason_code='qa_reproduce')
    session.commit();decision_id=bad_decision.decision_id
    a=report_for(c)
    from app.evaluation.report import build_payload
    from app.database.models import ReportKind
    shifted=AS_OF.astimezone(timezone(timedelta(hours=3)))
    b=build_payload(kind=ReportKind.SELECTION_RANKING,as_of=shifted,filters={},ranking=ranking(c,as_of=shifted))
    hash_observation={'same_instant':a.as_of==b.as_of,'utc_hash':a.digest,'offset_hash':b.digest,'hashes_differ':a.digest!=b.digest}
    actual_test_role=test_evaluation.split_role
with Session(engine) as fresh:
    row=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==forged_id))
    hidden=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==concealed_id))
    decision=fresh.scalar(select(SelectionDecision).where(SelectionDecision.decision_id==decision_id))
    observed={'disposable_directory':str(state),'fresh_session':True,'status':'FAIL','forged_ranking':{'genuine_metric':genuine,'stored_metric':row.payload['ranking']['ranked'][0]['validation']['statistics']['compounded_excess_return'],'stored_criterion':row.payload['ranking']['ranked'][0]['criterion_value'],'hash_verified':verify_report(row),'committed':True},'concealed_test':{'actual_evaluation_role':actual_test_role,'actual_consultations':used,'default_budget':1,'report_committed':hidden is not None,'cited_evaluations':hidden.cited_evaluation_ids},'forged_decision':{'criterion':decision.ranking_criterion,'candidates_compared':decision.candidates_compared,'selection_hash':decision.selection_hash,'committed':True},'utc_identity':hash_observation}
    assert observed['forged_ranking']['stored_metric']=='999' and observed['forged_ranking']['hash_verified']
    assert used==1 and hidden is not None and decision.candidates_compared==999 and hash_observation['hashes_differ']
engine.dispose()
(out/'persisted-row-witness.json').write_text(json.dumps(observed,indent=2),encoding='utf-8')
print(json.dumps(observed,indent=2))
