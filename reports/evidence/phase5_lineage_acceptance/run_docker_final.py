"""Execute the existing CI Docker gates against an isolated Compose project."""

import json

import ctypes

import threading

import os

import socket

import subprocess

import time

import urllib.request

import uuid

from pathlib import Path

OUT = Path(__file__).resolve().parent

ROOT = OUT.parents[2]

REDUCED=OUT/'docker_reduced'

REDUCED.mkdir(exist_ok=True)

SNAP = ROOT/'reports/phase5_lineage_acceptance_snapshot'

DOCKER = 'C:/Program Files/Docker/Docker/resources/bin/docker.exe'

PROJECT = 'atlas-qa-p2-'+uuid.uuid4().hex[:8]

IMAGE = PROJECT+':2122b28'

SECRET = 'QA_DOCKER_PHASE2_DISPOSABLE'

env = os.environ.copy()

env['PATH'] = str(Path(DOCKER).parent)+os.pathsep+env.get('PATH','')

ports = []

for _ in range(2):

    with socket.socket() as sock:

        sock.bind(('127.0.0.1',0))

        ports.append(sock.getsockname()[1])

env.update(POSTGRES_USER='atlas',POSTGRES_PASSWORD=SECRET,POSTGRES_DB='atlas_qa_phase2',POSTGRES_PORT=str(ports[0]),API_PORT=str(ports[1]),ENVIRONMENT='test',LOG_FORMAT='json')

(SNAP/'.env').write_text('\n'.join(f'{key}={env[key]}' for key in ['POSTGRES_USER','POSTGRES_PASSWORD','POSTGRES_DB','POSTGRES_PORT','API_PORT','ENVIRONMENT','LOG_FORMAT'])+'\n')

override=REDUCED/'compose.image.yml'

override.write_text('services:\n  api:\n    image: '+IMAGE+'\n')

compose = [DOCKER,'compose','--project-name',PROJECT,'--file',str(SNAP/'docker-compose.yml'),'--file',str(override)]

results = {'commit':'2122b289f796c3480202a8eafc887de729d87d3a','project':PROJECT,'image':IMAGE,'postgres_port':ports[0],'api_port':ports[1],'checks':[]}

class MemoryStatus(ctypes.Structure):

    _fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong),('total',ctypes.c_ulonglong),('available',ctypes.c_ulonglong),('page_total',ctypes.c_ulonglong),('page_available',ctypes.c_ulonglong),('virtual_total',ctypes.c_ulonglong),('virtual_available',ctypes.c_ulonglong),('extended',ctypes.c_ulonglong)]

def free_mb():

    memory=MemoryStatus();memory.length=ctypes.sizeof(memory)

    assert ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))

    return round(memory.available/1024**2,1)

def save():

    (REDUCED/'docker-acceptance.json').write_text(json.dumps(results,indent=2))

def run(name,cmd,timeout=120,input=None):

    start=time.monotonic()

    if input is not None:(REDUCED/(name+'.stdin.py')).write_text(input,encoding='utf-8')

    try:

        with (REDUCED/(name+'.log')).open('w',encoding='utf-8') as log:

            stopped=threading.Event();samples=[];pressure=[]

            def monitor():

                consecutive=0

                while not stopped.wait(3):

                    available=free_mb();samples.append(available)

                    consecutive=consecutive+1 if available < 384 else 0

                    if consecutive>=3 and name.startswith('docker-') and 'exec' in cmd:

                        pressure.append(available)

                        subprocess.run(compose+['stop','api'],cwd=SNAP,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)

                        break

            watcher=threading.Thread(target=monitor,daemon=True);watcher.start()

            try:proc=subprocess.run(cmd,cwd=SNAP,env=env,input=input,text=True,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)

            finally:stopped.set();watcher.join(timeout=35)

            if pressure:

                results['checks'].append({'name':name,'command':cmd,'exit_code':proc.returncode,'status':'BLOCKED','reason':'Host memory below 384 MiB for three samples; only QA Compose API stopped','minimum_available_mb':min(samples)})

                if name=='docker-remediation-tests' or name.startswith('docker-history-'):results['full_historical_docker']='BLOCKED'

                save();raise RuntimeError('Host memory protection: '+name)

        check={'name':name,'command':cmd,'exit_code':proc.returncode,'duration_seconds':round(time.monotonic()-start,2),'status':'PASS' if proc.returncode==0 else 'FAIL','minimum_available_mb':min(samples) if samples else free_mb()}

        results['checks'].append(check);save()

        (REDUCED/(name+'.exit')).write_text(str(proc.returncode))

        if proc.returncode and not name.startswith('docker-history-') and name not in ('docker-remediation-tests','docker-phase5-independent','docker-phase5-project','docker-trusted-edges','docker-reconstruction-boundary','docker-soft-spots','docker-typed-claims','docker-contract-alignment','docker-final-contract','docker-union-contract','docker-frozen-scope','docker-lineage'):

            raise RuntimeError(name+' failed; inspect log')

        return (REDUCED/(name+'.log')).read_text(encoding='utf-8')

    except subprocess.TimeoutExpired:

        results['checks'].append({'name':name,'command':cmd,'exit_code':None,'status':'BLOCKED','reason':'timeout','timeout_seconds':timeout});save()

        raise

def assert_gate(name,passed,details):

    results['checks'].append({'name':name,'status':'PASS' if passed else 'FAIL','details':details});save()

    assert passed,name

def http(path):

    with urllib.request.urlopen(f'http://127.0.0.1:{ports[1]}'+path,timeout=5) as response:

        return json.load(response)

def database_prefix(database):

    return "import os,sys\nfrom app.config import get_settings\nfrom sqlalchemy.engine import make_url\nos.environ['DATABASE_URL']=make_url(get_settings().database_url).set(database="+repr(database)+").render_as_string(hide_password=False)\nget_settings.cache_clear()\nsys.path.insert(0,'/tmp/qa')\n"

def pytest_gate(name,files,xml,database="atlas_qa_edges"):

    script=database_prefix(database)+"import subprocess\nenv=os.environ.copy();env.update(ATLAS_TEST_DATABASE_URL=os.environ['DATABASE_URL'],PYTHONPATH='/app')\ncommand="+repr(['python','-m','pytest',*files,'-c','/app/pyproject.toml','--junitxml=/tmp/qa/'+xml])+"\nraise SystemExit(subprocess.run(command,env=env).returncode)\n"

    run(name,compose+['exec','-T','api','python','-'],input=script,timeout=900)

    run(name+'-evidence',compose+['cp','api:/tmp/qa/'+xml,str(OUT/xml)])

started=False

try:

    available=free_mb()

    if available < 1024:

        results['checks'].append({'name':'memory-preflight','status':'BLOCKED','available_mb':available,'minimum_mb':1024});save();raise RuntimeError('Insufficient host memory')

    assert_gate('memory-preflight',True,{'available_mb':available,'minimum_mb':1024})

    run('docker-build',[DOCKER,'build','--no-cache','--progress=plain','-t',IMAGE,'.'],timeout=900)

    run('docker-image-id',[DOCKER,'image','inspect',IMAGE,'--format','{{.Id}}'])

    manifest=json.loads((OUT/'source-manifest.json').read_text())

    runtime={p:h for p,h in manifest.items() if p.startswith(('app/','scripts/')) or p in ('requirements.lock.txt','pyproject.toml','alembic.ini')}

    code="import pathlib,hashlib,json; files="+repr(list(runtime))+"; print(json.dumps({p:hashlib.sha256(pathlib.Path('/app',p).read_bytes()).hexdigest() for p in files}))"

    actual=json.loads(run('image-source-before-tests',[DOCKER,'run','--rm',IMAGE,'python','-c',code]))

    assert_gate('frozen-source-before-tests',actual==runtime,{'files':len(runtime),'matches':actual==runtime})

    run('docker-freeze',[DOCKER,'run','--rm',IMAGE,'pip','freeze'])

    run('docker-identity',[DOCKER,'run','--rm',IMAGE,'id'])

    run('docker-pip-check',[DOCKER,'run','--rm',IMAGE,'pip','check'])

    started=True

    run('compose-up',compose+['up','-d','--wait','--wait-timeout','180'],timeout=600)

    state=run('compose-ps',compose+['ps','--format','json'])

    containers=[json.loads(line) for line in state.splitlines() if line.strip()]

    assert_gate('container-health',len(containers)==2 and all(c.get('Health')=='healthy' for c in containers),[{'Service':c.get('Service'),'Health':c.get('Health')} for c in containers])

    for tag,args in [('upgrade',['upgrade','head']),('check',['check']),('downgrade',['downgrade','base']),('upgrade-again',['upgrade','head'])]:

        run('docker-migrate-'+tag,[*compose,'exec','-T','api','alembic',*args])

    responses={p:http(p) for p in ('/health','/health/ready','/info')}

    assert_gate('docker-health-and-simulation',responses['/health/ready']['status']=='ok' and responses['/info']['dry_run_only'] and not responses['/info']['live_trading_supported'] and SECRET not in json.dumps(responses),responses)

    run('docker-edge-directory',compose+['exec','-T','api','mkdir','-p','/tmp/qa'])

    run('docker-copy-project-tests',compose+['cp',str(SNAP/'tests'),'api:/app/tests'])

    files=['test_phase3_review.py','test_remediation_acceptance.py','test_migration_backfill.py','test_decimal_stored_path.py','test_final_determinism.py','test_lossless_canonical.py','test_final_acceptance_boundaries.py','test_phase4_independent.py','test_phase4_followup.py','test_corrected_acceptance.py','test_final_identity_eligibility.py','test_hypothesis_trust_acceptance.py','security_probe.py','test_phase5_independent.py','phase5_restart_probe.py','phase5_http_probe.py','test_phase5_boundary_matrix.py','test_phase5_trusted_edges.py','test_phase5_reconstruction_boundary.py','test_phase5_soft_spots.py','test_phase5_typed_claims.py','test_phase5_final_contract.py','test_phase5_union_contract.py','test_phase5_frozen_scope.py','test_phase5_freeze_trace.py','test_phase5_lineage_acceptance.py']

    historical=sorted(n for n in json.loads((OUT/'preserved-tests.json').read_text()) if not n.startswith('test_phase5_'))
    files=list(dict.fromkeys(files+historical))

    for file in files:run('copy-'+file,compose+['cp',str(OUT/file),'api:/tmp/qa/'+file])

    import hashlib
    expected={name:hashlib.sha256((OUT/name).read_bytes()).hexdigest() for name in files}
    verify_code="import pathlib,hashlib,json; names="+repr(files)+"; print(json.dumps({n:hashlib.sha256(pathlib.Path('/tmp/qa',n).read_bytes()).hexdigest() for n in names}))"
    copied=json.loads(run('docker-qa-identity',compose+['exec','-T','api','python','-c',verify_code]))
    assert_gate('unchanged-qa-in-image',copied==expected,{'files':len(expected),'sha256':expected})

    for database in ('atlas_qa_edges','atlas_qa_clean_smoke','atlas_qa_phase5'):

        run('create-'+database,compose+['exec','-T','postgres','createdb','-U','atlas',database])

    pytest_gate('docker-phase5-independent',['/tmp/qa/test_phase5_independent.py','/tmp/qa/test_phase5_boundary_matrix.py'],'container-phase5.xml')

    pytest_gate('docker-trusted-edges',['/tmp/qa/test_phase5_trusted_edges.py'],'container-trusted-edges.xml')

    pytest_gate('docker-reconstruction-boundary',['/tmp/qa/test_phase5_reconstruction_boundary.py'],'container-reconstruction.xml')

    pytest_gate('docker-soft-spots',['/tmp/qa/test_phase5_soft_spots.py'],'container-soft-spots.xml')

    pytest_gate('docker-typed-claims',['/tmp/qa/test_phase5_typed_claims.py'],'container-typed-claims.xml')

    pytest_gate('docker-contract-alignment',['tests/unit/test_phase5_contract_alignment.py','tests/unit/test_phase5_citation_union.py','tests/unit/test_phase5_lineage_citations.py','-o','addopts=-q'],'container-contract-alignment.xml')

    pytest_gate('docker-final-contract',['/tmp/qa/test_phase5_final_contract.py'],'container-final-contract.xml')

    pytest_gate('docker-union-contract',['/tmp/qa/test_phase5_union_contract.py'],'container-union-contract.xml')

    pytest_gate('docker-frozen-scope',['/tmp/qa/test_phase5_frozen_scope.py','/tmp/qa/test_phase5_freeze_trace.py','-s'],'container-frozen-scope.xml')

    pytest_gate('docker-lineage',['/tmp/qa/test_phase5_lineage_acceptance.py','-s'],'container-lineage.xml')

    # The project phase-5 gates complement the unchanged reviewer matrices.

    pytest_gate('docker-phase5-project',['tests/unit/test_phase5_acceptance.py','tests/unit/test_phase5_regressions.py','tests/integration/test_phase5_postgres.py','-o','addopts=-q'],'container-phase5-project.xml')

    run('docker-security',compose+['exec','-T','api','python','/tmp/qa/security_probe.py'])

    smoke=database_prefix('atlas_qa_clean_smoke')

    run('docker-clean-smoke-migration',compose+['exec','-T','api','python','-'],input=smoke+"import subprocess;subprocess.run(['alembic','upgrade','head'],check=True)\n")

    for kind in ('backtest','research','evaluation'):

        run('docker-clean-'+kind+'-smoke',compose+['exec','-T','api','python','-'],input=smoke+f"import runpy;runpy.run_path('scripts/{kind}_smoke.py',run_name='__main__')\n")

    p5=database_prefix('atlas_qa_phase5')

    run('docker-phase5-migration',compose+['exec','-T','api','python','-'],input=p5+"import subprocess;subprocess.run(['alembic','upgrade','head'],check=True)\n")

    run('docker-phase5-seed',compose+['exec','-T','api','python','-'],input=p5+"import phase5_restart_probe as p;p.seed()\n")

    run('docker-phase5-fresh-process',compose+['exec','-T','api','python','-'],input=p5+"import phase5_restart_probe as p;p.verify()\n")

    run('docker-phase5-http',compose+['exec','-T','api','python','-'],input=p5+(OUT/'phase5_http_probe.py').read_text())

    run('compose-restart',compose+['restart','api','postgres'])

    ready=False

    for _ in range(30):

        try:

            ready=http('/health/ready')['status']=='ok'

            if ready:break

        except Exception:pass

        time.sleep(2)

    assert_gate('docker-ready-after-restart',ready,{'ready':ready})

    run('docker-phase5-restart-reconstruction',compose+['exec','-T','api','python','-'],input=p5+"import phase5_restart_probe as p;p.verify()\n")

    run('docker-phase5-state',compose+['cp','api:/tmp/qa-p5-state.json',str(REDUCED/'docker-phase5-state.json')])

    final_logs=run('docker-final-logs',compose+['logs','--no-color'])

    assert_gate('docker-no-secret',SECRET not in final_logs,{'synthetic_secret_absent':SECRET not in final_logs})

    results['reduced_phase5_acceptance']='FAIL' if any(c['status']=='FAIL' for c in results['checks']) else 'PASS';save()

    available=free_mb()

    if available<1536:

        results['full_historical_docker']='BLOCKED'

        results['checks'].append({'name':'docker-remediation-tests','status':'BLOCKED','reason':'Full historical corpus requires 1536 MiB available; host measurement is below safety threshold','available_mb':available});save()

    else:

        for number,file in enumerate(historical):
            database='atlas_history_'+str(number)
            run('create-'+database,compose+['exec','-T','postgres','createdb','-U','atlas',database])
            pytest_gate('docker-history-'+file.removeprefix('test_').removesuffix('.py'),['/tmp/qa/'+file], 'container-history-'+file.removeprefix('test_').removesuffix('.py')+'.xml',database)
        results['full_historical_docker']='FAIL' if any(c['status']=='FAIL' for c in results['checks'] if c['name'].startswith('docker-history-')) else 'PASS';save()

    results['acceptance']='FAIL' if any(c['status']=='FAIL' for c in results['checks']) else 'BLOCKED' if any(c['status']=='BLOCKED' for c in results['checks']) else 'PASS';save()

except Exception as exc:

    results['acceptance']='BLOCKED' if any(c['status']=='BLOCKED' for c in results['checks']) else 'INCOMPLETE';results['error_type']=type(exc).__name__;save();raise

finally:

    if started:

        run('compose-final-logs',compose+['logs','--no-color'])

        run('compose-down',compose+['down','-v','--remove-orphans'])

        results['own_stack_removed']=True;save()

    (SNAP/'.env').unlink(missing_ok=True)

print(json.dumps({'project':PROJECT,'status':results['acceptance'],'reduced':results.get('reduced_phase5_acceptance'),'full':results.get('full_historical_docker')}))

