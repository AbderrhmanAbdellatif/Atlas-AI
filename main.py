"""Smoke test: connect to the exchange and print recent market data.

Run this first to confirm the setup works. It needs no API keys — it only
touches public endpoints.

    python main.py
"""

import os

from dotenv import load_dotenv

from aibot.exchange import build_exchange
from aibot.market_data import load_candles

load_dotenv()


def main() -> None:
    symbol = os.getenv('SYMBOL', 'BTC/USDT')
    timeframe = os.getenv('TIMEFRAME', '1h')

    exchange = build_exchange(authenticated=False)
    print(f'connected to {exchange.id} ({len(exchange.markets)} markets)')

    ticker = exchange.fetch_ticker(symbol)
    print(f"{symbol}  last={ticker['last']}  bid={ticker['bid']}  ask={ticker['ask']}")

    df = load_candles(exchange, symbol, timeframe, limit=100)
    print(f'\nlast 5 closed {timeframe} candles:')
    print(df.tail())


if __name__ == '__main__':
    main()
