"""Run after container restart: real NUMERIC, run completion and persistence."""
from decimal import Decimal
from sqlalchemy import select,text
from sqlalchemy.orm import Session
from app.database.session import get_engine
from app.database.models import OhlcvCandle,CollectionRun,DataQualityIssue
with Session(get_engine()) as session:
    candles=list(session.scalars(select(OhlcvCandle).order_by(OhlcvCandle.volume)))
    assert [c.volume for c in candles]==[Decimal('0')]*4+[Decimal('1e-18')]
    assert all(not c.volume.is_signed() for c in candles)
    for zero in map(Decimal,['0','-0','0.0','-0.0']):
        eq=list(session.scalars(select(OhlcvCandle.id).where(OhlcvCandle.volume==zero)))
        ge=list(session.scalars(select(OhlcvCandle.id).where(OhlcvCandle.volume>=zero)))
        lt=list(session.scalars(select(OhlcvCandle.id).where(OhlcvCandle.volume<zero)))
        assert (len(eq),len(ge),len(lt))==(4,5,0)
    rendered=list(session.scalars(text('SELECT volume::text FROM ohlcv_candles ORDER BY volume')))
    assert all(not v.startswith('-') for v in rendered)
    runs=list(session.scalars(select(CollectionRun).order_by(CollectionRun.id)))
    assert [(r.candles_stored,r.duplicates_skipped,r.status) for r in runs]==[(5,0,'succeeded'),(0,5,'succeeded')]
    assert all(r.finished_at is not None for r in runs)
    assert list(session.scalars(select(DataQualityIssue)))==[]
    print({'stored_volumes':rendered,'rows':len(candles),'completed_runs':len(runs),'sql_comparisons':'PASS','restart_persistence':'PASS'})
