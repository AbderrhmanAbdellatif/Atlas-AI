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
REDUCED=OUT/'docker_final_contract'
REDUCED.mkdir(exist_ok=True)

SNAP = ROOT/'reports/phase5_final_acceptance_snapshot'

DOCKER = 'C:/Program Files/Docker/Docker/resources/bin/docker.exe'

PROJECT = 'atlas-qa-p2-'+uuid.uuid4().hex[:8]

IMAGE = json.loads((OUT/'docker_reduced/docker-acceptance.json').read_text())['image']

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

results = {'commit':'bbd6331657984f4fcdfa9aaed04bf4cdfa157123','project':PROJECT,'image':IMAGE,'postgres_port':ports[0],'api_port':ports[1],'checks':[]}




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
                if name=='docker-remediation-tests':results['full_historical_docker']='BLOCKED'
                save();raise RuntimeError('Host memory protection: '+name)


        check={'name':name,'command':cmd,'exit_code':proc.returncode,'duration_seconds':round(time.monotonic()-start,2),'status':'PASS' if proc.returncode==0 else 'FAIL','minimum_available_mb':min(samples) if samples else free_mb()}

        results['checks'].append(check);save()

        (REDUCED/(name+'.exit')).write_text(str(proc.returncode))

        if proc.returncode and name not in ('docker-remediation-tests','docker-phase5-independent','docker-phase5-project','docker-trusted-edges','docker-reconstruction-boundary','docker-soft-spots','docker-typed-claims','docker-contract-alignment'):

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

def pytest_gate(name,files,xml):
    script=database_prefix('atlas_qa_edges')+"import subprocess\nenv=os.environ.copy();env.update(ATLAS_TEST_DATABASE_URL=os.environ['DATABASE_URL'],PYTHONPATH='/app',ATLAS_CODE_VERSION='QA_TRUSTED_RUNTIME_BUILD')\ncommand="+repr(['python','-m','pytest',*files,'-c','/app/pyproject.toml','--junitxml=/tmp/qa/'+xml])+"\nraise SystemExit(subprocess.run(command,env=env).returncode)\n"
    run(name,compose+['exec','-T','api','python','-'],input=script,timeout=900)
    run(name+'-evidence',compose+['cp','api:/tmp/qa/'+xml,str(OUT/xml)])

started=False
try:
    available=free_mb()
    if available<1024:
        results['checks'].append({'name':'memory-preflight','status':'BLOCKED','available_mb':available,'minimum_mb':1024});save();raise RuntimeError('Insufficient memory')
    started=True
    run('compose-up',compose+['up','-d','--wait','--wait-timeout','180'],timeout=300)
    run('compose-ps',compose+['ps','--format','json'])
    run('create-atlas_qa_edges',compose+['exec','-T','postgres','createdb','-U','atlas','atlas_qa_edges'])
    run('docker-edge-directory',compose+['exec','-T','api','mkdir','-p','/tmp/qa'])
    run('docker-copy-project-tests',compose+['cp',str(SNAP/'tests'),'api:/app/tests'])
    for name in ['test_phase3_review.py','test_phase5_independent.py','test_phase5_trusted_edges.py','test_phase5_reconstruction_boundary.py','test_phase5_soft_spots.py','test_phase5_final_contract.py']:
        run('copy-'+name,compose+['cp',str(OUT/name),'api:/tmp/qa/'+name])
    pytest_gate('docker-phase5-project',['/tmp/qa/test_phase5_final_contract.py'],'container-final-contract.xml')
    results['acceptance']='FAIL' if any(c['status']=='FAIL' for c in results['checks']) else 'PASS';save()
finally:
    if started:
        run('compose-final-logs',compose+['logs','--no-color'])
        run('compose-down',compose+['down','-v','--remove-orphans'])
        results['own_stack_removed']=True;save()
    (SNAP/'.env').unlink(missing_ok=True)
