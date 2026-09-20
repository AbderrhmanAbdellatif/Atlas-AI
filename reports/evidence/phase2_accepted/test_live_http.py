"""Real loopback TCP checks against the frozen release snapshot."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from app.config import Settings

EVIDENCE = Path(__file__).resolve().parent


def clean_environment():
    return {k: v for k, v in os.environ.items() if k.lower() not in Settings.model_fields}


@pytest.fixture(scope="module")
def real_server(tmp_path_factory):
    work = tmp_path_factory.mktemp("qa_final_http")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = clean_environment()
    env.update(DATABASE_URL=f"sqlite:///{work / 'http.sqlite3'}", API_HOST="127.0.0.1",
               API_PORT=str(port), ENVIRONMENT="test", LOG_FORMAT="json")
    for args in [("upgrade", "head"), ("check",)]:
        result = subprocess.run([sys.executable, "-m", "alembic", *args], env=env,
                                capture_output=True, text=True, timeout=30)
        (EVIDENCE / ("http-migration-" + args[0] + ".log")).write_text(result.stdout + result.stderr)
        assert result.returncode == 0, result.stderr
    state = {"env": env, "url": f"http://127.0.0.1:{port}", "process": None, "log": None}

    def stop():
        if state["process"] is not None:
            state["process"].terminate()
            state["process"].wait(timeout=15)
            state["log"].close()
            state["process"] = None

    def start(log_name):
        state["log"] = (EVIDENCE / log_name).open("w", encoding="utf-8")
        state["process"] = subprocess.Popen([sys.executable, "-m", "app.main"], env=env,
                                             stdout=state["log"], stderr=subprocess.STDOUT)
        for _ in range(100):
            assert state["process"].poll() is None, "Server exited; inspect TCP server log"
            try:
                if httpx.get(state["url"] + "/health", timeout=1, trust_env=False).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        raise AssertionError("Server did not become healthy")

    state.update(start=start, stop=stop)
    try:
        start("tcp-server.log")
        yield state
    finally:
        stop()
        result = subprocess.run([sys.executable, "-m", "alembic", "downgrade", "base"],
                                env=env, capture_output=True, text=True, timeout=30)
        (EVIDENCE / "http-migration-downgrade.log").write_text(result.stdout + result.stderr)
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("path", ["/health", "/health/ready", "/info"])
def test_real_tcp_health_endpoints(real_server, path):
    response = httpx.get(real_server["url"] + path, timeout=5, trust_env=False)
    assert response.status_code == 200
    assert response.headers.get("x-request-id")
    data = response.json()
    if path == "/info":
        assert data["dry_run_only"] is True
        assert data["live_trading_supported"] is False
    else:
        assert data["status"] == "ok"


def test_real_process_restart_recovers_readiness(real_server):
    real_server["stop"]()
    real_server["start"]("tcp-server-restarted.log")
    assert httpx.get(real_server["url"] + "/health/ready", timeout=5, trust_env=False).status_code == 200


def test_real_process_rejects_live_trading_flag():
    env = clean_environment()
    env["DRY_RUN_ONLY"] = "false"
    result = subprocess.run([sys.executable, "-m", "app.main"], env=env,
                            capture_output=True, text=True, timeout=15)
    (EVIDENCE / "dry-run-only-startup.log").write_text(result.stdout + result.stderr)
    assert result.returncode != 0
    assert "ValidationError" in result.stderr
    assert "dry_run_only" in result.stderr
