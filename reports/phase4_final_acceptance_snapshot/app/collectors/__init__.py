"""Public market-data collection (Phase 2).

Public endpoints only: this package needs no exchange account, and the
configuration schema has no field for a key, secret or passphrase.
"""

from app.collectors.exchange import ExchangeNotUsableError, MarketInfo, PublicExchange
from app.collectors.ohlcv import Candle, OhlcvFetchError, fetch_closed_candles
from app.collectors.service import (
    CollectionSummary,
    SeriesHealth,
    SeriesOutcome,
    collect_all,
    collect_series,
    series_health,
)
from app.collectors.validation import QualityIssue, ValidationReport, validate_series

__all__ = [
    "Candle",
    "CollectionSummary",
    "ExchangeNotUsableError",
    "MarketInfo",
    "OhlcvFetchError",
    "PublicExchange",
    "QualityIssue",
    "SeriesHealth",
    "SeriesOutcome",
    "ValidationReport",
    "collect_all",
    "collect_series",
    "fetch_closed_candles",
    "series_health",
    "validate_series",
]
