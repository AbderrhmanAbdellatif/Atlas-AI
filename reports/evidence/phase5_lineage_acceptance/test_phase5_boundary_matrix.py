"""Additional bounded Phase 5 probes after reading actual boundary behavior."""
import copy
import itertools
import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D, localcontext, ROUND_CEILING, ROUND_FLOOR
import pytest
from sqlalchemy import select, text, func
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_phase3_review import db
from test_phase5_independent import case, candidate, ranking, payload, decision, pairs, clone_eval
from app.database.models import SelectionDecision, AnalysisReport, ReportKind, DecidedBy
from app.evaluation.selection import rank_candidates, candidate_from_hash, SelectionError
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload, persist_report, canonical_json, ReportError
from tests.phase5_helpers import AS_OF


@pytest.mark.parametrize('level',['criterion','sign','count','hash','experiment'])
def test_ranking_all_tie_break_levels_and_input_permutations(case,level):
    s,h=case;c=candidate(s,h);a=c.validation
    low=replace(c,validation=replace(a,compounded_excess_return=D('.1'),sign_stability=D('.5')))
    high=replace(low)
    if level=='criterion':high=replace(high,validation=replace(high.validation,compounded_excess_return=D('.2')))
    if level=='sign':high=replace(high,validation=replace(high.validation,sign_stability=D('1')))
    if level=='count':
        high=replace(high,validation=replace(high.validation,candidate_count=2,included_count=2,windows=a.windows+a.windows))
    if level=='hash':low=replace(low,specification_hash='b'*64);high=replace(high,specification_hash='a'*64)
    if level=='experiment':
        low=replace(low,validation=replace(low.validation,included_experiment_ids=('b',)))
        high=replace(high,validation=replace(high.validation,included_experiment_ids=('a',)))
    reference=None
    for order in itertools.permutations([low,high]):
        r=rank_candidates(list(order),as_of=AS_OF,comparability_key=a.comparability_key)
        assert r.leader is high
        if reference is not None:assert r.as_dict()==reference
        reference=r.as_dict()


@pytest.mark.parametrize('prec,rounding',[(6,ROUND_FLOOR),(9,ROUND_CEILING),(28,ROUND_FLOOR),(60,ROUND_CEILING)])
def test_aggregate_report_bytes_hostile_context_fresh_session(case,prec,rounding):
    s,h=case;digest=h['specification_hash']
    original=payload(aggregate_runs(pairs(s,h)))
    s.commit()
    with Session(s.get_bind()) as fresh:
        source=pairs(fresh,{'specification_hash':digest})
        with localcontext() as ctx:
            ctx.prec=prec;ctx.rounding=rounding;ctx.Emax=9;ctx.Emin=-9;ctx.capitals=0
            for signal in ctx.traps:ctx.traps[signal]=True
            ctx.clear_flags();before=repr(ctx)
            a=aggregate_runs(source);p=payload(a)
            assert repr(ctx)==before
            assert p.digest==original.digest and canonical_json(p.body)==canonical_json(original.body)


def test_ranking_report_cannot_claim_as_of_before_its_evidence(case):
    s,h=case;c=candidate(s,h);before=c.validation.windows[0].period_start-timedelta(days=1)
    with pytest.raises((SelectionError,ReportError)):
        r=ranking(c,as_of=before)
        persist_report(s,build_payload(kind=ReportKind.SELECTION_RANKING,as_of=before,filters={},ranking=r))


@pytest.mark.parametrize('component',['hypothesis_version','specification_version'])
def test_nonexistent_composite_reference_is_rejected_by_service_on_each_engine(case,component):
    s,h=case;c=candidate(s,h)
    with pytest.raises((ValueError,RuntimeError,DBAPIError)):
        decision(s,replace(c,**{component:999}))
    s.rollback()
    assert s.scalar(select(func.count()).select_from(SelectionDecision))==0


def test_system_decision_with_human_approver_is_rejected(case):
    s,h=case;c=candidate(s,h)
    with pytest.raises((ValueError,RuntimeError,DBAPIError)):
        decision(s,c,decided_by=DecidedBy.SYSTEM,approver_id='qa-person')
    s.rollback()


@pytest.mark.parametrize('table,operation',[('analysis_reports','UPDATE'),('analysis_reports','DELETE'),('selection_decisions','UPDATE'),('selection_decisions','DELETE')])
def test_postgres_direct_sql_append_only(case,table,operation):
    s,h=case
    if s.get_bind().dialect.name!='postgresql':pytest.skip('DB-trigger guarantee applies only to PostgreSQL; ORM guard separately tested on SQLite')
    c=candidate(s,h);r=persist_report(s,payload(c.validation));decision(s,c,report_id=r.report_id);s.commit()
    column='report_hash' if table=='analysis_reports' else 'reason_code'
    sql=f"UPDATE {table} SET {column}='edited'" if operation=='UPDATE' else f'DELETE FROM {table}'
    with pytest.raises(DBAPIError):s.execute(text(sql));s.flush()
    s.rollback()
    assert s.scalar(text(f'SELECT count(*) FROM {table}'))==1


def test_changed_input_changes_hash_and_key_order_does_not(case):
    s,h=case;a=aggregate_runs(pairs(s,h))
    one=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={'z':None,'a':'qa'},aggregates=[a])
    two=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF,filters={'a':'qa','z':None},aggregates=[a])
    assert one.digest==two.digest
    changed=build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY,as_of=AS_OF+timedelta(seconds=1),filters={'a':'qa','z':None},aggregates=[a])
    assert changed.digest!=one.digest
    first=persist_report(s,one);second=persist_report(s,two)
    assert first.report_hash==second.report_hash and first.report_id!=second.report_id


def test_evaluation_of_one_experiment_cannot_vouch_for_another(case):
    s,h=case;ex,ev=pairs(s,h)[0];dev=pairs(s,h,'development')[0][0]
    try:
        aggregate=aggregate_runs([(dev,ev)])
        row=persist_report(s,payload(aggregate))
    except (ValueError,RuntimeError):return
    body=row.payload['aggregates'][0]
    assert body['accounting']['included_experiment_ids']==[ev.experiment_id],body
