"""Real PostgreSQL migration over preexisting Phase 3 data, own disposable DB."""
from datetime import timedelta
from pathlib import Path
from decimal import Decimal
import json,subprocess,sys,os
import pytest
from sqlalchemy import text,select,inspect
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError
from app.backtest.dataset import Dataset
from app.database.models import SimulatedOrder
from app.strategies.base import Signal
from test_phase3_review import db,bar,config,experiment,Scripted,EX,SYMBOL,START
import dataclasses

MINUTES={'1m':1,'3m':3,'5m':5,'15m':15,'30m':30,'1h':60,'2h':120,'4h':240,'6h':360,'8h':480,'12h':720,'1d':1440,'3d':4320,'1w':10080}
OUT=Path(__file__).resolve().parent

def alembic(label,*args,success=True):
    cmd=[sys.executable,'-m','alembic',*args]
    p=subprocess.run(cmd,capture_output=True,text=True,timeout=90)
    (OUT/(label+'.log')).write_text(p.stdout+p.stderr,encoding='utf-8')
    (OUT/(label+'.exit')).write_text(str(p.returncode))
    if success:assert p.returncode==0,p.stderr
    else:assert p.returncode!=0
    return p

@pytest.mark.parametrize('db',['postgres'],indirect=True)
def test_populated_backfill_uses_each_experiment_timeframe_and_retains_data(db):
    with Session(db) as session:
        for tf,minutes in MINUTES.items():
            bars=tuple(dataclasses.replace(bar(i),open_time=START+timedelta(minutes=minutes*i),close_time=START+timedelta(minutes=minutes*(i+1))) for i in range(3))
            result=experiment(session,Scripted({0:Signal.ENTER,1:Signal.EXIT,2:Signal.ENTER}),dataset=Dataset(EX,SYMBOL,tf,bars),timeframe=tf)
            assert result.completed
        session.commit()
    with db.connect() as connection:
        before=[dict(r) for r in connection.execute(text('SELECT * FROM simulated_orders ORDER BY id')).mappings()]
        assert len(before)==42
    for cycle in [1,2]:
        alembic(f'backfill-{cycle}-downgrade','downgrade','687b325adec0')
        assert 'signal_bar_close_time' not in {c['name'] for c in inspect(db).get_columns('simulated_orders')}
        with db.begin() as connection:
            # The immutability trigger must already be restored on downgrade.
            with pytest.raises(DBAPIError) as raised:
                connection.execute(text('UPDATE simulated_orders SET status=status'))
            assert raised.value.orig.sqlstate=='23001'
        alembic(f'backfill-{cycle}-upgrade','upgrade','head')
        alembic(f'backfill-{cycle}-check','check')
        names={x['name'] for x in inspect(db).get_check_constraints('simulated_orders')}
        assert {'ck_simulated_orders_fill_after_signal_close','ck_simulated_orders_signal_bar_closes_after_open'}<=names
        with db.connect() as connection:
            after=[dict(r) for r in connection.execute(text('SELECT * FROM simulated_orders ORDER BY id')).mappings()]
            assert after==before
            rows=connection.execute(text('SELECT o.signal_bar_open_time,o.signal_bar_close_time,e.timeframe FROM simulated_orders o JOIN experiments e ON e.id=o.experiment_id')).all()
            assert all(close-open_==timedelta(minutes=MINUTES[tf]) for open_,close,tf in rows)
        with Session(db) as session:
            first=session.scalar(select(SimulatedOrder).order_by(SimulatedOrder.id))
            values={c.name:getattr(first,c.name) for c in SimulatedOrder.__table__.columns if c.name!='id'}
            values.update(sequence=999,execution_bar_open_time=first.signal_bar_close_time-timedelta(seconds=1))
            with pytest.raises(DBAPIError) as raised:session.execute(SimulatedOrder.__table__.insert().values(**values))
            assert raised.value.orig.sqlstate=='23514'
            assert raised.value.orig.diag.constraint_name=='ck_simulated_orders_fill_after_signal_close'
            session.rollback()
            with pytest.raises(DBAPIError) as raised:session.execute(text('DELETE FROM simulated_orders'))
            assert raised.value.orig.sqlstate=='23001'
            session.rollback()
    (OUT/'backfill-evidence.json').write_text(json.dumps({'timeframes':MINUTES,'orders_preserved':42,'cycles':2,'expired_orders_preserved':14,'constraint_sqlstate':'23514','immutability_sqlstate':'23001'},indent=2))

@pytest.mark.parametrize('db',['postgres'],indirect=True)
def test_invalid_legacy_fill_causes_atomic_upgrade_rollback(db):
    from test_phase3_review import dataset
    with Session(db) as session:
        out=experiment(session,dataset=dataset([bar(i) for i in range(5)]));session.commit()
        row=session.scalar(select(SimulatedOrder).limit(1));parent=row.experiment_id
    alembic('atomic-downgrade','downgrade','687b325adec0')
    with db.begin() as connection:
        connection.execute(text("INSERT INTO simulated_orders(experiment_id,sequence,side,status,signal_bar_open_time,execution_bar_open_time,quantity,notional,fee) VALUES (:parent,999,'buy','filled',:start,:early,1,1,0)"),dict(parent=parent,start=START,early=START+timedelta(minutes=30)))
    failed=alembic('atomic-upgrade-expected-rejection','upgrade','head',success=False)
    assert 'fill_after_signal_close' in failed.stderr
    assert 'signal_bar_close_time' not in {c['name'] for c in inspect(db).get_columns('simulated_orders')}
    with db.connect() as connection:
        assert connection.scalar(text('SELECT version_num FROM alembic_version'))=='687b325adec0'
        assert connection.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname='simulated_orders_immutable'"))==1
