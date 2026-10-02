"""Reload research records after actual PostgreSQL/container restart."""
import dataclasses,json,os
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.database.session import get_engine
from app.research import repository as repo
from app.research.hypothesis import HypothesisDraft,HypothesisStatus
from app.research.service import evaluate_specification
from app.strategies.validator import parse_specification
from test_phase4_independent import TABLES,EX,NOW,config

state=json.loads(Path(os.getenv('ATLAS_QA_RESEARCH_STATE','/tmp/qa-p4-state.json')).read_text())
engine=get_engine()
with engine.connect() as c:
    current={table:[dict(r) for r in c.execute(text(f'SELECT * FROM {table} ORDER BY id')).mappings()] for table in TABLES}
    assert json.loads(json.dumps(current,default=str,sort_keys=True))==state['records']
with Session(engine) as s:
    hr=repo.latest_hypothesis(s,state['hypothesis_id']);sr=repo.latest_specification(s,state['specification_id'])
    d=HypothesisDraft.model_validate(hr.content);spec=parse_specification(sr.document).raise_if_invalid()
    h=repo.StoredHypothesis(hr.id,hr.hypothesis_id,hr.version,HypothesisStatus(hr.status),hr.content_hash)
    p=repo.StoredSpecification(sr.id,sr.specification_id,sr.version,sr.specification_hash,True)
    replay=evaluate_specification(s,draft=d,stored_hypothesis=h,stored_specification=p,specification=spec,exchange=EX,config=config(),now=NOW);s.commit()
    assert json.loads(json.dumps(dataclasses.asdict(replay.outcome.result),default=str,sort_keys=True))==state['result']
    assert replay.outcome.metrics.as_dict()==state['metrics']
    assert (replay.outcome.config_hash,replay.outcome.dataset_fingerprint)==(state['config_hash'],state['dataset_fingerprint'])
print(json.dumps({'phase':'after-restart','four_tables_unchanged':True,'hypothesis_versions_persisted':True,'full_result_replay':'PASS','hashes_and_metrics_equal':True}))
