"""Evidence provenance and cleanup checks; no application changes."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
SNAP = ROOT / 'reports/phase5_final_qa_snapshot'
OLD = OUT.parent / 'phase5_independent'
SHA = '4773e035e7ccf570eb0b0f0c24cffc848afb30cd'
DOCKER = 'C:/Program Files/Docker/Docker/resources/bin/docker.exe'
commands = []


def execute(name, command, cwd=ROOT, env=None):
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
    (OUT / (name + '.log')).write_text(result.stdout + result.stderr, encoding='utf-8')
    (OUT / (name + '.exit')).write_text(str(result.returncode), encoding='utf-8')
    commands.append({'name': name, 'command': command, 'cwd': str(cwd), 'exit_code': result.returncode})
    assert result.returncode == 0, name
    return result.stdout.strip()


head = execute('final-head', ['git', 'rev-parse', 'HEAD'])
assert head == SHA
branch = execute('final-branch', ['git', 'branch', '--show-current'])
source = json.loads((OUT / 'source-manifest.json').read_text())
source_changed = [p for p, h in source.items() if hashlib.sha256((SNAP / p).read_bytes()).hexdigest() != h]
assert not source_changed
originals = json.loads((OUT / 'preserved-tests.json').read_text())
old_manifest = json.loads((OLD / 'evidence-sha256.json').read_text())
preserved = []
for name, expected in originals.items():
    current = hashlib.sha256((OUT / name).read_bytes()).hexdigest()
    baseline = (OLD / name).read_bytes()
    assert current == expected == old_manifest[name], name
    assert baseline.replace(b'\r\n', b'\n') == (OUT / name).read_bytes().replace(b'\r\n', b'\n'), name
    preserved.append({'file': name, 'sha256': current, 'matches_prior_evidence_manifest': True})
(OUT / 'original-tests-verification.json').write_text(json.dumps(preserved, indent=2))
protected = execute('protected-working-tree-diff', ['git', 'diff', 'HEAD', '--', 'app', 'tests', 'scripts', 'docs', 'migrations', 'requirements.lock.txt', 'pyproject.toml', 'alembic.ini', '.github', '.dockerignore', '.env.example', 'Dockerfile', 'docker-compose.yml', 'reports/qa_tests'])
assert not protected
env = os.environ.copy()
env['PYTHONPATH'] = str(SNAP)
metadata = "import app,platform,sys,json,importlib.metadata as m; print(json.dumps({'python':sys.version,'platform':platform.platform(),'executable':sys.executable,'app_imported_from':app.__file__,'packages':{p:m.version(p) for p in ['pytest','ruff','SQLAlchemy','alembic','psycopg','structlog','ccxt','pydantic','fastapi']}}))"
environment = json.loads(execute('host-environment', [sys.executable, '-c', metadata], SNAP, env))
assert str(SNAP).lower() in environment['app_imported_from'].lower()
(OUT / 'environment.json').write_text(json.dumps(environment, indent=2))
execute('security-static-runtime', [sys.executable, str(OUT / 'security_probe.py')], SNAP, env)
docker = json.loads((OUT / 'docker-acceptance.json').read_text())
execute('image-python', [DOCKER, 'run', '--rm', docker['image'], 'python', '--version'])
execute('docker-version', [DOCKER, 'version', '--format', '{{json .}}'])
execute('docker-compose-version', [DOCKER, 'compose', 'version'])
image_id = execute('docker-image-id', [DOCKER, 'image', 'inspect', docker['image'], '--format', '{{.Id}}'])
runtime = {p:h for p,h in source.items() if p.startswith(('app/','scripts/')) or p in ('requirements.lock.txt','pyproject.toml','alembic.ini')}
hash_script = "import pathlib,hashlib,json; files=" + repr(list(runtime)) + "; print(json.dumps({p:hashlib.sha256(pathlib.Path('/app',p).read_bytes()).hexdigest() for p in files}))"
clean_source = json.loads(execute('clean-image-source', [DOCKER, 'run', '--rm', docker['image'], 'python', '-c', hash_script]))
assert clean_source == runtime
compose_state=[json.loads(line) for line in (OUT/'compose-ps.log').read_text().splitlines() if line.strip()]
compose_image=next(c['Image'] for c in compose_state if c['Service']=='api')
compose_source=json.loads(execute('compose-image-source',[DOCKER,'run','--rm',compose_image,'python','-c',hash_script]))
assert compose_source==runtime
execute('compose-image-id',[DOCKER,'image','inspect',compose_image,'--format','{{.Id}}'])
(OUT/'image-source-verification.json').write_text(json.dumps({'exact_commit':SHA,'runtime_files':len(runtime),'clean_image':docker['image'],'compose_image':compose_image,'clean_image_matches_exact_source':True,'compose_image_matches_exact_source':True,'files':runtime},indent=2))
containers = execute('docker-final-containers', [DOCKER, 'ps', '-a', '--filter', 'label=com.docker.compose.project=' + docker['project'], '--format', '{{.ID}}'])
volumes = execute('docker-final-volumes', [DOCKER, 'volume', 'ls', '--filter', 'label=com.docker.compose.project=' + docker['project'], '--format', '{{.Name}}'])
assert not containers and not volumes
assert not (SNAP / '.env').exists()
clusters = []
for file in OUT.rglob('postgres-disposable.json'):
    cluster = json.loads(file.read_text())
    stopped = cluster.get('server_stopped') is True
    pid_exists = (Path(cluster['directory']) / 'data/postmaster.pid').exists()
    assert stopped and not pid_exists, str(file)
    clusters.append({'manifest': str(file.relative_to(OUT)), 'directory': cluster['directory'], 'port': cluster['port'], 'server_stopped': stopped, 'postmaster_pid_absent': not pid_exists})
result = {'commit': head, 'branch': branch, 'snapshot_files_verified': len(source), 'source_changed': source_changed, 'original_independent_files_verified': len(preserved), 'protected_working_tree_unchanged': True, 'postgres_clusters': clusters, 'docker_image_id': image_id, 'own_docker_containers_absent': not containers, 'own_docker_volumes_absent': not volumes, 'snapshot_env_absent': True, 'commands': commands}
(OUT / 'final-verification.json').write_text(json.dumps(result, indent=2))
print(json.dumps({'status': 'PASS', 'commit': head, 'source_files': len(source), 'original_tests_files': len(preserved), 'stopped_postgres_clusters': len(clusters), 'docker_cleanup': True}))
