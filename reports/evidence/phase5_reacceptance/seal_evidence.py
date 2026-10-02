"""Validate counts and references, verify immutability, then seal current evidence."""
from pathlib import Path
import collections,hashlib,json,re,subprocess
out=Path(__file__).resolve().parent;root=out.parents[2]
report=root/'reports/QA_REPORT_PHASE5_ACCEPTED.md';data=json.loads(report.with_suffix('.json').read_text(encoding='utf-8'))
body=report.read_text(encoding='utf-8');links=re.findall(r'\]\(<([^>]+)>\)',body)
missing=[x for x in links if not Path(re.sub(r':\d+$','',x)).exists()]
assert not missing,missing
expected={'PASS':2946,'FAIL':98,'SKIP':13,'BLOCKED':0,'executed':3044,'selected':3057}
assert data['counts']==expected
assert collections.Counter(c['status'] for c in data['cases'])=={'PASS':2946,'FAIL':98,'SKIP':13}
assert sum(d['counts'].get('FAIL',0) for d in data['defects'])==96
assert data['historical_diagnostic_failure_executions']==2 and data['required_gates_blocked']==1
assert {f['id'] for f in data['fixes']}=={f'P5A-{n:02d}' for n in range(1,7)}
assert data['infrastructure']['full_historical_docker']=='BLOCKED'
verification=json.loads((out/'final-verification.json').read_text());assert verification['status']=='PASS' and verification['original_tests_verified']==28
assert len(verification['stopped_postgres_clusters'])==24
protected=subprocess.run(['git','diff','--exit-code','HEAD','--','app','tests','scripts','docs','migrations','Dockerfile','docker-compose.yml','requirements.lock.txt','pyproject.toml','alembic.ini','.env.example','.github','reports/qa_tests','reports/evidence/phase5_acceptance'],cwd=root,capture_output=True,text=True)
assert protected.returncode==0
status=subprocess.check_output(['git','status','--short'],cwd=root,text=True)
allowed={' M reports/QA_REPORT_PHASE5_ACCEPTED.md',' M reports/QA_REPORT_PHASE5_ACCEPTED.json','?? reports/evidence/phase5_reacceptance/','?? reports/phase5_reacceptance_snapshot/'}
assert set(status.splitlines())<=allowed,status
(out/'final-git-status.txt').write_text(status,encoding='utf-8')
for p in (report,report.with_suffix('.json')):
    assert hashlib.sha256(p.read_bytes()).hexdigest()==json.loads((out/'report-sha256.json').read_text())[p.name]
checks={'status':'PASS','all_report_links_exist':True,'links_checked':len(links),'raw_counts_reconciled':True,'new_failure_executions':96,'historical_failure_executions':2,'required_gate_blockers':1,'original_tests_verified':28,'protected_source_unchanged':True,'previous_evidence_unchanged':True,'stopped_clusters':24,'skip_reasons':dict(collections.Counter(c['detail'] for c in data['cases'] if c['status']=='SKIP'))}
(out/'report-validation.json').write_text(json.dumps(checks,indent=2,ensure_ascii=False),encoding='utf-8')
files={p.relative_to(out).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.rglob('*')) if p.is_file() and p.name!='evidence-sha256.json' and '__pycache__' not in p.parts and '.pytest_cache' not in p.parts}
(out/'evidence-sha256.json').write_text(json.dumps(files,indent=2),encoding='utf-8')
print(json.dumps({'status':'PASS','sealed_files':len(files),'links_verified':len(links),'counts':data['counts'],'required_gate_blocked':1}))
