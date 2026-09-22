"""Targeted audit of the new reconstruction boundary; old suites are untouched."""
import copy
from dataclasses import replace
from datetime import timedelta
import pytest
from sqlalchemy import delete,select,func
from sqlalchemy.orm import Session

from test_phase3_review import db
from test_phase5_independent import case,candidate,ranking,payload,decision,held_out,pairs,linked
from test_phase5_trusted_edges import report_for,REFUSALS
from app.config import Settings
from app.database.models import AnalysisReport,SelectionDecision,SelectionDecisionKind,OhlcvCandle,CollectionRun,ReportKind
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload,persist_report,verify_report,IncompleteProvenanceError,ReportError
from app.evaluation.selection import record_decision,candidate_from_hash,consultation_budget,TestBudgetExceeded as BudgetError
from app.evaluation.suitability import judge_suitability
from app.tracking.provenance import resolve_provenance
from app.research import repository
from app.research.service import submit_specification
from tests.phase4_helpers import hypothesis_draft,threshold_payload
from tests.phase5_helpers import AS_OF,PERIODS,add_collection_run
from tests.phase3_helpers import EXCHANGE,SYMBOL,TIMEFRAME


def nothing_written(s):
    assert s.scalar(select(func.count()).select_from(AnalysisReport))==0
    assert s.scalar(select(func.count()).select_from(SelectionDecision))==0


@pytest.mark.parametrize('budget',[0,1,3])
def test_decision_discovers_omitted_test_evaluation_in_development_diagnostics(case,budget):
    s,h=case;c=candidate(s,h)
    for _ in range(max(1,budget)):held_out(s,h);s.commit()
    settings=Settings(_env_file=None,max_test_consultations_per_specification=budget)
    assert consultation_budget(s,h['specification_hash'],settings=settings).exhausted
    ex,_=pairs(s,h,'test')[0]
    transported=replace(c,development=aggregate_runs([(ex,None)]))
    with pytest.raises(BudgetError):
        record_decision(s,ranking=ranking(transported),candidate=transported,
            decision=SelectionDecisionKind.HELD,reason_code='qa_boundary',settings=settings,uses_test_evidence=False)
    nothing_written(s)


def test_selected_candidate_matches_ranked_evidence_not_just_specification_hash(case):
    s,h=case;c=candidate(s,h);r=ranking(c)
    # Same real rule, but a different transport candidate with no validation.
    # It is not the ranked Candidate that r actually describes.
    with pytest.raises(REFUSALS):
        record_decision(s,ranking=r,candidate=replace(c,validation=None),
            decision=SelectionDecisionKind.PROMOTED,reason_code='qa_boundary')
    nothing_written(s)


def other_specification(s):
    draft=hypothesis_draft(title='Independent QA second rule',periods=PERIODS)
    stored=repository.record_hypothesis(s,draft)
    document=threshold_payload()
    document['entry']['right']['value']='110'
    document['exit']['right']['value']='110'
    proposal=submit_specification(s,document,stored)
    s.commit()
    return proposal.stored


def test_ranking_report_cannot_attribute_one_rules_metrics_to_another_real_rule(case):
    s,h=case;c=candidate(s,h);other=other_specification(s)
    assert other.specification_hash!=c.specification_hash
    swapped=candidate_from_hash(s,other.specification_hash,validation=c.validation)
    p=report_for(swapped)
    try:row=persist_report(s,p)
    except REFUSALS:nothing_written(s);return
    s.commit();identity=row.report_id
    with Session(s.get_bind()) as fresh:
        saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(saved)
        assert saved.payload['ranking']['ranked'][0]['specification_hash']==h['specification_hash']


@pytest.mark.parametrize('section',['comparability_key','config_citation','dataset_citation','collection_citation','provenance_detail','suitability'])
def test_every_source_claim_in_a_report_is_verified_or_rebuilt(case,section):
    s,h=case;linked(s);c=candidate(s,h);ex,ev=pairs(s,h)[0]
    chain=resolve_provenance(s,evaluation_id=ev.evaluation_id);assert chain.complete
    suitability=judge_suitability(s,exchange=EXCHANGE,symbol=SYMBOL,timeframe=TIMEFRAME,
        window_start=ex.period_start,window_end=ex.period_end)
    assert suitability.judgement.value=='usable'
    p=payload(c.validation,provenance=[chain],suitability=[suitability],require_complete_provenance=True)
    genuine=copy.deepcopy(p.body)
    if section=='comparability_key':p.body['comparability_key']['config_hash']='f'*64
    elif section=='config_citation':p.body['citations']['config_hashes']=['f'*64]
    elif section=='dataset_citation':p.body['citations']['dataset_fingerprints']=['f'*64]
    elif section=='collection_citation':p.body['citations']['collection_run_ids']=[2147483600]
    elif section=='provenance_detail':
        link=next(x for x in p.body['provenance'][0]['links'] if x['name']=='dataset_fingerprint')
        link['detail']['dataset_fingerprint']='f'*64
    else:p.body['suitability'][0]['judgement']='unusable'
    try:row=persist_report(s,p)
    except REFUSALS:nothing_written(s);return
    s.commit();identity=row.report_id
    with Session(s.get_bind()) as fresh:
        saved=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==identity))
        assert verify_report(saved)
        assert saved.payload==genuine


def test_persisted_exclusion_uses_same_half_open_window_as_api(case):
    s,h=case;add_collection_run(s);c=candidate(s,h);ex,ev=pairs(s,h)[0]
    s.execute(delete(OhlcvCandle).where(OhlcvCandle.open_time>=ex.period_end));s.commit()
    genuine=judge_suitability(s,exchange=EXCHANGE,symbol=SYMBOL,timeframe=TIMEFRAME,
        window_start=ex.period_start,window_end=ex.period_end)
    assert genuine.judgement.value=='usable'
    unsupported_exclusion=aggregate_runs([(ex,ev)],unusable_experiment_ids=frozenset({ex.experiment_id}))
    with pytest.raises(REFUSALS):persist_report(s,payload(unsupported_exclusion))
    nothing_written(s)


@pytest.mark.parametrize('remove',['candle','collection_run'])
@pytest.mark.parametrize('kind',['aggregate','ranking_only'])
def test_complete_provenance_rechecked_after_real_source_deletion(case,remove,kind):
    s,h=case;run=linked(s);c=candidate(s,h);ex,ev=pairs(s,h)[0]
    chain=resolve_provenance(s,evaluation_id=ev.evaluation_id);assert chain.complete
    p=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={},
        aggregates=[c.validation] if kind=='aggregate' else [],ranking=ranking(c) if kind=='ranking_only' else None,
        provenance=[chain],require_complete_provenance=True)
    if remove=='candle':s.execute(delete(OhlcvCandle).where(OhlcvCandle.open_time==ex.period_start))
    else:s.execute(delete(CollectionRun).where(CollectionRun.id==run.id))
    s.commit()
    with pytest.raises(IncompleteProvenanceError):persist_report(s,p)
    nothing_written(s)


@pytest.mark.parametrize('kind',['aggregate','ranking_only'])
def test_write_time_as_of_refusal_has_contract_reason_and_no_rows(case,kind):
    s,h=case;c=candidate(s,h)
    p=payload(c.validation) if kind=='aggregate' else report_for(c)
    before=c.validation.windows[0].period_start-timedelta(days=1)
    p.body['as_of']=before.isoformat();p=replace(p,as_of=before)
    with pytest.raises(ReportError) as error:persist_report(s,p)
    assert error.value.reason=='as_of_precedes_evidence'
    nothing_written(s)


def test_genuine_report_hash_and_citations_match_after_commit_and_fresh_session(case):
    s,h=case;linked(s);c=candidate(s,h);_,ev=pairs(s,h)[0]
    chain=resolve_provenance(s,evaluation_id=ev.evaluation_id)
    p=payload(c.validation,provenance=[chain],require_complete_provenance=True)
    original=copy.deepcopy(p.body);row=persist_report(s,p);d=decision(s,c,report_id=row.report_id)
    s.commit();report_id=row.report_id;decision_id=d.decision_id
    with Session(s.get_bind()) as fresh:
        r=fresh.scalar(select(AnalysisReport).where(AnalysisReport.report_id==report_id))
        selected=fresh.scalar(select(SelectionDecision).where(SelectionDecision.decision_id==decision_id))
        assert verify_report(r) and r.payload==original and r.report_hash==p.digest
        assert r.cited_evaluation_ids==original['citations']['evaluation_ids']
        assert r.cited_experiment_ids==original['citations']['experiment_ids']
        assert selected.evidence['validation']['included_evaluation_ids']==list(c.validation.included_evaluation_ids)
