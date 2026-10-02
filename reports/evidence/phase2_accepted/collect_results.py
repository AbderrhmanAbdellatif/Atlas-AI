from pathlib import Path
import hashlib,json,xml.etree.ElementTree as ET,subprocess

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
SHA='3941250cf2ec178d3a2c8798797ee4a48256ce87'
groups=[]
cases=[]
for name in ['project','independent','live-http','postgres-executed','network','phase2-review','decimal-zero','zero-acceptance']:
    nodes=ET.parse(OUT/(name+'.xml')).findall('.//testcase')
    group={'suite':name,'selected':len(nodes),'PASS':0,'FAIL':0,'SKIP':0,'BLOCKED':0,'exit_code':int((OUT/(name+'.exit')).read_text())}
    for case in nodes:
        status='FAIL' if case.find('failure') is not None or case.find('error') is not None else 'SKIP' if case.find('skipped') is not None else 'PASS'
        group[status]+=1
        cases.append({'suite':name,'name':case.attrib['name'],'status':status,'time':case.attrib.get('time')})
    group['executed']=group['PASS']+group['FAIL']
    groups.append(group)
totals={key:sum(g[key] for g in groups) for key in ['selected','executed','PASS','FAIL','SKIP','BLOCKED']}
docker=json.loads((OUT/'docker-acceptance.json').read_text())
pg=json.loads((OUT/'postgres-disposable.json').read_text())
assert docker.get('acceptance')=='PASS' and docker.get('own_stack_removed') is True
assert pg['server_stopped'] is True
assert all(c['status']=='PASS' for c in docker['checks'])
assert totals=={'selected':714,'executed':711,'PASS':711,'FAIL':0,'SKIP':3,'BLOCKED':0},totals
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==SHA
assert subprocess.run(['git','diff','--exit-code','--','app','tests','docs','Dockerfile','docker-compose.yml','requirements.lock.txt','pyproject.toml'],cwd=ROOT,capture_output=True).returncode==0
result={'commit':SHA,'comparison_commit':'227e1bce1295a4082709537205955cd5c1c56ba0','overall':'PASS','phase2_accepted':True,'totals':totals,'groups':groups,'P2F-01':'VERIFIED_FIXED','previous_defects':{f'P2-{i:02}':'REGRESSION_PASS_NOT_REOPENED' for i in range(1,10)},'remaining_reproducible_defects':[], 'test_cases':cases,'additional_checks':{'ruff':int((OUT/'ruff.exit').read_text()),'pip_check':int((OUT/'pip-check.exit').read_text()),'docker_commands_and_assertions':len(docker['checks']),'docker':docker,'postgres':pg},'count_policy':'Pytest counts are unique cases in this run; infrastructure setup, assertions and teardown are reported separately. Three SQLite concurrency skips are not PASS or BLOCKED.', 'evidence_directory':str(OUT)}
(ROOT/'reports/QA_REPORT_PHASE2_ACCEPTED.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
manifest={str(f.relative_to(OUT)):hashlib.sha256(f.read_bytes()).hexdigest() for f in OUT.rglob('*') if f.is_file() and '__pycache__' not in f.parts and f.name!='evidence-sha256.json'}
(OUT/'evidence-sha256.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps({'totals':totals,'docker_check_records':len(docker['checks']),'build_seconds':docker['checks'][0]['duration_seconds'],'image':docker['image'],'postgres_port':pg['port'],'pg_directory':pg['directory'],'evidence_files':len(manifest)},indent=2))
