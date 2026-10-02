from pathlib import Path
import hashlib,json
OUT=Path(__file__).resolve().parent
OLD=OUT.parent/'phase2_independent'
p=(OLD/'run_disposable_postgres.py').read_text()
p=p.replace('phase2_snapshot','phase2_final_snapshot').replace('phase2_independent','phase2_final')
p=p.replace("    # The project integration suite already ran successfully on the first\n    # isolated cluster. This second run reproduces only the targeted QA cases.", "    run('postgres-executed',[sys.executable,'-m','pytest','-m','integration','-rs','--junitxml=../evidence/phase2_final/postgres-executed.xml'],timeout=300)")
p=p.replace("    pwfile.unlink(missing_ok=True)","    if (STATE/'server.log').exists():\n        (OUT/'postgres-server.log').write_bytes((STATE/'server.log').read_bytes())\n    pwfile.unlink(missing_ok=True)")
(OUT/'run_disposable_postgres.py').write_text(p)
d=(OLD/'run_docker_acceptance.py').read_text().replace('phase2_snapshot','phase2_final_snapshot').replace('179476fb7bff99bd964dba917aa90118281f3b06','227e1bce1295a4082709537205955cd5c1c56ba0').replace(':179476f',':227e1bc')
d=d.replace("'build','--progress=plain'","'build','--no-cache','--progress=plain'")
start=d.index('    locked=')
end=d.index("    user=",start)
d=d[:start]+'''    from packaging.requirements import Requirement
    from packaging.markers import default_environment
    target=default_environment()
    target.update(sys_platform='linux',platform_system='Linux',os_name='posix',python_version='3.12',python_full_version='3.12.14')
    locked={}
    for line in (SNAP/'requirements.lock.txt').read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):continue
        requirement=Requirement(line)
        if requirement.marker is None or requirement.marker.evaluate(target):
            locked[requirement.name.lower().replace('_','-')]=next(iter(requirement.specifier)).version
    drift={key:{'locked':value,'installed':installed.get(key)} for key,value in locked.items() if installed.get(key)!=value}
    assert_gate('docker-lock-match',not drift and 'winloop' not in installed and 'uvloop' in installed,{'locked_count':len(locked),'drift':drift,'linux_markers_verified':True})
'''+d[end:]
(OUT/'run_docker_acceptance.py').write_text(d)
manifest={f.name:{'sha256':hashlib.sha256(f.read_bytes()).hexdigest(),'unchanged':f.read_bytes()==(OLD/f.name).read_bytes()} for f in OUT.glob('test_*.py')}
(OUT/'preserved-tests.json').write_text(json.dumps(manifest,indent=2))
