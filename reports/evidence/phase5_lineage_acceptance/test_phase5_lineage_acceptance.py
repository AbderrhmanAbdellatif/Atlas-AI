"""Focused independent P5E lineage cases, using persisted records on both engines."""
import copy
import json
from datetime import timedelta

import pytest
from sqlalchemy import select, update, func

from test_phase3_review import db
from test_phase5_independent import case, pairs, candidate, ranking
from test_phase5_frozen_scope import fresh
from app.database.models import OhlcvCandle, AnalysisReport, ReportKind
from app.evaluation.report import build_payload, persist_report, report_hash, canonical_json
from app.evaluation.trusted import TrustedEvidenceError
from app.tracking.provenance import resolve_provenance, collection_runs_for_window
from tests.phase5_helpers import AS_OF, add_collection_run


def window(ex):
    return dict(exchange=ex.exchange, symbol=ex.symbol, timeframe=ex.timeframe,
                period_start=ex.period_start, period_end=ex.period_end)


def report(s, h):
    return build_payload(kind=ReportKind.SELECTION_RANKING, as_of=AS_OF,
                         filters={}, ranking=ranking(candidate(s, h)))


def add_candle(s, template, **changes):
    values={col.key:copy.deepcopy(getattr(template,col.key)) for col in template.__table__.columns
            if col.key not in ('id','created_at','updated_at')}
    values.update(changes)
    s.add(OhlcvCandle(**values));s.flush()


@pytest.mark.parametrize('variant', ['one','multiple','duplicate_references','exchange',
    'symbol','timeframe','before_start','after_end','exact_end','no_links','caller_extra'])
def test_lineage_filtering_and_provenance_agree_after_fresh_session(case,variant):
    s,h=case;ex,ev=pairs(s,h)[0]
    candles=list(s.scalars(select(OhlcvCandle).where(
        OhlcvCandle.open_time>=ex.period_start,OhlcvCandle.open_time<ex.period_end
    ).order_by(OhlcvCandle.open_time)))
    assert len(candles)>=2
    first=add_collection_run(s);second=add_collection_run(s)
    s.execute(update(OhlcvCandle).values(collection_run_id=None))
    s.execute(update(OhlcvCandle).where(OhlcvCandle.id.in_([c.id for c in candles]))
              .values(collection_run_id=first.id))
    expected=[first.id]
    if variant=='multiple':
        s.execute(update(OhlcvCandle).where(OhlcvCandle.id==candles[-1].id)
                  .values(collection_run_id=second.id));expected=sorted([first.id,second.id])
    elif variant in ('exchange','symbol','timeframe'):
        change={variant:{'exchange':'other-qa','symbol':'OTHER/USDT','timeframe':'2h'}[variant]}
        setattr(second,variant,change[variant])
        add_candle(s,candles[0],**change,collection_run_id=second.id)
    elif variant in ('before_start','after_end','exact_end'):
        when={'before_start':ex.period_start-timedelta(hours=1),
              'after_end':ex.period_end+timedelta(hours=1),'exact_end':ex.period_end}[variant]
        existing=s.scalar(select(OhlcvCandle).where(OhlcvCandle.exchange==ex.exchange,
            OhlcvCandle.symbol==ex.symbol,OhlcvCandle.timeframe==ex.timeframe,
            OhlcvCandle.open_time==when))
        if existing:existing.collection_run_id=second.id
        else:add_candle(s,candles[0],open_time=when,collection_run_id=second.id)
    elif variant=='no_links':
        s.execute(update(OhlcvCandle).values(collection_run_id=None));expected=[]
    s.commit()
    assert list(collection_runs_for_window(s,**window(ex)))==expected
    chain=resolve_provenance(s,evaluation_id=ev.evaluation_id)
    run_link=next(link for link in chain.links if link.name=='collection_runs')
    assert list((run_link.detail or {}).get('run_ids',[]))==expected
    p=report(s,h)
    assert not p.body['aggregates'] and not p.body['provenance']
    if variant=='caller_extra':
        p.body['citations']['collection_run_ids']=[second.id]
        with pytest.raises(TrustedEvidenceError) as error:persist_report(s,p)
        assert error.value.reason=='citations_disagree'
        assert s.scalar(select(func.count()).select_from(AnalysisReport))==0
        return
    if variant=='duplicate_references':
        p.body['citations']['collection_run_ids']=[first.id,first.id]
    saved,digest=fresh(s,persist_report(s,p))
    wanted=dict(experiment_ids=[ex.experiment_id],evaluation_ids=[ev.evaluation_id],
        config_hashes=[ex.config_hash],dataset_fingerprints=[ex.dataset_fingerprint],
        collection_run_ids=expected)
    assert saved['citations']==wanted
    assert digest==report_hash(saved)
    print('LINEAGE_CASE',json.dumps(dict(dialect=s.get_bind().dialect.name,case=variant,
        expected=wanted,actual=saved['citations'],provenance_runs=expected)))


@pytest.mark.parametrize('with_chain',[False,True])
def test_lineage_joins_before_final_body_and_write_guard(case,monkeypatch,with_chain):
    import app.evaluation.trusted as t
    import app.evaluation.report as writer
    s,h=case;ex,ev=pairs(s,h)[0];run=add_collection_run(s)
    s.execute(update(OhlcvCandle).values(collection_run_id=run.id));s.commit()
    p=report(s,h)
    if with_chain:
        p=build_payload(kind=ReportKind.SELECTION_RANKING,as_of=AS_OF,filters={},
            ranking=ranking(candidate(s,h)),provenance=[resolve_provenance(s,evaluation_id=ev.evaluation_id)])
    events=[];captured={}
    for name,label in [('discover_related_evidence','discovery'),
                       ('trusted_collection_runs_for_evidence','lineage')]:
        original=getattr(t,name)
        def observe(*a,_fn=original,_label=label,**kw):
            events.append(_label);result=_fn(*a,**kw)
            if _label=='lineage':assert result==frozenset([run.id])
            return result
        monkeypatch.setattr(t,name,observe)
    old_body=t.rebuild_report_body;old_guard=writer.enforce_held_out_budget
    def body(*a,**kw):
        assert events==['discovery','lineage']
        assert kw['union'].collection_run_ids==frozenset([run.id])
        assert kw['union'].experiment_ids==frozenset([ex.experiment_id])
        assert kw['union'].evaluation_ids==frozenset([ev.evaluation_id])
        events.append('body');captured['body']=copy.deepcopy(old_body(*a,**kw))
        captured['evidence']=kw['evidence'];return captured['body']
    def guard(session,evidence,**kw):
        assert events==['discovery','lineage','body']
        assert evidence==captured['evidence'];events.append('guard')
        return old_guard(session,evidence,**kw)
    monkeypatch.setattr(t,'rebuild_report_body',body)
    monkeypatch.setattr(writer,'enforce_held_out_budget',guard)
    saved,digest=fresh(s,persist_report(s,p))
    assert events==['discovery','lineage','body','guard']
    assert canonical_json(saved)==canonical_json(captured['body'])
    assert digest==report_hash(captured['body'])
    print('LINEAGE_FREEZE',json.dumps(dict(dialect=s.get_bind().dialect.name,
        with_chain=with_chain,events=events,citations=saved['citations'])))
