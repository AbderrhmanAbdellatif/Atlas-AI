from pathlib import Path
import hashlib,json
OUT=Path(__file__).resolve().parent
OLD=OUT.parent/'phase2_accepted'
for name in ['run_local.py','run_disposable_postgres.py','run_docker_acceptance.py','docker_zero_collect.py','docker_zero_verify.py']:
    s=(OLD/name).read_text().replace('phase2_accepted_snapshot','phase3_snapshot').replace('phase2_accepted','phase3_independent')
    s=s.replace('3941250cf2ec178d3a2c8798797ee4a48256ce87','56ed4a5f74b67cf129227875798163713cbc651b').replace(':3941250',':56ed4a5')
    if name=='run_docker_acceptance.py':
        at=s.index('    insert=')
        s=s[:at]+"    run('docker-phase3',compose+['exec','-T','api','python','-'],input=(OUT/'docker_phase3.py').read_text())\n"+s[at:]
        at=s.index("    final_logs=run(")
        s=s[:at]+"    run('docker-phase3-persistence',compose+['exec','-T','api','python','-'],input=(OUT/'docker_phase3_verify.py').read_text())\n"+s[at:]
    (OUT/name).write_text(s)
(OUT/'preserved-tests.json').write_text(json.dumps({f.name:{'unchanged':f.read_bytes()==(OUT/f.name).read_bytes(),'sha256':hashlib.sha256(f.read_bytes()).hexdigest()} for f in OLD.glob('test_*.py')},indent=2))
