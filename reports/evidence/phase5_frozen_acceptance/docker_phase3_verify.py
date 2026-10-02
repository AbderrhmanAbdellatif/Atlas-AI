from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.database.session import get_engine
from app.database.models import Experiment,SimulatedOrder,SimulatedTrade
with Session(get_engine()) as session:
    rows=list(session.scalars(select(Experiment).order_by(Experiment.id)))
    counts=[session.scalar(select(func.count()).select_from(model)) for model in [Experiment,SimulatedOrder,SimulatedTrade]]
    assert counts==[2,4,2],counts
    assert rows[0].config_hash==rows[1].config_hash and rows[0].dataset_fingerprint==rows[1].dataset_fingerprint and rows[0].metrics==rows[1].metrics
    assert all(row.status=='completed' for row in rows)
    print({'counts':counts,'identical_metrics_and_hashes':True,'restart_persistence':'PASS'})
