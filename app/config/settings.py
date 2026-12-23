"""Environment-based configuration.

Every knob the system has comes from the environment (or a local .env file),
never from a value hard-coded in source. Secrets are typed as SecretStr so an
accidental log/report interpolation prints ``**********`` instead of the value.
"""

from __future__ import annotations

import json
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.redaction import REDACTED, is_sensitive_key, redact_url

Environment = Literal["development", "test", "production"]
LogFormat = Literal["json", "console"]


class Settings(BaseSettings):
    """Application settings, loaded from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
        case_sensitive=False,
    )

    # --- core ------------------------------------------------------------
    app_name: str = "Atlas AI"
    app_version: str = "0.1.0"
    environment: Environment = "development"
    debug: bool = False

    # --- logging ---------------------------------------------------------
    log_level: str = "INFO"
    log_format: LogFormat = "json"

    # --- api -------------------------------------------------------------
    # Loopback by default: a development run must not expose an unauthenticated
    # /info on every interface. The container sets API_HOST=0.0.0.0 explicitly,
    # where the published port is itself bound to 127.0.0.1 by compose.
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)

    # --- database --------------------------------------------------------
    # Research database only. The Freqtrade simulator keeps its own separate
    # database (see docs/architecture.md) and is never mixed into this one.
    database_url: str = "postgresql+psycopg://atlas:atlas@localhost:5432/atlas"
    database_echo: bool = False
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_pool_timeout_seconds: int = Field(default=30, ge=1, le=600)
    # How long a single connection attempt may take before it is reported as
    # a failure. Bounded so a dead database degrades readiness quickly instead
    # of holding the probe open.
    database_connect_timeout_seconds: int = Field(default=10, ge=1, le=120)

    # --- market data collection (Phase 2) --------------------------------
    # Public endpoints only. There is deliberately no field for an exchange
    # API key, secret or passphrase anywhere in this schema: the collector
    # reads public market data and nothing else, so there is no credential
    # to leak or misuse.
    #
    # The exchange id is configuration, never a constant in the code. A
    # regional venue does not necessarily expose the same public endpoints
    # as its global sibling, so the collector checks capabilities at runtime
    # rather than assuming.
    exchange_id: str = "binance"
    # A small, explicit set of spot markets to start with. NoDecode hands the
    # raw text to the validator below; otherwise only JSON would load.
    market_symbols: Annotated[tuple[str, ...], NoDecode] = ("BTC/USDT", "ETH/USDT")
    market_timeframes: Annotated[tuple[str, ...], NoDecode] = ("1h",)

    # How far back a backfill reaches on first run.
    history_days: int = Field(default=30, ge=1, le=3650)
    # Rows per request. The exchange caps this; CCXT does not paginate for us.
    ohlcv_page_limit: int = Field(default=1000, ge=1, le=5000)
    # Guard against an unbounded backfill loop if an exchange keeps returning
    # full pages: at 1000 rows a page this is millions of candles.
    ohlcv_max_pages: int = Field(default=500, ge=1, le=10_000)

    exchange_request_timeout_seconds: int = Field(default=30, ge=1, le=300)
    exchange_max_retries: int = Field(default=4, ge=0, le=10)
    exchange_retry_backoff_seconds: float = Field(default=1.0, ge=0.0, le=60.0)

    # Data is stale when the newest stored candle is older than this many
    # timeframe intervals. 2 allows for the forming candle plus one late
    # arrival before the state is reported as stale.
    freshness_tolerance_intervals: int = Field(default=2, ge=1, le=100)

    collection_interval_seconds: int = Field(default=900, ge=10, le=86_400)

    @field_validator("market_symbols", "market_timeframes", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        """Accept a comma-separated string from the environment, or a JSON list."""
        if isinstance(value, str) and value.lstrip().startswith("["):
            return json.loads(value)
        if isinstance(value, str):
            return tuple(item.strip() for item in value.split(",") if item.strip())
        return value

    @field_validator("market_symbols")
    @classmethod
    def _validate_symbols(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("at least one market symbol is required")
        for symbol in value:
            if "/" not in symbol:
                raise ValueError(
                    f"{symbol!r} is not a unified CCXT symbol; expected BASE/QUOTE"
                )
        return value

    @field_validator("market_timeframes")
    @classmethod
    def _validate_timeframes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        from app.timeframes import is_supported_timeframe

        if not value:
            raise ValueError("at least one timeframe is required")
        for timeframe in value:
            if not is_supported_timeframe(timeframe):
                raise ValueError(f"unsupported timeframe {timeframe!r}")
        return value

    # --- backtesting (Phase 3) -------------------------------------------
    # Simulation parameters, in the environment rather than in the code, so
    # every experiment can record the assumptions it ran under. Fees and
    # slippage are in basis points (1 bp = 0.01%): an explicit unit, because
    # "fee = 0.001" is read as both a tenth of a percent and a tenth of a
    # basis point by different people, and the two differ by 100x.
    backtest_initial_capital: Decimal = Field(default=Decimal(10_000), gt=0, le=Decimal(10**12))
    backtest_fee_bps: Decimal = Field(default=Decimal(10), ge=0, lt=Decimal(10_000))
    backtest_slippage_bps: Decimal = Field(default=Decimal(5), ge=0, lt=Decimal(10_000))
    # The smallest notional a venue would accept. Below it an order is not
    # placed, and the refusal is recorded rather than the fill invented.
    backtest_min_order_quote: Decimal = Field(default=Decimal(10), ge=0)
    backtest_position_fraction: Decimal = Field(default=Decimal(1), gt=0, le=1)
    backtest_quantity_precision: int = Field(default=8, ge=0, le=18)
    # Fraction of expected intervals a backtest tolerates missing. Zero:
    # a gap is a hole in the price path, and it is never filled in.
    backtest_max_missing_fraction: Decimal = Field(default=Decimal(0), ge=0, le=1)

    # --- research programme policy (Phase 5) -----------------------------
    # How many times one specification hash may be examined on the held-out
    # test window. One, by default: the second look is test-set reuse, and a
    # budget that defaults to "unlimited" is not a budget. The count itself
    # is derived from hypothesis_evaluations - there is no counter to keep in
    # step - so this is the only knob.
    #
    # The name deliberately has no area prefix, so the environment variable
    # is exactly MAX_TEST_CONSULTATIONS_PER_SPECIFICATION as approved.
    max_test_consultations_per_specification: int = Field(default=1, ge=0, le=1000)

    # --- unattended held-out gate (Phase 6, step 6) ----------------------
    # A separate permission, never a substitute for the Phase 4/5 budget.
    # The field name gives the exact approved environment variable:
    # ATLAS_ALLOW_NEW_TEST_CONSULTATION. No scheduler is started by Settings.
    atlas_allow_new_test_consultation: bool = False

    # Step 7: no universal duration is safe for every deployment. Both values
    # must be explicitly supplied when constructing the reconciliation lease.
    scheduler_attempt_lease_seconds: int | None = Field(default=None, gt=0)
    scheduler_longest_expected_job_seconds: int | None = Field(default=None, gt=0)

    @field_validator(
        "scheduler_attempt_lease_seconds", "scheduler_longest_expected_job_seconds",
        mode="before",
    )
    @classmethod
    def _lease_seconds(cls, value: object) -> object:
        if value is None or type(value) is int:
            return value
        if isinstance(value, str) and value.isascii() and value.isdecimal():
            return int(value)
        raise ValueError("reconciliation durations must be positive integer seconds")

    # Step 13: the scheduler service (docs/phase-6.md S7, S9.9). Read only by
    # app.scheduler.service, which validates them at startup - so a disabled or
    # half-configured Settings stays constructible, as Phase 1 requires. None of
    # these names a credential: recipients are allowlist *names*, never
    # destinations.
    scheduler_enabled: bool = False
    scheduler_timezone: str = "UTC"
    scheduler_pipeline_interval_seconds: int | None = Field(default=None, gt=0)
    scheduler_reconciliation_interval_seconds: int | None = Field(default=None, gt=0)
    scheduler_misfire_grace_seconds: int = Field(default=60, ge=1, le=86_400)
    scheduler_collection_enabled: bool = True
    # "specification_id:version:role,..." - DEVELOPMENT/VALIDATION only.
    scheduler_research_jobs: str = ""
    # "specification_hash:role,..."
    scheduler_report_jobs: str = ""
    # "name,name" - names from the Step 11 allowlist.
    scheduler_delivery_recipients: str = ""
    # Phase 7 step 5B2: how often the scheduler looks for one queued manual
    # research request. Scheduler-only; not published, not client-controlled.
    scheduler_manual_research_poll_seconds: int = Field(default=30, ge=5, le=3600)

    # --- manual research runs (Phase 7, step 5B1a) -----------------------
    # The most manual research requests that may be active - queued plus
    # running - at once. Read by the submission route (step 5B1b), which
    # refuses a request beyond it; nothing reads it before then.
    research_run_max_active: int = Field(default=5, ge=1, le=100)
    # Step 5B1b: whether POST /actions/research-runs accepts *new* requests.
    # Off by default. It gates new submissions only: replaying an already
    # accepted request (same Idempotency-Key, same body) still answers, and the
    # scheduler process keeps executing requests already recorded.
    research_run_requests_enabled: bool = False

    # --- llm provider (adapter is added in Phase 4) ----------------------
    llm_provider: str = "disabled"
    llm_model: str = ""
    llm_api_key: SecretStr | None = None
    llm_request_timeout_seconds: int = Field(default=60, ge=1, le=3600)

    # --- telegram (implemented in Phase 6; disabled mode must stay usable)
    telegram_enabled: bool = False
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    # Step 11 (docs/phase-6.md S11, S14.3). Named allowlist entries,
    # "name=destination,name2=destination2"; a SecretStr so destinations never
    # reach /info or a log. Absent: TELEGRAM_CHAT_ID is the one-entry "default".
    # Validated by app.reporting.delivery at startup, not here, so a disabled or
    # half-configured Settings stays constructible (Phase 1 behaviour).
    telegram_recipients: SecretStr | None = None
    telegram_request_timeout_seconds: int = Field(default=30, ge=1, le=120)
    # Attempts per logical delivery. 1 means a FAILED delivery is not retried
    # unless configured; there is no automatic retry loop or backoff here.
    delivery_max_attempts: int = Field(default=1, ge=1, le=10)
    delivery_unknown_policy: Literal["never_resend", "resend_after"] = "never_resend"
    delivery_unknown_resend_after_seconds: int | None = Field(default=None, gt=0)

    # --- trading safety rail --------------------------------------------
    # Hard, non-negotiable invariant of this project: simulation only.
    # There is no code path that flips this to live trading.
    dry_run_only: Literal[True] = True

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        normalized = value.upper()
        if normalized not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}, got {value!r}")
        return normalized

    def __repr_args__(self) -> list[tuple[str, object]]:  # type: ignore[override]
        """Redact credential-bearing URLs in repr()/str().

        SecretStr covers the token fields, but a DSN carries its password in a
        plain string - and repr() of the settings object ends up in tracebacks
        and debug logs, so it must be redacted at the source.
        """
        return [
            (key, redact_url(value) if isinstance(value, str) and "://" in value else value)
            for key, value in super().__repr_args__()
        ]

    @property
    def telegram_configured(self) -> bool:
        """True only when Telegram is both enabled and fully credentialed."""
        return bool(self.telegram_enabled and self.telegram_bot_token and self.telegram_chat_id)

    @property
    def llm_configured(self) -> bool:
        return self.llm_provider != "disabled" and self.llm_api_key is not None

    def safe_dump(self) -> dict[str, object]:
        """Config snapshot with every secret removed - safe for logs and reports.

        Redaction is driven by three independent rules so that adding a new
        setting cannot silently introduce a leak: the declared type
        (``SecretStr``), the field name, and the value shape (a URL that can
        carry credentials in userinfo *or* in a query parameter).
        """
        data = self.model_dump()
        for key, value in list(data.items()):
            declared_secret = isinstance(self.__dict__.get(key), SecretStr) or isinstance(
                value, SecretStr
            )
            if declared_secret or (is_sensitive_key(key) and key != "database_url"):
                data[key] = REDACTED
            elif isinstance(value, str) and "://" in value:
                data[key] = redact_url(value)
        # Kept readable (scheme/host/database are useful in a support ticket)
        # but stripped of userinfo and credential query parameters.
        data["database_url"] = redact_url(self.database_url)
        return data


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings accessor - the single entry point used by the app."""
    return Settings()


def reset_settings_cache() -> None:
    """Drop the cached Settings (used by tests that patch the environment)."""
    get_settings.cache_clear()
