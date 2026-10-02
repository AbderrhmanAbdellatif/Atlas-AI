import json
import subprocess
from pathlib import Path

OUT = Path(__file__).resolve().parent
docker = Path('C:/Program Files/Docker/Docker/resources/bin/docker.exe')
checks = []
for name,args,timeout in [('docker-cli',['--version'],10),('docker-compose-version',['compose','version'],10),('docker-engine',['info','--format','{{json .ServerVersion}}'],25)]:
    command = [str(docker),*args]
    try:
        result = subprocess.run(command,capture_output=True,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
        (OUT/(name+'.log')).write_bytes(result.stdout+b'\n'+result.stderr)
        checks.append({'name':name,'command':command,'exit_code':result.returncode,'timeout':False})
    except subprocess.TimeoutExpired as exc:
        (OUT/(name+'.log')).write_bytes((exc.stdout or b'')+b'\n'+(exc.stderr or b''))
        checks.append({'name':name,'command':command,'exit_code':None,'timeout':True,'timeout_seconds':timeout})
    except FileNotFoundError:
        checks.append({'name':name,'command':command,'exit_code':None,'error':'FileNotFoundError'})
    (OUT/'docker-checks.json').write_text(json.dumps(checks,indent=2))
print(json.dumps(checks))
