import json
from pathlib import Path
out=Path(__file__).resolve().parent
markers=['RANKING_FIVE','COVERAGE_SCOPE','FREEZE_ORDER','FREEZE_BOUNDARY','VERSION_SEQUENCE','LINEAGE_CASE','LINEAGE_FREEZE']
rows=[]
for file in out.rglob('*.log'):
 if file.name.endswith('-harness.log'):continue
 for line in file.read_text(encoding='utf-8',errors='replace').splitlines():
  for marker in markers:
   if marker+' {' in line:
    raw=line.split(marker+' ',1)[1]
    try:data=json.loads(raw)
    except ValueError:continue
    rows.append(dict(marker=marker,log=file.relative_to(out).as_posix(),observed=data))
(out/'focused-observations.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
print('structured observations',len(rows))
