"""Prepare an exact committed-source snapshot and unchanged reviewer suites."""
import hashlib,io,json,subprocess,tarfile
from pathlib import Path
OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
OLD=OUT.parent/'phase5_final_independent'
SNAP=ROOT/'reports/phase5_acceptance_snapshot'
HEAD='09ecff79d59593b3c68d940c68ed55ae5772bb82'
IMPL='2914d66ffe19cacd27aaa834d7c4ae9c2229ade8'
PREV='4773e035e7ccf570eb0b0f0c24cffc848afb30cd'
def git(*args):return subprocess.check_output(['git',*args],cwd=ROOT)
assert git('rev-parse','HEAD').decode().strip()==HEAD
assert (OUT/'initial-git-status.txt').read_text()==''
later=git('diff','--name-only',IMPL,HEAD).decode().splitlines()
assert later==['docs/QA_HANDOFF.md'],later
(OUT/'later-commit.diff').write_bytes(git('diff',IMPL,HEAD))
(OUT/'implementation.diff').write_bytes(git('diff',PREV,IMPL,'--','app','tests','scripts','docs','Dockerfile','docker-compose.yml','requirements.lock.txt','pyproject.toml'))
(OUT/'changed-files.txt').write_bytes(git('diff','--name-status',PREV,IMPL,'--','app','tests','scripts','docs','Dockerfile','docker-compose.yml','requirements.lock.txt','pyproject.toml'))
files=[p for p in git('ls-tree','-r','--name-only',HEAD).decode().splitlines() if not p.startswith('reports/') or p.startswith('reports/qa_tests/')]
archive=git('-c','core.autocrlf=false','archive','--format=tar',HEAD,'--',*files)
SNAP.mkdir(exist_ok=True)
manifest={}
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
    for member in tar:
        if not member.isfile():continue
        target=(SNAP/member.name).resolve();assert target.is_relative_to(SNAP.resolve())
        contents=tar.extractfile(member).read();target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(contents)
        manifest[member.name]=hashlib.sha256(contents).hexdigest()
(OUT/'source-manifest.json').write_text(json.dumps(manifest,indent=2))
prior=json.loads((OLD/'evidence-sha256.json').read_text())
tests={};eols=[]
for path in sorted(OLD.glob('test_*.py')):
    raw=path.read_bytes();blob=git('show',HEAD+':'+path.relative_to(ROOT).as_posix())
    variants=[raw,blob,raw.replace(b'\r\n',b'\n'),blob.replace(b'\n',b'\r\n')]
    chosen=next((b for b in variants if hashlib.sha256(b).hexdigest()==prior[path.name]),None)
    assert chosen is not None,path
    assert chosen.replace(b'\r\n',b'\n')==blob.replace(b'\r\n',b'\n'),path
    (OUT/path.name).write_bytes(chosen);tests[path.name]=hashlib.sha256(chosen).hexdigest()
    eols.append({'file':path.name,'matches_prior_manifest_bytes':True,'matches_committed_text':True,'git_blob_same_bytes':chosen==blob})
assert len(tests)==27 and tests['test_phase5_trusted_edges.py']=='cd151d66f711f1816d17a3c8728edb11430557dbf46bfffa7623d7925da88c05'
helper_audit=[]
exclude={'prepare.py','build_final_report.py','seal_evidence.py','final_verify.py','repair_harness_paths.py','persistence_witness.py'}
for path in OLD.glob('*.py'):
    if path.name.startswith('test_') or path.name in exclude:continue
    raw=path.read_bytes();expected=prior.get(path.name)
    candidates=[raw,raw.replace(b'\r\n',b'\n'),raw.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')]
    assert any(hashlib.sha256(b).hexdigest()==expected for b in candidates),(path.name,'helper differs from prior seal')
    content=raw.decode('utf-8').replace('phase5_final_qa_snapshot','phase5_acceptance_snapshot').replace('phase5_final_independent','phase5_acceptance').replace(PREV,HEAD).replace('4773e03','09ecff7')
    if path.name=='run_regressions.py':
        content=content.replace("NAMES=['run_local'","NAMES=['run_trusted_edges','run_local'").replace('max_workers=4','max_workers=2')
    (OUT/path.name).write_text(content,encoding='utf-8')
    helper_audit.append({'name':path.name,'original_matches_prior_seal_after_eol_only':True})
(OUT/'helper-source-audit.json').write_text(json.dumps(helper_audit,indent=2))
(OUT/'preserved-tests.json').write_text(json.dumps(tests,indent=2))
(OUT/'line-ending-verification.json').write_text(json.dumps(eols,indent=2))
(OUT/'version-verification.json').write_text(json.dumps({'head':HEAD,'implementation':IMPL,'previous':PREV,'scope_contract':'852a7a8083f7a5ae709c189072214d1316003f83','branch':git('branch','--show-current').decode().strip(),'initial_worktree_clean':True,'later_commit_changed_files':later,'later_commit_docs_only':True,'runtime_test_build_configuration_diff_empty':True,'snapshot_files':len(manifest),'old_tests_copied_unchanged':len(tests)},indent=2))
print(json.dumps({'head':HEAD,'implementation':IMPL,'source_files':len(manifest),'original_tests':len(tests),'later_docs_only':True}))
