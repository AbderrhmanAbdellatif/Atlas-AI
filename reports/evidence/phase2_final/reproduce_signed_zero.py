"""Diagnostic reproduction. Exit 0 confirms the defect, not acceptance."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'phase2_final_snapshot'))
from test_phase2_review import Client,settings,START,SYMBOL,row
from app.collectors.exchange import PublicExchange
from app.collectors.ohlcv import Candle
from app.collectors.validation import check_candle
from app.collectors.service import collect_series
from app.database.base import Base
from app.database.models import CollectionRun,CollectionStatus,OhlcvCandle
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from datetime import timedelta
bad=row(0,'1');bad[5]='-0'
candle=Candle.from_ccxt(bad,SYMBOL,'1h')
assert check_candle(candle,'1h')==[]
print('Input passes candle validation: positive OHLC=1, volume=-0, valid UTC interval')
engine=create_engine('sqlite://')
Base.metadata.create_all(engine)
with Session(engine) as session:
    result=collect_series(session,PublicExchange(Client([[bad]]),settings()),SYMBOL,'1h',settings=settings(),since=START,now=START+timedelta(hours=1,minutes=30))
    print(result)
    assert result.status==CollectionStatus.FAILED
    assert session.scalar(select(func.count()).select_from(OhlcvCandle))==0
    assert session.scalar(select(CollectionRun)).status==CollectionStatus.FAILED
    print('DEFECT REPRODUCED: valid zero-volume candle loses the run on SQLite; durable FAILED record retained')
