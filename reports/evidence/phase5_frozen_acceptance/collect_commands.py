"""Collect exact executed commands and all outcome evidence without filtering failures."""
import json
from pathlib import Path
OUT=Path(__file__).resolve().parent
entries=[]
for p in sorted(OUT.rglob('postgres-disposable.json')):
 r=json.loads(p.read_text())
 for c in r['commands']:entries.append(dict(c,manifest=p.relative_to(OUT).as_posix(),cwd=str(OUT.parents[2]/'reports/phase5_frozen_acceptance_snapshot'),evidence=(p.parent/(c['name']+'.log')).relative_to(OUT).as_posix()))
for p in [OUT/'local-commands.json',OUT/'focused-reproduction-command.json']:
 if p.exists():
  r=json.loads(p.read_text())
  for c in r if isinstance(r,list) else [r]:entries.append(dict(c,manifest=p.name))
for p in sorted(OUT.glob('docker_*/docker-acceptance.json')):
 r=json.loads(p.read_text())
 for c in r['checks']:entries.append(dict(c,manifest=p.relative_to(OUT).as_posix(),evidence=(p.parent/(c['name']+'.log')).relative_to(OUT).as_posix() if (p.parent/(c['name']+'.log')).exists() else None))
if (OUT/'final-verification.json').exists():
 for c in json.loads((OUT/'final-verification.json').read_text())['commands']:
  entries.append(dict(c,manifest='final-verification.json',evidence=c['name']+'.log'))
for p in sorted(OUT.glob('*.exit')):
 name=p.stem
 if not any(x.get('name')==name for x in entries):entries.append({'name':name,'exit_code':int(p.read_text().strip()),'evidence':name+'.log','command_location':'See matching preserved run_*.py; supplemental probe command'})
(OUT/'executed-commands.json').write_text(json.dumps(entries,indent=2,ensure_ascii=False),encoding='utf-8')
print('commands/checks',len(entries))
