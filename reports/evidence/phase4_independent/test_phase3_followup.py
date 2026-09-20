"""Targeted completion of independent Phase 3 acceptance cases."""
import importlib.util
from decimal import Decimal as D
from datetime import timedelta
import pytest
from sqlalchemy import select,text
from sqlalchemy.orm import Session
from app.backtest.engine import run_backtest
from app.backtest.service import run_experiment
from app.evaluation.metrics import compute_metrics
from app.database.models import OhlcvCandle,Experiment,SimulatedOrder,SimulatedTrade,ImmutableExperimentError
from app.collectors.exchange import PublicExchange
from app.config import Settings
from app.strategies.base import Signal
from test_phase3_review import db,seed,bar,dataset,config,Scripted,experiment,START,EX,SYMBOL

def test_benchmark_computed_by_service_matches_manual_accounting():
    data=dataset([bar(0,'7'),bar(1,'10','12'),bar(2,'13','14'),bar(3,'15')])
    with Session() as session:
        outcome=run_experiment(session,Scripted({0:Signal.ENTER,2:Signal.EXIT}),exchange=EX,symbol=SYMBOL,timeframe='1h',dataset=data,config=config(fee_bps=D('100'),slippage_bps=D('1000')),persist=False)
    assert outcome.completed
    assert outcome.metrics.benchmark_return==D('.3501')
    assert outcome.metrics.total_return==D('.20295') and outcome.metrics.excess_return==D('-.14715')

def test_all_losses_metrics_match_manual_two_trade_example():
    result=run_backtest(dataset([bar(i,p) for i,p in enumerate(['9','10','8','10','8'])]),Scripted({0:Signal.ENTER,1:Signal.EXIT,2:Signal.ENTER,3:Signal.EXIT}),config())
    m=compute_metrics(result,timeframe='1h')
    assert (m.final_equity,m.trades,m.wins,m.losses,m.win_rate,m.average_trade_return,m.total_return,m.max_drawdown,m.exposure,m.turnover)==(D('640'),2,0,2,D('0'),D('-.2'),D('-.36'),D('.36'),D('.4'),D('3.24'))

def test_exit_cannot_execute_before_signal_candle_close(db):
    seed(db,[bar(i) for i in range(5)])
    with db.begin() as connection:
        connection.execute(OhlcvCandle.__table__.update().where(OhlcvCandle.open_time==START+timedelta(hours=2)).values(close_time=START+timedelta(hours=4)))
    with Session(db) as session:
        result=experiment(session)
        assert result.status.value=='invalid',f'{result.status}: EXIT bar closes at 04:00 but execution={result.result.orders[-1] if result.result else None}'

def test_orm_immutability_for_each_record_type(db):
    seed(db,[bar(i,str(10+i)) for i in range(5)])
    with Session(db) as session:
        assert experiment(session).completed;session.commit()
        for model in [Experiment,SimulatedOrder,SimulatedTrade]:
            row=session.scalar(select(model).limit(1))
            with pytest.raises(ImmutableExperimentError):
                row.id=row.id;session.flush()
            session.rollback()
            row=session.scalar(select(model).limit(1))
            with pytest.raises(ImmutableExperimentError):
                session.delete(row);session.flush()
            session.rollback()

def test_supported_exchange_surface_and_installed_runtime_are_simulation_only():
    assert importlib.util.find_spec('freqtrade') is None
    client=PublicExchange.create(Settings(_env_file=None))
    try:
        for name in ['create_order','cancel_order','withdraw','deposit','transfer','transfer_out','set_leverage','fetch_balance','fetch_positions','create_market_order']:
            assert getattr(client.client,name,None) is None,name
        for name in ['apiKey','secret','password','uid']:
            assert not getattr(client.client,name,None)
        assert not client.client.verbose and client.client.enableRateLimit
    finally:client.close()
