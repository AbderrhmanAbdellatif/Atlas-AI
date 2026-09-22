import json,dataclasses,importlib.util
from datetime import UTC,datetime,timedelta
from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from app.backtest.config import BacktestConfig
from app.backtest.service import run_experiment
from app.database.session import get_engine
from app.strategies.base import Signal
class Strategy:
    name='qa_phase3';version='1';warmup_bars=0
    def parameters(self):return {}
    def decide(self,history,position):
        return {0:Signal.ENTER,2:Signal.EXIT}.get(history.cursor,Signal.HOLD)
start=datetime(2026,1,1,tzinfo=UTC)
with Session(get_engine()) as session:
    results=[run_experiment(session,Strategy(),exchange='qa-public',symbol='BTC/USDT',timeframe='1h',start=start,end=start+timedelta(hours=4),now=start+timedelta(hours=5),config=BacktestConfig(initial_capital=Decimal('100'),fee_bps=Decimal('0'),slippage_bps=Decimal('0'))) for _ in range(2)]
    session.commit()
    a,b=results
    assert a.completed and b.completed
    assert a.experiment_id!=b.experiment_id
    assert (a.config_hash,a.dataset_fingerprint)==(b.config_hash,b.dataset_fingerprint)
    assert json.dumps(dataclasses.asdict(a.result),sort_keys=True,default=str)==json.dumps(dataclasses.asdict(b.result),sort_keys=True,default=str)
    assert a.metrics==b.metrics and a.metrics.trades==1 and a.result.final_equity==100
    print({'determinism':'PASS','config_hash':a.config_hash,'dataset_fingerprint':a.dataset_fingerprint,'trades':a.metrics.trades,'final_equity':str(a.result.final_equity)})
    for table in ['experiments','simulated_orders','simulated_trades']:
        assert session.scalar(text(f'SELECT count(*) FROM {table}'))>0
        for sql in [f'UPDATE {table} SET id=id',f'DELETE FROM {table}']:
            try:
                with session.begin_nested():session.execute(text(sql))
            except DBAPIError as exc:
                assert getattr(exc.orig,'sqlstate',None)=='23001'
            else:raise AssertionError(sql+' was allowed')
    print('Six direct SQL UPDATE/DELETE attempts rejected by PostgreSQL immutability triggers')
assert importlib.util.find_spec('freqtrade') is None
print('Freqtrade absent from image runtime')
