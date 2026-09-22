"""Reconcile report, source identity and case evidence, then seal immutable artifacts."""
import collections,hashlib,json,re,subprocess
from pathlib import Path
out=Path(__file__).resolve().parent;root=out.parents[2]
report=root/'reports/QA_REPORT_PHASE5_ACCEPTED.md'
body=report.read_text(encoding='utf-8')
links=re.findall(r'\]\(<([^>]+)>\)',body)
missing=[p for p in links if not Path(re.sub(r':\d+$','',p)).exists()]
assert not missing,missing
machine=json.loads(report.with_suffix('.json').read_text(encoding='utf-8'))
results=json.loads((out/'test-results.json').read_text(encoding='utf-8'))
assert machine['counts']==results['totals']=={'PASS':3470,'FAIL':51,'SKIP':13,'BLOCKED':0,'executed':3521,'selected':3534}
assert collections.Counter(c['status'] for c in machine['cases'])=={'PASS':3470,'FAIL':51,'SKIP':13}
assert sum(b['counts'].get('FAIL',0) for b in machine['defects'])==48
assert machine['historical_diagnostic_failure_executions']==3
assert {f['id'] for f in machine['fixes']}=={f'P5F-{n:02d}' for n in range(1,9)}
assert json.loads((out/'final-verification.json').read_text())['status']=='PASS'
protected=subprocess.run(['git','diff','--exit-code','HEAD','--','app','tests','scripts','docs','migrations','Dockerfile','docker-compose.yml','requirements.lock.txt','pyproject.toml','alembic.ini','.env.example','.github','reports/qa_tests'],cwd=root,capture_output=True,text=True)
assert protected.returncode==0
status=subprocess.check_output(['git','status','--short'],cwd=root,text=True)
assert all(row.startswith('?? reports/') for row in status.splitlines()),status
(out/'final-git-status.txt').write_text(status,encoding='utf-8')
for file in (report,report.with_suffix('.json')):
    assert hashlib.sha256(file.read_bytes()).hexdigest()==json.loads((out/'report-sha256.json').read_text())[file.name]
skips=collections.Counter(c['detail'] for c in machine['cases'] if c['status']=='SKIP')
checks={'status':'PASS','all_report_links_exist':True,'links_checked':len(links),'counts_reconciled':True,'pytest_defect_failures_reconciled':True,'historical_diagnostics_reconciled':True,'original_tests_unchanged':True,'protected_source_diff_exit_code':0,'skip_reasons':dict(skips)}
(out/'report-validation.json').write_text(json.dumps(checks,indent=2,ensure_ascii=False),encoding='utf-8')
files={p.relative_to(out).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.rglob('*')) if p.is_file() and p.name!='evidence-sha256.json' and '__pycache__' not in p.parts and '.pytest_cache' not in p.parts}
(out/'evidence-sha256.json').write_text(json.dumps(files,indent=2),encoding='utf-8')
print(json.dumps({'status':'PASS','evidence_files':len(files),'links_verified':len(links),'counts':machine['counts']}))
