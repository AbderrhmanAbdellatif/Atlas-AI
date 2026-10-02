import json,subprocess,sys,time
from pathlib import Path
out=Path(__file__).resolve().parent
manifest=out/'docker_reduced/docker-acceptance.json'
while True:
 try:
  state=json.loads(manifest.read_text())
  if state.get('own_stack_removed'):break
 except (OSError,ValueError):pass
 time.sleep(3)
for script in ('run_container_final_contract.py','run_regressions.py'):
 with (out/(script+'.log')).open('w',encoding='utf-8') as log:
  p=subprocess.run([sys.executable,str(out/script)],stdout=log,stderr=subprocess.STDOUT)
 print(json.dumps({'script':script,'exit_code':p.returncode}),flush=True)
