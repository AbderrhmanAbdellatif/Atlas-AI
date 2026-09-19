"""Environment-based configuration.

Every knob the system has comes from the environment (or a local .env file),
never from a value hard-coded in source. Secrets are typed as SecretStr so an
accidental log/report interpolation prints ``**********`` instead of the value.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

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
    api_host: str = "0.0.0.0"  # noqa: S104 - bound inside the container network
    api_port: int = 8000

    # --- database --------------------------------------------------------
    # Research database only. The Freqtrade simulator keeps its own separate
    # database (see docs/architecture.md) and is never mixed into this one.
    database_url: str = "postgresql+psycopg://atlas:atlas@localhost:5432/atlas"
    database_echo: bool = False
    database_pool_size: int = 5
    database_pool_timeout_seconds: int = 30

    # --- llm provider (adapter is added in Phase 4) ----------------------
    llm_provider: str = "disabled"
    llm_model: str = ""
    llm_api_key: SecretStr | None = None
    llm_request_timeout_seconds: int = 60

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

    @field_validator("api_port", "database_pool_size", "database_pool_timeout_seconds")
    @classmethod
    def _validate_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("must be a positive integer")
        return value

    def __repr_args__(self) -> list[tuple[str, object]]:  # type: ignore[override]
        """Redact credential-bearing URLs in repr()/str().

        SecretStr covers the token fields, but a DSN carries its password in a
        plain string - and repr() of the settings object ends up in tracebacks
        and debug logs, so it must be redacted at the source.
        """
        return [
            (key, _redact_url(value) if key == "database_url" and isinstance(value, str) else value)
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
        """Config snapshot with every secret removed - safe for logs and reports."""
        data = self.model_dump()
        for key, value in list(data.items()):
            if isinstance(self.__dict__.get(key), SecretStr) or isinstance(value, SecretStr):
                data[key] = "***"
        # URLs can embed credentials - never emit them verbatim.
        data["database_url"] = _redact_url(self.database_url)
        return data


def _redact_url(url: str) -> str:
    """Strip the userinfo section from a connection URL."""
    if "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    if "@" not in rest:
        return url
    _, host_part = rest.rsplit("@", 1)
    return f"{scheme}://***:***@{host_part}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings accessor - the single entry point used by the app."""
    return Settings()


def reset_settings_cache() -> None:
    """Drop the cached Settings (used by tests that patch the environment)."""
    get_settings.cache_clear()
