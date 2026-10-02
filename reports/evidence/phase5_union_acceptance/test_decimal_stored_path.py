"""Confirm the fingerprint finding also affects the normal stored-data service."""
from decimal import localcontext
from sqlalchemy.orm import Session
from app.strategies.baselines import NoTrade
from test_phase3_review import db,seed,bar,experiment

def test_valid_stored_prices_remain_loadable_under_another_decimal_context(db):
    seed(db,[bar(i,'10000000000.000000000000000001') for i in range(5)])
    with Session(db) as session:
        reference=experiment(session,NoTrade());session.commit()
        assert reference.completed
        with localcontext() as context:
            context.prec=6;context.Emin=-9;context.Emax=9
            actual=experiment(session,NoTrade())
        assert actual.completed and actual.dataset_fingerprint==reference.dataset_fingerprint
