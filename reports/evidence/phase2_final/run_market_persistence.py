"""Phase 2 data and audit records survive replacement on an owned Compose stack."""
from pathlib import Path
import json
BASE=Path(__file__).resolve().parent
code=(BASE/'run_docker_acceptance.py').read_text().split('started=False')[0]
exec(compile(code,str(BASE/'run_docker_acceptance.py'),'exec'))
OUT=BASE/'market_persistence'
OUT.mkdir(exist_ok=True)
IMAGE=json.loads((BASE/'docker-acceptance.json').read_text())['image']
override=OUT/'image.yml'
override.write_text('services:\n  api:\n    image: '+IMAGE+'\n')
compose += ['--file',str(override)]
results['image']=IMAGE
try:
    run('compose-up',compose+['up','-d','--no-build','--wait','--wait-timeout','180'],timeout=240)
    run('migrate',compose+['exec','-T','api','alembic','upgrade','head'])
    definitions=(BASE/'test_phase2_review.py').read_text().split('@pytest.fixture')[0]
    insert=definitions+'''
from app.database.session import get_engine
from app.config import get_settings
config=get_settings()
with Session(get_engine(config)) as session:
    for expected_stored in [2,0]:
        exchange=PublicExchange(Client([[row(0),row(2)]]),config)
        outcome=collect_series(session,exchange,SYMBOL,'1h',settings=config,since=START,now=START+timedelta(hours=3,minutes=30))
        assert outcome.status==CollectionStatus.PARTIAL, outcome
        assert outcome.stored==expected_stored, outcome
        print(outcome)
'''
    run('collect-repeat',compose+['exec','-T','api','python','-'],input=insert)
    run('compose-replace',compose+['up','-d','--no-build','--force-recreate','--wait','--wait-timeout','180'],timeout=240)
    verify='''
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.database.session import get_engine
from app.database.models import OhlcvCandle,CollectionRun,DataQualityIssue,Market
with Session(get_engine()) as session:
    counts={model.__name__:session.scalar(select(func.count()).select_from(model)) for model in [OhlcvCandle,CollectionRun,DataQualityIssue,Market]}
    assert counts['OhlcvCandle']==2 and counts['CollectionRun']==2 and counts['DataQualityIssue']>=2 and counts['Market']==1,counts
    runs=list(session.scalars(select(CollectionRun).order_by(CollectionRun.id)))
    assert [(r.candles_stored,r.duplicates_skipped,r.status) for r in runs]==[(2,0,'partial'),(0,2,'partial')]
    print(counts)
    print('Phase 2 OHLCV, metadata, run counts and quality issues survive container replacement')
'''
    run('persistence-verify',compose+['exec','-T','api','python','-'],input=verify)
    assert_gate('health-after-replacement',http('/health/ready')['status']=='ok',{'status':'ok'})
    results['acceptance']='PASS';save()
finally:
    run('compose-logs',compose+['logs','--no-color'])
    run('compose-down',compose+['down','-v','--remove-orphans'])
    results['own_stack_removed']=True;save()
