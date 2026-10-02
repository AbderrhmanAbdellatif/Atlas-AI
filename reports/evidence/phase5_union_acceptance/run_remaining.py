import json,subprocess,sys,time
from pathlib import Path
out=Path(__file__).resolve().parent
while True:
 try:
  state=json.loads((out/'docker_reduced/docker-acceptance.json').read_text())
  if state.get('own_stack_removed'):break
 except (OSError,ValueError):pass
 time.sleep(3)
with (out/'run_regressions.py.log').open('w',encoding='utf-8') as log:
 p=subprocess.run([sys.executable,str(out/'run_regressions.py')],stdout=log,stderr=subprocess.STDOUT)
print(json.dumps({'script':'run_regressions.py','exit_code':p.returncode}),flush=True)
