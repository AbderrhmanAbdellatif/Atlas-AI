import json,subprocess,sys,time
from pathlib import Path
out=Path(__file__).resolve().parent
while True:
 p=out/'harness-results.json'
 try:
  r=json.loads(p.read_text())
  if len(r)==27:break
 except (OSError,ValueError):pass
 time.sleep(3)
assert all(x['exit_code']==0 for x in r)
for script in ['final_verify.py','summarize_results.py','collect_commands.py','build_report.py','seal_evidence.py']:
 process=subprocess.run([sys.executable,str(out/script)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 print(script,process.returncode,process.stdout[-1400:],flush=True)
 if process.returncode:raise SystemExit(process.returncode)
