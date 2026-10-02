import os,sys
from app.config import get_settings
from sqlalchemy.engine import make_url
os.environ['DATABASE_URL']=make_url(get_settings().database_url).set(database='atlas_qa_edges').render_as_string(hide_password=False)
get_settings.cache_clear()
sys.path.insert(0,'/tmp/qa')
import subprocess
env=os.environ.copy();env.update(ATLAS_TEST_DATABASE_URL=os.environ['DATABASE_URL'],PYTHONPATH='/app')
command=['python', '-m', 'pytest', 'tests/unit/test_phase5_acceptance.py', 'tests/unit/test_phase5_regressions.py', 'tests/integration/test_phase5_postgres.py', '-o', 'addopts=-q', '-c', '/app/pyproject.toml', '--junitxml=/tmp/qa/container-phase5-project.xml']
raise SystemExit(subprocess.run(command,env=env).returncode)
