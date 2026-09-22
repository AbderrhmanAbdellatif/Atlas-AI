"""Inspect supported exchange capabilities without network requests."""
import importlib.util,importlib.metadata,json
from app.collectors.exchange import PublicExchange
from app.config import Settings
names=['create_order','cancel_order','withdraw','deposit','transfer','transfer_out','set_leverage','fetch_balance','fetch_positions','create_market_order']
ex=PublicExchange.create(Settings(_env_file=None))
try:
    exposed={name:callable(getattr(ex.client,name,None)) for name in names}
    creds={name:bool(getattr(ex.client,name,None)) for name in ['apiKey','secret','password','uid']}
    assert not any(exposed.values()) and not any(creds.values())
    assert importlib.util.find_spec('freqtrade') is None
    print(json.dumps({'supported_trading_paths':exposed,'credential_presence':creds,'freqtrade_installed':False,'ccxt_version':importlib.metadata.version('ccxt'),'scope':'Supported public interface; underlying ccxt library is not a Python sandbox.'},indent=2))
finally:ex.close()
