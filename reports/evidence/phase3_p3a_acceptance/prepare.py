from pathlib import Path
import hashlib,json,subprocess,zipfile,shutil
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
OLD=OUT.parent/'phase3_accepted'
SNAP=ROOT/'reports/phase3_p3a_snapshot'
SHA='a1f593d131112942cb0364d771431eb99c6a8b40'
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==SHA
for name in ['QA_REPORT_PHASE3_ACCEPTED.md','QA_REPORT_PHASE3_ACCEPTED.json']:
    shutil.copyfile(ROOT/'reports'/name,OUT/('previous-'+name))
paths=[p for p in subprocess.check_output(['git','ls-tree','--name-only',SHA],cwd=ROOT,text=True).splitlines() if p!='reports']+['reports/qa_tests']
subprocess.run(['git','archive','--format=zip','-o',str(OUT/'source.zip'),SHA,*paths],cwd=ROOT,check=True)
SNAP.mkdir(exist_ok=False)
with zipfile.ZipFile(OUT/'source.zip') as z:z.extractall(SNAP)
(OUT/'source-manifest.json').write_text(json.dumps({str(p.relative_to(SNAP)):hashlib.sha256(p.read_bytes()).hexdigest() for p in SNAP.rglob('*') if p.is_file()},indent=2))
for p in OLD.glob('test_*.py'):shutil.copyfile(p,OUT/p.name)
(OUT/'preserved-tests.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in OLD.glob('test_*.py')},indent=2))
for p in [*OLD.glob('run_*.py'),*OLD.glob('docker_*.py'),OLD/'security_probe.py']:
    s=p.read_text().replace('phase3_accepted_snapshot','phase3_p3a_snapshot').replace('phase3_accepted/','phase3_p3a_acceptance/').replace("'phase3_accepted'","'phase3_p3a_acceptance'").replace('3cf97a4cdeed1d6832a895484e126f306ca57b13',SHA).replace(':3cf97a4',':a1f593d')
    (OUT/p.name).write_text(s)
(OUT/'implementation.diff').write_bytes(subprocess.check_output(['git','diff','3cf97a4',SHA,'--','app','tests','docs'],cwd=ROOT))
print('Exact snapshot, archived previous report, byte-identical independent tests:',SNAP)
