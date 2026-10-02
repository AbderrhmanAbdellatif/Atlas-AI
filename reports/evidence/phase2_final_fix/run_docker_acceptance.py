"""Re-run the CI Docker gates against the WORKING TREE after the P2F-01 fix.

Adapted from the independent QA runner
(reports/evidence/phase2_final/run_docker_acceptance.py, unmodified) so the
gate set is identical; the differences are deliberate and listed here:

* the build context and Compose project are the working tree, not the frozen
  snapshot of the tested commit, because the point is to exercise the fix;
* ``.env`` is written to the working tree and removed again in ``finally``
  (the repository has no ``.env``; only ``.env.example`` is tracked);
* one gate is added - ``docker-signed-zero`` - which stores a candle with
  ``volume=Decimal("-0")`` through the running container against real
  PostgreSQL and reads it back as numerical zero (P2F-01).
"""
import json
import os
import socket
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SNAP = ROOT  # the working tree, not the frozen snapshot
DOCKER = 'C:/Program Files/Docker/Docker/resources/bin/docker.exe'
PROJECT = 'atlas-p2f01-'+uuid.uuid4().hex[:8]
IMAGE = PROJECT+':p2f01'
SECRET = 'P2F01_DOCKER_DISPOSABLE'
env = os.environ.copy()
env['PATH'] = str(Path(DOCKER).parent)+os.pathsep+env.get('PATH','')
ports = []
for _ in range(2):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        ports.append(sock.getsockname()[1])
env.update(POSTGRES_USER='atlas',POSTGRES_PASSWORD=SECRET,POSTGRES_DB='atlas_p2f01',POSTGRES_PORT=str(ports[0]),API_PORT=str(ports[1]),ENVIRONMENT='test',LOG_FORMAT='json')
(SNAP/'.env').write_text('\n'.join(f'{key}={env[key]}' for key in ['POSTGRES_USER','POSTGRES_PASSWORD','POSTGRES_DB','POSTGRES_PORT','API_PORT','ENVIRONMENT','LOG_FORMAT'])+'\n')
compose = [DOCKER,'compose','--project-name',PROJECT,'--file',str(SNAP/'docker-compose.yml')]
results = {'tree':'working tree after the P2F-01 fix','project':PROJECT,'image':IMAGE,'postgres_port':ports[0],'api_port':ports[1],'checks':[]}

def save():
    (OUT/'docker-acceptance.json').write_text(json.dumps(results,indent=2))

def run(name,cmd,timeout=120,input=None):
    start=time.monotonic()
    try:
        with (OUT/(name+'.log')).open('w',encoding='utf-8') as log:
            proc=subprocess.run(cmd,cwd=SNAP,env=env,input=input,text=True,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
        check={'name':name,'command':cmd,'exit_code':proc.returncode,'duration_seconds':round(time.monotonic()-start,2),'status':'PASS' if proc.returncode==0 else 'FAIL'}
        results['checks'].append(check);save()
        (OUT/(name+'.exit')).write_text(str(proc.returncode))
        if proc.returncode:
            raise RuntimeError(name+' failed; inspect log')
        return (OUT/(name+'.log')).read_text(encoding='utf-8')
    except subprocess.TimeoutExpired:
        results['checks'].append({'name':name,'command':cmd,'exit_code':None,'status':'BLOCKED','reason':'timeout','timeout_seconds':timeout});save()
        raise

def assert_gate(name,passed,details):
    results['checks'].append({'name':name,'status':'PASS' if passed else 'FAIL','details':details});save()
    assert passed,name

def http(path):
    with urllib.request.urlopen(f'http://127.0.0.1:{ports[1]}'+path,timeout=5) as response:
        return json.load(response)

started=False
try:
    run('docker-build',[DOCKER,'build','--no-cache','--progress=plain','-t',IMAGE,'.'],timeout=900)
    run('docker-pip-check',[DOCKER,'run','--rm',IMAGE,'pip','check'])
    run('docker-import',[DOCKER,'run','--rm',IMAGE,'python','-c','import app; print(app.__version__)'])
    frozen=run('docker-freeze',[DOCKER,'run','--rm',IMAGE,'pip','freeze'])
    installed={line.split('==',1)[0].lower().replace('_','-'):line.split('==',1)[1] for line in frozen.splitlines() if '==' in line}
    from packaging.requirements import Requirement
    from packaging.markers import default_environment
    target=default_environment()
    target.update(sys_platform='linux',platform_system='Linux',os_name='posix',python_version='3.12',python_full_version='3.12.14')
    locked={}
    for line in (SNAP/'requirements.lock.txt').read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):continue
        requirement=Requirement(line)
        if requirement.marker is None or requirement.marker.evaluate(target):
            locked[requirement.name.lower().replace('_','-')]=next(iter(requirement.specifier)).version
    drift={key:{'locked':value,'installed':installed.get(key)} for key,value in locked.items() if installed.get(key)!=value}
    assert_gate('docker-lock-match',not drift and 'winloop' not in installed and 'uvloop' in installed,{'locked_count':len(locked),'drift':drift,'linux_markers_verified':True})
    user=run('docker-user',[DOCKER,'run','--rm',IMAGE,'whoami']).strip()
    assert_gate('docker-nonroot',user=='atlas',{'user':user})
    started=True
    run('compose-up',compose+['up','-d','--build','--wait','--wait-timeout','180'],timeout=600)
    state=run('compose-ps',compose+['ps','--format','json'])
    containers=[json.loads(line) for line in state.splitlines() if line.strip()]
    assert_gate('container-health',len(containers)==2 and all(c.get('Health')=='healthy' for c in containers),[{'Service':c.get('Service'),'State':c.get('State'),'Health':c.get('Health')} for c in containers])
    for name,args in [('docker-migrate-up',['upgrade','head']),('docker-migrate-check',['check']),('docker-migrate-down',['downgrade','base']),('docker-migrate-up-again',['upgrade','head'])]:
        run(name,compose+['exec','-T','api','alembic',*args])
    responses={path:http(path) for path in ['/health','/health/ready','/info']}
    assert_gate('docker-http-health',responses['/health']['status']=='ok' and responses['/health/ready']['status']=='ok',responses)
    logs=run('compose-logs',compose+['logs','--no-color'])
    assert_gate('docker-no-secret-and-simulation',SECRET not in logs and SECRET not in json.dumps(responses) and responses['/info']['dry_run_only'] is True and responses['/info']['live_trading_supported'] is False,{'synthetic_secret_absent':SECRET not in logs and SECRET not in json.dumps(responses),'simulation_only':True})
    insert="from app.config import get_settings\nfrom app.database.session import session_scope\nfrom app.database.models import SystemEvent\nwith session_scope(get_settings()) as session:\n    session.add(SystemEvent(component='ci',event_type='persistence',message='survives'))\nprint('committed')\n"
    run('docker-persistence-insert',compose+['exec','-T','api','python','-'],input=insert)
    run('compose-restart',compose+['restart','api','postgres'])
    ready=False
    for _ in range(30):
        try:
            ready=http('/health/ready')['status']=='ok'
            if ready:break
        except Exception:
            pass
        time.sleep(2)
    assert_gate('docker-ready-after-restart',ready,{'ready':ready})
    verify="from sqlalchemy import select\nfrom app.config import get_settings\nfrom app.database.session import session_scope\nfrom app.database.models import SystemEvent\nwith session_scope(get_settings()) as session:\n    row=session.execute(select(SystemEvent)).scalar_one()\n    assert row.message=='survives'\n    print('persisted:',row.message)\n"
    run('docker-persistence-verify',compose+['exec','-T','api','python','-'],input=verify)
    run('docker-migrate-up-final',compose+['exec','-T','api','alembic','upgrade','head'])
    zero = """
from datetime import UTC, datetime
from decimal import Decimal
from sqlalchemy import select
from app.collectors.ohlcv import Candle
from app.collectors.repository import store_candles
from app.config import get_settings
from app.database.models import OhlcvCandle
from app.database.session import session_scope

candle = Candle(
    symbol='BTC/USDT', timeframe='1h',
    open_time=datetime(2026, 1, 1, 23, 0, tzinfo=UTC),
    open=Decimal('100'), high=Decimal('110'), low=Decimal('90'),
    close=Decimal('105'), volume=Decimal('-0'),
)
with session_scope(get_settings()) as session:
    assert store_candles(session, 'p2f01', [candle]).stored == 1
with session_scope(get_settings()) as session:
    stored = session.execute(select(OhlcvCandle)).scalar_one()
    assert stored.volume == Decimal('0'), stored.volume
    assert stored.volume.as_tuple().sign == 0
    nonnegative = session.execute(
        select(OhlcvCandle).where(OhlcvCandle.volume >= 0)
    ).scalars().all()
    assert len(nonnegative) == 1
    print('signed zero stored and read back as', stored.volume)
"""
    output=run('docker-signed-zero',compose+['exec','-T','api','python','-'],input=zero)
    assert_gate('docker-signed-zero','signed zero stored and read back as' in output,{'output':output.strip().splitlines()[-1:]})
    port=run('compose-port',compose+['port','postgres','5432']).strip()
    assert_gate('docker-loopback',port.startswith('127.0.0.1:'),{'binding':port})
    results['acceptance']='PASS';save()
except Exception as exc:
    results['acceptance']='INCOMPLETE'
    results['error_type']=type(exc).__name__;save()
    raise
finally:
    (SNAP/'.env').unlink(missing_ok=True)
    if started:
        run('compose-final-logs',compose+['logs','--no-color'])
        run('compose-down',compose+['down','-v','--remove-orphans'])
        results['own_stack_removed']=True;save()
print(json.dumps(results))

