import subprocess,sys,json,os
from pathlib import Path
OUT=Path(__file__).resolve().parent
SNAP=OUT.parents[2]/'reports/phase5_frozen_acceptance_snapshot'
records=[]
def run(name,args,env=None):
    cmd=[sys.executable,*args]
    with (OUT/(name+'.log')).open('w',encoding='utf-8') as log:
        p=subprocess.run(cmd,cwd=SNAP,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=600)
    (OUT/(name+'.exit')).write_text(str(p.returncode))
    records.append(dict(name=name,command=cmd,exit_code=p.returncode))
    (OUT/'local-commands.json').write_text(json.dumps(records,indent=2))
prefix='../evidence/phase5_frozen_acceptance/'
run('project',['-m','pytest','--junitxml='+prefix+'project.xml','--cov=app','--cov-report=term-missing','--cov-report=json:'+prefix+'coverage.json'])
files=['release_edges','additional_edges','security_review','logging_contract','binary_boundaries','exception_contract']
run('independent',['-m','pytest','reports/qa_tests/test_independent.py',*[prefix+'test_'+f+'.py' for f in files],'-c','pyproject.toml','--junitxml='+prefix+'independent.xml'])
run('live-http',['-m','pytest',prefix+'test_live_http.py','-c','pyproject.toml','--junitxml='+prefix+'live-http.xml'])
run('ruff',['-m','ruff','check','.'])
run('pip-check',['-m','pip','check'])
env=os.environ.copy();env['ATLAS_ALLOW_NETWORK_TESTS']='1'
run('network',['-m','pytest','-m','network','-rs','--junitxml='+prefix+'network.xml'],env)
