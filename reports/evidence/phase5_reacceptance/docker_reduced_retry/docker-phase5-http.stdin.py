import os,sys
from app.config import get_settings
from sqlalchemy.engine import make_url
os.environ['DATABASE_URL']=make_url(get_settings().database_url).set(database='atlas_qa_phase5').render_as_string(hide_password=False)
get_settings.cache_clear()
sys.path.insert(0,'/tmp/qa')
"""Actual loopback TCP requests to a fresh Uvicorn process on a disposable DB."""

import json

import os

import socket

import subprocess

import sys

import tempfile

import time

import urllib.request

import urllib.error

from pathlib import Path

from urllib.parse import urlencode

from sqlalchemy import create_engine, select

from sqlalchemy.orm import Session

from app.config import get_settings

from app.database.models import AnalysisReport

from tests.phase5_helpers import AS_OF, PERIODS

from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME



with socket.socket() as sock:

    sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]

with Session(create_engine(get_settings().database_url)) as s:

    report=s.scalars(select(AnalysisReport)).first()

    assert report

    digest=report.payload['filters']['specification_hash']

    evaluation=report.payload['citations']['evaluation_ids'][0]

    report_id=report.report_id

log=Path(os.getenv('ATLAS_QA_HTTP_LOG',str(Path(tempfile.gettempdir())/'qa-phase5-uvicorn.log')))

with log.open('w',encoding='utf-8') as sink:

    cmd=[sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(port)]

    child=subprocess.Popen(cmd,stdout=sink,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)

    base=f'http://127.0.0.1:{port}'

    def request(path,method='GET'):

        try:

            with urllib.request.urlopen(urllib.request.Request(base+path,method=method),timeout=5) as r:

                return r.status,r.read().decode()

        except urllib.error.HTTPError as exc:return exc.code,exc.read().decode()

    try:

        for _ in range(80):

            try:

                if request('/health')[0]==200:break

            except OSError:pass

            time.sleep(.25)

        routes=['/health/ready','/info','/research/experiments','/research/evaluations',

            '/research/aggregates?'+urlencode({'specification_hash':digest}),

            '/research/budget/'+digest,'/research/provenance?'+urlencode({'evaluation_id':evaluation}),

            '/research/suitability?'+urlencode({'exchange':EXCHANGE,'symbol':SYMBOL,'timeframe':TIMEFRAME,

                'window_start':PERIODS[1].start.isoformat(),'window_end':PERIODS[1].end.isoformat()}),

            '/research/reports','/research/reports/'+report_id,'/research/selections']

        for route in routes:

            code,body=request(route);assert code==200,(route,code,body)

            assert 'QA_PHASE2_DISPOSABLE_ONLY' not in body and 'QA_DOCKER_PHASE2_DISPOSABLE' not in body

            if route=='/info':assert json.loads(body)['dry_run_only'] is True

            if route=='/research/experiments':assert len(json.loads(body))==2

            if route=='/research/selections':assert len(json.loads(body))==1

            print(json.dumps({'path':route,'method':'GET','status':code,'result':'PASS'}))

        assert request('/research/experiments',method='POST')[0]==405

        assert request('/research/experiments?limit=501')[0]==422

        assert request('/research/aggregates?specification_hash='+digest+'&split_role=test')[0]==422

        print('PASS 14 actual HTTP/TCP checks, read-only, linked evidence, no synthetic DB credential exposure')

    finally:

        child.terminate();child.wait(timeout=15)

