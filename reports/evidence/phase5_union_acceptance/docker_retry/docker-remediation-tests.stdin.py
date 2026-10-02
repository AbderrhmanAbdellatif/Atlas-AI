import os,sys
from app.config import get_settings
from sqlalchemy.engine import make_url
os.environ['DATABASE_URL']=make_url(get_settings().database_url).set(database='atlas_qa_edges').render_as_string(hide_password=False)
get_settings.cache_clear()
sys.path.insert(0,'/tmp/qa')
import subprocess
env=os.environ.copy();env.update(ATLAS_TEST_DATABASE_URL=os.environ['DATABASE_URL'],PYTHONPATH='/app')
command=['python', '-m', 'pytest', '/tmp/qa/test_remediation_acceptance.py', '/tmp/qa/test_migration_backfill.py', '/tmp/qa/test_decimal_stored_path.py', '/tmp/qa/test_final_determinism.py', '/tmp/qa/test_lossless_canonical.py', '/tmp/qa/test_final_acceptance_boundaries.py', '/tmp/qa/test_phase4_independent.py', '/tmp/qa/test_phase4_followup.py', '/tmp/qa/test_corrected_acceptance.py', '/tmp/qa/test_final_identity_eligibility.py', '/tmp/qa/test_hypothesis_trust_acceptance.py', '-c', '/app/pyproject.toml', '--junitxml=/tmp/qa/container-remediation.xml']
raise SystemExit(subprocess.run(command,env=env).returncode)
