"""Run inside the clean image via Compose exec, with deterministic public data."""
from datetime import UTC, datetime, timedelta
from sqlalchemy.orm import Session
from app.collectors.exchange import PublicExchange
from app.collectors.service import collect_series
from app.collectors.timeframes import to_milliseconds
from app.config import get_settings
from app.database.session import get_engine
from app.database.models import CollectionStatus

START=datetime(2026,1,1,tzinfo=UTC)
SYMBOL='BTC/USDT'
class Client:
    id='qa-public'
    has={'fetchOHLCV':True}
    timeframes={'1h':'1h'}
    markets={SYMBOL:{'id':'BTCUSDT','symbol':SYMBOL,'base':'BTC','quote':'USDT','type':'spot','active':True}}
    def __init__(self):
        rows=[[to_milliseconds(START+timedelta(hours=i)),'1','1','1','1',v] for i,v in enumerate(['0','-0','0.0','-0.0','1e-18'])]
        self.pages=[rows[:3],rows[3:]]
    def load_markets(self,reload=False):return self.markets
    def fetch_ohlcv(self,symbol,timeframe,since,limit):return self.pages.pop(0) if self.pages else []

config=get_settings()
with Session(get_engine(config)) as session:
    for expected in [(5,0),(0,5)]:
        result=collect_series(session,PublicExchange(Client(),config),SYMBOL,'1h',settings=config,since=START,now=START+timedelta(hours=5,minutes=30))
        assert result.status==CollectionStatus.SUCCEEDED, result
        assert (result.stored,result.duplicates_skipped)==expected,result
        assert (result.fetched,result.rejected)==(5,0),result
        print(result)
print('All four zero representations collected through application service and persisted')
