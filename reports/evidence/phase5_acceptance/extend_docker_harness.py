"""Add only this round's reviewer suite to the existing disposable runner."""
from pathlib import Path
out=Path(__file__).resolve().parent
path=out/'run_docker_acceptance.py'
code=path.read_text()
assert "'docker-trusted-edges')" in code
code=code.replace("'docker-trusted-edges')","'docker-trusted-edges','docker-reconstruction-boundary')")
assert "'test_phase5_trusted_edges.py']:" in code
code=code.replace("'test_phase5_trusted_edges.py']:","'test_phase5_trusted_edges.py','test_phase5_reconstruction_boundary.py']:")
marker="    run('docker-security',"
addition='''    reconstruction_script=trusted_script.replace('test_phase5_trusted_edges.py','test_phase5_reconstruction_boundary.py').replace('container-trusted-edges.xml','container-reconstruction.xml')
    run('docker-reconstruction-boundary',compose+['exec','-T','api','python','-'],input=reconstruction_script,timeout=600)
    run('docker-reconstruction-evidence',compose+['cp','api:/tmp/qa/container-reconstruction.xml',str(OUT/'container-reconstruction.xml')])
'''
assert marker in code
path.write_text(code.replace(marker,addition+marker),encoding='utf-8')
