"""Create exact-commit QA snapshot and preserve every earlier test verbatim."""
import hashlib
import io
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
OLD=OUT.parent/'phase4_accepted'
SNAP=ROOT/'reports/phase4_hypothesis_acceptance_snapshot'
HEAD='9b013221b95f0406115dec3cdf0937abc459308f'
IMPL='594c27325fb9c7a6b097e0193c6637c469c65f13'
BASE='d0521a50e7fc43decee06605bdf83befce281485'

def git(*args):return subprocess.check_output(['git',*args],cwd=ROOT)
assert git('rev-parse','HEAD').decode().strip()==HEAD
assert git('status','--short','--untracked-files=no').decode().strip()==''
tip=git('diff','--name-only',IMPL,HEAD).decode().splitlines()
assert tip==['docs/QA_HANDOFF.md'],tip
files=[p for p in git('ls-tree','-r','--name-only',HEAD).decode().splitlines() if not p.startswith('reports/') or p.startswith('reports/qa_tests/')]
assert not SNAP.exists()
SNAP.mkdir()
with tarfile.open(fileobj=io.BytesIO(git('archive',HEAD,*files))) as archive:
    archive.extractall(SNAP,filter='data')
source={p:hashlib.sha256((SNAP/p).read_bytes()).hexdigest() for p in files}
(OUT/'source-manifest.json').write_text(json.dumps(source,indent=2))
old_manifest=json.loads((OLD/'evidence-sha256.json').read_text())
preserved={}
for file in OLD.glob('test_*.py'):
    digest=hashlib.sha256(file.read_bytes()).hexdigest()
    assert digest==old_manifest[file.name],file.name
    shutil.copyfile(file,OUT/file.name)
    preserved[file.name]=digest
(OUT/'preserved-tests.json').write_text(json.dumps(preserved,indent=2))
for name in ['QA_REPORT_PHASE4_FINAL_ACCEPTANCE.md','QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json','QA_REPORT_PHASE4_ACCEPTED.md','QA_REPORT_PHASE4_ACCEPTED.json']:
    shutil.copyfile(ROOT/'reports'/name,OUT/('previous_'+name))
for file in OLD.glob('*.py'):
    if file.name.startswith('test_') or file.name in {'initial_matrix_source.py','build_report.py'}:continue
    if file.name=='prepare_review.py':continue
    text=file.read_text(encoding='utf-8').replace('phase4_accepted_snapshot','phase4_hypothesis_acceptance_snapshot').replace('evidence/phase4_accepted/','evidence/phase4_hypothesis_acceptance/').replace("/ 'phase4_accepted'","/ 'phase4_hypothesis_acceptance'").replace('d0521a50e7fc43decee06605bdf83befce281485',HEAD).replace(':d0521a5',':9b01322')
    if file.name=='final_verify.py':text=text.replace("OLD = OUT.parent / 'phase4_final_acceptance'","OLD = OUT.parent / 'phase4_accepted'")
    if file.name=='run_regressions.py':text=text.replace("'run_corrected_postgres']","'run_corrected_postgres','run_final_matrix_postgres']")
    (OUT/file.name).write_text(text,encoding='utf-8')
(OUT/'implementation.diff').write_bytes(git('diff',BASE,IMPL,'--','app','tests','docs/phase-4.md'))
(OUT/'tip.diff').write_bytes(git('diff',IMPL,HEAD))
(OUT/'changed-files.txt').write_bytes(git('diff','--name-status',BASE,IMPL))
version={'head':HEAD,'implementation':IMPL,'previous_tested':BASE,'branch':git('branch','--show-current').decode().strip(),'tip_changes':tip,'production_equal_between_implementation_and_tip':True,'snapshot_files':len(source),'old_tests_copied_unchanged':len(preserved)}
(OUT/'version-verification.json').write_text(json.dumps(version,indent=2))
print(json.dumps(version,indent=2))
