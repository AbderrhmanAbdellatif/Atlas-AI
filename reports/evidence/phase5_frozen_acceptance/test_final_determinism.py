"""Independent tests limited to the final Decimal identity/policy changes."""
from test_phase3_review import db,bar,seed,config,experiment,dataset,Scripted,START,EX,SYMBOL
import dataclasses
from datetime import timedelta
from decimal import Decimal as D, localcontext, ROUND_HALF_EVEN, ROUND_FLOOR, ROUND_CEILING, Inexact, Rounded, InvalidOperation, FloatOperation
from fractions import Fraction
from unittest.mock import patch
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.backtest.config import BacktestConfig, canonical_decimal_text, config_hash
from app.backtest.dataset import DataQualityPolicy, load_dataset, exceeds_missing_tolerance
from app.database.models import Experiment
from app.strategies.base import Signal,describe
from app.strategies.baselines import NoTrade,MovingAverageCrossover

CONTEXTS=[dict(prec=p,rounding=r) for p in [6,9,28,60] for r in [ROUND_HALF_EVEN,ROUND_FLOOR,ROUND_CEILING]]+[
    dict(prec=6,Emax=9,Emin=-9,capitals=0),
    dict(prec=1,Emax=0,Emin=0,capitals=0,clamp=1,trapped=True),
    dict(prec=60,Emax=3,Emin=-3,capitals=1,trapped=True),
]

def apply(ctx,settings):
    for key,value in settings.items():
        if key!='trapped':setattr(ctx,key,value)
    if settings.get('trapped'):
        for trap in [Inexact,Rounded,InvalidOperation]:ctx.traps[trap]=True
    ctx.flags[FloatOperation]=True

def state(ctx):
    return (ctx.prec,ctx.rounding,ctx.Emax,ctx.Emin,ctx.capitals,ctx.clamp,dict(ctx.flags),dict(ctx.traps))

@pytest.mark.parametrize('settings',CONTEXTS)
def test_gap_verdict_exact_boundaries_and_context_preserved(settings):
    cases=[(1,3,'0.3333333'),(1,4,'0.25'),(1,4,'0.249999999999999999'),(1,4,'0.250000000000000001'),(0,3,'-0'),(1,3,'0'),(3,3,'1'),(1,10**100,'1e-100'),(10**70+1,10**71,'0.1')]
    with localcontext() as ctx:
        apply(ctx,settings);before=state(ctx)
        for missing,expected,t in cases:
            tolerance=D(t)
            independent=Fraction(missing,expected)>Fraction(tolerance)
            assert exceeds_missing_tolerance(missing,expected,tolerance)==independent
        assert state(ctx)==before

@pytest.mark.parametrize('settings',CONTEXTS)
def test_hash_numeric_equivalence_nested_parameters_and_no_context_leak(settings):
    identity={'name':'qa-canonical','version':'1','parameters':{'threshold':D('1E-8'),'nested':[D('-0'),{'limit':D('1E+3')}]}}
    other={'name':'qa-canonical','version':'1','parameters':{'threshold':D('.00000001'),'nested':[D('0.000'),{'limit':D('1000.00')}]}}
    first=config(initial_capital=D('1000'),min_order_quote=D('1E-8'),fee_bps=D('-0'))
    second=config(initial_capital=D('1E+3'),min_order_quote=D('.00000001'),fee_bps=D('0.00'))
    expected=config_hash(first,identity)
    with localcontext() as ctx:
        apply(ctx,settings);before=state(ctx)
        assert config_hash(first,identity)==config_hash(second,other)==expected
        assert config_hash(dataclasses.replace(first,min_order_quote=D('0.000000010000000001')),identity)!=expected
        changed={**identity,'parameters':{**identity['parameters'],'threshold':D('1E-9')}}
        assert config_hash(first,changed)!=expected
        assert D(first.canonical()['min_order_quote'])==first.min_order_quote
        assert state(ctx)==before

@pytest.mark.parametrize('settings',CONTEXTS)
def test_stored_domain_fingerprint_context_matrix(db,settings):
    prices=['1E-18','0.000000000000000002','1E+3','10000000000.000000000000000001','99999999999999999999.999999999999999999']
    bars=[bar(i,p) for i,p in enumerate(prices)]
    seed(db,bars)
    args=dict(start=START,end=START+timedelta(hours=4),now=START+timedelta(days=2))
    with Session(db) as session:
        reference=load_dataset(session,EX,SYMBOL,'1h',**args)
        with localcontext() as ctx:
            apply(ctx,settings);before=state(ctx)
            actual=load_dataset(session,EX,SYMBOL,'1h',**args)
            assert actual.bars==reference.bars
            assert actual.identity.fingerprint==reference.identity.fingerprint==dataset(bars).identity.fingerprint
            changed=bars.copy();changed[0]=bar(0,'2E-18')
            assert dataset(changed).identity.fingerprint!=actual.identity.fingerprint
            assert state(ctx)==before

def test_human_ratio_format_cannot_change_gap_verdict(db):
    seed(db,[bar(0),bar(2)])
    with Session(db) as session:
        for tolerance,expected in [('0.3333333','invalid'),('0.34','completed')]:
            with patch('app.backtest.dataset._format_fraction',return_value='0.000000') as formatter:
                outcome=experiment(session,NoTrade(),end=START+timedelta(hours=2),policy=DataQualityPolicy(max_missing_fraction=D(tolerance)),persist=False)
                assert outcome.status.value==expected
                assert formatter.call_count==(1 if expected=='invalid' else 0)

def comparable(out):
    return (out.status,out.result,out.metrics.as_dict(),out.config_hash,out.dataset_fingerprint)

@pytest.mark.parametrize('settings',CONTEXTS)
def test_full_experiment_and_reloaded_identity(db,settings):
    seed(db,[bar(i,p) for i,p in enumerate(['10','11','9','13','10','15','8','12','14','10','7','15'])])
    cfg=config(fee_bps=D('13.37'),slippage_bps=D('7.19'),quantity_precision=8)
    opts=dict(end=START+timedelta(hours=11),config=cfg)
    with Session(db) as session:
        reference=experiment(session,MovingAverageCrossover(fast=1,slow=2),**opts);session.commit()
        assert reference.completed and reference.result.filled_orders
        with localcontext() as ctx:
            apply(ctx,settings);before=state(ctx)
            # SQLite bind context is explicitly documented as a known boundary.
            # Exercise all simulation/identity paths under hostility there,
            # then persist/reload after returning to the normal bind context.
            persist=db.dialect.name=='postgresql'
            actual=experiment(session,MovingAverageCrossover(fast=1,slow=2),persist=persist,**opts)
            if persist:session.commit()
            assert comparable(actual)==comparable(reference)
            if persist:
                stored=session.scalar(select(Experiment).where(Experiment.experiment_id==actual.experiment_id))
                assert stored.config_hash==actual.config_hash and stored.dataset_fingerprint==actual.dataset_fingerprint
                assert stored.metrics==actual.metrics.as_dict() and stored.config==cfg.canonical()
            assert state(ctx)==before
        if db.dialect.name=='sqlite':
            persisted=experiment(session,MovingAverageCrossover(fast=1,slow=2),**opts);session.commit()
            stored=session.scalar(select(Experiment).where(Experiment.experiment_id==persisted.experiment_id))
            assert comparable(persisted)==comparable(actual)
            assert stored.metrics==actual.metrics.as_dict() and stored.config_hash==actual.config_hash

def threshold_configs():
    # An accepted nonnegative setting, not an OHLCV NUMERIC value. The config
    # contract sets no scale/precision cap on min_order_quote; it is stored in JSON.
    exact=config(initial_capital=D('10'),min_order_quote=D('10'))
    tiny_above=D('10.'+'0'*59+'1')
    return exact,dataclasses.replace(exact,min_order_quote=tiny_above)

def test_canonical_config_does_not_collapse_a_distinct_accepted_threshold():
    exact,above=threshold_configs()
    assert above.min_order_quote>exact.min_order_quote
    strategy=Scripted({0:Signal.ENTER})
    with Session() as session:
        data=dataset([bar(i) for i in range(3)])
        a=experiment(session,strategy,dataset=data,config=exact,persist=False)
        b=experiment(session,strategy,dataset=data,config=above,persist=False)
    assert a.completed and b.completed
    assert a.result.orders[0].status.value=='filled'
    assert b.result.orders[0].status.value=='skipped_min_notional'
    assert a.config_hash!=b.config_hash,(a.config_hash,b.config_hash,above.canonical())

def test_persisted_configuration_replays_the_same_order_decision(db):
    seed(db,[bar(i) for i in range(3)])
    _,above=threshold_configs()
    strategy=Scripted({0:Signal.ENTER})
    with Session(db) as session:
        first=experiment(session,strategy,config=above,end=START+timedelta(hours=2));session.commit()
        stored=session.scalar(select(Experiment).where(Experiment.experiment_id==first.experiment_id))
        restored=BacktestConfig.from_canonical(stored.config)
        replay=experiment(session,strategy,config=restored,end=START+timedelta(hours=2));session.commit()
        assert first.completed and replay.completed
        assert first.result.orders[0].status==replay.result.orders[0].status,{
            'original_threshold':str(above.min_order_quote),'stored_threshold':stored.config['min_order_quote'],
            'original_status':first.result.orders[0].status.value,'replay_status':replay.result.orders[0].status.value,
            'hashes_equal':first.config_hash==replay.config_hash}
