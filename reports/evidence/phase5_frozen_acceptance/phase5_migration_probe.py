"""New QA check: actual revision reversibility and transactional DDL failure."""
import json
import os
import subprocess
import sys
from sqlalchemy import create_engine, text, inspect
from sqlalchemy.orm import Session
from app.config import get_settings
from tests.phase5_helpers import research_history, add_collection_run

engine=create_engine(get_settings().database_url)

def migrate(*args,expected=0):
    p=subprocess.run([sys.executable,'-m','alembic',*args],capture_output=True,text=True)
    # No environment/DSN printed; synthetic isolated DB is set by our cluster harness.
    print(json.dumps({'alembic':list(args),'exit_code':p.returncode,'expected':expected}))
    assert p.returncode==expected,p.stdout+p.stderr

def snapshot():
    with engine.connect() as con:
        tables=sorted(t for t in inspect(con).get_table_names() if t not in ['analysis_reports','selection_decisions','alembic_version'])
        return {t: [dict(r) for r in con.execute(text('SELECT * FROM '+t+' ORDER BY id')).mappings()] for t in tables}

migrate('downgrade','d28f2cabc5e3')
with Session(engine) as s:
    research_history(s);add_collection_run(s);s.commit()
before=snapshot()
assert before['experiments'] and before['hypothesis_evaluations'] and before['ohlcv_candles']
migrate('upgrade','head');migrate('check')
assert before==snapshot()
migrate('downgrade','d28f2cabc5e3')
assert before==snapshot()
with engine.begin() as con:
    assert not inspect(con).has_table('analysis_reports')
    con.execute(text('CREATE TABLE selection_decisions (qa_collision int)'))
migrate('upgrade','head',expected=1)
with engine.begin() as con:
    assert not inspect(con).has_table('analysis_reports'),'failed upgrade left first table behind'
    assert con.scalar(text('SELECT version_num FROM alembic_version'))=='d28f2cabc5e3'
    con.execute(text('DROP TABLE selection_decisions'))
assert before==snapshot()
migrate('upgrade','head');migrate('check')
assert before==snapshot()
with engine.connect() as con:
    assert len(con.execute(text("SELECT tgname FROM pg_trigger WHERE tgname IN ('analysis_reports_immutable','selection_decisions_immutable')")).all())==2
print('PASS accepted Phase 1-4 rows preserved byte-for-value; new-table downgrade/upgrade; failed migration atomic; triggers restored')
