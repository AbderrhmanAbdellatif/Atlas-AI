"""Seed two exact configurations in an OWN disposable DB before restart."""
import dataclasses,json,os
from pathlib import Path
from datetime import UTC,datetime,timedelta
from decimal import Decimal as D
from sqlalchemy.orm import Session
from app.database.session import get_engine
from app.database.models import Experiment,SimulatedOrder,SimulatedTrade
from app.collectors.ohlcv import Candle
from app.collectors.repository import store_candles
from app.backtest.config import BacktestConfig
from app.backtest.service import run_experiment
from app.strategies.base import Signal

class Strategy:
    name='qa-p3a-restart';version='1';warmup_bars=0
    def parameters(self):return {'entry':0}
    def decide(self,history,position):return Signal.ENTER if history.cursor==0 else Signal.HOLD

start=datetime(2026,1,1,tzinfo=UTC);symbol='BTC/USDT';exchange='qa-p3a-restart'
records=[]
with Session(get_engine()) as session:
    store_candles(session,exchange,[Candle(symbol,'1h',start+timedelta(hours=i),D(p),D(p),D(p),D(p),D('1')) for i,p in enumerate(['10','10','20'])]);session.commit()
    for threshold,status,equity in [('10','filled','20'),('10.'+'0'*59+'1','skipped_min_notional','10')]:
        cfg=BacktestConfig(initial_capital=D('10'),fee_bps=D('0'),slippage_bps=D('0'),min_order_quote=D(threshold),quantity_precision=0)
        out=run_experiment(session,Strategy(),exchange=exchange,symbol=symbol,timeframe='1h',config=cfg,start=start,end=start+timedelta(hours=2),now=start+timedelta(days=1))
        session.commit()
        assert out.completed and out.result.orders[0].status.value==status and out.result.final_equity==D(equity)
        row=session.get(Experiment,out.stored_id)
        assert D(row.config['min_order_quote'])==cfg.min_order_quote
        records.append({'experiment_id':out.experiment_id,'threshold':threshold,'status':status,'config_hash':out.config_hash,'dataset_fingerprint':out.dataset_fingerprint,'config':row.config,'metrics':out.metrics.as_dict(),'result':json.loads(json.dumps(dataclasses.asdict(out.result),default=str,sort_keys=True))})
    assert records[0]['config_hash']!=records[1]['config_hash']
    assert records[0]['dataset_fingerprint']==records[1]['dataset_fingerprint']
Path(os.getenv('ATLAS_QA_REPLAY_STATE','/tmp/qa-p3a-replay.json')).write_text(json.dumps(records,indent=2))
print(json.dumps({'phase':'before-restart','stored_experiments':len(records),'thresholds_exact':True,'hashes_different':True,'statuses':[r['status'] for r in records],'equities':['20','10']}))
