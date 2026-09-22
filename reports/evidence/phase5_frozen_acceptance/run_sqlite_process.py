import os
import subprocess
import sys
import tempfile
import json
from pathlib import Path

OUT=Path(__file__).resolve().parent
SNAP=OUT.parents[2]/'reports/phase5_frozen_acceptance_snapshot'
state=Path(tempfile.mkdtemp(prefix='atlas-qa-phase5-sqlite-'))
env=os.environ.copy();env.update(DATABASE_URL='sqlite:///'+(state/'phase5.db').as_posix(),
    ATLAS_QA_P5_STATE=str(state/'state.json'),ATLAS_QA_HTTP_LOG=str(OUT/'phase5-sqlite-http-server.log'),
    PYTHONPATH=str(SNAP)+os.pathsep+str(OUT))
results=[]
def run(name,code):
    cmd=[sys.executable,'-c',code]
    with (OUT/(name+'.log')).open('w',encoding='utf-8') as log:
        p=subprocess.run(cmd,cwd=SNAP,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=90)
    results.append(dict(name=name,command=cmd,exit_code=p.returncode));(OUT/(name+'.exit')).write_text(str(p.returncode))
    (OUT/'sqlite-process.json').write_text(json.dumps(dict(directory=str(state),commands=results),indent=2))
    assert p.returncode==0,name
run('phase5-sqlite-schema','from sqlalchemy import create_engine; from app.config import get_settings; from app.database.base import Base; import app.database.models; Base.metadata.create_all(create_engine(get_settings().database_url))')
run('phase5-sqlite-seed','import phase5_restart_probe as p;p.seed()')
run('phase5-sqlite-fresh-process','import phase5_restart_probe as p;p.verify()')
run('phase5-sqlite-http',"import runpy;runpy.run_path("+repr(str(OUT/'phase5_http_probe.py'))+")")
(OUT/'sqlite-phase5-state.json').write_bytes((state/'state.json').read_bytes())
print('PASS SQLite fresh process and real HTTP; only isolated temporary database used')
