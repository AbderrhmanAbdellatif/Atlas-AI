"""Targeted supported-domain check: Decimal('-0') equals Decimal('0')."""
from decimal import Decimal
from sqlalchemy import Column, Integer, MetaData, Table, select
from sqlalchemy.orm import Session
from app.database.base import ExactDecimal
from app.collectors.ohlcv import Candle
from app.collectors.repository import store_candles
from test_phase2_review import engine, START, SYMBOL

def test_signed_zero_preserves_database_numeric_comparison(engine):
    assert Decimal('-0') == Decimal('0')
    assert ExactDecimal.validate(Decimal('-0')) == Decimal('0')
    meta = MetaData()
    table = Table('qa_signed_zero', meta, Column('id', Integer, primary_key=True), Column('value', ExactDecimal()))
    meta.create_all(engine)
    try:
        with engine.begin() as connection:
            connection.execute(table.insert(), [{'id':1,'value':Decimal('-0')},{'id':2,'value':Decimal('0')}])
            equal = list(connection.scalars(select(table.c.id).where(table.c.value == Decimal('0')).order_by(table.c.id)))
            nonnegative = list(connection.scalars(select(table.c.id).where(table.c.value >= Decimal('0')).order_by(table.c.id)))
            assert (equal, nonnegative) == ([1,2],[1,2])
    finally:
        meta.drop_all(engine)

def test_numerically_valid_zero_candle_satisfies_ohlc_constraints(engine):
    candle = Candle(symbol=SYMBOL,timeframe='1h',open_time=START,open=Decimal('0'),high=Decimal('-0'),low=Decimal('0'),close=Decimal('0'),volume=Decimal('1'))
    assert candle.high >= candle.low
    with Session(engine) as session:
        assert store_candles(session,'independent',[candle]).stored == 1
        session.commit()
