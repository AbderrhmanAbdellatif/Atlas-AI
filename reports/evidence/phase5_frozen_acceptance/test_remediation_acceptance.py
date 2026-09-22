"""Independent, scoped Phase 3 remediation acceptance. Synthetic data only."""
import dataclasses
from datetime import timedelta
from decimal import Decimal as D, localcontext, ROUND_HALF_EVEN, ROUND_FLOOR, ROUND_CEILING, Inexact, Rounded, FloatOperation
from unittest.mock import patch
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from app.backtest.config import SizingMode
from app.backtest.dataset import DataQualityPolicy, Dataset
from app.backtest.engine import run_backtest
from app.backtest.service import run_experiment, run_walk_forward
from app.database.models import Experiment, OhlcvCandle, DataQualityIssue, DataQualityKind, DataQualitySeverity, SimulatedOrder
from app.strategies.baselines import MovingAverageCrossover, NoTrade
from app.strategies.base import Signal
from test_phase3_review import db, bar, dataset, config, Scripted, seed, experiment, START, EX, SYMBOL

def state(c):
    return (c.prec,c.rounding,c.Emin,c.Emax,c.capitals,c.clamp,dict(c.flags),dict(c.traps))

def semantic(outcome):
    return (outcome.status,outcome.result,outcome.metrics,outcome.dataset_fingerprint,outcome.config_hash)

@pytest.mark.parametrize('precision',[6,9,28,60])
@pytest.mark.parametrize('rounding',[ROUND_HALF_EVEN,ROUND_FLOOR,ROUND_CEILING])
@pytest.mark.parametrize('sizing',['fraction','fixed'])
def test_complete_service_determinism_and_caller_context(precision,rounding,sizing):
    bars=[bar(i,p) for i,p in enumerate(['10.000000000000000001','11','9','13','10','15','8','12','14','10','7','15'])]
    cfg=config(fee_bps=D('13.37'),slippage_bps=D('7.19'),quantity_precision=8)
    if sizing=='fixed':cfg=dataclasses.replace(cfg,sizing=SizingMode.FIXED_QUOTE,fixed_quote_amount=D('333.333333333333333333'))
    def run():
        with Session() as session:
            return experiment(session,MovingAverageCrossover(fast=1,slow=2),dataset=dataset(bars),config=cfg,persist=False)
    reference=run()
    assert reference.completed and reference.result.filled_orders and reference.metrics.sharpe_ratio is not None
    with localcontext() as ctx:
        ctx.prec=precision;ctx.rounding=rounding;ctx.flags[FloatOperation]=True
        before=state(ctx)
        actual=run()
        assert semantic(actual)==semantic(reference)
        assert state(ctx)==before

def test_strict_traps_do_not_affect_whole_service_or_escape_to_caller():
    bars=[bar(i,p) for i,p in enumerate(['10','11','9','13','10','15','8','12'])]
    cfg=config(quantity_precision=8,fee_bps=D('13.37'),slippage_bps=D('7.19'))
    with Session() as session:
        reference=experiment(session,MovingAverageCrossover(fast=1,slow=2),dataset=dataset(bars),config=cfg,persist=False)
        with localcontext() as ctx:
            ctx.prec=1;ctx.traps[Inexact]=True;ctx.traps[Rounded]=True;ctx.flags[FloatOperation]=True
            before=state(ctx)
            actual=experiment(session,MovingAverageCrossover(fast=1,slow=2),dataset=dataset(bars),config=cfg,persist=False)
            assert semantic(actual)==semantic(reference)
            assert state(ctx)==before

def test_fingerprint_and_service_independent_of_ambient_exponent_limit():
    bars=[bar(i,'10000000000.000000000000000001') for i in range(5)]
    with Session() as session:
        reference=experiment(session,NoTrade(),dataset=dataset(bars),persist=False)
        with localcontext() as ctx:
            ctx.prec=6;ctx.Emax=9;ctx.Emin=-9
            before=state(ctx)
            actual=experiment(session,NoTrade(),dataset=dataset(bars),persist=False)
            assert semantic(actual)==semantic(reference)
            assert state(ctx)==before

def test_configuration_hash_independent_of_decimal_capitals():
    data=dataset([bar(i) for i in range(5)])
    cfg=config(initial_capital=D('1E+3'),min_order_quote=D('1E-8'))
    with Session() as session:
        with localcontext() as ctx:
            ctx.capitals=1
            reference=experiment(session,NoTrade(),dataset=data,config=cfg,persist=False)
        with localcontext() as ctx:
            ctx.capitals=0
            actual=experiment(session,NoTrade(),dataset=data,config=cfg,persist=False)
        assert semantic(actual)==semantic(reference), (actual.config_hash,reference.config_hash)

def test_gap_quality_verdict_is_independent_of_ambient_context(db):
    seed(db,[bar(0),bar(2)])
    results=[]
    with Session(db) as session:
        for precision in [6,9,28,60]:
            with localcontext() as ctx:
                ctx.prec=precision
                out=experiment(session,NoTrade(),end=START+timedelta(hours=2),policy=DataQualityPolicy(max_missing_fraction=D('0.3333333')),persist=False)
                results.append((precision,out.status.value,out.invalid_reason))
    assert all(status=='invalid' and reason=='missing_intervals' for _,status,reason in results),results

@pytest.mark.parametrize('length',[2,3,4,5,6])
def test_each_walkforward_slice_warmup_boundary(db,length):
    data=dataset([bar(i,str(10+i%5)) for i in range(30)])
    strategy=MovingAverageCrossover(fast=1,slow=3)
    with Session(db) as session:
        with patch('app.backtest.service.run_backtest',wraps=run_backtest) as engine:
            windows=run_walk_forward(session,strategy,data,train=length,validation=length,test=length,config=config(),persist=True)
            session.commit()
            outcomes=[o for w in windows for o in w.outcomes]
            assert len(windows)>=2 and {role for w in windows for role in ('train','validation','test')}
            if length<5:
                assert all(o.status.value=='invalid' and o.invalid_reason=='insufficient_warmup' and o.result is None for o in outcomes)
                assert engine.call_count==0
            else:
                assert all(o.completed for o in outcomes)
                assert engine.call_count>0
            assert session.query(Experiment).count()==len(outcomes)

@pytest.mark.parametrize('side',[Signal.ENTER,Signal.EXIT])
@pytest.mark.parametrize('offset_seconds',[-1,0,1])
def test_runtime_signal_close_guard_boundary(side,offset_seconds):
    bars=[bar(i) for i in range(5)]
    signal_index=0 if side is Signal.ENTER else 2
    bars[signal_index]=dataclasses.replace(bars[signal_index],close_time=bars[signal_index].close_time+timedelta(seconds=offset_seconds))
    result=run_backtest(dataset(bars),Scripted({0:Signal.ENTER,2:Signal.EXIT}),config())
    target=next(o for o in result.orders if o.signal_bar_index==signal_index)
    if offset_seconds>0:
        assert target.status.value=='rejected_signal_not_closed' and target.fill_price is None
    else:assert target.filled and target.execution_bar_open_time>=target.signal_bar_close_time

@pytest.mark.parametrize('index',[0,2,4])
@pytest.mark.parametrize('offset_seconds',[-1,1])
def test_loader_rejects_shrunk_or_stretched_candles(db,index,offset_seconds):
    seed(db,[bar(i) for i in range(5)])
    with db.begin() as connection:
        connection.execute(OhlcvCandle.__table__.update().where(OhlcvCandle.open_time==START+timedelta(hours=index)).values(close_time=START+timedelta(hours=index+1,seconds=offset_seconds)))
    with Session(db) as session:
        out=experiment(session,persist=True)
        session.commit()
        assert out.status.value=='invalid' and out.invalid_reason=='inconsistent_candle_duration'
        assert session.query(SimulatedOrder).count()==0

@pytest.mark.parametrize('issue_index,severity,expected',[(-2,'rejected','completed'),(-1,'rejected','invalid'),(5,'rejected','invalid'),(6,'rejected','completed'),(-1,'warning','completed'),(5,'warning','completed')])
def test_requested_boundaries_are_closed_and_separate_from_actual(db,issue_index,severity,expected):
    seed(db,[bar(i) for i in range(5)])
    with Session(db) as session:
        session.add(DataQualityIssue(exchange=EX,symbol=SYMBOL,timeframe='1h',open_time=START+timedelta(hours=issue_index),kind=DataQualityKind.DUPLICATE_CANDLE,severity=DataQualitySeverity(severity),detail='synthetic boundary',context={}))
        session.flush()
        out=experiment(session,NoTrade(),start=START-timedelta(hours=1),end=START+timedelta(hours=5))
        session.commit()
        assert out.status.value==expected
        row=session.scalar(select(Experiment))
        assert row.requested_start==START-timedelta(hours=1) and row.requested_end==START+timedelta(hours=5)
        if expected=='completed':
            assert row.period_start==START and row.period_end==START+timedelta(hours=5)
            if severity=='warning':assert row.data_quality_warnings
        else:assert out.invalid_reason=='rejected_quality_issue'

@pytest.mark.parametrize('offset',[-1,0,1])
def test_sql_execution_close_constraint_is_enforced(db,offset):
    seed(db,[bar(i) for i in range(5)])
    with Session(db) as session:
        out=experiment(session);session.commit()
        source=session.scalar(select(SimulatedOrder).where(SimulatedOrder.sequence==1))
        values={c.name:getattr(source,c.name) for c in SimulatedOrder.__table__.columns if c.name!='id'}
        values['sequence']=900
        values['execution_bar_open_time']=source.signal_bar_close_time+timedelta(seconds=offset)
        if offset<0:
            with pytest.raises(IntegrityError) as raised:session.execute(SimulatedOrder.__table__.insert().values(**values))
            assert 'fill_after_signal_close' in str(raised.value)
            session.rollback()
        else:
            session.execute(SimulatedOrder.__table__.insert().values(**values));session.commit()
            assert session.query(SimulatedOrder).filter_by(sequence=900).count()==1
