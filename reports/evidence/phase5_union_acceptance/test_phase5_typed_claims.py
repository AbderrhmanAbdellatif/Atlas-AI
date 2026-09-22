"""Targeted strict-canonical comparison regression: bool is equal to int in Python."""
import copy
from dataclasses import replace
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_phase3_review import db
from test_phase5_independent import case,candidate,ranking,payload,decision
from test_phase5_trusted_edges import REFUSALS
from test_phase5_reconstruction_boundary import nothing_written
from app.database.models import AnalysisReport
from app.evaluation.report import build_payload,persist_report,canonical_json,verify_report
from app.database.models import ReportKind
from tests.phase5_helpers import AS_OF

@pytest.mark.parametrize('field',['candidate_count','included_count','excluded_count','ranking_count'])
def test_reconstruction_preserves_exact_json_types_not_python_loose_equality(case,field):
    s,h=case;c=candidate(s,h)
    p=payload(c.validation) if field!='ranking_count' else build_payload(kind=ReportKind.SELECTION_RANKING,as_of=AS_OF,filters={},ranking=ranking(c))
    trusted=copy.deepcopy(p.body)
    container=p.body['aggregates'][0]['accounting'] if field!='ranking_count' else p.body['ranking']
    key=field if field!='ranking_count' else 'candidates_compared'
    assert type(container[key]) is int and container[key] in (0,1)
    container[key]=bool(container[key])
    assert p.body==trusted and canonical_json(p.body)!=canonical_json(trusted)
    try:row=persist_report(s,p)
    except REFUSALS:nothing_written(s);return
    s.commit();identity=row.report_id
    with Session(s.get_bind()) as fresh:
        saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(saved)
        print('QA_JSON_TYPE',s.get_bind().dialect.name,field,'persisted_hash',saved.report_hash)
        assert canonical_json(saved.payload)==canonical_json(trusted),'Report saved boolean instead of reconstructed integer; equal Python dicts are not equal canonical JSON'


def test_decision_rebinding_preserves_reconstructed_integer_types(case):
    s,h=case;c=candidate(s,h);r=ranking(c)
    from app.evaluation.selection import record_decision
    from app.database.models import SelectionDecision,SelectionDecisionKind
    d=record_decision(s,ranking=replace(r,candidates_compared=True),candidate=c,decision=SelectionDecisionKind.HELD,reason_code='qa_type_control')
    s.commit();identity=d.decision_id
    with Session(s.get_bind()) as fresh:
        saved=fresh.scalar(select(SelectionDecision).where(SelectionDecision.decision_id==identity))
        assert type(saved.candidates_compared) is int and saved.candidates_compared==1
