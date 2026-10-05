"""GET /info publishes a closed allowlist of settings, and nothing else.

Phase 7 Step 4B0. ``/info`` used to return ``Settings.safe_dump()``: every
setting, filtered by a denylist. That published the raw Telegram chat id, the
database user, host, port and name, the scheduler's job definitions and the
delivery recipient names - and any setting added later would have followed
automatically. The response is now built field by field from an allowlist.

Every test here goes through the real endpoint, with an unmistakable value
planted in every setting the allowlist excludes.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.config import Settings

#: The settings /info publishes under ``config`` - the approved Step 4B0 list.
ALLOWED_CONFIG = {
    "exchange_id",
    "market_symbols",
    "market_timeframes",
    "collection_interval_seconds",
    "scheduler_enabled",
    "scheduler_timezone",
    "scheduler_collection_enabled",
    "scheduler_pipeline_interval_seconds",
    "scheduler_reconciliation_interval_seconds",
    "scheduler_misfire_grace_seconds",
    "max_test_consultations_per_specification",
    "atlas_allow_new_test_consultation",
}

#: Settings published as top-level fields (app_name as ``app``, app_version as
#: ``version``), unchanged by Step 4B0.
TOP_LEVEL_SETTINGS = {"app_name", "app_version", "environment", "dry_run_only"}

TOP_LEVEL_FIELDS = {
    "app",
    "version",
    "environment",
    "dry_run_only",
    "live_trading_supported",
    "config",
}

PINNED_CHAT_ID = "-1009999"

#: A value for every excluded setting, as the environment would supply it.
#: Text values carry a SENTINEL marker; numbers are chosen so that no allowed
#: value can contain them.
EXCLUDED_ENV = {
    "debug": "true",
    "log_level": "DEBUG",
    "log_format": "console",
    "api_host": "10.98.76.54",
    "api_port": "48613",
    "database_url": (
        "postgresql+psycopg://dbuser_SENTINEL:dbpass_SENTINEL"
        "@dbhost-sentinel.internal:6543/dbname_SENTINEL?sslpassword=sslpass_SENTINEL"
    ),
    "database_echo": "true",
    "database_pool_size": "83",
    "database_pool_timeout_seconds": "587",
    "database_connect_timeout_seconds": "113",
    "history_days": "3217",
    "ohlcv_page_limit": "4871",
    "ohlcv_max_pages": "9431",
    "exchange_request_timeout_seconds": "287",
    "exchange_max_retries": "9",
    "exchange_retry_backoff_seconds": "57.25",
    "freshness_tolerance_intervals": "97",
    "backtest_initial_capital": "918273645",
    "backtest_fee_bps": "9182.5",
    "backtest_slippage_bps": "8173.5",
    "backtest_min_order_quote": "7364519",
    "backtest_position_fraction": "0.918273",
    "backtest_quantity_precision": "17",
    "backtest_max_missing_fraction": "0.817263",
    "scheduler_attempt_lease_seconds": "7777123",
    "scheduler_longest_expected_job_seconds": "6666123",
    "scheduler_research_jobs": "spec_SENTINEL:1:DEVELOPMENT",
    "scheduler_report_jobs": "hash_SENTINEL:VALIDATION",
    "scheduler_delivery_recipients": "recipient_name_SENTINEL",
    "llm_provider": "provider_SENTINEL",
    "llm_model": "model_SENTINEL",
    "llm_api_key": "llmkey_SENTINEL",
    "llm_request_timeout_seconds": "3517",
    "telegram_enabled": "true",
    "telegram_bot_token": "424242:tokensecretSENTINELabcdefghijklmnopqrstuvwxyz",
    "telegram_chat_id": PINNED_CHAT_ID,
    "telegram_recipients": "opsrecipient_SENTINEL=-100888777",
    "telegram_request_timeout_seconds": "117",
    "delivery_max_attempts": "7",
    "delivery_unknown_policy": "resend_after",
    "delivery_unknown_resend_after_seconds": "5555123",
    # Phase 7 step 5B1a: not published (docs/phase-7.md).
    "research_run_max_active": "73",
    # Phase 7 step 5B1b: not published either.
    "research_run_requests_enabled": "true",
    # Phase 7 step 5B2: scheduler-only, not published either.
    "scheduler_manual_research_poll_seconds": "37",
}

#: Distinctive values for the published settings, so the test can tell that
#: they really come from Settings.
ALLOWED_ENV = {
    "app_name": "Atlas QA",
    "app_version": "9.9.9",
    "environment": "test",
    "exchange_id": "kraken",
    "market_symbols": '["SOL/USDT", "ADA/USDT"]',
    "market_timeframes": '["4h", "1d"]',
    "collection_interval_seconds": "1234",
    "scheduler_enabled": "true",
    "scheduler_timezone": "Europe/Istanbul",
    "scheduler_collection_enabled": "false",
    "scheduler_pipeline_interval_seconds": "3600",
    "scheduler_reconciliation_interval_seconds": "600",
    "scheduler_misfire_grace_seconds": "45",
    "max_test_consultations_per_specification": "2",
    "atlas_allow_new_test_consultation": "true",
}

#: Everything planted that must never appear in the /info body.
EXCLUDED_NEEDLES = [
    PINNED_CHAT_ID,
    "100888777",
    "SENTINEL",
    "sentinel",
    "10.98.76.54",
    "6543",
    "48613",
    "DEBUG",
    "console",
    "resend_after",
    "424242",
    *(
        value
        for value in EXCLUDED_ENV.values()
        if value.replace(".", "").isdigit() and len(value) >= 3
    ),
]

#: Names that must not appear anywhere in the OpenAPI document either.
SENSITIVE_NAMES = [
    "telegram_chat_id",
    "telegram_bot_token",
    "telegram_recipients",
    "telegram_enabled",
    "database_url",
    "llm_api_key",
    "llm_provider",
    "llm_model",
    "scheduler_research_jobs",
    "scheduler_report_jobs",
    "scheduler_delivery_recipients",
    "api_host",
]


@pytest.fixture
def planted(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Settings loaded from the environment, as in production, with every
    setting given a planted value."""
    for name, value in {**EXCLUDED_ENV, **ALLOWED_ENV}.items():
        monkeypatch.setenv(name.upper(), value)
    return Settings(_env_file=None)


def _info(settings: Settings) -> tuple[dict[str, object], str, dict[str, object]]:
    client = TestClient(create_app(settings))
    response = client.get("/info")
    assert response.status_code == 200
    return response.json(), response.text, client.get("/openapi.json").json()


def test_every_setting_is_classified() -> None:
    """A new setting must be placed deliberately. Classifying it as excluded
    is the default: it would not appear in /info even without this test."""
    classified = ALLOWED_CONFIG | TOP_LEVEL_SETTINGS | set(EXCLUDED_ENV)
    assert set(Settings.model_fields) == classified
    assert not ALLOWED_CONFIG & set(EXCLUDED_ENV)


def test_planted_values_were_really_loaded(planted: Settings) -> None:
    """Guard: the exclusion tests below mean nothing unless the planted
    values reached Settings."""
    assert planted.telegram_chat_id == PINNED_CHAT_ID
    assert planted.scheduler_report_jobs == "hash_SENTINEL:VALIDATION"
    assert "dbhost-sentinel.internal" in planted.database_url
    assert planted.llm_api_key is not None
    assert planted.api_port == 48613
    # And the old dump really did carry them, which is the exposure fixed here.
    dumped = json.dumps(planted.safe_dump(), default=str)
    assert PINNED_CHAT_ID in dumped
    assert "dbhost-sentinel.internal" in dumped


def test_info_config_is_exactly_the_allowlist(planted: Settings) -> None:
    body, _, _ = _info(planted)
    assert set(body) == TOP_LEVEL_FIELDS
    assert set(body["config"]) == ALLOWED_CONFIG  # type: ignore[arg-type]


def test_info_reports_the_allowed_values(planted: Settings) -> None:
    body, _, _ = _info(planted)
    assert body["app"] == "Atlas QA"
    assert body["version"] == "9.9.9"
    assert body["environment"] == "test"
    assert body["dry_run_only"] is True
    assert body["live_trading_supported"] is False
    assert body["config"] == {
        "exchange_id": "kraken",
        "market_symbols": ["SOL/USDT", "ADA/USDT"],
        "market_timeframes": ["4h", "1d"],
        "collection_interval_seconds": 1234,
        "scheduler_enabled": True,
        "scheduler_timezone": "Europe/Istanbul",
        "scheduler_collection_enabled": False,
        "scheduler_pipeline_interval_seconds": 3600,
        "scheduler_reconciliation_interval_seconds": 600,
        "scheduler_misfire_grace_seconds": 45,
        "max_test_consultations_per_specification": 2,
        "atlas_allow_new_test_consultation": True,
    }


def test_unset_optional_intervals_are_null() -> None:
    body, _, _ = _info(Settings(_env_file=None, environment="test"))
    assert body["config"]["scheduler_pipeline_interval_seconds"] is None  # type: ignore[index]
    assert body["config"]["scheduler_reconciliation_interval_seconds"] is None  # type: ignore[index]


def test_telegram_chat_id_is_never_returned(planted: Settings) -> None:
    _, text, openapi = _info(planted)
    assert PINNED_CHAT_ID not in text
    assert "telegram_chat_id" not in text
    assert "telegram_chat_id" not in json.dumps(openapi)


@pytest.mark.parametrize("needle", EXCLUDED_NEEDLES)
def test_no_excluded_value_reaches_the_body(planted: Settings, needle: str) -> None:
    _, text, _ = _info(planted)
    assert needle not in text


@pytest.mark.parametrize("name", sorted(EXCLUDED_ENV))
def test_no_excluded_setting_name_reaches_the_body(planted: Settings, name: str) -> None:
    _, text, _ = _info(planted)
    assert f'"{name}"' not in text


def test_openapi_enumerates_only_the_allowed_fields(planted: Settings) -> None:
    _, _, openapi = _info(planted)
    schemas = openapi["components"]["schemas"]  # type: ignore[index]
    response_ref = openapi["paths"]["/info"]["get"]["responses"]["200"]  # type: ignore[index]
    assert response_ref["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/InfoResponse"
    }
    info_schema = schemas["InfoResponse"]
    assert set(info_schema["properties"]) == TOP_LEVEL_FIELDS
    assert info_schema["properties"]["config"] == {"$ref": "#/components/schemas/InfoConfig"}
    assert info_schema["additionalProperties"] is False
    config_schema = schemas["InfoConfig"]
    assert set(config_schema["properties"]) == ALLOWED_CONFIG
    assert config_schema["additionalProperties"] is False
    rendered = json.dumps({"InfoResponse": info_schema, "InfoConfig": config_schema})
    for name in EXCLUDED_ENV:
        assert f'"{name}"' not in rendered


@pytest.mark.parametrize("name", SENSITIVE_NAMES)
def test_sensitive_names_are_absent_from_the_whole_openapi_document(
    planted: Settings, name: str
) -> None:
    _, _, openapi = _info(planted)
    assert name not in json.dumps(openapi)


def test_a_new_setting_does_not_appear_automatically() -> None:
    """The allowlist is structural: a setting added later - even one with
    an innocuous name, and even a plain non-secret type - is not published."""

    class FutureSettings(Settings):
        future_plain_setting: str = "future_value_SENTINEL"
        future_endpoint: str = "https://futureuser:futurepass_SENTINEL@future.example/x"
        future_flag: bool = True

    _, text, openapi = _info(FutureSettings(_env_file=None, environment="test"))
    for needle in ("future_plain_setting", "future_endpoint", "future_flag", "SENTINEL", "future"):
        assert needle not in text
        assert needle not in json.dumps(openapi)


def test_a_credential_url_in_an_allowed_text_setting_is_still_stripped() -> None:
    """Value-level defence in depth for the few published free-text settings:
    a misconfigured URL keeps no userinfo, as safe_dump guaranteed before."""
    settings = Settings(
        _env_file=None,
        environment="test",
        exchange_id="https://exuser:expass_SENTINEL@exchange.example/api",
        market_symbols=("https://symuser:sympass_SENTINEL@host.example/BTC",),
    )
    _, text, _ = _info(settings)
    assert "expass_SENTINEL" not in text
    assert "sympass_SENTINEL" not in text
