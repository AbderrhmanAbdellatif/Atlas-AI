"""Focused final acceptance: stored replay, JSON contract, and long exact text.

Existing reviewer tests are imported unchanged. Raw Decimal strategy payloads
are probed separately from the documented JSON-serialisable parameters contract.
"""
import dataclasses
import json
from decimal import Decimal as D, localcontext, Inexact, Rounded, InvalidOperation

import pytest
from sqlalchemy import select, func
from sqlalchemy.exc import StatementError
from sqlalchemy.orm import Session

from app.backtest.config import BacktestConfig, canonical_decimal_text, config_hash
from app.database.models import Experiment
from app.strategies.base import Strategy, Signal, describe
from test_phase3_review import db, bar, seed, experiment, config, START
from datetime import timedelta

B = D('10.' + '0' * 59 + '1')
DEEP_ONE = D('1.' + '0' * 99 + '1')


class NestedStrategy:
    name = 'qa-nested-exact'
    version = '1'
    warmup_bars = 0

    def __init__(self, values=None):
        self.values = values or {
            'logic': {'entry_ceiling': B},
            'levels': [D('1E-8'), D('-0.0')],
            'pair': (D('1E+3'), DEEP_ONE),
        }

    def parameters(self):
        # A strategy controls its public identity payload. Its documented
        # contract requires JSON serialisability; exact text satisfies it.
        return json.loads(json.dumps(self.values, default=canonical_decimal_text))

    @classmethod
    def from_stored(cls, payload):
        return cls({
            'logic': {'entry_ceiling': D(payload['logic']['entry_ceiling'])},
            'levels': [D(x) for x in payload['levels']],
            'pair': tuple(D(x) for x in payload['pair']),
        })

    def decide(self, history, position):
        if history.cursor == 0 and history.current.close < self.values['logic']['entry_ceiling']:
            return Signal.ENTER
        if history.cursor == 1 and position.is_open:
            return Signal.EXIT
        return Signal.HOLD


@pytest.mark.parametrize('threshold,expected', [('10', 'filled'), ('10.' + '0' * 59 + '1', 'skipped_min_notional')])
def test_nested_decimal_strategy_json_storage_and_full_replay(db, threshold, expected):
    seed(db, [bar(0, '10'), bar(1, '10'), bar(2, '20')])
    cfg = config(initial_capital=D('10'), min_order_quote=D(threshold))
    strategy = NestedStrategy()
    identity = describe(strategy)
    raw_identity = {**identity, 'parameters': strategy.values}
    assert config_hash(cfg, raw_identity) == config_hash(cfg, identity)
    assert strategy.parameters()['logic']['entry_ceiling'] == '10.' + '0' * 59 + '1'
    assert strategy.parameters()['levels'] == ['0.00000001', '0']
    with Session(db) as session:
        first = experiment(session, strategy, config=cfg, end=START + timedelta(hours=2))
        session.commit()
        assert first.completed and first.result.orders[0].status.value == expected
        identifier = first.experiment_id
    # New session: require actual JSON/JSONB retrieval, not an ORM identity-map hit.
    with Session(db) as session:
        row = session.scalar(select(Experiment).where(Experiment.experiment_id == identifier))
        assert row.config == cfg.canonical()
        assert row.strategy_parameters == strategy.parameters()
        restored = BacktestConfig.from_canonical(row.config)
        reloaded_strategy = NestedStrategy.from_stored(row.strategy_parameters)
        assert restored == cfg and restored.min_order_quote == D(threshold)
        assert reloaded_strategy.values['logic']['entry_ceiling'] == B
        assert reloaded_strategy.values['pair'][1] == DEEP_ONE
        assert describe(reloaded_strategy) == identity
        replay = experiment(session, reloaded_strategy, config=restored, end=START + timedelta(hours=2))
        session.commit()
        assert replay.completed and replay.experiment_id != identifier
        assert replay.config_hash == first.config_hash == row.config_hash
        assert replay.dataset_fingerprint == first.dataset_fingerprint == row.dataset_fingerprint
        assert replay.result.orders == first.result.orders
        assert replay.result.trades == first.result.trades
        assert dataclasses.asdict(replay.result) == dataclasses.asdict(first.result)
        assert replay.metrics.as_dict() == first.metrics.as_dict() == row.metrics
    print(json.dumps({'dialect': db.dialect.name, 'parameter_contract': 'JSON-ready exact decimal text', 'decision': expected, 'full_replay': 'PASS', 'raw_and_json_identity_equal': True}))


def test_raw_decimal_parameters_are_outside_documented_json_storage_contract(db):
    assert 'Must be JSON-serialisable' in Strategy.parameters.__doc__

    class RawStrategy(NestedStrategy):
        def parameters(self):
            return self.values

    strategy = RawStrategy()
    with pytest.raises(TypeError, match='Decimal'):
        json.dumps(strategy.parameters())
    cfg = config(initial_capital=D('10'), min_order_quote=B)
    assert config_hash(cfg, describe(strategy)) == config_hash(cfg, describe(NestedStrategy()))
    seed(db, [bar(0, '10'), bar(1, '10'), bar(2, '20')])
    with Session(db) as session:
        with pytest.raises(StatementError) as captured:
            experiment(session, strategy, config=cfg, end=START + timedelta(hours=2))
        assert isinstance(captured.value.orig, TypeError)
        assert 'Decimal' in str(captured.value.orig)
        session.rollback()
        assert session.scalar(select(func.count()).select_from(Experiment)) == 0
    print(json.dumps({'dialect': db.dialect.name, 'raw_decimal_persistence': 'UNSUPPORTED', 'actual_error': str(captured.value.orig), 'contract': 'Strategy.parameters must be JSON-serialisable', 'partial_experiments': 0}))


@pytest.mark.parametrize('literal', ['1E+100000', '-1E+100000', '1E-100000', '-1E-100000', '1234567890' * 1000 + '.123450000', '-000.001230000'])
def test_large_fixed_point_and_sign_boundaries(literal):
    value = D(literal)
    expected = format(value, 'f')
    if '.' in expected:
        expected = expected.rstrip('0').rstrip('.')
    with localcontext() as context:
        context.prec = 1
        context.Emax = context.Emin = 0
        context.clamp = 1
        context.capitals = 0
        for trap in [Inexact, Rounded, InvalidOperation]:
            context.traps[trap] = True
        context.flags[Rounded] = True
        before = (context.copy(), dict(context.flags), dict(context.traps))
        actual = canonical_decimal_text(value)
        assert actual == expected and D(actual) == value
        assert actual.startswith('-') == value.is_signed()
        assert str(context) == str(before[0])
        assert dict(context.flags) == before[1] and dict(context.traps) == before[2]


def test_explicit_small_equivalence_and_all_zero_coefficient():
    assert canonical_decimal_text(D('0.00000001')) == canonical_decimal_text(D('1E-8')) == '0.00000001'
    for sign in [0, 1]:
        for exponent in [-100000, 0, 100000]:
            assert canonical_decimal_text(D((sign, (0,) * 500, exponent))) == '0'
