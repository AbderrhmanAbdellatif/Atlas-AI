"""Avoid running acceptance container corpus alongside the host corpus."""
import json,subprocess,sys,time
from pathlib import Path
out=Path(__file__).resolve().parent
while True:
    try:
        status=json.loads((out/'harness-results.json').read_text())
        if len(status)==28:
            assert all(x['exit_code']==0 for x in status)
            break
    except (OSError,ValueError):
        pass
    time.sleep(3)
with (out/'docker-retry-harness.log').open('w',encoding='utf-8') as log:
    p=subprocess.run([sys.executable,str(out/'run_docker_retry.py')],stdout=log,stderr=subprocess.STDOUT)
(out/'docker-retry-harness.exit').write_text(str(p.returncode))
print(json.dumps({'docker_retry_wrapper_exit':p.returncode}))
