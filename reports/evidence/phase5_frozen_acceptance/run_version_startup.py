"""Own cluster, own temporary directory and port. Never uses an existing database."""

import json

import os

import socket

import subprocess

import sys

import tempfile

from pathlib import Path



OUT = Path(__file__).resolve().parent

ROOT = OUT.parents[2]

SNAP = ROOT/'reports/phase5_frozen_acceptance_snapshot'

OUT = OUT/'version_startup_database'

OUT.mkdir(exist_ok=True)

BIN = Path('C:/Users/ABDULRAHMAN/pgtools/pgsql/bin')

STATE = Path(tempfile.mkdtemp(prefix='atlas-phase2-qa-')).resolve()

DATA = STATE/'data'

with socket.socket() as sock:

    sock.bind(('127.0.0.1',0))

    port = sock.getsockname()[1]

env = os.environ.copy()
env['ATLAS_CODE_VERSION']='QA_TRUSTED_RUNTIME_BUILD'

password = 'QA_PHASE2_DISPOSABLE_ONLY'

pwfile = STATE/'init-password.txt'

pwfile.write_text(password)

url = f'postgresql+psycopg://qa_phase2:{password}@127.0.0.1:{port}/atlas_phase2_test'

env.update(ATLAS_TEST_DATABASE_URL=url,DATABASE_URL=url,PGPASSWORD=password,ATLAS_PG_ALLOW_RESTART='1',ATLAS_PG_STATE=str(STATE))

results = {'directory':str(STATE),'port':port,'isolated':True,'commands':[]}



def run(name, command, timeout=90):

    with (OUT/(name+'.log')).open('w',encoding='utf-8') as log:

        process = subprocess.run([str(x) for x in command],cwd=SNAP,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)

    (OUT/(name+'.exit')).write_text(str(process.returncode))

    results['commands'].append({'name':name,'command':[str(x) for x in command],'exit_code':process.returncode})

    (OUT/'postgres-disposable.json').write_text(json.dumps(results,indent=2))

    if process.returncode and name not in ('version-startup',):

        raise RuntimeError(name+' failed; see preserved log')



try:

    run('pg-version',[BIN/'postgres.exe','--version'])

    run('pg-init',[BIN/'initdb.exe','-D',DATA,'-U','qa_phase2','--pwfile',pwfile,'--auth-host=scram-sha-256','--auth-local=scram-sha-256','--encoding=UTF8','--locale=C'])

    run('pg-start',[BIN/'pg_ctl.exe','-D',DATA,'-l',STATE/'server.log','-o',f'-h 127.0.0.1 -p {port}','-w','start'])

    run('pg-createdb',[BIN/'createdb.exe','-h','127.0.0.1','-p',str(port),'-U','qa_phase2','atlas_phase2_test'])

    for name,args in [('pg-upgrade',['upgrade','head']),('pg-check',['check']),('pg-downgrade',['downgrade','base']),('pg-upgrade-again',['upgrade','head'])]:

        run(name,[sys.executable,'-m','alembic',*args])

    run('version-startup',[sys.executable,'-m','pytest','../evidence/phase5_frozen_acceptance/test_phase5_final_contract.py','-s','-c','pyproject.toml','-k','code_version','--junitxml=../evidence/phase5_frozen_acceptance/version-startup.xml'],timeout=600)

    run('pg-fresh-smoke-db',[BIN/'createdb.exe','-h','127.0.0.1','-p',str(port),'-U','qa_phase2','atlas_qa_fresh_smoke'])
    original_url=env['DATABASE_URL']
    env['DATABASE_URL']=original_url.replace('/atlas_phase2_test','/atlas_qa_fresh_smoke')
    run('fresh-smoke-migrations',[sys.executable,'-m','alembic','upgrade','head'])
    for script in ('backtest','research','evaluation'):
        run('fresh-'+script+'-smoke',[sys.executable,'scripts/'+script+'_smoke.py'],timeout=180)
    env['DATABASE_URL']=original_url

    insert = "from app.config import get_settings; from app.database.session import session_scope; from app.database.models import SystemEvent\nwith session_scope(get_settings()) as s: s.add(SystemEvent(component='qa-phase2',event_type='persistence',message='survives-real-server-restart'))\nprint('row committed')"

    run('pg-persistence-insert',[sys.executable,'-c',insert])

    run('pg-restart',[BIN/'pg_ctl.exe','-D',DATA,'-m','fast','-w','restart'])

    verify = "from sqlalchemy import select; from app.config import get_settings; from app.database.session import session_scope; from app.database.models import SystemEvent\nwith session_scope(get_settings()) as s: assert s.execute(select(SystemEvent)).scalar_one().message=='survives-real-server-restart'\nprint('persistence after real PostgreSQL restart verified')"

    run('pg-persistence-verify',[sys.executable,'-c',verify])

finally:

    if (DATA/'postmaster.pid').exists():

        run('pg-stop',[BIN/'pg_ctl.exe','-D',DATA,'-m','fast','-w','stop'])

    if (STATE/'server.log').exists():

        (OUT/'postgres-server.log').write_bytes((STATE/'server.log').read_bytes())

    pwfile.unlink(missing_ok=True)

    results['server_stopped'] = not (DATA/'postmaster.pid').exists()

    (OUT/'postgres-disposable.json').write_text(json.dumps(results,indent=2))

print(json.dumps(results))



