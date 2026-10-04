"""API surface: health, readiness, info, error handling."""

from __future__ import annotations

from fastapi.testclient import TestClient

import app.database.session as session_module
from app.api.app import create_app


def test_liveness_does_not_require_the_database(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "Atlas AI"
    assert body["environment"] == "test"


def test_liveness_returns_a_request_id_header(client: TestClient) -> None:
    response = client.get("/health")
    assert response.headers["x-request-id"]


def test_liveness_echoes_a_supplied_request_id(client: TestClient) -> None:
    response = client.get("/health", headers={"x-request-id": "trace-me"})
    assert response.headers["x-request-id"] == "trace-me"


def test_readiness_ok_when_database_reachable(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["components"]["database"]["status"] == "ok"
    # Optional integrations are reported as disabled, not as failures.
    assert body["components"]["telegram"]["status"] == "disabled"
    assert body["components"]["llm"]["status"] == "disabled"


def test_readiness_degrades_to_503_when_database_is_down(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.api.routes.health.check_database_connection",
        lambda settings=None: (False, "OperationalError: connection refused"),
    )
    response = client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["components"]["database"]["status"] == "error"


def test_info_reports_simulation_only_and_redacts_secrets(client: TestClient) -> None:
    response = client.get("/info")
    assert response.status_code == 200
    body = response.json()
    assert body["dry_run_only"] is True
    assert body["live_trading_supported"] is False
    # Step 4B0: /info no longer publishes the (redacted) database URL - its
    # host, port, user and database name are not dashboard configuration.
    assert "database_url" not in body["config"]
    assert "://" not in response.text
    assert "password" not in response.text.lower()


def test_unhandled_errors_do_not_leak_internals(test_settings, db_engine, monkeypatch) -> None:
    def explode(settings=None):
        raise RuntimeError("secret-internal-detail")

    monkeypatch.setattr("app.api.routes.health.check_database_connection", explode)
    # raise_server_exceptions=False makes the client behave like a real HTTP
    # peer: it receives the handler's 500 instead of re-raising in-process.
    error_client = TestClient(create_app(test_settings), raise_server_exceptions=False)
    response = error_client.get("/health/ready", headers={"x-request-id": "trace-500"})
    assert response.status_code == 500
    assert "secret-internal-detail" not in response.text
    assert response.json()["detail"] == "Internal server error"
    # An error response must still be traceable back to its log line (QA-009).
    assert response.headers["x-request-id"] == "trace-500"
    assert response.json()["request_id"] == "trace-500"


def test_openapi_schema_is_served(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/health" in paths
    assert "/health/ready" in paths


def test_engine_is_disposed_on_shutdown(client: TestClient) -> None:
    """Exercised by the fixture teardown; assert the hook exists and is safe."""
    session_module.dispose_engine()
    assert session_module.active_engine_count() == 0
