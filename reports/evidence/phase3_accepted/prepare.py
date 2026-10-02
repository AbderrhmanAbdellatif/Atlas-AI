from pathlib import Path
import hashlib,json,subprocess,zipfile,shutil
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
OLD=OUT.parent/'phase3_final'
SNAP=ROOT/'reports/phase3_accepted_snapshot'
SHA='3cf97a4cdeed1d6832a895484e126f306ca57b13'
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==SHA
paths=[p for p in subprocess.check_output(['git','ls-tree','--name-only',SHA],cwd=ROOT,text=True).splitlines() if p!='reports']+['reports/qa_tests']
subprocess.run(['git','archive','--format=zip','-o',str(OUT/'source.zip'),SHA,*paths],cwd=ROOT,check=True)
SNAP.mkdir(exist_ok=False)
with zipfile.ZipFile(OUT/'source.zip') as z:z.extractall(SNAP)
(OUT/'source-manifest.json').write_text(json.dumps({str(p.relative_to(SNAP)):hashlib.sha256(p.read_bytes()).hexdigest() for p in SNAP.rglob('*') if p.is_file()},indent=2))
for p in OLD.glob('test_*.py'):shutil.copyfile(p,OUT/p.name)
(OUT/'preserved-tests.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in OLD.glob('test_*.py')},indent=2))
for p in [*OLD.glob('run_*.py'),*OLD.glob('docker_*.py'),OLD/'security_probe.py']:
    s=p.read_text().replace('phase3_final_snapshot','phase3_accepted_snapshot').replace('phase3_final/','phase3_accepted/').replace("'phase3_final'","'phase3_accepted'").replace('fc2c734787a4d1e017f3550a7ae82888cc3e1fa3',SHA).replace(':fc2c734',':3cf97a4')
    (OUT/p.name).write_text(s)
(OUT/'implementation.diff').write_bytes(subprocess.check_output(['git','diff','fc2c734',SHA,'--','app','tests','docs'],cwd=ROOT))
print('Snapshot and byte-identical independent tests ready:',SNAP)
