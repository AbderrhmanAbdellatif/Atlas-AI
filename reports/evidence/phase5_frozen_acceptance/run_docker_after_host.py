"""Run Docker after the native corpus to keep host memory protection effective."""
import json,subprocess,sys,time
from pathlib import Path
out=Path(__file__).resolve().parent
while True:
    try:
        rows=json.loads((out/'harness-results.json').read_text())
        probe=json.loads((out/'frozen_scope_database/postgres-disposable.json').read_text())
        if len(rows)==29 and probe.get('server_stopped'):
            assert all(r['exit_code']==0 for r in rows)
            break
    except (OSError,ValueError):pass
    time.sleep(3)
with (out/'docker-harness.log').open('w',encoding='utf-8') as log:
    p=subprocess.run([sys.executable,str(out/'run_docker_final.py')],stdout=log,stderr=subprocess.STDOUT)
(out/'docker-harness.exit').write_text(str(p.returncode))
print(json.dumps({'docker_wrapper_exit':p.returncode}))
