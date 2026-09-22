"""Independent source, test identity and disposable-resource cleanup audit."""
import hashlib,json,os,subprocess,sys
from pathlib import Path
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[2]
SNAP=ROOT/'reports/phase5_reacceptance_snapshot'
HEAD='37b740d01abdcaf0a1e53d19fd108d2648ee0148'
IMPL='a552a55d05301cbe2d2318b1f88b0989655339c1'
DOCKER='C:/Program Files/Docker/Docker/resources/bin/docker.exe'
commands=[]
def run(name,cmd,cwd=ROOT,env=None):
    p=subprocess.run(cmd,cwd=cwd,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace')
    (OUT/(name+'.log')).write_text(p.stdout+p.stderr,encoding='utf-8')
    (OUT/(name+'.exit')).write_text(str(p.returncode))
    commands.append({'name':name,'command':cmd,'cwd':str(cwd),'exit_code':p.returncode})
    assert p.returncode==0,(name,p.returncode)
    return p.stdout.strip()
assert run('final-head',['git','rev-parse','HEAD'])==HEAD
branch=run('final-branch',['git','branch','--show-current'])
later=run('later-files',['git','diff','--name-only',IMPL,HEAD]).splitlines()
assert all(p.startswith(('docs/','reports/evidence/')) for p in later)
assert not run('later-runtime-diff',['git','diff',IMPL,HEAD,'--','app','tests','scripts','migrations','pyproject.toml','requirements.lock.txt','Dockerfile','docker-compose.yml','.env.example','.github','alembic.ini','.dockerignore'])
protected=['app','tests','scripts','docs','migrations','requirements.lock.txt','pyproject.toml','alembic.ini','Dockerfile','docker-compose.yml','.dockerignore','.env.example','.github','reports/qa_tests']
assert not run('protected-working-tree-diff',['git','diff','HEAD','--',*protected])
source=json.loads((OUT/'source-manifest.json').read_text())
assert all(hashlib.sha256((SNAP/p).read_bytes()).hexdigest()==h for p,h in source.items())
originals=json.loads((OUT/'preserved-tests.json').read_text())
prior=json.loads((OUT.parent/'phase5_acceptance/evidence-sha256.json').read_text())
assert len(originals)==28
preserved=[]
for name,expected in originals.items():
    assert hashlib.sha256((OUT/name).read_bytes()).hexdigest()==expected==prior[name]
    preserved.append({'name':name,'sha256':expected,'matches_previous_seal':True})
(OUT/'original-tests-verification.json').write_text(json.dumps(preserved,indent=2))
environment=os.environ.copy();environment['PYTHONPATH']=str(SNAP)
metadata="import app,sys,platform,json,importlib.metadata as m; print(json.dumps({'python':sys.version,'platform':platform.platform(),'app_source':app.__file__,'packages':{p:m.version(p) for p in ['pytest','ruff','SQLAlchemy','alembic','psycopg','structlog','ccxt','fastapi']}}))"
host=json.loads(run('host-environment',[sys.executable,'-c',metadata],SNAP,environment))
assert str(SNAP).lower() in host['app_source'].lower()
(OUT/'environment.json').write_text(json.dumps(host,indent=2))
run('security-static-runtime',[sys.executable,str(OUT/'security_probe.py')],SNAP,environment)
docker=json.loads((OUT/'docker-acceptance.json').read_text())
assert docker.get('own_stack_removed') is True
runtime={p:h for p,h in source.items() if p.startswith(('app/','scripts/')) or p in ('requirements.lock.txt','pyproject.toml','alembic.ini')}
code="import pathlib,hashlib,json; files="+repr(list(runtime))+"; print(json.dumps({p:hashlib.sha256(pathlib.Path('/app',p).read_bytes()).hexdigest() for p in files}))"
images=[docker['image']]
for file in docker['source_state_files']:
    state=[json.loads(line) for line in (OUT/file).read_text().splitlines() if line.strip()]
    images.append(next(c['Image'] for c in state if c['Service']=='api'))
image_checks=[]
for n,image in enumerate(images):
    assert json.loads(run(f'image-{n}-source',[DOCKER,'run','--rm',image,'python','-c',code]))==runtime
    image_id=run(f'image-{n}-id',[DOCKER,'image','inspect',image,'--format','{{.Id}}'])
    image_checks.append({'image':image,'id':image_id,'source_matches':True})
run('image-python',[DOCKER,'run','--rm',images[0],'python','--version'])
run('image-postgres-version',[DOCKER,'run','--rm','postgres:16-alpine','postgres','--version'])
run('docker-version',[DOCKER,'version','--format','{{json .}}'])
run('docker-compose-version',[DOCKER,'compose','version'])
for n,project in enumerate(docker['projects']):
    assert not run(f'docker-final-containers-{n}',[DOCKER,'ps','-a','--filter','label=com.docker.compose.project='+project,'--format','{{.ID}}'])
    assert not run(f'docker-final-volumes-{n}',[DOCKER,'volume','ls','--filter','label=com.docker.compose.project='+project,'--format','{{.Name}}'])
assert not (SNAP/'.env').exists()
clusters=[]
for file in OUT.rglob('postgres-disposable.json'):
    c=json.loads(file.read_text());assert c['server_stopped'] and not (Path(c['directory'])/'data/postmaster.pid').exists()
    clusters.append({'manifest':file.relative_to(OUT).as_posix(),'directory':c['directory'],'port':c['port'],'stopped':True})
(OUT/'image-source-verification.json').write_text(json.dumps({'head':HEAD,'implementation':IMPL,'runtime_files_verified':len(runtime),'images':image_checks,'files':runtime},indent=2))
run('final-git-status',['git','status','--short'])
result={'status':'PASS','head':HEAD,'implementation':IMPL,'branch':branch,'later_commit_docs_evidence_only':True,'source_files_verified':len(source),'original_tests_verified':len(originals),'protected_source_unchanged':True,'docker_cleanup':True,'temporary_env_absent':True,'stopped_postgres_clusters':clusters,'commands':commands}
(OUT/'final-verification.json').write_text(json.dumps(result,indent=2))
print(json.dumps({'status':'PASS','head':HEAD,'source_files':len(source),'original_tests':len(originals),'clusters_stopped':len(clusters),'images_verified':len(images)}))
