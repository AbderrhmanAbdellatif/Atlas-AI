from pathlib import Path
p=Path(__file__).resolve().parent/'run_docker_acceptance.py'
s=p.read_text()
s=s.replace("if proc.returncode:\n            raise", "if proc.returncode and name != 'docker-remediation-tests':\n            raise")
at=s.index("    insert=\"")
addition='''    # Separate disposable database for destructive independent tests. It is
    # in our own Compose cluster; the collector/restart evidence stays intact.
    run('docker-edge-database',compose+['exec','-T','postgres','createdb','-U','atlas','atlas_qa_edges'])
    run('docker-edge-directory',compose+['exec','-T','api','mkdir','-p','/tmp/qa'])
    for file in ['test_phase3_review.py','test_remediation_acceptance.py','test_migration_backfill.py','security_probe.py']:
        run('docker-copy-'+file,compose+['cp',str(OUT/file),'api:/tmp/qa/'+file])
    script="import os,subprocess,sys\\nfrom app.config import get_settings\\nfrom sqlalchemy.engine import make_url\\nurl=make_url(get_settings().database_url.get_secret_value()).set(database='atlas_qa_edges').render_as_string(hide_password=False)\\nenv=os.environ.copy();env.update(ATLAS_TEST_DATABASE_URL=url,DATABASE_URL=url,PYTHONPATH='/app')\\ncommand=[sys.executable,'-m','pytest','/tmp/qa/test_remediation_acceptance.py','/tmp/qa/test_migration_backfill.py','-c','/app/pyproject.toml','--junitxml=/tmp/qa/container-remediation.xml']\\nraise SystemExit(subprocess.run(command,env=env).returncode)\\n"
    run('docker-remediation-tests',compose+['exec','-T','api','python','-'],input=script,timeout=360)
    run('docker-remediation-evidence',compose+['cp','api:/tmp/qa/container-remediation.xml',str(OUT/'container-remediation.xml')])
    run('docker-security',compose+['exec','-T','api','python','/tmp/qa/security_probe.py'])
'''
s=s[:at]+addition+s[at:]
s=s.replace("results['acceptance']='PASS';save()", "results['acceptance']='FAIL' if any(c['status']=='FAIL' for c in results['checks']) else 'PASS';save()")
s=s.replace("print(json.dumps(results))", "(SNAP/'.env').unlink(missing_ok=True)\nprint(json.dumps(results))")
p.write_text(s)
