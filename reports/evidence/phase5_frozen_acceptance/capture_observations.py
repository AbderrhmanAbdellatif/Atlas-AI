"""Extract synthetic witnesses from preserved native logs, without rewriting logs."""
import json
from pathlib import Path
out=Path(__file__).resolve().parent
labels=['RANKING_FIVE','COVERAGE_SCOPE','FOREIGN_DATABASE_ROW','VERSION_SEQUENCE','FREEZE_BOUNDARY']
rows=[]
for name in ['frozen_scope_database/frozen-scope.log','freeze_trace_database/freeze-trace.log']:
    for line in (out/name).read_text(encoding='utf-8').splitlines():
        for label in labels:
            if label not in line:continue
            try:value=json.loads(line.split(label,1)[1].strip())
            except ValueError:continue
            rows.append({'label':label,'log':name,'observation':value})
assert sum(r['label']=='FREEZE_BOUNDARY' for r in rows)==4
assert sum(r['label']=='COVERAGE_SCOPE' for r in rows)==4
assert sum(r['label']=='FOREIGN_DATABASE_ROW' for r in rows)==4
(out/'scope-and-freeze-observations.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
print(json.dumps({'witnesses':len(rows)}))
