"""Configuration behaviour: validation, secret handling, disabled modes."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.redaction import redact_url


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def test_defaults_are_safe() -> None:
    settings = _settings()
    assert settings.environment == "development"
    assert settings.dry_run_only is True
    assert settings.telegram_enabled is False
    assert settings.telegram_configured is False
    assert settings.llm_configured is False


def test_log_level_is_normalised_and_validated() -> None:
    assert _settings(log_level="debug").log_level == "DEBUG"
    with pytest.raises(ValidationError):
        _settings(log_level="verbose")


@pytest.mark.parametrize("field", ["api_port", "database_pool_size"])
def test_non_positive_numbers_rejected(field: str) -> None:
    with pytest.raises(ValidationError):
        _settings(**{field: 0})


def test_env_vars_are_read_case_insensitively(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_PORT", "9123")
    monkeypatch.setenv("ENVIRONMENT", "production")
    settings = Settings(_env_file=None)
    assert settings.api_port == 9123
    assert settings.environment == "production"


def test_the_env_template_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    """The README's first step is ``cp .env.example .env``; the copy must load."""
    for name in ("MARKET_SYMBOLS", "MARKET_TIMEFRAMES"):
        monkeypatch.delenv(name, raising=False)
    template = Path(__file__).resolve().parents[2] / ".env.example"
    settings = Settings(_env_file=template)
    assert settings.market_symbols == ("BTC/USDT", "ETH/USDT")
    assert settings.market_timeframes == ("1h",)


def test_market_lists_are_comma_separated_in_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Compose passes ``.env`` to the containers as environment variables."""
    monkeypatch.setenv("MARKET_SYMBOLS", "SOL/USDT, BTC/USDT")
    monkeypatch.setenv("MARKET_TIMEFRAMES", "1h,4h")
    settings = Settings(_env_file=None)
    assert settings.market_symbols == ("SOL/USDT", "BTC/USDT")
    assert settings.market_timeframes == ("1h", "4h")


def test_secrets_never_appear_in_repr_or_safe_dump() -> None:
    settings = _settings(
        llm_api_key="sk-super-secret",
        telegram_bot_token="123:telegram-secret",
        database_url="postgresql+psycopg://user:dbpassword@db:5432/atlas",
    )
    rendered = repr(settings) + str(settings) + str(settings.safe_dump())
    assert "sk-super-secret" not in rendered
    assert "telegram-secret" not in rendered
    assert "dbpassword" not in rendered
    # The real value stays retrievable for legitimate use.
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "sk-super-secret"


def test_telegram_requires_both_token_and_chat_id() -> None:
    missing_chat_id = _settings(telegram_enabled=True, telegram_bot_token="t")
    not_enabled = _settings(telegram_bot_token="t", telegram_chat_id="1", telegram_enabled=False)
    complete = _settings(telegram_enabled=True, telegram_bot_token="t", telegram_chat_id="1")

    assert missing_chat_id.telegram_configured is False
    assert not_enabled.telegram_configured is False
    assert complete.telegram_configured is True


def test_dry_run_only_cannot_be_disabled() -> None:
    """The simulation-only invariant is enforced by the type system."""
    with pytest.raises(ValidationError):
        _settings(dry_run_only=False)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # The username is not a credential and is kept: it makes a support
        # ticket actionable. Only the password is removed.
        ("postgresql+psycopg://u:p@host:5432/db", "postgresql+psycopg://u:***@host:5432/db"),
        ("sqlite+pysqlite:///./local.sqlite3", "sqlite+pysqlite:///./local.sqlite3"),
        ("not-a-url", "not-a-url"),
    ],
)
def test_redact_url(url: str, expected: str) -> None:
    assert redact_url(url) == expected
