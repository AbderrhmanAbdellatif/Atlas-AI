"""Bounded independent follow-ups for the committed Phase 5 trust boundary.

No old test is edited. All fixtures use reviewer-owned SQLite/PostgreSQL only.
"""
import copy
from dataclasses import replace
from datetime import timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, func, update, delete
from fastapi.testclient import TestClient

from test_phase3_review import db
from test_phase5_independent import case, candidate, ranking, pairs, payload, decision, held_out, linked
from app.api.app import create_app
from app.api.dependencies import get_db
from app.config import Settings
from app.database.models import AnalysisReport, SelectionDecision, SelectionDecisionKind, ReportKind, OhlcvCandle, DataQualitySeverity
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload, persist_report, canonical_json, verify_report, ReportError, IncompleteProvenanceError
from app.evaluation.selection import record_decision, consultation_budget, TestBudgetExceeded as BudgetError, SelectionError
from app.evaluation.trusted import TrustedEvidenceError
from app.evaluation.suitability import judge_suitability
from app.tracking.provenance import resolve_provenance
from tests.phase5_helpers import AS_OF, PERIODS, add_collection_run, add_issue
from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME

REFUSALS=(TrustedEvidenceError,ReportError,SelectionError)


def report_for(c, aggregates=False):
    return build_payload(kind=ReportKind.SELECTION_RANKING,as_of=AS_OF,filters={},ranking=ranking(c),
        aggregates=[c.validation] if aggregates else [])


@pytest.mark.parametrize('mode',['ranking_only','ranking_plus_aggregate'])
def test_ranking_metrics_are_recomputed_at_report_persistence(case,mode):
    s,h=case;c=candidate(s,h);p=report_for(c,mode=='ranking_plus_aggregate')
    entry=p.body['ranking']['ranked'][0]
    entry['criterion_value']='999'
    entry['validation']['statistics']['compounded_excess_return']='999'
    with pytest.raises(REFUSALS):persist_report(s,p)
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0


@pytest.mark.parametrize('field',['experiment_ids','evaluation_ids'])
def test_top_level_citations_cannot_disagree_with_verified_inner_aggregate(case,field):
    s,h=case;c=candidate(s,h);p=payload(c.validation);ex,ev=pairs(s,h,'development')[0]
    p.body['citations'][field]=[ex.experiment_id if field=='experiment_ids' else ev.evaluation_id]
    with pytest.raises(REFUSALS):persist_report(s,p)
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0


@pytest.mark.parametrize('door',['bare_experiment','ranking_with_clean_aggregate'])
def test_test_evidence_cannot_hide_by_omitting_evaluation_or_using_another_section(case,door):
    s,h=case;c=candidate(s,h);held_out(s,h);s.commit()
    ex,ev=pairs(s,h,'test')[0]
    assert consultation_budget(s,h['specification_hash']).used==1
    if door=='bare_experiment':
        # Every supplied metric and experiment ID is genuine. Only the caller's
        # citation list omits the reverse evaluation link that the DB contains.
        p=payload(aggregate_runs([(ex,None)]))
    else:
        p=report_for(c,aggregates=True)
        t=aggregate_runs([(ex,ev)])
        p.body['ranking']['ranked'][0]['validation']=t.as_dict()
        p.body['ranking']['ranked'][0]['criterion_value']=str(t.compounded_excess_return)
        p.body['citations']['experiment_ids']=sorted(set(p.body['citations']['experiment_ids']+[ex.experiment_id]))
        p.body['citations']['evaluation_ids']=sorted(set(p.body['citations']['evaluation_ids']+[ev.evaluation_id]))
    with pytest.raises(REFUSALS):persist_report(s,p,uses_test_evidence=False,specification_hash='f'*64)
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0


@pytest.mark.parametrize('field',['criterion','count','selection_hash','as_of'])
def test_decision_does_not_trust_unverified_ranking_metadata(case,field):
    s,h=case;c=candidate(s,h);r=ranking(c)
    changes={'criterion':'test_excess_return'} if field=='criterion' else {'candidates_compared':999} if field=='count' else {'selection_hash':'f'*64} if field=='selection_hash' else {'as_of':c.validation.windows[0].period_start-timedelta(days=1)}
    with pytest.raises(REFUSALS):
        record_decision(s,ranking=replace(r,**changes),candidate=c,decision=SelectionDecisionKind.HELD,reason_code='qa_boundary')
    assert s.scalar(select(func.count()).select_from(SelectionDecision))==0


def test_decision_cannot_use_development_in_validation_slot_after_valid_ranking(case):
    s,h=case;c=candidate(s,h);r=ranking(c)
    bad=replace(c,validation=aggregate_runs(pairs(s,h,'development')))
    with pytest.raises(REFUSALS):
        record_decision(s,ranking=r,candidate=bad,decision=SelectionDecisionKind.PROMOTED,reason_code='qa_boundary')


def test_reference_checks_compare_hypothesis_version_relationship_not_only_id(case):
    s,h=case;c=candidate(s,h)
    assert h['hypothesis'].hypothesis_id==c.hypothesis_id
    assert h['hypothesis'].version!=c.hypothesis_version
    with pytest.raises(REFUSALS):decision(s,replace(c,hypothesis_version=h['hypothesis'].version))


@pytest.mark.parametrize('door',['ranking_only','aggregate'])
def test_as_of_is_revalidated_against_sources_when_payload_changes_before_save(case,door):
    s,h=case;c=candidate(s,h)
    p=report_for(c) if door=='ranking_only' else payload(c.validation)
    before=c.validation.windows[0].period_start-timedelta(days=1)
    p.body['as_of']=before.isoformat();p=replace(p,as_of=before)
    with pytest.raises(REFUSALS):persist_report(s,p)


def test_nested_ranking_same_instant_utc_and_offset_has_one_report_identity(case):
    s,h=case;c=candidate(s,h)
    def make(t):
        return build_payload(kind=ReportKind.SELECTION_RANKING,as_of=t,filters={},ranking=ranking(c,as_of=t))
    utc=make(AS_OF);offset=make(AS_OF.astimezone(timezone(timedelta(hours=3))))
    assert canonical_json(utc.body)==canonical_json(offset.body)
    assert utc.digest==offset.digest


def test_complete_provenance_rechecked_at_persistence_after_link_is_lost(case):
    s,h=case;linked(s);c=candidate(s,h);ex,ev=pairs(s,h)[0]
    chain=resolve_provenance(s,evaluation_id=ev.evaluation_id);assert chain.complete
    p=payload(c.validation,provenance=[chain],require_complete_provenance=True)
    s.execute(update(OhlcvCandle).where(OhlcvCandle.open_time==ex.period_start).values(collection_run_id=None));s.commit()
    assert not resolve_provenance(s,evaluation_id=ev.evaluation_id).complete
    with pytest.raises(IncompleteProvenanceError):persist_report(s,p)


def test_ranking_only_required_provenance_must_cover_ranking_candidates(case):
    s,h=case;linked(s);c=candidate(s,h);_,dev=pairs(s,h,'development')[0]
    chain=resolve_provenance(s,evaluation_id=dev.evaluation_id);assert chain.complete
    with pytest.raises(IncompleteProvenanceError):
        p=build_payload(kind=ReportKind.SELECTION_RANKING,as_of=AS_OF,filters={},ranking=ranking(c),
            provenance=[chain],require_complete_provenance=True)
        persist_report(s,p)


@pytest.mark.parametrize('edge',['absent_next_bar','rejected_next_bar'])
def test_api_judges_actual_half_open_window_without_extra_bar(case,edge):
    s,h=case;add_collection_run(s);c=candidate(s,h)
    end=c.validation.windows[0].period_end
    assert end==PERIODS[1].end
    if edge=='absent_next_bar':s.execute(delete(OhlcvCandle).where(OhlcvCandle.open_time>=end))
    else:add_issue(s,severity=DataQualitySeverity.REJECTED,open_time=end)
    s.commit()
    actual=judge_suitability(s,exchange=EXCHANGE,symbol=SYMBOL,timeframe=TIMEFRAME,
        window_start=PERIODS[1].start,window_end=end)
    assert actual.judgement.value=='usable'
    app=create_app(Settings(_env_file=None));app.dependency_overrides[get_db]=lambda:s
    response=TestClient(app).get('/research/aggregates',params={'specification_hash':h['specification_hash']})
    assert response.status_code==200,response.text
    assert response.json()['accounting']['included_count']==1,response.json()
    assert response.json()['accounting']['excluded_count']==0


@pytest.mark.parametrize('metric',['compounded_total_return','compounded_benchmark_return','compounded_excess_return'])
def test_top_level_metric_tampering_is_still_refused(case,metric):
    s,h=case;c=candidate(s,h);p=payload(c.validation)
    p.body['aggregates'][0]['statistics'][metric]='999'
    with pytest.raises(TrustedEvidenceError):persist_report(s,p)


def test_normal_persistence_and_valid_ranked_report_still_work(case):
    s,h=case;linked(s);c=candidate(s,h);p=report_for(c,aggregates=True)
    row=persist_report(s,p);d=decision(s,c,report_id=row.report_id);s.commit()
    assert verify_report(row) and d.candidates_compared==1 and d.test_consultations==0
