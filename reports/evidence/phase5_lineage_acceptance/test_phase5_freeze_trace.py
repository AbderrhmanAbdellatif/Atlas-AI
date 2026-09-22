"""Observe the freeze boundary, without assuming discovery is invoked only once."""
import copy
import json
import pytest
from test_phase3_review import db
from test_phase5_independent import case,pairs,held_out,linked
from test_phase5_frozen_scope import fresh,experiment_chain_report,GENEROUS
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload,persist_report,canonical_json,report_hash
from app.database.models import ReportKind
from tests.phase5_helpers import AS_OF

@pytest.mark.parametrize('with_chain',[False,True])
def test_every_discovery_precedes_final_body_and_write_guard(case,monkeypatch,with_chain):
    import app.evaluation.trusted as module
    import app.evaluation.report as writer
    s,h=case;held_out(s,h);s.commit();linked(s);ex,ev=pairs(s,h,'test')[0]
    p=experiment_chain_report(s,ex) if with_chain else build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={},aggregates=[aggregate_runs([(ex,None)])])
    events=[];frozen={}
    old_discover=module.discover_related_evidence;old_body=module.rebuild_report_body;old_guard=writer.enforce_held_out_budget
    def discover(*a,**kw):
        assert not any(x!='discovery' for x in events),'discovery occurred after the final body began'
        result=old_discover(*a,**kw);events.append('discovery');return result
    def body(*a,**kw):
        assert events and all(x=='discovery' for x in events)
        assert kw['union'].evaluation_ids==frozenset(e.evaluation_id for e in kw['evidence'].evaluations)
        assert kw['union'].experiment_ids==frozenset(e.experiment_id for e in kw['evidence'].experiments)
        assert ev.evaluation_id in kw['union'].evaluation_ids
        frozen['evidence']=kw['evidence'];events.append('body')
        result=old_body(*a,**kw);frozen['body']=copy.deepcopy(result);return result
    def guard(session,evidence,**kw):
        assert events[-1]=='body'
        assert evidence.roles==frozen['evidence'].roles
        assert evidence.specification_hashes==frozen['evidence'].specification_hashes
        events.append('guard');return old_guard(session,evidence,**kw)
    monkeypatch.setattr(module,'discover_related_evidence',discover)
    monkeypatch.setattr(module,'rebuild_report_body',body)
    monkeypatch.setattr(writer,'enforce_held_out_budget',guard)
    saved,digest=fresh(s,persist_report(s,p,settings=GENEROUS))
    assert events[-2:]==['body','guard'] and all(x=='discovery' for x in events[:-2])
    assert canonical_json(saved)==canonical_json(frozen['body'])
    assert digest==report_hash(frozen['body'])
    print('FREEZE_BOUNDARY',json.dumps({'dialect':s.get_bind().dialect.name,'with_chain':with_chain,'events':events,'final_citations':saved['citations']}))
