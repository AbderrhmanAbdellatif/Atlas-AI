"""Verify audit inventory against the exact frozen ORM and preserve new test identity."""

import hashlib,json,sys

from pathlib import Path

out=Path(__file__).resolve().parent

sys.path.insert(0,str(out.parents[2]/'reports/phase5_lineage_acceptance_snapshot'))

from app.database.models import AnalysisReport,SelectionDecision

p=out/'trusted-boundary-audit.json'

audit=json.loads(p.read_text(encoding='utf-8-sig'))

for cls,key in [(AnalysisReport,'analysis_report_fields'),(SelectionDecision,'selection_decision_fields')]:

    assert set(cls.__table__.columns.keys())==set(audit[key])

new=json.loads((out/'new-test-design.json').read_text())

assert hashlib.sha256((out/new['file']).read_bytes()).hexdigest()==new['sha256']
trace=json.loads((out/'freeze-test-design.json').read_text())
assert hashlib.sha256((out/trace['file']).read_bytes()).hexdigest()==trace['sha256']
audit['mapped_columns_checked']=sum(len(cls.__table__.columns) for cls in [AnalysisReport,SelectionDecision])

audit['new_tests_unmodified_since_first_run']=True

p.write_text(json.dumps(audit,indent=2),encoding='utf-8')

print(json.dumps({'mapped_columns':audit['mapped_columns_checked'],'new_tests_unchanged':True}))

