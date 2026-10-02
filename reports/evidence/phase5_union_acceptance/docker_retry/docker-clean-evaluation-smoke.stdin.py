import os,sys
from app.config import get_settings
from sqlalchemy.engine import make_url
os.environ['DATABASE_URL']=make_url(get_settings().database_url).set(database='atlas_qa_clean_smoke').render_as_string(hide_password=False)
get_settings.cache_clear()
sys.path.insert(0,'/tmp/qa')
import runpy;runpy.run_path('scripts/evaluation_smoke.py',run_name='__main__')
