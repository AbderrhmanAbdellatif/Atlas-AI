"""Count actual JUnit outcomes, preserving failures and skips."""

import json

from pathlib import Path

import xml.etree.ElementTree as ET



OUT = Path(__file__).resolve().parent

rows = []

cases = []

for file in sorted(OUT.glob('*.xml')):

    counts = dict(PASS=0, FAIL=0, SKIP=0, BLOCKED=0)

    for case in ET.parse(file).getroot().iter('testcase'):

        failure = case.find('failure')

        error = case.find('error')

        skipped = case.find('skipped')

        status = 'FAIL' if failure is not None or error is not None else 'SKIP' if skipped is not None else 'PASS'

        counts[status] += 1

        detail = failure if failure is not None else error if error is not None else skipped

        cases.append(dict(suite=file.name, classname=case.get('classname'), name=case.get('name'), status=status,

                          detail=None if detail is None else detail.text, seconds=case.get('time')))

    rows.append(dict(suite=file.name, **counts, executed=counts['PASS']+counts['FAIL']))

totals = {key: sum(row[key] for row in rows) for key in ['PASS', 'FAIL', 'SKIP', 'BLOCKED', 'executed']}

totals['selected'] = totals['executed'] + totals['SKIP']

result = dict(counting_policy='JUnit test-case executions; repeated platforms count separately; gates excluded', totals=totals, suites=rows, cases=cases)

(OUT/'test-results.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')

(OUT/'failed-tests.json').write_text(json.dumps([c for c in cases if c['status']=='FAIL'], indent=2, ensure_ascii=False), encoding='utf-8')

print(json.dumps(dict(totals=totals, suites=rows), indent=2))

