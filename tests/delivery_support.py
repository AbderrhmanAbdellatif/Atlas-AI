"""A scripted fake Telegram for Step 11 tests. No network, deterministic.

``FakeTelegram`` is an ``httpx.MockTransport`` handler: every outbound request
is recorded exactly as it would have left the process, so security tests
inspect the final payload, not an intermediate string.
"""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import timedelta

import httpx
from pydantic import SecretStr

from app.reporting.delivery import (
    DeliveryConfig,
    DeliveryPolicy,
    RecipientAllowlist,
    TelegramAdapter,
)

TOKEN = "123456:QA_STEP11_DISPOSABLE_TOKEN"
DESTINATION = "-1009876543210"
ALLOWLIST_SPEC = f"ops={DESTINATION},desk=@qa_step11_desk"


class FakeTelegram:
    """Answers each request with the next scripted action (default: success)."""

    def __init__(self, script: list | None = None, *, block: threading.Event | None = None):
        self.script = list(script or [])
        self.requests: list[dict] = []
        self.urls: list[str] = []
        self.block = block
        self.entered = threading.Event()
        self._next_id = 100

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        self.requests.append(json.loads(request.content))
        self.entered.set()
        if self.block is not None:
            assert self.block.wait(60), "test never released the fake transport"
        action = self.script.pop(0) if self.script else "ok"
        if callable(action):
            return action(request)
        if action == "ok":
            self._next_id += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self._next_id}})
        if action == "connect":
            raise httpx.ConnectError("connect failed", request=request)
        if action == "read_timeout":
            raise httpx.ReadTimeout("read timed out", request=request)
        if action == "garbled":
            return httpx.Response(200, text="<html>not json</html>")
        if action == "ok_false":
            return httpx.Response(200, json={"ok": False})
        if isinstance(action, int):
            return httpx.Response(action, json={"ok": False, "error_code": action,
                                                 "description": f"synthetic {action}"})
        raise AssertionError(f"unknown scripted action {action!r}")

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def texts(self) -> list[str]:
        return [request["text"] for request in self.requests]


def config(fake: FakeTelegram, *, max_attempts: int = 1, resend_after: int | None = None
           ) -> DeliveryConfig:
    allowlist = RecipientAllowlist.parse(ALLOWLIST_SPEC)
    adapter = TelegramAdapter(token=SecretStr(TOKEN), allowlist=allowlist, client=fake.client())
    policy = DeliveryPolicy(
        max_attempts=max_attempts,
        unknown_policy="resend_after" if resend_after else "never_resend",
        unknown_resend_after=timedelta(seconds=resend_after) if resend_after else None)
    return DeliveryConfig(allowlist, adapter, policy)


class Clock:
    """A settable clock for the resend_after policy."""

    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def blocking_send_in_child(url: str, report_id: str, conn) -> None:
    """Child process: open an attempt, then block inside the transport forever."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from app.reporting.delivery import deliver_report

    engine = create_engine(url)

    def hang(request):
        with engine.connect() as c:
            lock_pid = c.scalar(text("SELECT pid FROM pg_locks WHERE locktype='advisory' "
                                     "AND granted LIMIT 1"))
        conn.send({"lock_pid": lock_pid})
        time.sleep(300)
        raise AssertionError("the parent must kill this process")

    deliver_report(engine=engine, session_factory=sessionmaker(engine), report_id=report_id,
                   recipient="ops", config=config(FakeTelegram([hang])))


Handler = Callable[[httpx.Request], httpx.Response]
