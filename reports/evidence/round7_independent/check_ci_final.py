"""Read-only QA checks. Credentials stay in memory; no credential values are saved."""
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SHA = '29eecc3c8b8e9116c2e0c0d56caf7d9cb0f52492'
REPO = 'AbderrhmanAbdellatif/Atlas-AI'
environment = {'platform': platform.platform(), 'python': platform.python_version(),
    'tools': {name: shutil.which(name) for name in ['docker','docker-compose','podman','psql','pg_ctl','gh','act']},
    'postgres_test_url_present': bool(os.getenv('ATLAS_TEST_DATABASE_URL')),
    'known_install_paths': {path: Path(path).exists() for path in ['C:/Program Files/Docker/Docker/resources/bin/docker.exe','C:/Program Files/PostgreSQL']}}
for name, cmd in [('services', ['powershell','-NoProfile','-Command', "Get-Service '*docker*','*postgres*' -ErrorAction SilentlyContinue | Select-Object Name,Status | ConvertTo-Json"]), ('wsl', ['wsl','--list','--quiet'])]:
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        environment[name] = {'exit_code': result.returncode, 'stdout': result.stdout.decode('utf-8',errors='replace').replace('\x00','').strip(), 'stderr': result.stderr.decode('utf-8',errors='replace').replace('\x00','').strip()}
    except (FileNotFoundError,subprocess.TimeoutExpired) as exc:
        environment[name] = {'error': type(exc).__name__}
(OUT / 'environment.json').write_text(json.dumps(environment,indent=2))
print(json.dumps(environment))
env = os.environ.copy()
env.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never')
credential = subprocess.run(['git','-c','credential.interactive=never','credential','fill'],cwd=ROOT,env=env,input='protocol=https\nhost=github.com\n\n',capture_output=True,text=True,timeout=30)
fields = dict(line.split('=',1) for line in credential.stdout.splitlines() if '=' in line)
token = os.getenv('GH_TOKEN') or os.getenv('GITHUB_TOKEN') or fields.get('password')
results = {'authenticated': bool(token)}

def request(path):
    headers = {'Accept':'application/vnd.github+json','User-Agent':'Atlas-Independent-QA','X-GitHub-Api-Version':'2022-11-28'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request('https://api.github.com/repos/'+REPO+path, headers=headers)
    try:
        with urllib.request.urlopen(req,timeout=25) as response:
            return {'http_status': response.status, 'data': json.load(response)}
    except urllib.error.HTTPError as exc:
        return {'http_status':exc.code,'message':json.load(exc).get('message')}
    except urllib.error.URLError as exc:
        return {'http_status':None,'error':type(exc.reason).__name__,'message':str(exc.reason)}

paths = {'branch_runs':'/actions/runs?branch=fix%2Fphase1-qa-remediation&per_page=10','branch':'/branches/fix/phase1-qa-remediation','submitted_commit':'/commits/'+SHA,'old_run':'/actions/runs/35492602927','old_jobs':'/actions/runs/35492602927/jobs','permissions':'/actions/permissions','workflows':'/actions/workflows','submitted_runs':'/actions/runs?head_sha='+SHA}
for name,path in paths.items():
    results[name] = request(path)
    (OUT/'ci-diagnostics.json').write_text(json.dumps(results,indent=2))
run = results.get('old_run',{}).get('data',{})
suite_id = run.get('check_suite_id')
if suite_id:
    results['check_suite'] = request(f'/check-suites/{suite_id}')
    results['check_runs'] = request(f'/check-suites/{suite_id}/check-runs')
    for check in results['check_runs'].get('data',{}).get('check_runs',[]):
        results[f"annotations_{check['id']}"] = request(f"/check-runs/{check['id']}/annotations")
(OUT/'ci-diagnostics.json').write_text(json.dumps(results,indent=2))
print(json.dumps({'authenticated':bool(token),'http_statuses':{k:v.get('http_status') for k,v in results.items() if isinstance(v,dict)},'old_run':{k:run.get(k) for k in ['id','head_sha','status','conclusion','html_url']},'old_job_count':results['old_jobs'].get('data',{}).get('total_count'),'check_count':results.get('check_runs',{}).get('data',{}).get('total_count'),'submitted_runs':[{k:r.get(k) for k in ['id','head_sha','status','conclusion','html_url']} for r in results['submitted_runs'].get('data',{}).get('workflow_runs',[])]}))


