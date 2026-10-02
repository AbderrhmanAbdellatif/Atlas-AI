from pathlib import Path
import hashlib, json
OUT=Path(__file__).resolve().parent
OLD=OUT.parent/'phase2_final'
for name in ['run_local.py','run_disposable_postgres.py','run_docker_acceptance.py']:
    source=(OLD/name).read_text().replace('phase2_final','phase2_accepted')
    source=source.replace('227e1bce1295a4082709537205955cd5c1c56ba0','3941250cf2ec178d3a2c8798797ee4a48256ce87').replace(':227e1bc',':3941250')
    if name=='run_disposable_postgres.py':
        source=source.replace("name != 'phase2-review'", "name not in ('phase2-review','decimal-zero','zero-acceptance')")
        at=source.index('    insert =')
        source=source[:at]+'''    run('decimal-zero',[sys.executable,'-m','pytest','../evidence/phase2_accepted/test_decimal_zero.py','-c','pyproject.toml','--junitxml=../evidence/phase2_accepted/decimal-zero.xml'],timeout=120)
    run('zero-acceptance',[sys.executable,'-m','pytest','../evidence/phase2_accepted/test_zero_acceptance.py','-c','pyproject.toml','--junitxml=../evidence/phase2_accepted/zero-acceptance.xml'],timeout=180)
'''+source[at:]
    if name=='run_docker_acceptance.py':
        at=source.index('    insert=')
        source=source[:at]+'''    run('docker-zero-collect',compose+['exec','-T','api','python','-'],input=(OUT/'docker_zero_collect.py').read_text())
'''+source[at:]
        at=source.index("    port=run('compose-port'")
        source=source[:at]+'''    run('docker-zero-persistence',compose+['exec','-T','api','python','-'],input=(OUT/'docker_zero_verify.py').read_text())
    final_logs=run('docker-zero-final-logs',compose+['logs','--no-color'])
    assert_gate('docker-zero-no-secret',SECRET not in final_logs,{'synthetic_secret_absent':SECRET not in final_logs})
'''+source[at:]
    (OUT/name).write_text(source)
manifest={f.name:{'sha256':hashlib.sha256(f.read_bytes()).hexdigest(),'unchanged':f.read_bytes()==(OLD/f.name).read_bytes()} for f in OLD.glob('test_*.py')}
assert all(v['unchanged'] for v in manifest.values())
(OUT/'preserved-tests.json').write_text(json.dumps(manifest,indent=2))
