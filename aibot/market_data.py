"""Market data helpers: paginated OHLCV fetching and a pandas view of it."""

import ccxt
import pandas as pd

OHLCV_COLUMNS = ['timestamp', 'open', 'high', 'low', 'close', 'volume']


def fetch_all_ohlcv(exchange: ccxt.Exchange, symbol: str, timeframe: str,
                    since: int | None = None, limit: int = 1000) -> list[list]:
    """Fetch OHLCV across pages until the present.

    CCXT returns one page per call (usually 500-1000 rows) regardless of how
    much history you ask for, so backfilling means looping on `since`.
    """
    candles: list[list] = []
    while True:
        batch = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
        if not batch:
            break
        candles += batch
        if len(batch) < limit:
            break                     # short page means we reached the present
        since = batch[-1][0] + 1      # +1ms so the last row isn't repeated
    return candles


def to_dataframe(rows: list[list], drop_forming: bool = True) -> pd.DataFrame:
    """Convert OHLCV rows to a UTC-indexed DataFrame.

    The final candle is still forming and its values keep changing, so signals
    computed on it disagree with what a backtest would have seen. Dropping it
    by default keeps live and historical behaviour consistent.
    """
    df = pd.DataFrame(rows, columns=OHLCV_COLUMNS)
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)
    df = df.set_index('timestamp')
    return df.iloc[:-1] if drop_forming and len(df) else df


def load_candles(exchange: ccxt.Exchange, symbol: str, timeframe: str,
                 limit: int = 500) -> pd.DataFrame:
    """Most recent `limit` candles as a DataFrame, forming bar excluded."""
    if not exchange.has.get('fetchOHLCV'):
        raise ccxt.NotSupported(f'{exchange.id} does not provide OHLCV data')
    if symbol not in exchange.markets:
        raise ccxt.BadSymbol(f'{symbol} is not listed on {exchange.id}')
    return to_dataframe(exchange.fetch_ohlcv(symbol, timeframe, limit=limit))
