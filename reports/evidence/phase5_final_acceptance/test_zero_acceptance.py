"""Independent acceptance matrix: supported zeros, domain guards and real SQL."""
from decimal import Decimal
from datetime import timedelta

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, select, text
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import Session

from app.collectors.exchange import PublicExchange
from app.collectors.service import collect_series
from app.database.base import ExactDecimal
from app.database.models import OhlcvCandle, CollectionRun, CollectionStatus, DataQualityIssue
from test_phase2_review import engine, Client, settings, row, START, SYMBOL


@pytest.mark.parametrize('zero', ['0', '-0', '0.0', '-0.0'])
def test_zero_form_full_service_sql_comparisons_and_recollection(engine, zero):
    original = Decimal(zero)
    canonical = ExactDecimal.validate(original)
    assert canonical == 0 and not canonical.is_signed()
    assert canonical.as_tuple().exponent == original.as_tuple().exponent
    config = settings()
    page = [row(0, '1'), row(1, '1')]
    page[0][5] = zero
    page[1][5] = '0.000000000000000001'
    with Session(engine) as session:
        for stored, duplicates in [(2, 0), (0, 2)]:
            outcome = collect_series(session, PublicExchange(Client([page]), config), SYMBOL,
                                     '1h', settings=config, since=START,
                                     now=START+timedelta(hours=2, minutes=30))
            assert outcome.status == CollectionStatus.SUCCEEDED
            assert (outcome.fetched, outcome.stored, outcome.duplicates_skipped, outcome.rejected) == (2, stored, duplicates, 0)
    # New Session proves committed state, not the caller's identity map.
    with Session(engine) as session:
        candles = list(session.scalars(select(OhlcvCandle).order_by(OhlcvCandle.volume)))
        assert [c.volume for c in candles] == [Decimal('0'), Decimal('1e-18')]
        assert not candles[0].volume.is_signed()
        for compare_zero in map(Decimal, ['0', '-0', '0.0', '-0.0']):
            equal = list(session.scalars(select(OhlcvCandle.id).where(OhlcvCandle.volume == compare_zero)))
            nonnegative = list(session.scalars(select(OhlcvCandle.id).where(OhlcvCandle.volume >= compare_zero)))
            negative = list(session.scalars(select(OhlcvCandle.id).where(OhlcvCandle.volume < compare_zero)))
            assert (len(equal), len(nonnegative), len(negative)) == (1, 2, 0)
        assert len(list(session.scalars(select(OhlcvCandle.id).where(OhlcvCandle.volume < Decimal('1e-18'))))) == 1
        raw = session.execute(text('SELECT volume FROM ohlcv_candles ORDER BY volume')).scalars().all()
        assert Decimal(str(raw[0])) == 0 and not str(raw[0]).startswith('-')
        runs = list(session.scalars(select(CollectionRun)))
        assert len(runs) == 2 and all(r.status == CollectionStatus.SUCCEEDED and r.finished_at is not None for r in runs)
        assert list(session.scalars(select(DataQualityIssue))) == []


@pytest.mark.parametrize('value', ['-1', '-1e-18', 'NaN', 'sNaN', 'Infinity', '-Infinity',
                                  '1e20', '1e-19', '0E-19', '-0E-19'])
def test_domain_rejections_remain_enforced_before_either_database(engine, value):
    with pytest.raises(ValueError):
        ExactDecimal.validate(Decimal(value))
    metadata = MetaData()
    table = Table('qa_zero_domain', metadata, Column('id', Integer, primary_key=True), Column('value', ExactDecimal()))
    metadata.create_all(engine)
    try:
        with engine.begin() as connection:
            with pytest.raises(StatementError):
                connection.execute(table.insert().values(id=1, value=Decimal(value)))
            assert list(connection.scalars(select(table.c.id))) == []
    finally:
        metadata.drop_all(engine)


@pytest.mark.parametrize('value', ['1e-18', '1.2300', '99999999999999999999.999999999999999999'])
def test_nonzero_values_and_precision_are_preserved(engine, value):
    original = Decimal(value)
    assert ExactDecimal.validate(original).as_tuple() == original.as_tuple()
    metadata = MetaData()
    table = Table('qa_zero_nonzero', metadata, Column('id', Integer, primary_key=True), Column('value', ExactDecimal()))
    metadata.create_all(engine)
    try:
        with engine.begin() as connection:
            connection.execute(table.insert().values(id=1, value=original))
            assert connection.scalar(select(table.c.value)) == original
    finally:
        metadata.drop_all(engine)
