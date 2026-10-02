from pathlib import Path
import hashlib,json,subprocess,zipfile,shutil
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
OLD=OUT.parent/'phase3_independent'
SNAP=ROOT/'reports/phase3_final_snapshot'
SHA='fc2c734787a4d1e017f3550a7ae82888cc3e1fa3'
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==SHA
paths=[p for p in subprocess.check_output(['git','ls-tree','--name-only',SHA],cwd=ROOT,text=True).splitlines() if p!='reports']
paths.append('reports/qa_tests')
subprocess.run(['git','archive','--format=zip','-o',str(OUT/'source.zip'),SHA,*paths],cwd=ROOT,check=True)
SNAP.mkdir(exist_ok=False)
with zipfile.ZipFile(OUT/'source.zip') as z:z.extractall(SNAP)
manifest={str(p.relative_to(SNAP)):hashlib.sha256(p.read_bytes()).hexdigest() for p in SNAP.rglob('*') if p.is_file()}
(OUT/'source-manifest.json').write_text(json.dumps(manifest,indent=2))
for p in OLD.glob('test_*.py'):shutil.copyfile(p,OUT/p.name)
(OUT/'preserved-tests.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in OLD.glob('test_*.py')},indent=2))
for name in ['run_local.py','run_disposable_postgres.py','run_review_postgres.py','run_followup_postgres.py','run_collection_postgres.py','run_docker_acceptance.py','docker_phase3.py','docker_phase3_verify.py','docker_zero_collect.py','docker_zero_verify.py','security_probe.py']:
    s=(OLD/name).read_text().replace('phase3_snapshot','phase3_final_snapshot').replace('phase3_independent','phase3_final').replace('56ed4a5f74b67cf129227875798163713cbc651b',SHA).replace(':56ed4a5',':fc2c734')
    (OUT/name).write_text(s)
(OUT/'implementation.diff').write_bytes(subprocess.check_output(['git','diff','56ed4a5',SHA,'--','app','tests','docs'],cwd=ROOT))
print('Snapshot prepared:',SNAP)
