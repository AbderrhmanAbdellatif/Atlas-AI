"""Independent extra probes using the just-built exact-HEAD image, isolated network/PG."""
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

OUT=Path(__file__).resolve().parent
D='C:/Program Files/Docker/Docker/resources/bin/docker.exe'
image=json.loads((OUT/'docker-acceptance.json').read_text())['image']
name='atlas-qa-p5-boundary-'+uuid.uuid4().hex[:8]
password='QA_P5_BOUNDARY_DISPOSABLE'
url='postgresql+psycopg://atlas:'+password+'@qa-pg/atlas_p5_edges'
checks=[]
def run(label,args,allow=(),timeout=180):
    cmd=[D,*args]
    with (OUT/(label+'.log')).open('w',encoding='utf-8') as log:
        p=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
    checks.append(dict(name=label,command=cmd,exit_code=p.returncode))
    (OUT/(label+'.exit')).write_text(str(p.returncode))
    (OUT/'docker-boundary.json').write_text(json.dumps(dict(image=image,network=name,checks=checks),indent=2))
    assert p.returncode==0 or p.returncode in allow,label

network=False;pg=False
try:
    run('docker-boundary-network',['network','create',name]);network=True
    run('docker-boundary-pg',['run','-d','--name',name,'--network',name,'--network-alias','qa-pg',
        '-e','POSTGRES_USER=atlas','-e','POSTGRES_PASSWORD='+password,'-e','POSTGRES_DB=atlas_p5_edges','postgres:16-alpine']);pg=True
    for i in range(40):
        p=subprocess.run([D,'exec',name,'pg_isready','-U','atlas','-d','atlas_p5_edges'],capture_output=True)
        if p.returncode==0:break
        time.sleep(.5)
    assert p.returncode==0
    common=['run','--rm','--network',name,'-v',str(OUT)+':/tmp/qa','-e','DATABASE_URL='+url,
        '-e','ATLAS_TEST_DATABASE_URL='+url,'-e','PYTHONPATH=/app:/tmp/qa',image]
    run('docker-boundary-tests',common+['python','-m','pytest','/tmp/qa/test_phase5_boundary_matrix.py','-c','/app/pyproject.toml','--junitxml=/tmp/qa/container-phase5-boundary.xml'],allow=(1,),timeout=480)
    run('docker-boundary-http-db',['exec',name,'createdb','-U','atlas','atlas_p5_http'])
    http_common=[x.replace('/atlas_p5_edges','/atlas_p5_http') for x in common]
    run('docker-boundary-http-migration',http_common+['alembic','upgrade','head'])
    # State is on QA evidence bind mount, so a fresh container can rebuild it.
    code="import os;os.environ['ATLAS_QA_P5_STATE']='/tmp/qa/docker-http-state.json';import phase5_restart_probe as p;p.seed()"
    run('docker-boundary-http-seed',http_common+['python','-c',code])
    run('docker-boundary-http',http_common+['python','/tmp/qa/phase5_http_probe.py'])
finally:
    if pg:run('docker-boundary-remove',['rm','-f','-v',name])
    if network:run('docker-boundary-network-remove',['network','rm',name])
print('Completed isolated extra container checks; inspect individual pytest counts')
