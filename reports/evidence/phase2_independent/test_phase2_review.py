"""Independent deterministic contract probes; no exchange network access."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier

import ccxt
import pytest
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, func, select, event
from sqlalchemy.exc import DBAPIError, StatementError
from sqlalchemy.orm import Session

from app.collectors.exchange import PublicExchange, MarketInfo
from app.collectors.ohlcv import Candle, fetch_closed_candles, fetch_page, OhlcvFetchError
from app.collectors.repository import store_candles, load_candles, upsert_market
from app.collectors.service import collect_series
from app.collectors.timeframes import to_milliseconds, floor_to_timeframe, is_aligned
from app.config import Settings
from app.database.base import Base, ExactDecimal
from app.database.models import CollectionRun, CollectionStatus, DataQualityIssue, DataQualityKind, OhlcvCandle

START=datetime(2026,1,1,tzinfo=UTC)
SYMBOL='BTC/USDT'

def row(hour, price='10'):
    return [to_milliseconds(START+timedelta(hours=hour)),price,price,price,price,'1']

class Client:
    id='independent'
    has={'fetchOHLCV':True}
    timeframes={'1h':'1h'}
    markets={SYMBOL:{'id':'BTCUSDT','symbol':SYMBOL,'base':'BTC','quote':'USDT','type':'spot','active':True}}
    def __init__(self,pages,barrier=None):
        self.pages=list(pages);self.calls=[];self.barrier=barrier
    def load_markets(self,reload=False):
        return self.markets
    def fetch_ohlcv(self,symbol,timeframe,since,limit):
        self.calls.append(since)
        return self.pages.pop(0) if self.pages else []

def settings(**kwargs):
    return Settings(_env_file=None,ohlcv_page_limit=3,exchange_retry_backoff_seconds=0,**kwargs)

@pytest.fixture(params=['sqlite','postgres'])
def engine(request):
    if request.param=='postgres':
        url=os.getenv('ATLAS_TEST_DATABASE_URL')
        if not url:pytest.skip('QA disposable PostgreSQL URL absent')
        eng=create_engine(url)
    else:
        eng=create_engine('sqlite://')
    Base.metadata.create_all(eng)
    with eng.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):conn.execute(table.delete())
    yield eng
    eng.dispose()

def collect(engine,pages,now_hour=3):
    config=settings()
    ex=PublicExchange(Client(pages),config)
    with Session(engine) as session:
        result=collect_series(session,ex,SYMBOL,'1h',settings=config,since=START,now=START+timedelta(hours=now_hour,minutes=30))
        session.commit()
        issues=list(session.scalars(select(DataQualityIssue)))
        runs=list(session.scalars(select(CollectionRun)))
        return result,issues,runs

def test_short_page_does_not_silently_truncate_requested_history():
    client=Client([[row(0),row(1)],[row(2)]])
    result=fetch_closed_candles(PublicExchange(client,settings()),SYMBOL,'1h',START,now=START+timedelta(hours=3,minutes=30),settings=settings())
    assert [c.open_time for c in result.candles]==[START+timedelta(hours=h) for h in range(3)]

def test_full_page_boundary_keeps_newest_closed_and_drops_forming():
    client=Client([[row(0),row(1),row(2)],[row(3),row(4)]])
    result=fetch_closed_candles(PublicExchange(client,settings()),SYMBOL,'1h',START,now=START+timedelta(hours=4,minutes=30),settings=settings())
    assert [c.open_time for c in result.candles]==[START+timedelta(hours=h) for h in range(4)]
    assert len(set(c.open_time for c in result.candles))==4
    assert result.dropped_forming==1
    assert client.calls==[to_milliseconds(START),to_milliseconds(START+timedelta(hours=2))+1]

def test_conflicting_source_duplicates_are_recorded_not_overwritten(engine):
    result,issues,_=collect(engine,[[row(0),row(0,'11'),row(1)],[row(2)]])
    assert any(i.kind==DataQualityKind.DUPLICATE_CANDLE for i in issues),result
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(OhlcvCandle).where(OhlcvCandle.open_time==START))==0

def test_gap_warning_marks_run_partial(engine):
    result,issues,runs=collect(engine,[[row(0),row(2)]])
    assert any(i.kind==DataQualityKind.MISSING_INTERVAL for i in issues)
    assert result.status==CollectionStatus.PARTIAL,result
    assert runs[0].status==CollectionStatus.PARTIAL

def test_source_order_warning_is_persisted(engine):
    _,issues,_=collect(engine,[[row(1),row(0),row(2)]])
    assert any(i.kind==DataQualityKind.OUT_OF_ORDER for i in issues)

@pytest.mark.parametrize('badrow',[[None,'10','10','10','10','1'],[0,'bad','10','10','10','1']])
def test_malformed_external_rows_do_not_escape_and_leave_run_unfinished(engine,badrow):
    result,issues,runs=collect(engine,[[badrow,row(2)]])
    assert runs[0].finished_at is not None
    assert result.status in (CollectionStatus.PARTIAL,CollectionStatus.FAILED)
    assert issues or result.error_code

@pytest.mark.parametrize('value',['0','0.000000000000000001','0.1','99999999999999999999.999999999999999999'])
def test_supported_decimal_boundary_round_trip(engine,value):
    meta=MetaData()
    table=Table('qa_exact_decimal',meta,Column('id',Integer,primary_key=True),Column('value',ExactDecimal(),nullable=False))
    meta.drop_all(engine);meta.create_all(engine)
    try:
        with engine.begin() as conn:
            conn.execute(table.insert().values(id=1,value=Decimal(value)))
            assert conn.scalar(select(table.c.value))==Decimal(value)
    finally:meta.drop_all(engine)

def test_decimal_order_comparison_and_tenths_sum(engine):
    meta=MetaData();table=Table('qa_exact_order',meta,Column('id',Integer,primary_key=True),Column('value',ExactDecimal()))
    meta.drop_all(engine);meta.create_all(engine)
    try:
        with engine.begin() as conn:
            numbers=[Decimal('10'),Decimal('2'),Decimal('0.1'),Decimal('0'),Decimal('99999999999999999999.999999999999999999')]
            conn.execute(table.insert(),[{'id':i,'value':v} for i,v in enumerate(numbers)])
            assert list(conn.scalars(select(table.c.value).order_by(table.c.value)))==sorted(numbers)
            assert list(conn.scalars(select(table.c.value).where(table.c.value>Decimal('2')).order_by(table.c.value)))==sorted(numbers)[3:]
            conn.execute(table.delete())
            conn.execute(table.insert(),[{'id':i,'value':Decimal('0.1')} for i in range(10)])
            assert sum(conn.scalars(select(table.c.value)),Decimal(0))==Decimal('1.0')
    finally:meta.drop_all(engine)

@pytest.mark.parametrize('value',['100000000000000000000','NaN','Infinity','1.0000000000000000005'])
def test_invalid_or_out_of_domain_decimals_are_rejected(engine,value):
    meta=MetaData();table=Table('qa_exact_invalid',meta,Column('id',Integer,primary_key=True),Column('value',ExactDecimal()))
    meta.drop_all(engine);meta.create_all(engine)
    try:
        with pytest.raises((DBAPIError,StatementError,ValueError,ArithmeticError)):
            with engine.begin() as conn:conn.execute(table.insert().values(id=1,value=Decimal(value)))
    finally:meta.drop_all(engine)

def candle(hour=0):
    return Candle(SYMBOL,'1h',START+timedelta(hours=hour),*[Decimal('10')]*4,Decimal('1'))

def test_repeated_storage_counts_match_actual_rows(engine):
    with Session(engine) as session:
        first=store_candles(session,'independent',[candle()]);session.commit()
        second=store_candles(session,'independent',[candle()]);session.commit()
        actual=session.scalar(select(func.count()).select_from(OhlcvCandle))
        assert (first.stored,first.duplicates_skipped,second.stored,second.duplicates_skipped,actual)==(1,0,0,1,1)

def test_repeated_collection_reports_database_outcomes(engine):
    first,_,_=collect(engine,[[row(0),row(1),row(2)]])
    second,_,_=collect(engine,[[row(0),row(1),row(2)]])
    assert (first.stored,second.stored,second.duplicates_skipped)==(3,0,3)

def test_rollback_does_not_leave_candles(engine):
    with Session(engine) as session:
        store_candles(session,'independent',[candle()]);session.rollback()
        assert session.scalar(select(func.count()).select_from(OhlcvCandle))==0

def test_concurrent_overlapping_storage_counts_match_database(engine):
    if engine.dialect.name!='postgresql':pytest.skip('Concurrency proof requires PostgreSQL')
    barrier=Barrier(2)
    def worker():
        with Session(engine) as session:
            barrier.wait(timeout=10)
            result=store_candles(session,'independent',[candle(0),candle(1)])
            session.commit()
            return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(worker) for _ in range(2)]
        results=[f.result(timeout=20) for f in futures]
    with Session(engine) as s:actual=s.scalar(select(func.count()).select_from(OhlcvCandle))
    assert actual==2
    assert sum(r.stored for r in results)==actual,results
    assert sum(r.duplicates_skipped for r in results)==2,results

def test_weekly_alignment_uses_utc_for_offset_aware_input():
    monday_utc=datetime(2026,1,5,tzinfo=UTC)
    local=monday_utc.astimezone(timezone(timedelta(hours=3)))
    assert is_aligned(local,'1w')
    assert floor_to_timeframe(local,'1w')==monday_utc

def test_concurrent_collection_of_new_market_completes(engine):
    if engine.dialect.name!='postgresql':pytest.skip('Concurrency proof requires PostgreSQL')
    barrier=Barrier(2)
    def rendezvous(conn,cursor,statement,parameters,context,executemany):
        if statement.lstrip().startswith('SELECT') and 'FROM markets' in statement:
            barrier.wait(timeout=15)
    event.listen(engine,'after_cursor_execute',rendezvous)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(collect,engine,[[row(0),row(1),row(2)]]) for _ in range(2)]
            results=[f.result(timeout=25)[0] for f in futures]
        assert sum(r.stored for r in results)==3
        assert sum(r.duplicates_skipped for r in results)==3
    finally:event.remove(engine,'after_cursor_execute',rendezvous)

def test_public_wrapper_does_not_expose_order_placement():
    ex=PublicExchange.create(Settings(_env_file=None))
    try:
        assert not getattr(ex.client,'apiKey',None)
        assert not getattr(ex.client,'secret',None)
        assert not callable(getattr(ex.client,'create_order',None)), 'raw public client exposes create_order'
    finally:ex.close()

def test_concurrent_market_upsert_is_atomic(engine):
    if engine.dialect.name!='postgresql':pytest.skip('Concurrency proof requires PostgreSQL')
    barrier=Barrier(2)
    def rendezvous(conn,cursor,statement,parameters,context,executemany):
        if statement.lstrip().startswith('SELECT') and 'FROM markets' in statement:
            barrier.wait(timeout=15)
    def worker():
        with Session(engine) as session:
            upsert_market(session,MarketInfo('independent',SYMBOL,'BTC','USDT','spot',True,{}))
            session.commit()
    event.listen(engine,'after_cursor_execute',rendezvous)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(worker) for _ in range(2)]
            for f in futures:f.result(timeout=25)
    finally:event.remove(engine,'after_cursor_execute',rendezvous)

def test_timeout_and_rate_limit_retry_without_external_network():
    class RetryClient(Client):
        def fetch_ohlcv(self,*args):
            self.calls.append(args)
            if len(self.calls)==1:raise ccxt.RequestTimeout('synthetic')
            if len(self.calls)==2:raise ccxt.RateLimitExceeded('synthetic')
            return [row(0)]
    client=RetryClient([]);delays=[]
    config=Settings(_env_file=None,exchange_max_retries=2,exchange_retry_backoff_seconds=0.1)
    assert len(fetch_page(PublicExchange(client,config),SYMBOL,'1h',0,3,settings=config,sleep=delays.append))==1
    assert delays==[0.1,0.2]
