"""Freeze exact Git source and preserve previous independent tests byte-for-byte."""
import hashlib,io,json,subprocess,zipfile
from pathlib import Path
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[2]
PREV=ROOT/'reports/evidence/phase5_frozen_acceptance'
SNAP=ROOT/'reports/phase5_lineage_acceptance_snapshot'
HEAD='2122b289f796c3480202a8eafc887de729d87d3a'
IMPL='c7ece660daba45adb75931a9e1fc2048f90953e6'
OLD='fb895565e75b49c282391ed05257b455f79eb7dd'
def git(*args):return subprocess.check_output(['git',*args],cwd=ROOT)
assert git('rev-parse','HEAD').decode().strip()==HEAD
initial=git('status','--short').decode()
# This preparation file is the only reviewer addition before snapshotting.
assert all('reports/evidence/phase5_lineage_acceptance/' in l for l in initial.splitlines())
(OUT/'initial-git-status.txt').write_text(initial)
paths=[p for p in git('ls-files').decode().splitlines() if not p.startswith('reports/') or p.startswith('reports/qa_tests/')]
assert not SNAP.exists()
archive=git('archive','--format=zip',HEAD,'--',*paths)
with zipfile.ZipFile(io.BytesIO(archive)) as z:z.extractall(SNAP)
hashes={p:hashlib.sha256((SNAP/p).read_bytes()).hexdigest() for p in paths}
(OUT/'source-manifest.json').write_text(json.dumps(hashes,indent=2))
seal=json.loads((PREV/'evidence-sha256.json').read_text())
tests={};helpers={}
for p in PREV.glob('*.py'):
 if p.name not in seal:continue
 candidates=[p.read_bytes(),git('show',HEAD+':'+p.relative_to(ROOT).as_posix())]
 candidates += [b.replace(b'\r\n',b'\n') for b in list(candidates)]
 raw=next(b for b in candidates if hashlib.sha256(b).hexdigest()==seal[p.name])
 if p.name.startswith('test_'):
  (OUT/p.name).write_bytes(raw);tests[p.name]=seal[p.name]
 elif p.name not in ('build_report.py','prepare_review.py','retry_after_host.py','run_remaining.py','extend_docker_harness.py','run_reduced_retry.py','run_docker_retry.py','seal_evidence.py'):
  text=raw.decode().replace('phase5_frozen_acceptance','phase5_lineage_acceptance').replace(OLD,HEAD).replace('c44b7a187afcb6eab7b9db8f5aa343b7d53fd632',IMPL)
  (OUT/p.name).write_text(text,encoding='utf-8')
  helpers[p.name]={'source_sha256':seal[p.name],'changes':'review directory and commit identity substitutions only before adaptations'}
assert len(tests)==34
(OUT/'preserved-tests.json').write_text(json.dumps(tests,indent=2))
(OUT/'helper-source-audit.json').write_text(json.dumps(helpers,indent=2))
for suffix in ('md','json'):(OUT/('previous-report.'+suffix)).write_bytes((ROOT/('reports/QA_REPORT_PHASE5_FINAL_ACCEPTANCE.'+suffix)).read_bytes())
later=git('diff','--name-only',IMPL,HEAD).decode().splitlines()
assert later==['docs/QA_HANDOFF.md']
for name,args in [('implementation.diff',['diff',OLD,IMPL,'--','app','tests','scripts','docs','migrations','pyproject.toml','requirements.lock.txt','Dockerfile','docker-compose.yml','.env.example','.github','alembic.ini']),('later-commit.diff',['diff',IMPL,HEAD])]:
 (OUT/name).write_bytes(git(*args))
runtime=git('diff',IMPL,HEAD,'--','app','tests','scripts','migrations','pyproject.toml','requirements.lock.txt','Dockerfile','docker-compose.yml','.env.example','.github','alembic.ini','.dockerignore')
assert not runtime
v={'head':HEAD,'implementation':IMPL,'previous':OLD,'previous_implementation':'c44b7a187afcb6eab7b9db8f5aa343b7d53fd632','branch':git('branch','--show-current').decode().strip(),'initial_worktree_clean':True,'later_changed_files':later,'later_docs_evidence_only':True,'runtime_test_build_configuration_diff_empty':True,'snapshot_files':len(paths),'old_tests_copied_unchanged':len(tests)}
(OUT/'version-verification.json').write_text(json.dumps(v,indent=2))
print(json.dumps(v))
