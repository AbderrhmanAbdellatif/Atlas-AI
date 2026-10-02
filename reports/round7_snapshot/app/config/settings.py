"""Environment-based configuration.

Every knob the system has comes from the environment (or a local .env file),
never from a value hard-coded in source. Secrets are typed as SecretStr so an
accidental log/report interpolation prints ``**********`` instead of the value.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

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

    # --- llm provider (adapter is added in Phase 4) ----------------------
    llm_provider: str = "disabled"
    llm_model: str = ""
    llm_api_key: SecretStr | None = None
    llm_request_timeout_seconds: int = Field(default=60, ge=1, le=3600)

    # --- telegram (implemented in Phase 6; disabled mode must stay usable)
    telegram_enabled: bool = False
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None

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
