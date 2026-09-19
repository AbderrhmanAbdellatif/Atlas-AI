"""Exchange connection built from environment config.

Everything else in the bot should get its exchange object from here, so the
sandbox default and the credential handling live in exactly one place.
"""

import os

import ccxt
from dotenv import load_dotenv

load_dotenv()


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def build_exchange(*, authenticated: bool = True) -> ccxt.Exchange:
    """Return a configured, market-loaded exchange.

    Public market data needs no keys, so pass authenticated=False for
    read-only scripts and they will run before any keys exist.
    """
    exchange_id = os.getenv('EXCHANGE_ID', 'binance')
    config = {
        'enableRateLimit': True,   # keeps us under the exchange's limit
        'timeout': 30000,
        'options': {'defaultType': 'spot'},
    }

    if authenticated:
        missing = [k for k in ('EXCHANGE_API_KEY', 'EXCHANGE_SECRET') if not os.getenv(k)]
        if missing:
            raise RuntimeError(
                f"Missing {' and '.join(missing)} in .env — copy .env.example to .env "
                f"and fill them in, or call build_exchange(authenticated=False) for "
                f"public market data."
            )
        config['apiKey'] = os.environ['EXCHANGE_API_KEY']
        config['secret'] = os.environ['EXCHANGE_SECRET']
        if os.getenv('EXCHANGE_PASSWORD'):
            config['password'] = os.environ['EXCHANGE_PASSWORD']

    exchange = getattr(ccxt, exchange_id)(config)

    # Sandbox unless explicitly turned off. Anything that can spend real money
    # should require a deliberate edit to .env, not just a forgotten flag.
    if _env_flag('USE_SANDBOX', True):
        exchange.set_sandbox_mode(True)

    # Precision rules, minimum sizes and symbol mappings all come from here.
    exchange.load_markets()
    return exchange
