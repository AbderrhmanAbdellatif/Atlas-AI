"""Actual Phase 2 PARTIAL runs passed to the Phase 3 dataset policy."""
from datetime import timedelta
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.collectors.exchange import PublicExchange
from app.collectors.service import collect_series
from app.backtest.service import run_experiment
from app.database.models import DataQualityIssue,Experiment
from app.strategies.baselines import NoTrade
from test_phase2_review import Client,settings,row
from test_phase3_review import db,START,SYMBOL,config

@pytest.mark.parametrize('kind',['gap','warning','conflict_first','conflict_middle','conflict_last'])
def test_partial_collection_quality_is_honored_over_requested_range(db,kind):
    if kind=='gap':pages=[[row(0),row(2)]]
    elif kind=='warning':pages=[[row(1),row(0),row(2)]]
    else:
        conflict={'conflict_first':0,'conflict_middle':1,'conflict_last':2}[kind]
        rows=[]
        for index in range(3):
            rows.append(row(index))
            if index==conflict:rows.append(row(index,'11'))
        # Keep both terminal duplicates on the same returned page so the
        # source conflict is actually observed before the present cutoff.
        pages=[rows[:2],rows[2:]]
    cfg=settings();now=START+timedelta(hours=3,minutes=30)
    with Session(db) as session:
        collection=collect_series(session,PublicExchange(Client(pages),cfg),SYMBOL,'1h',settings=cfg,since=START,now=now)
        assert collection.status.value=='partial'
        issues=[(issue.kind,issue.severity,issue.open_time) for issue in session.scalars(select(DataQualityIssue))]
        assert issues
        backtest=run_experiment(session,NoTrade(),exchange='independent',symbol=SYMBOL,timeframe='1h',config=config(),start=START,end=START+timedelta(hours=2),now=now)
        session.commit()
        expected='completed' if kind=='warning' else 'invalid'
        assert backtest.status.value==expected,f'{kind}: collected {collection}; issues={issues}; backtest={backtest.status}'
        stored=session.scalar(select(Experiment))
        assert stored.status==expected
        if kind=='warning':assert stored.data_quality_warnings
