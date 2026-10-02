"""Reload the original committed experiments AFTER PostgreSQL restart and replay."""
import dataclasses,json,os
from pathlib import Path
from datetime import UTC,datetime,timedelta
from decimal import Decimal as D
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.session import get_engine
from app.database.models import Experiment
from app.backtest.config import BacktestConfig
from app.backtest.service import run_experiment
from app.strategies.base import Signal

class Strategy:
    name='qa-p3a-restart';version='1';warmup_bars=0
    def parameters(self):return {'entry':0}
    def decide(self,history,position):return Signal.ENTER if history.cursor==0 else Signal.HOLD

records=json.loads(Path(os.getenv('ATLAS_QA_REPLAY_STATE','/tmp/qa-p3a-replay.json')).read_text())
start=datetime(2026,1,1,tzinfo=UTC)
with Session(get_engine()) as session:
    for record in records:
        row=session.scalar(select(Experiment).where(Experiment.experiment_id==record['experiment_id']))
        assert row is not None and row.config==record['config'] and row.metrics==record['metrics']
        assert (row.config_hash,row.dataset_fingerprint)==(record['config_hash'],record['dataset_fingerprint'])
        cfg=BacktestConfig.from_canonical(row.config)
        assert cfg.min_order_quote==D(record['threshold'])
        out=run_experiment(session,Strategy(),exchange='qa-p3a-restart',symbol='BTC/USDT',timeframe='1h',config=cfg,start=start,end=start+timedelta(hours=2),now=start+timedelta(days=1))
        session.commit()
        assert out.completed and out.experiment_id!=record['experiment_id']
        assert out.result.orders[0].status.value==record['status']
        assert (out.config_hash,out.dataset_fingerprint)==(record['config_hash'],record['dataset_fingerprint'])
        assert out.metrics.as_dict()==record['metrics']
        assert json.loads(json.dumps(dataclasses.asdict(out.result),default=str,sort_keys=True))==record['result']
print(json.dumps({'phase':'after-restart','reloaded_and_replayed':len(records),'exact_config':True,'same_hashes':True,'same_decisions_orders_trades_metrics_full_result':True}))
