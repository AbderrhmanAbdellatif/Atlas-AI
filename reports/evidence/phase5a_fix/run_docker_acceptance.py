"""Execute the existing CI Docker gates against an isolated Compose project."""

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

# The reviewer's directory is read-only here: it supplies the QA suites
# and probe scripts, and holds their delivered evidence, which nothing in
# this file writes to.
SRC = ROOT/'reports/evidence/phase5_acceptance'
# The tree under test is this working tree, so the build context, the
# compose file, the lock comparison and the temporary .env all point here.
SNAP = ROOT

DOCKER = 'C:/Program Files/Docker/Docker/resources/bin/docker.exe'

PROJECT = 'atlas-p5a-'+uuid.uuid4().hex[:8]

IMAGE = PROJECT+':p5a'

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

compose = [DOCKER,'compose','--project-name',PROJECT,'--file',str(SNAP/'docker-compose.yml')]

results = {'commit':'09ecff79d59593b3c68d940c68ed55ae5772bb82','project':PROJECT,'image':IMAGE,'postgres_port':ports[0],'api_port':ports[1],'checks':[]}



def save():

    (OUT/'docker-acceptance.json').write_text(json.dumps(results,indent=2))



def run(name,cmd,timeout=120,input=None):

    start=time.monotonic()

    try:

        with (OUT/(name+'.log')).open('w',encoding='utf-8') as log:

            proc=subprocess.run(cmd,cwd=ROOT,env=env,input=input,text=True,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)

        check={'name':name,'command':cmd,'exit_code':proc.returncode,'duration_seconds':round(time.monotonic()-start,2),'status':'PASS' if proc.returncode==0 else 'FAIL'}

        results['checks'].append(check);save()

        (OUT/(name+'.exit')).write_text(str(proc.returncode))

        if proc.returncode and name not in ('docker-remediation-tests','docker-phase5-independent','docker-phase5-project','docker-trusted-edges','docker-reconstruction-boundary'):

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

    if os.getenv('ATLAS_QA_REUSE_IMAGE'):

        run('docker-reuse-clean-image',[DOCKER,'image','inspect',IMAGE,'--format','{{.Id}}'])

    else:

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

    run('docker-zero-collect',compose+['exec','-T','api','python','-'],input=(SRC/'docker_zero_collect.py').read_text())

    run('docker-phase3',compose+['exec','-T','api','python','-'],input=(SRC/'docker_phase3.py').read_text())

    # Separate disposable database for destructive independent tests. It is

    # in our own Compose cluster; the collector/restart evidence stays intact.

    run('docker-edge-database',compose+['exec','-T','postgres','createdb','-U','atlas','atlas_qa_edges'])

    run('docker-edge-directory',compose+['exec','-T','api','mkdir','-p','/tmp/qa'])

    run('docker-copy-project-tests',compose+['cp',str(ROOT/'tests'),'api:/app/tests'])

    for file in ['test_phase3_review.py','test_remediation_acceptance.py','test_migration_backfill.py','test_decimal_stored_path.py','test_final_determinism.py','test_lossless_canonical.py','test_final_acceptance_boundaries.py','test_phase4_independent.py','test_phase4_followup.py','test_corrected_acceptance.py','test_final_identity_eligibility.py','test_hypothesis_trust_acceptance.py','hypothesis_restart_probe.py','security_probe.py','test_phase5_independent.py','phase5_restart_probe.py','phase5_http_probe.py','test_phase5_boundary_matrix.py','test_phase5_trusted_edges.py','test_phase5_reconstruction_boundary.py']:

        run('docker-copy-'+file,compose+['cp',str(SRC/file),'api:/tmp/qa/'+file])

    script="import os,subprocess,sys\nfrom app.config import get_settings\nfrom sqlalchemy.engine import make_url\nurl=make_url(get_settings().database_url).set(database='atlas_qa_edges').render_as_string(hide_password=False)\nenv=os.environ.copy();env.update(ATLAS_TEST_DATABASE_URL=url,DATABASE_URL=url,PYTHONPATH='/app')\ncommand=[sys.executable,'-m','pytest','/tmp/qa/test_remediation_acceptance.py','/tmp/qa/test_migration_backfill.py','/tmp/qa/test_decimal_stored_path.py','/tmp/qa/test_final_determinism.py','/tmp/qa/test_lossless_canonical.py','/tmp/qa/test_final_acceptance_boundaries.py','/tmp/qa/test_phase4_independent.py','/tmp/qa/test_phase4_followup.py','/tmp/qa/test_corrected_acceptance.py','/tmp/qa/test_final_identity_eligibility.py','/tmp/qa/test_hypothesis_trust_acceptance.py','-s','-c','/app/pyproject.toml','--junitxml=/tmp/qa/container-remediation.xml']\nraise SystemExit(subprocess.run(command,env=env).returncode)\n"

    run('docker-remediation-tests',compose+['exec','-T','api','python','-'],input=script,timeout=600)

    run('docker-remediation-evidence',compose+['cp','api:/tmp/qa/container-remediation.xml',str(OUT/'container-remediation.xml')])

    p5_script="import os,subprocess,sys\nfrom app.config import get_settings\nfrom sqlalchemy.engine import make_url\nurl=make_url(get_settings().database_url).set(database='atlas_qa_edges').render_as_string(hide_password=False)\nenv=os.environ.copy();env.update(ATLAS_TEST_DATABASE_URL=url,DATABASE_URL=url,PYTHONPATH='/app')\ncommand=[sys.executable,'-m','pytest','/tmp/qa/test_phase5_independent.py','/tmp/qa/test_phase5_boundary_matrix.py','-c','/app/pyproject.toml','--junitxml=/tmp/qa/container-phase5.xml']\nraise SystemExit(subprocess.run(command,env=env).returncode)\n"

    run('docker-phase5-independent',compose+['exec','-T','api','python','-'],input=p5_script,timeout=600)

    run('docker-phase5-evidence',compose+['cp','api:/tmp/qa/container-phase5.xml',str(OUT/'container-phase5.xml')])

    p5_project=p5_script.replace("'/tmp/qa/test_phase5_independent.py','/tmp/qa/test_phase5_boundary_matrix.py'","'tests/unit/test_phase5_acceptance.py','tests/unit/test_phase5_regressions.py','tests/integration/test_phase5_postgres.py','-o','addopts=-q'").replace('container-phase5.xml','container-phase5-project.xml')

    run('docker-phase5-project',compose+['exec','-T','api','python','-'],input=p5_project,timeout=600)

    run('docker-phase5-project-evidence',compose+['cp','api:/tmp/qa/container-phase5-project.xml',str(OUT/'container-phase5-project.xml')])

    trusted_script=p5_script.replace("'/tmp/qa/test_phase5_independent.py','/tmp/qa/test_phase5_boundary_matrix.py'","'/tmp/qa/test_phase5_trusted_edges.py'").replace('container-phase5.xml','container-trusted-edges.xml')

    run('docker-trusted-edges',compose+['exec','-T','api','python','-'],input=trusted_script,timeout=600)

    run('docker-trusted-edges-evidence',compose+['cp','api:/tmp/qa/container-trusted-edges.xml',str(OUT/'container-trusted-edges.xml')])

    reconstruction_script=trusted_script.replace('test_phase5_trusted_edges.py','test_phase5_reconstruction_boundary.py').replace('container-trusted-edges.xml','container-reconstruction.xml')
    run('docker-reconstruction-boundary',compose+['exec','-T','api','python','-'],input=reconstruction_script,timeout=600)
    run('docker-reconstruction-evidence',compose+['cp','api:/tmp/qa/container-reconstruction.xml',str(OUT/'container-reconstruction.xml')])
    run('docker-security',compose+['exec','-T','api','python','/tmp/qa/security_probe.py'])

    run('docker-deep-database',compose+['exec','-T','postgres','createdb','-U','atlas','atlas_qa_deep'])

    deep_prefix="import os\nfrom app.config import get_settings\nfrom sqlalchemy.engine import make_url\nos.environ['DATABASE_URL']=make_url(get_settings().database_url).set(database='atlas_qa_deep').render_as_string(hide_password=False)\nget_settings.cache_clear()\n"

    run('docker-deep-migration',compose+['exec','-T','api','python','-'],input=deep_prefix+"import subprocess; subprocess.run(['alembic','upgrade','head'],check=True)\n")

    run('docker-deep-seed',compose+['exec','-T','api','python','-'],input=deep_prefix+(SRC/'deep_replay_seed.py').read_text())

    run('docker-research-database',compose+['exec','-T','postgres','createdb','-U','atlas','atlas_qa_research'])

    research_prefix="import os,sys\nfrom app.config import get_settings\nfrom sqlalchemy.engine import make_url\nos.environ['DATABASE_URL']=make_url(get_settings().database_url).set(database='atlas_qa_research').render_as_string(hide_password=False)\nget_settings.cache_clear()\nsys.path.insert(0,'/tmp/qa')\n"

    run('docker-research-migration',compose+['exec','-T','api','python','-'],input=research_prefix+"import subprocess; subprocess.run(['alembic','upgrade','head'],check=True)\n")

    run('docker-research-backtest-smoke',compose+['exec','-T','api','python','-'],input=research_prefix+"import runpy; runpy.run_path('scripts/backtest_smoke.py',run_name='__main__')\n")

    run('docker-research-smoke',compose+['exec','-T','api','python','-'],input=research_prefix+"import runpy; runpy.run_path('scripts/research_smoke.py',run_name='__main__')\n")

    run('docker-research-seed',compose+['exec','-T','api','python','-'],input=research_prefix+(SRC/'research_restart_seed.py').read_text())

    run('docker-hypothesis-database',compose+['exec','-T','postgres','createdb','-U','atlas','atlas_qa_hypothesis'])

    hypothesis_prefix=research_prefix.replace('atlas_qa_research','atlas_qa_hypothesis')

    run('docker-hypothesis-migration',compose+['exec','-T','api','python','-'],input=hypothesis_prefix+"import subprocess; subprocess.run(['alembic','upgrade','head'],check=True)\n")

    run('docker-hypothesis-seed',compose+['exec','-T','api','python','-'],input=hypothesis_prefix+(SRC/'hypothesis_restart_seed.py').read_text())

    run('docker-phase5-database',compose+['exec','-T','postgres','createdb','-U','atlas','atlas_qa_phase5'])

    p5_prefix=research_prefix.replace('atlas_qa_research','atlas_qa_phase5')

    run('docker-phase5-migration',compose+['exec','-T','api','python','-'],input=p5_prefix+"import subprocess; subprocess.run(['alembic','upgrade','head'],check=True)\n")

    run('docker-phase5-seed',compose+['exec','-T','api','python','-'],input=p5_prefix+"import phase5_restart_probe as p; p.seed()\n")

    run('docker-phase5-http',compose+['exec','-T','api','python','-'],input=p5_prefix+(SRC/'phase5_http_probe.py').read_text())

    run('docker-phase5-fresh-process',compose+['exec','-T','api','python','-'],input=p5_prefix+"import phase5_restart_probe as p; p.verify()\n")

    run('docker-evaluation-smoke',compose+['exec','-T','api','python','-'],input=research_prefix+"import runpy; runpy.run_path('scripts/evaluation_smoke.py',run_name='__main__')\n")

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

    run('docker-zero-persistence',compose+['exec','-T','api','python','-'],input=(SRC/'docker_zero_verify.py').read_text())

    run('docker-phase3-persistence',compose+['exec','-T','api','python','-'],input=(SRC/'docker_phase3_verify.py').read_text())

    run('docker-deep-replay',compose+['exec','-T','api','python','-'],input=deep_prefix+(SRC/'deep_replay_verify.py').read_text())

    run('docker-deep-state',compose+['cp','api:/tmp/qa-p3a-replay.json',str(OUT/'docker-deep-replay-state.json')])

    run('docker-research-replay',compose+['exec','-T','api','python','-'],input=research_prefix+(SRC/'research_restart_verify.py').read_text())

    run('docker-research-state',compose+['cp','api:/tmp/qa-p4-state.json',str(OUT/'docker-research-state.json')])

    run('docker-hypothesis-replay',compose+['exec','-T','api','python','-'],input=hypothesis_prefix+(SRC/'hypothesis_restart_verify.py').read_text())

    run('docker-phase5-restart-reconstruction',compose+['exec','-T','api','python','-'],input=p5_prefix+"import phase5_restart_probe as p; p.verify()\n")

    run('docker-phase5-state',compose+['cp','api:/tmp/qa-p5-state.json',str(OUT/'docker-phase5-state.json')])

    final_logs=run('docker-zero-final-logs',compose+['logs','--no-color'])

    assert_gate('docker-zero-no-secret',SECRET not in final_logs,{'synthetic_secret_absent':SECRET not in final_logs})

    port=run('compose-port',compose+['port','postgres','5432']).strip()

    assert_gate('docker-loopback',port.startswith('127.0.0.1:'),{'binding':port})

    results['acceptance']='FAIL' if any(c['status']=='FAIL' for c in results['checks']) else 'PASS';save()

except Exception as exc:

    results['acceptance']='INCOMPLETE'

    results['error_type']=type(exc).__name__;save()

    raise

finally:

    if started:

        run('compose-final-logs',compose+['logs','--no-color'])

        run('compose-down',compose+['down','-v','--remove-orphans'])

        results['own_stack_removed']=True;save()

(SNAP/'.env').unlink(missing_ok=True)

print(json.dumps(results))



