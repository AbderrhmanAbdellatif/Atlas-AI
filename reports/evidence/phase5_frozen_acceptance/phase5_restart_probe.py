"""Fresh-process Phase 5 reconstruction, before and after real PG/container restart."""
import json
import os
from pathlib import Path
from sqlalchemy import create_engine, select, update, text
from sqlalchemy.orm import Session
from app.config import get_settings
from app.database.models import AnalysisReport, SelectionDecision, ReportKind, SelectionDecisionKind, OhlcvCandle
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.selection import candidate_from_hash, rank_candidates, record_decision, consultation_budget
from app.evaluation.report import build_payload, persist_report, canonical_json, verify_report
from app.evaluation.suitability import judge_suitability
from app.tracking.provenance import resolve_provenance
from tests.phase5_helpers import research_history, pairs_for, add_collection_run, AS_OF, PERIODS
from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME

STATE=Path(os.getenv('ATLAS_QA_P5_STATE','/tmp/qa-p5-state.json'))
engine=create_engine(get_settings().database_url)


def derive(s,digest):
    pairs=pairs_for(s,digest,'validation')
    a=aggregate_runs(pairs)
    c=candidate_from_hash(s,digest,validation=a)
    r=rank_candidates([c],as_of=AS_OF,comparability_key=a.comparability_key)
    chain=resolve_provenance(s,evaluation_id=pairs[0][1].evaluation_id)
    assert chain.complete
    judgement=judge_suitability(s,exchange=EXCHANGE,symbol=SYMBOL,timeframe=TIMEFRAME,
        window_start=PERIODS[1].start,window_end=PERIODS[1].end)
    assert judgement.judgement.value=='usable'
    p=build_payload(kind=ReportKind.SELECTION_RANKING,as_of=AS_OF,filters={'specification_hash':digest},
        aggregates=[a],ranking=r,suitability=[judgement],provenance=[chain],require_complete_provenance=True)
    return p,c,r


def seed():
    with Session(engine) as s:
        h=research_history(s);run=add_collection_run(s)
        s.execute(update(OhlcvCandle).values(collection_run_id=run.id));s.commit()
        p,c,r=derive(s,h['specification_hash'])
        first=persist_report(s,p);second=persist_report(s,p)
        d=record_decision(s,ranking=r,candidate=c,decision=SelectionDecisionKind.HELD,
            reason_code='qa_restart',report_id=first.report_id)
        assert first.report_hash==second.report_hash and first.report_id!=second.report_id
        s.commit()
        STATE.write_text(json.dumps({'hash':h['specification_hash'],'payload':canonical_json(p.body),
            'digest':p.digest,'report_ids':[first.report_id,second.report_id],'decision_id':d.decision_id,
            'selection_hash':r.selection_hash},sort_keys=True),encoding='utf-8')
    print('PASS Phase 5 persisted report/ranking/provenance/decision with explicit as_of')


def verify():
    state=json.loads(STATE.read_text(encoding='utf-8'))
    with Session(engine) as s:
        p,c,r=derive(s,state['hash'])
        assert canonical_json(p.body)==state['payload'] and p.digest==state['digest']
        assert r.selection_hash==state['selection_hash']
        for ident in state['report_ids']:
            row=s.scalar(select(AnalysisReport).where(AnalysisReport.report_id==ident))
            assert verify_report(row) and row.report_hash==state['digest']
        d=s.scalar(select(SelectionDecision).where(SelectionDecision.decision_id==state['decision_id']))
        assert d.selection_hash==r.selection_hash and d.evidence['validation']['included_experiment_ids']==list(c.validation.included_experiment_ids)
        assert consultation_budget(s,state['hash']).used==0
    print('PASS fresh process reconstructs identical Phase 5 bytes/hash and durable decision')


if __name__=='__main__':
    import sys
    (seed if sys.argv[1]=='seed' else verify)()
