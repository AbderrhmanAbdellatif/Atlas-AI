"""Correct only new QA runner paths; preserve failed setup attempts."""
import json
import shutil
from pathlib import Path

out=Path(__file__).resolve().parent
archive=out/'setup_attempts'
archive.mkdir(exist_ok=True)
for name in ('phase5-independent.xml','trusted-edges.xml','trusted-edges-harness.log','phase5_database','trusted_edges_database'):
    source=out/name
    if source.is_dir(): shutil.copytree(source,archive/name,dirs_exist_ok=True)
    elif source.exists(): shutil.copy2(source,archive/name)
for name in ('run_phase5_postgres.py','run_trusted_edges.py','run_docker_acceptance.py'):
    path=out/name
    shutil.copy2(path,archive/name)
    text=path.read_text().replace('test_phase5_final_independent.py','test_phase5_independent.py')
    if name=='run_trusted_edges.py': text=text.replace('test_phase5_independent.py','test_phase5_trusted_edges.py')
    if name=='run_docker_acceptance.py':
        text=text.replace("'docker-phase5-project')", "'docker-phase5-project','docker-trusted-edges')")
        text=text.replace("'test_phase5_boundary_matrix.py']:","'test_phase5_boundary_matrix.py','test_phase5_trusted_edges.py']:")
        text=text.replace("'tests/unit/test_phase5_acceptance.py','tests/integration/test_phase5_postgres.py'", "'tests/unit/test_phase5_acceptance.py','tests/unit/test_phase5_regressions.py','tests/integration/test_phase5_postgres.py'")
        marker="    run('docker-security',"
        addition='''    trusted_script=p5_script.replace("'/tmp/qa/test_phase5_independent.py','/tmp/qa/test_phase5_boundary_matrix.py'","'/tmp/qa/test_phase5_trusted_edges.py'").replace('container-phase5.xml','container-trusted-edges.xml')
    run('docker-trusted-edges',compose+['exec','-T','api','python','-'],input=trusted_script,timeout=600)
    run('docker-trusted-edges-evidence',compose+['cp','api:/tmp/qa/container-trusted-edges.xml',str(OUT/'container-trusted-edges.xml')])
'''
        text=text.replace(marker,addition+marker)
    path.write_text(text,encoding='utf-8')
(archive/'classification.json').write_text(json.dumps({'type':'reviewer_harness_setup','product_defect':False,'reason':'QA helper directory-name replacement also changed one original test filename. File not found, pytest exit 4; no test executed. Corrected runner paths only; originals unchanged.'},indent=2))
