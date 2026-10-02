"""Seal only this review's completed evidence; preserve previous artifacts."""
import hashlib,json,re,subprocess
from pathlib import Path
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[2]
report=ROOT/'reports/QA_REPORT_PHASE5_FINAL_ACCEPTANCE.md';machine=report.with_suffix('.json')
results=json.loads(machine.read_text(encoding='utf-8'));raw=json.loads((OUT/'test-results.json').read_text(encoding='utf-8'))
assert results['raw_junit_counts']==raw['totals']
links=re.findall(r'\]\(<([^>]+)>\)',report.read_text(encoding='utf-8'))
for link in links:
    path=Path(re.sub(r':\d+$','',link));assert path.exists(),link
assert results['decision'] in ('PASS','FAIL','BLOCKED')
status=subprocess.check_output(['git','status','--short'],cwd=ROOT)
(OUT/'final-git-status.log').write_bytes(status)
validation={'status':'PASS','report_links_checked':len(links),'raw_totals':raw['totals'],'remaining_blocked_gates':results['blocked_gates'],'deliverables_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [report,machine]}}
(OUT/'report-validation.json').write_text(json.dumps(validation,indent=2,ensure_ascii=False),encoding='utf-8')
files={}
for p in sorted(OUT.rglob('*')):
    if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc' and p.name!='evidence-sha256.json':files[p.relative_to(OUT).as_posix()]=hashlib.sha256(p.read_bytes()).hexdigest()
(OUT/'evidence-sha256.json').write_text(json.dumps(files,indent=2))
assert all(hashlib.sha256((OUT/p).read_bytes()).hexdigest()==h for p,h in files.items())
print(json.dumps({'sealed_files':len(files),'report_links':len(links),'totals':raw['totals']}))
