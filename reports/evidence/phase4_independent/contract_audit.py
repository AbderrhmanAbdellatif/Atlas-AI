"""Bounded contract observations, separate from pytest case counts."""
import copy
import json
import subprocess
from pathlib import Path
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.database.base import Base
from app.database.models import EvidenceRecord
from app.research import repository
from app.research.hypothesis import HypothesisDraft
from app.strategies.validator import IssueCode, parse_specification
from test_phase4_independent import payload, draft

OUT = Path(__file__).resolve().parent
data = payload()
deep = copy.deepcopy(data['entry'])
for _ in range(10):
    deep = {'kind': 'not', 'operands': [deep]}
inputs = {
    'unknown_field': payload(exec='QA_NO_EXEC'),
    'unsupported_indicator': payload(entry={'kind':'compare','left':{'kind':'ema','period':3},'op':'gt','right':{'kind':'constant','value':'1'}}),
    'future_reference': payload(entry={'kind':'compare','left':{'kind':'price','shift':-1},'op':'gt','right':{'kind':'constant','value':'1'}}),
    'invalid_parameter': payload(warmup_bars=-1),
    'schema_invalid': payload(name=17),
    'unsupported_timeframe': payload(timeframe='qa-invalid'),
    'ambiguous_timing': payload(entry={'kind':'never'}),
    'malformed_expression': payload() | {'entry': []},
    'too_complex': payload(entry=deep),
    'unsupported_schema_version': payload(schema_version='99'),
}
observed = {}
for name, value in inputs.items():
    original = copy.deepcopy(value)
    first = parse_specification(value)
    assert not first.valid and value == original, name
    assert all(parse_specification(copy.deepcopy(value)).as_dict() == first.as_dict() for _ in range(3))
    observed[name] = [issue.code.value for issue in first.issues]

# Duplicate citations have distinct sequence identities, not a documented
# semantic-deduplication contract. Verify preservation rather than inventing one.
engine = create_engine('sqlite:///:memory:')
Base.metadata.create_all(engine)
d = draft()
assert d.evidence
duplicate = HypothesisDraft.model_validate(d.model_dump() | {'evidence': (d.evidence[0], d.evidence[0])})
with Session(engine) as session:
    saved = repository.record_hypothesis(session, duplicate)
    session.commit()
    rows = list(session.scalars(select(EvidenceRecord).order_by(EvidenceRecord.sequence)))
    assert len(rows) == 2 and [row.sequence for row in rows] == [1, 2]
    assert rows[0].locator == rows[1].locator
engine.dispose()

root = OUT.parents[2]
baseline = subprocess.check_output(['git','show','a1f593d131112942cb0364d771431eb99c6a8b40:app/errors.py'],cwd=root)
submitted = subprocess.check_output(['git','show','b386577a74ad1535a9b4258e32e8ac3e034fe64d:app/errors.py'],cwd=root)
assert baseline == submitted
result = {
    'status':'PASS', 'validation_refused_without_repair_and_deterministic': observed,
    'declared_issue_codes':[code.value for code in IssueCode],
    'issue_codes_not_emitted_by_these_payloads': sorted({code.value for code in IssueCode} - {code for codes in observed.values() for code in codes}),
    'classification_note':'The mapper intentionally uses coarse classes: unsupported indicators map to malformed_expression, negative shifts to invalid_parameter, extra executable fields to unknown_field. Entry never emits ambiguous_timing and impossible_lookback. No bypass is inferred from unused enum members.',
    'duplicate_evidence':'two preserved rows, sequences 1 and 2; no semantic deduplication promised',
    'safe_diagnostic_fields_file_byte_identical_to_phase3':True,
    'diagnostic_sources':{
        'experiment_id':'generated UUID', 'strategy':'Phase 3 class constant; Phase 4 bounded validated [a-z0-9][a-z0-9_-]* specification name',
        'symbol':'validated only as containing /; no exchange-membership assurance',
        'timeframe':'validated enum on accepted paths; untrusted truncated input on rejected specification path (P4-01)',
        'status':'fixed status/verdict enums', 'reason':'fixed issue code/status on Phase 4 log calls',
        'bars':'integer count','trades':'integer count','orders':'integer count'},
    'scope':'Observational command gate, excluded from pytest counts; no application mutation.'
}
(OUT/'contract-audit.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result,indent=2))
