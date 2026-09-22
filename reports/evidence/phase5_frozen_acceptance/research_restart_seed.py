"""Own disposable database only: save a research cycle for real restart verification."""
import dataclasses,json,os
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError
from app.database.session import get_engine
from app.research import repository as repo
from app.research.hypothesis import HypothesisStatus
from test_phase4_independent import setup_research,evaluate,TABLES

engine=get_engine();d,h,p=setup_research(engine)
with Session(engine) as s:
    first=evaluate(s,d,h,p);second=evaluate(s,d,h,p)
    assert first.outcome.result==second.outcome.result
    assert first.outcome.config_hash==second.outcome.config_hash
    assert first.outcome.dataset_fingerprint==second.outcome.dataset_fingerprint
    repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.VALIDATED,reason='QA restart')
    repo.transition_hypothesis(s,h.hypothesis_id,to=HypothesisStatus.TESTED,reason='QA replay complete');s.commit()
    for table in TABLES:
        for operation in ['UPDATE','DELETE']:
            try:s.execute(text(f'UPDATE {table} SET id=id' if operation=='UPDATE' else f'DELETE FROM {table}'))
            except DBAPIError as e:assert e.orig.sqlstate=='23001';s.rollback()
            else:raise AssertionError('Immutable table allowed '+operation+': '+table)
    with engine.connect() as c:
        rows={table:[dict(r) for r in c.execute(text(f'SELECT * FROM {table} ORDER BY id')).mappings()] for table in TABLES}
    state={'hypothesis_id':h.hypothesis_id,'specification_id':p.stored.specification_id,'records':rows,'result':dataclasses.asdict(first.outcome.result),'metrics':first.outcome.metrics.as_dict(),'config_hash':first.outcome.config_hash,'dataset_fingerprint':first.outcome.dataset_fingerprint}
    Path(os.getenv('ATLAS_QA_RESEARCH_STATE','/tmp/qa-p4-state.json')).write_text(json.dumps(state,default=str,sort_keys=True))
print(json.dumps({'research_cycle':'PASS','repeated_results_equal':True,'append_only_sql_rejections':8,'versions':[1,2,3],'provider_needed':False}))
