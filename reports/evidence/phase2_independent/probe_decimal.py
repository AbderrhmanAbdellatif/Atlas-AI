"""Additional numeric evidence on the QA-owned, stopped disposable cluster."""
import json
import os
import subprocess
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Column,Integer,MetaData,Table,create_engine,select
from app.database.base import ExactDecimal

OUT=Path(__file__).resolve().parent
info=json.loads((OUT/'postgres-disposable.json').read_text())
state=Path(info['directory']).resolve()
assert state.name.startswith('atlas-phase2-qa-')
assert info['server_stopped'] and not (state/'data/postmaster.pid').exists()
pgctl='C:/Users/ABDULRAHMAN/pgtools/pgsql/bin/pg_ctl.exe'
port=info['port']
url=f'postgresql+psycopg://qa_phase2:QA_PHASE2_DISPOSABLE_ONLY@127.0.0.1:{port}/atlas_phase2_test'
results=[]
def control(action):
    with (OUT/f'decimal-pg-{action}.log').open('w') as log:
        command=[pgctl,'-D',str(state/'data'),'-l',str(state/'server.log'),'-w',action]
        if action=='start':command.extend(['-o',f'-h 127.0.0.1 -p {port}'])
        proc=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=60,creationflags=subprocess.CREATE_NO_WINDOW)
    assert proc.returncode==0
try:
    control('start')
    for dialect,dsn in [('sqlite','sqlite://'),('postgresql',url)]:
        engine=create_engine(dsn,connect_args={'connect_timeout':5} if dialect=='postgresql' else {})
        meta=MetaData();table=Table('qa_decimal_probe',meta,Column('id',Integer,primary_key=True),Column('value',ExactDecimal()))
        meta.create_all(engine)
        try:
            for value in ['1.0000000000000000005','NaN','99999999999999999999.999999999999999999']:
                try:
                    with engine.begin() as conn:
                        conn.execute(table.delete())
                        conn.execute(table.insert().values(id=1,value=Decimal(value)))
                        actual=conn.scalar(select(table.c.value))
                    results.append({'dialect':dialect,'input':value,'output':str(actual),'rejected':False})
                except Exception as exc:
                    results.append({'dialect':dialect,'input':value,'rejected':True,'error_type':type(exc).__name__})
        finally:
            meta.drop_all(engine);engine.dispose()
finally:
    control('stop')
(OUT/'decimal-values.json').write_text(json.dumps(results,indent=2))
print(json.dumps(results))
