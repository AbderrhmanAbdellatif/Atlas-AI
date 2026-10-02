"""Same supported configuration path before/after remediation, no database/network."""
import app.backtest
import dataclasses,json
from decimal import Decimal as D
from sqlalchemy.orm import Session
from app.backtest.config import BacktestConfig
from app.strategies.base import Signal
from test_phase3_review import config,dataset,bar,Scripted,experiment
lower=config(initial_capital=D('10'),min_order_quote=D('10'))
upper=dataclasses.replace(lower,min_order_quote=D('10.'+'0'*59+'1'))
with Session() as session:
    params=dict(dataset=dataset([bar(i) for i in range(3)]),persist=False)
    first=experiment(session,Scripted({0:Signal.ENTER}),config=lower,**params)
    second=experiment(session,Scripted({0:Signal.ENTER}),config=upper,**params)
    restored=BacktestConfig.from_canonical(upper.canonical())
    replay=experiment(session,Scripted({0:Signal.ENTER}),config=restored,**params)
print(json.dumps({'lower':str(lower.min_order_quote),'upper':str(upper.min_order_quote),'canonical_upper':upper.canonical()['min_order_quote'],'hashes_equal':first.config_hash==second.config_hash,'lower_order':first.result.orders[0].status.value,'upper_order':second.result.orders[0].status.value,'replay_order':replay.result.orders[0].status.value,'original_equity':str(second.result.final_equity),'replay_equity':str(replay.result.final_equity)},indent=2))
