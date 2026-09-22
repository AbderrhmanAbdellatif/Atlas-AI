"""Independent Phase 3 acceptance probes. Deterministic synthetic market data."""
import dataclasses
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC,datetime,timedelta
from decimal import Decimal,localcontext,ROUND_HALF_UP
from pathlib import Path
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Column,Integer,MetaData,Table,create_engine,select,func,text,event,insert
from sqlalchemy.exc import DBAPIError,StatementError
from sqlalchemy.orm import Session

from app.backtest.bars import Bar,BarHistory,LookAheadError
from app.backtest.config import BacktestConfig,config_hash
from app.backtest.dataset import Dataset,load_dataset,InvalidDatasetError,DataQualityPolicy
from app.backtest.engine import run_backtest
from app.backtest.service import run_experiment,run_walk_forward
from app.collectors.ohlcv import Candle
from app.collectors.repository import store_candles
from app.database.base import Base,SignedExactDecimal
from app.database.models import OhlcvCandle,Experiment,SimulatedOrder,SimulatedTrade,DataQualityIssue,DataQualityKind,DataQualitySeverity
from app.evaluation.metrics import compute_metrics
from app.strategies.base import Signal,describe
from app.strategies.baselines import NoTrade,BuyAndHold,MovingAverageCrossover

D=Decimal
START=datetime(2026,1,1,tzinfo=UTC)
EX='qa-p3';SYMBOL='BTC/USDT'

def bar(i,price='10',close=None,close_hours=1):
    p=D(price);c=p if close is None else D(close)
    return Bar(START+timedelta(hours=i),START+timedelta(hours=i+close_hours),p,max(p,c),min(p,c),c,D('1'))

def dataset(bars):return Dataset(EX,SYMBOL,'1h',tuple(bars))

def config(**changes):
    return dataclasses.replace(BacktestConfig(initial_capital=D('1000'),fee_bps=D('0'),slippage_bps=D('0'),min_order_quote=D('0'),quantity_precision=0),**changes)

class Scripted:
    name='qa-scripted';version='1';warmup_bars=0
    def __init__(self,signals):self.signals=signals
    def parameters(self):return {str(i):v.value for i,v in self.signals.items()}
    def decide(self,history,position):return self.signals.get(history.cursor,Signal.HOLD)

def canonical(result):return json.dumps(dataclasses.asdict(result),sort_keys=True,default=str)

@pytest.fixture(params=['sqlite','postgres'])
def db(request):
    if request.param=='postgres':
        url=os.getenv('ATLAS_TEST_DATABASE_URL')
        if not url:pytest.skip('Disposable PostgreSQL URL absent')
        engine=create_engine(url)
        Base.metadata.drop_all(engine)
        with engine.begin() as connection:connection.execute(text('DROP TABLE IF EXISTS alembic_version'))
        cfg=Config(str(Path.cwd()/'alembic.ini'))
        cfg.set_main_option('sqlalchemy.url',url)
        command.upgrade(cfg,'head')
    else:
        engine=create_engine('sqlite://')
        Base.metadata.create_all(engine)
    yield engine
    engine.dispose()

def seed(db,bars):
    with Session(db) as session:
        store_candles(session,EX,[Candle(SYMBOL,'1h',b.open_time,b.open,b.high,b.low,b.close,b.volume) for b in bars])
        session.commit()

def experiment(session,strategy=None,**kwargs):
    params=dict(exchange=EX,symbol=SYMBOL,timeframe='1h',config=config(),start=START,end=START+timedelta(hours=4),now=START+timedelta(days=2))
    params.update(kwargs)
    return run_experiment(session,strategy or Scripted({0:Signal.ENTER,2:Signal.EXIT}),**params)

@pytest.mark.parametrize('mutated_index',[1,2,4])
def test_future_ohlcv_changes_do_not_change_past_decisions(mutated_index):
    bars=[bar(i,str(10+i)) for i in range(6)]
    class Observer(Scripted):
        def decide(self,history,position):
            visible=history.bars(10000)
            assert all(b.open_time<=history.current.open_time for b in visible)
            assert tuple(history)==history[:]==history.bars()
            assert len(history[::-1])==len(history)
            with pytest.raises(LookAheadError):history[len(history)]
            with pytest.raises(LookAheadError):history[-len(history)-1]
            assert history.closes(10000)==tuple(b.close for b in visible)
            assert not any(hasattr(history,n) or hasattr(position,n) for n in ['session','engine','exchange','buy','sell'])
            with pytest.raises(dataclasses.FrozenInstanceError):history.current.close=D('999')
            with pytest.raises(dataclasses.FrozenInstanceError):position.quantity=D('999')
            return Signal.ENTER if history.current.close>D('11') and not position.is_open else Signal.HOLD
    a=run_backtest(dataset(bars),Observer({}),config())
    altered=bars.copy();altered[mutated_index]=dataclasses.replace(bar(mutated_index,'100','120'),volume=D('300'))
    b=run_backtest(dataset(altered),Observer({}),config())
    assert a.decisions[:mutated_index]==b.decisions[:mutated_index]
    assert [o for o in a.orders if o.execution_bar_index is not None and o.execution_bar_index<mutated_index]==[o for o in b.orders if o.execution_bar_index is not None and o.execution_bar_index<mutated_index]

@pytest.mark.parametrize('kind',['profit','loss','none','open','sequential'])
def test_manual_cash_quantity_pnl_and_fees(kind):
    if kind in ('profit','loss'):
        last='15' if kind=='profit' else '5'
        data=dataset([bar(0,'7'),bar(1,'10','12'),bar(2,'13','14'),bar(3,last)])
        result=run_backtest(data,Scripted({0:Signal.ENTER,2:Signal.EXIT}),config(fee_bps=D('100'),slippage_bps=D('1000')))
        assert result.filled_orders[0].fill_price==D('11') and result.filled_orders[0].quantity==90
        assert result.equity_curve[1].cash==D('.1')
        expected=(D('1202.95'),D('202.95'),D('22.05'),D('2205')) if kind=='profit' else (D('401.05'),D('-598.95'),D('13.95'),D('1395'))
        assert (result.final_cash,result.trades[0].pnl_quote,result.fees_paid,result.filled_notional)==expected
        assert result.final_equity==expected[0] and result.final_quantity==0
        assert [o.fee for o in result.filled_orders]==[D('9.9'),D('12.15') if kind=='profit' else D('4.05')]
    elif kind=='none':
        result=run_backtest(dataset([bar(i,str(10+i)) for i in range(4)]),NoTrade(),config())
        assert (result.final_cash,result.final_equity,result.final_quantity,result.fees_paid)==(1000,1000,0,0)
        assert result.orders==result.trades==()
    elif kind=='open':
        result=run_backtest(dataset([bar(0,'9'),bar(1,'10'),bar(2,'12')]),BuyAndHold(),config())
        assert (result.final_cash,result.final_quantity,result.final_equity,result.trades[0].pnl_quote)==(0,100,1200,200)
        assert result.trades[0].open_at_end and result.trades[0].exit_price is None
    else:
        result=run_backtest(dataset([bar(i,p) for i,p in enumerate(['9','10','12','8','9'])]),Scripted({0:Signal.ENTER,1:Signal.EXIT,2:Signal.ENTER,3:Signal.EXIT}),config())
        assert (result.final_cash,result.final_equity,result.final_quantity)==(1350,1350,0)
        assert [t.pnl_quote for t in result.trades]==[D('200'),D('150')]
    for order in result.filled_orders:
        assert order.execution_bar_index==order.signal_bar_index+1
        assert order.execution_bar_open_time>order.signal_bar_open_time

@pytest.mark.parametrize('side',[Signal.ENTER,Signal.EXIT])
def test_last_bar_entry_and_exit_expire_without_fill(side):
    signals={3:side}
    if side==Signal.EXIT:signals[0]=Signal.ENTER
    result=run_backtest(dataset([bar(i) for i in range(4)]),Scripted(signals),config())
    assert result.orders[-1].status.value=='expired_no_next_bar'
    assert result.orders[-1].execution_bar_open_time is None
    assert result.final_quantity==(100 if side==Signal.EXIT else 0)

def test_metrics_match_independent_decimal_formulas():
    data=dataset([bar(0,'7'),bar(1,'10','12'),bar(2,'13','14'),bar(3,'15')])
    cfg=config(fee_bps=D('100'),slippage_bps=D('1000'))
    result=run_backtest(data,Scripted({0:Signal.ENTER,2:Signal.EXIT}),cfg)
    metrics=compute_metrics(result,timeframe='1h',benchmark_return=D('.3501'))
    with localcontext() as ctx:
        ctx.prec=70
        q=lambda n:n.quantize(D('1e-12'),rounding=ROUND_HALF_UP)
        equities=list(map(D,['1000','1080.1','1260.1','1202.95']))
        returns=[b/a-1 for a,b in zip(equities,equities[1:])]
        mean=sum(returns)/3;sd=(sum((x-mean)**2 for x in returns)/2).sqrt()
        expected=[D('.20295'),D('.3501'),D('-.14715'),1,1,0,D('1'),q(D('202.95')/D('999.9')),q((D('1260.1')-D('1202.95'))/D('1260.1')),q(sd*D('8760').sqrt()),q(mean/sd*D('8760').sqrt()),D('.5'),D('2.205'),D('22.05')]
    assert [metrics.total_return,metrics.benchmark_return,metrics.excess_return,metrics.trades,metrics.wins,metrics.losses,metrics.win_rate,metrics.average_trade_return,metrics.max_drawdown,metrics.volatility,metrics.sharpe_ratio,metrics.exposure,metrics.turnover,metrics.fees_paid]==expected
    assert 'Not a prediction' in metrics.as_dict()['disclaimer']

@pytest.mark.parametrize('strategy',[NoTrade(),BuyAndHold(),Scripted({0:Signal.ENTER,1:Signal.EXIT})])
def test_flat_zero_trade_or_single_trade_metrics(strategy):
    metrics=compute_metrics(run_backtest(dataset([bar(i) for i in range(4)]),strategy,config()),timeframe='1h')
    assert metrics.total_return==metrics.max_drawdown==metrics.volatility==0
    assert metrics.sharpe_ratio is None
    assert metrics.wins==metrics.losses==0
    if metrics.trades==0:assert metrics.win_rate is None and metrics.average_trade_return is None

def test_repeated_outputs_and_one_input_identity_changes():
    data=dataset([bar(i,str(10+i)) for i in range(5)]);strategy=Scripted({0:Signal.ENTER,2:Signal.EXIT});cfg=config()
    assert canonical(run_backtest(data,strategy,cfg))==canonical(run_backtest(data,strategy,cfg))
    base=config_hash(cfg,describe(strategy))
    for changed in [dataclasses.replace(cfg,initial_capital=D('1001')),dataclasses.replace(cfg,fee_bps=D('10')),dataclasses.replace(cfg,slippage_bps=D('10')),dataclasses.replace(cfg,position_fraction=D('.5'))]:
        assert config_hash(changed,describe(strategy))!=base
        assert canonical(run_backtest(data,strategy,changed))!=canonical(run_backtest(data,strategy,cfg))
    strategy.version='2';assert config_hash(cfg,describe(strategy))!=base
    changed=list(data.bars);changed[-1]=bar(4,'50')
    assert dataset(changed).identity.fingerprint!=data.identity.fingerprint

def test_builtin_strategy_does_not_depend_on_ambient_decimal_precision():
    values=['10000000000.000000000000000000']*2+['10000000000.000000000000000001','10000000000.000000000000000002']
    data=dataset([bar(i,p) for i,p in enumerate(values)])
    results=[]
    for precision in [28,60]:
        with localcontext() as ctx:
            ctx.prec=precision
            results.append(run_backtest(data,MovingAverageCrossover(1,2),config(quantity_precision=18)))
    assert results[0].decisions==results[1].decisions

def test_metrics_do_not_depend_on_ambient_decimal_precision():
    result=run_backtest(dataset([bar(i,p) for i,p in enumerate(['10','11','13','12'])]),BuyAndHold(),config())
    values=[]
    for precision in [6,60]:
        with localcontext() as ctx:
            ctx.prec=precision
            values.append(compute_metrics(result,timeframe='1h'))
    assert values[0]==values[1]

@pytest.mark.parametrize('size',[0,1])
def test_empty_and_one_bar_dataset_refused(size):
    with pytest.raises(InvalidDatasetError):dataset([bar(i) for i in range(size)])

def test_walk_forward_enforces_warmup_per_slice():
    data=dataset([bar(i,str(10+i)) for i in range(12)])
    with Session(create_engine('sqlite://')) as session:
        runs=run_walk_forward(session,MovingAverageCrossover(1,3),data,train=2,validation=2,test=2,config=config(),persist=False)
    assert runs and all(o.status.value=='invalid' for w in runs for o in w.outcomes)

def test_signed_decimal_order_boundary_round_trip(db):
    values=list(map(D,['-99999999999999999999.999999999999999999','-1','-1e-18','-0','0','-0.0','0.0','1e-18','1','99999999999999999999.999999999999999999']))
    meta=MetaData();table=Table('qa_signed',meta,Column('id',Integer,primary_key=True),Column('amount',SignedExactDecimal()))
    meta.create_all(db)
    try:
        with db.begin() as connection:
            connection.execute(table.insert(),[{'id':i,'amount':v} for i,v in enumerate(values)])
            assert list(connection.scalars(select(table.c.amount).order_by(table.c.amount,table.c.id)))==values
            assert len(list(connection.scalars(select(table.c.id).where(table.c.amount==0))))==4
            assert len(list(connection.scalars(select(table.c.id).where(table.c.amount>=0))))==7
            assert len(list(connection.scalars(select(table.c.id).where(table.c.amount<0))))==3
            assert connection.scalar(text('SELECT count(DISTINCT amount) FROM qa_signed'))==7
    finally:meta.drop_all(db)

@pytest.mark.parametrize('value',['-1e20','1e20','1e-19','-1e-19','NaN','Infinity'])
def test_signed_decimal_rejects_out_of_domain(db,value):
    meta=MetaData();table=Table('qa_signed_invalid',meta,Column('id',Integer,primary_key=True),Column('amount',SignedExactDecimal()))
    meta.create_all(db)
    try:
        with db.begin() as connection:
            with pytest.raises(StatementError):connection.execute(table.insert().values(id=1,amount=D(value)))
    finally:meta.drop_all(db)

@pytest.mark.parametrize('kind',['gap','forming','stale','rejected','warning','warmup','duplicate'])
def test_dataset_quality_policy_actual_database(db,kind):
    bars=[bar(i) for i in range(5)]
    if kind=='gap':bars.pop(2)
    seed(db,bars)
    with Session(db) as session:
        if kind=='duplicate':
            with pytest.raises(DBAPIError):store_candles_duplicate_direct(session)
            session.rollback();return
        if kind in ('rejected','warning'):
            session.add(DataQualityIssue(exchange=EX,symbol=SYMBOL,timeframe='1h',kind=DataQualityKind.INCONSISTENT_OHLC if kind=='rejected' else DataQualityKind.OUT_OF_ORDER,severity=DataQualitySeverity.REJECTED if kind=='rejected' else DataQualitySeverity.WARNING,detail='synthetic QA issue',open_time=START+timedelta(hours=2)))
            session.commit()
        strategy=MovingAverageCrossover(1,4) if kind=='warmup' else NoTrade()
        kwargs={}
        if kind=='forming':kwargs['now']=START+timedelta(hours=4,minutes=30)
        if kind=='stale':kwargs['end']=None
        outcome=experiment(session,strategy,**kwargs)
        session.commit()
        assert outcome.status.value==('completed' if kind=='warning' else 'invalid')
        if kind=='warning':assert outcome.result.warnings
        assert session.scalar(select(func.count()).select_from(OhlcvCandle))==len(bars)

def store_candles_duplicate_direct(session):
    row=session.scalar(select(OhlcvCandle).limit(1))
    fields={column.name:getattr(row,column.name) for column in OhlcvCandle.__table__.columns if column.name!='id'}
    session.execute(insert(OhlcvCandle).values(**fields));session.flush()

def test_invalid_candle_duration_cannot_enable_execution_before_close(db):
    seed(db,[bar(i) for i in range(5)])
    with db.begin() as connection:
        connection.execute(OhlcvCandle.__table__.update().where(OhlcvCandle.open_time==START).values(close_time=START+timedelta(hours=2)))
    with Session(db) as session:
        outcome=experiment(session,Scripted({0:Signal.ENTER}))
        assert outcome.status.value=='invalid',f'{outcome.status}: first close=02:00; fills={outcome.result.orders if outcome.result else None}'

def test_future_db_rows_do_not_reach_strategy_and_order_is_canonical(db):
    seed(db,[bar(i,str(10+i)) for i in reversed(range(7))])
    queries=[]
    def record(*args):queries.append(args[2])
    event.listen(db,'before_cursor_execute',record)
    class Spy(Scripted):
        calls=[]
        def decide(self,history,position):
            self.calls.append(len(queries))
            assert all(b.open_time<=history.current.open_time for b in history)
            return super().decide(history,position)
    try:
        with Session(db) as session:
            strategy=Spy({0:Signal.ENTER,2:Signal.EXIT})
            a=experiment(session,strategy,persist=False)
            assert len(set(strategy.calls))==1
            assert a.result.dataset['rows']==5
        with db.begin() as connection:
            connection.execute(OhlcvCandle.__table__.update().where(OhlcvCandle.open_time>START+timedelta(hours=4)).values(open=D('100'),high=D('100'),low=D('100'),close=D('100')))
        with Session(db) as session:b=experiment(session,Spy({0:Signal.ENTER,2:Signal.EXIT}),persist=False)
        assert canonical(a.result)==canonical(b.result)
    finally:event.remove(db,'before_cursor_execute',record)

def test_experiment_ids_replay_uniqueness_and_transaction_rollback(db):
    seed(db,[bar(i,str(10+i)) for i in range(5)])
    with Session(db) as session:
        rolled=experiment(session)
        assert rolled.completed
        session.rollback()
        for model in [Experiment,SimulatedOrder,SimulatedTrade]:assert session.scalar(select(func.count()).select_from(model))==0
        a=experiment(session);b=experiment(session);session.commit()
        assert a.experiment_id!=b.experiment_id and a.config_hash==b.config_hash and a.dataset_fingerprint==b.dataset_fingerprint
        assert a.metrics==b.metrics and canonical(a.result)==canonical(b.result)
        stored=session.scalar(select(Experiment).where(Experiment.id==a.stored_id))
        fields={c.name:getattr(stored,c.name) for c in Experiment.__table__.columns if c.name!='id'}
        with pytest.raises(DBAPIError):
            with session.begin_nested():session.execute(insert(Experiment).values(**fields))
        for order in session.scalars(select(SimulatedOrder)):
            assert order.execution_bar_open_time>order.signal_bar_open_time
        first=session.scalar(select(SimulatedOrder).limit(1))
        values={c.name:getattr(first,c.name) for c in SimulatedOrder.__table__.columns if c.name!='id'}
        values.update(sequence=999,execution_bar_open_time=first.signal_bar_open_time)
        with pytest.raises(DBAPIError):
            with session.begin_nested():session.execute(insert(SimulatedOrder).values(**values))

def test_direct_sql_immutability_for_all_result_tables(db):
    if db.dialect.name!='postgresql':pytest.skip('SQLite SQL trigger parity explicitly not promised')
    seed(db,[bar(i,str(10+i)) for i in range(5)])
    with Session(db) as session:
        assert experiment(session).completed;session.commit()
        for table in ['experiments','simulated_orders','simulated_trades']:
            assert session.scalar(text(f'SELECT count(*) FROM {table}'))>0
            for sql in [f'UPDATE {table} SET id=id',f'DELETE FROM {table}']:
                with pytest.raises(DBAPIError) as error:
                    with session.begin_nested():session.execute(text(sql))
                assert getattr(error.value.orig,'sqlstate',None)=='23001'

def test_concurrent_same_identity_creates_two_complete_experiments(db):
    if db.dialect.name!='postgresql':pytest.skip('Concurrent writer proof requires PostgreSQL')
    seed(db,[bar(i,str(10+i)) for i in range(5)])
    barrier=Barrier(2)
    def run():
        with Session(db) as session:
            barrier.wait(timeout=10)
            result=experiment(session);session.commit();return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(run) for _ in range(2)]
        a,b=[f.result(timeout=30) for f in futures]
    assert a.completed and b.completed and a.experiment_id!=b.experiment_id
    assert a.config_hash==b.config_hash and a.dataset_fingerprint==b.dataset_fingerprint and a.metrics==b.metrics
    with Session(db) as session:
        assert [session.scalar(select(func.count()).select_from(m)) for m in [Experiment,SimulatedOrder,SimulatedTrade]]==[2,4,2]
