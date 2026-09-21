"""Check report references and seal the final evidence without touching source."""
import collections
import hashlib
import json
import re
from pathlib import Path
import subprocess

out=Path(__file__).resolve().parent
root=out.parents[2]
report=root/'reports/QA_REPORT_PHASE5_FINAL.md'
body=report.read_text(encoding='utf-8')
missing=[]
for target in re.findall(r'\]\(<([^>]+)>\)',body):
    file=re.sub(r':\d+$','',target)
    if not Path(file).exists(): missing.append(target)
assert not missing, missing
data=json.loads((root/'reports/QA_REPORT_PHASE5_FINAL.json').read_text(encoding='utf-8'))
assert data['counts']=={'PASS':3366,'FAIL':79,'SKIP':13,'BLOCKED':0,'executed':3445,'selected':3458}
assert sum(b['test_counts']['FAIL'] for b in data['defects'])==76
assert collections.Counter(c['status'] for c in data['cases'])=={'PASS':3366,'FAIL':79,'SKIP':13}
assert set(f['id'] for f in data['fixes'])=={f'P5-{i:02}' for i in range(1,12)}
protected=subprocess.run(['git','diff','--exit-code','HEAD','--','app','tests','scripts','docs','Dockerfile','requirements.lock.txt','pyproject.toml','alembic.ini','docker-compose.yml','.github','reports/qa_tests'],cwd=root,capture_output=True,text=True)
assert protected.returncode==0
status=subprocess.run(['git','status','--short'],cwd=root,capture_output=True,text=True)
(out/'final-git-status.txt').write_text(status.stdout,encoding='utf-8')
skips=collections.Counter(c['detail'] for c in data['cases'] if c['status']=='SKIP')
checks={'status':'PASS','all_report_links_exist':True,'raw_counts_reconciled':True,'defect_failures_reconciled':True,'original_tests_not_changed':True,'protected_source_diff_exit_code':0,'skip_reasons':dict(skips)}
(out/'report-validation.json').write_text(json.dumps(checks,indent=2,ensure_ascii=False),encoding='utf-8')
files={p.relative_to(out).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.rglob('*')) if p.is_file() and p.name!='evidence-sha256.json' and '__pycache__' not in p.parts and '.pytest_cache' not in p.parts}
(out/'evidence-sha256.json').write_text(json.dumps(files,indent=2),encoding='utf-8')
print(json.dumps({'validation':'PASS','evidence_files':len(files),'skip_reasons':dict(skips)},ensure_ascii=False))
