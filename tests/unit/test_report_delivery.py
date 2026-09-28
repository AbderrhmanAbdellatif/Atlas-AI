"""Step 11: channel adaptation, the A-1 gate, allowlist, adapters. No database, no network."""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from structlog.testing import capture_logs

from app.config import Settings
from app.database.base import Base
from app.database.models import DeliveryAttemptStatus, DeliveryErrorClass
from app.evaluation.report import report_hash
from app.reporting import outbound
from app.reporting.delivery import (
    DeliveryConfigurationError,
    DeliveryPolicy,
    NullAdapter,
    Recipient,
    RecipientAllowlist,
    TelegramAdapter,
    deliver_report,
    delivery_config_from_settings,
)
from app.reporting.formatter import format_report
from app.reporting.outbound import (
    CUT,
    MAX_PARTS,
    TELEGRAM_TEXT_LIMIT,
    OversizedMessage,
    adapt,
    residual_credential,
    scan_row,
    units,
)
from app.scheduler.locks import UnsupportedLockBackend
from tests.delivery_support import ALLOWLIST_SPEC, DESTINATION, TOKEN, FakeTelegram, config
from tests.unit.test_report_formatter import all_cases, load, row

HEADER_LINES = 5  # "part i/n", report_id, report_hash, as_of, blank


def message_of(text, *, rid="3f2a9c1e-1b2c-4d5e-8f90-123456789abc", digest="a" * 64,
               as_of="2027-01-01T00:00:00+00:00"):
    return SimpleNamespace(text=text, report_id=rid, report_hash=digest, as_of=as_of)


def body_of(parts):
    """Strip headers and undo slice markers: must give back the original body."""
    bodies = ["\n".join(part.split("\n")[HEADER_LINES:]) for part in parts]
    joined = "\n".join(bodies)
    return joined.replace(CUT + "\n" + CUT, "")


# --- channel adaptation (S15.1: the adapter's job) -------------------------------------

@pytest.mark.parametrize("name", sorted(all_cases()))
def test_real_reports_adapt_losslessly_within_the_limit(name):
    message = format_report(row(all_cases()[name]))
    parts = adapt(message)
    assert parts == adapt(message)  # deterministic
    assert all(units(part) <= TELEGRAM_TEXT_LIMIT for part in parts)
    assert body_of(parts) == message.text.rstrip("\n")
    for index, part in enumerate(parts, start=1):
        head = part.split("\n")[:4]
        assert head == [f"Atlas AI report part {index}/{len(parts)}",
                        f"report_id: {message.report_id}", f"report_hash: {message.report_hash}",
                        f"as_of: {message.as_of}"]


def test_the_long_real_ranking_needs_more_than_one_ordered_part():
    message = format_report(row(load("selection_ranking")))
    parts = adapt(message)
    assert len(parts) >= 2
    assert body_of(parts) == message.text.rstrip("\n")


@pytest.mark.parametrize("limit", [300, 1000, TELEGRAM_TEXT_LIMIT])
def test_over_long_lines_are_sliced_marked_and_never_dropped(limit):
    long_line = "evidence-" + "x" * 9000 + "-end"
    text = f"first line\n{long_line}\nlast line\n"
    parts = adapt(message_of(text), limit=limit, max_parts=100)
    assert all(units(part) <= limit for part in parts)
    assert body_of(parts) == text.rstrip("\n")
    assert CUT in "".join(parts)


def test_surrogate_pairs_are_counted_in_utf16_and_never_split():
    text = "\U0001F600" * 5000  # 10,000 UTF-16 units, 5,000 characters
    parts = adapt(message_of(text), max_parts=10)
    assert all(units(part) <= TELEGRAM_TEXT_LIMIT for part in parts)
    for part in parts:
        part.encode("utf-16-le")  # would raise on a lone surrogate
    assert body_of(parts) == text


def test_too_many_parts_is_refused_not_truncated():
    text = "\n".join(f"line-{i:06d} " + "y" * 200 for i in range(2_000))
    with pytest.raises(OversizedMessage) as caught:
        adapt(message_of(text))
    assert caught.value.parts > MAX_PARTS


def test_part_count_digits_are_accounted_for_in_the_header():
    text = "\n".join("z" * 900 for _ in range(200))  # ~ 50 parts at limit 4096
    parts = adapt(message_of(text), max_parts=100)
    assert len(parts) >= 10 and all(units(part) <= TELEGRAM_TEXT_LIMIT for part in parts)


# --- Advisory A-1: the outbound credential gate --------------------------------------------

H, M = "QA11_HEAD_29", "QA11_MID_64"
A1 = {
    "arrow_assignment": f"'password' => '{H} {M}'",
    "arrow_bare": f"password => {H}",
    "authorization_token": f"Authorization: Token {H}",
    "authorization_digest": f'Authorization: Digest username="u", response="{H}"',
    "curly_quotes": f"password=“{H} {M}”",
    "curly_single": f"secret: ‘{H} {M}’",
    "url_slash_password": f"https://qa:{H}/{M}@example.invalid/x",
}


@pytest.mark.parametrize("case", sorted(A1))
def test_each_a1_shape_is_detected_in_raw_text(case):
    assert residual_credential(A1[case]) is not None


@pytest.mark.parametrize("case", sorted(A1))
@pytest.mark.parametrize("where", ["value", "key", "report_id"])
def test_each_a1_shape_is_detected_anywhere_in_a_row(case, where):
    payload = {"filters": {"k": A1[case]} if where == "value" else {A1[case]: "v"}}
    fields = dict(report_id="r", report_kind="provenance", report_hash=report_hash(payload),
                  payload=payload)
    if where == "report_id":
        fields.update(report_id=A1[case], payload={"filters": {}})
    assert scan_row(SimpleNamespace(**fields)) is not None


@pytest.mark.parametrize("safe", [
    "Authorization: Bearer abc", "Authorization: Basic abc", "password=***", "token: \"***\"",
    "https://example.invalid/path?q=a@b", "https://host.example/a/b@c", "rank => 1",
    '{"ratio":0.12345678901234567890123456789,"citation":"c-safe"}', "c-safe@dataset",
])
def test_the_gate_does_not_flag_ordinary_or_already_masked_text(safe):
    assert residual_credential(safe) is None


@pytest.mark.parametrize("name", sorted(all_cases()))
def test_no_real_or_golden_report_trips_the_gate(name):
    fixture = all_cases()[name]
    assert scan_row(row(fixture)) is None
    for part in adapt(format_report(row(fixture))):
        assert residual_credential(part) is None


# --- allowlist and startup validation (S11, S16) ------------------------------------------

def test_allowlist_parses_named_entries_and_hides_destinations():
    allowlist = RecipientAllowlist.parse(ALLOWLIST_SPEC)
    assert set(allowlist.entries) == {"ops", "desk"}
    assert DESTINATION not in repr(allowlist) and DESTINATION not in repr(allowlist.get("ops"))
    assert allowlist.get("nobody") is None and allowlist.get(None) is None


@pytest.mark.parametrize("spec", ["", "ops", "ops=", "=123", "Ops=123", "ops=abc",
                                  "ops=123,ops=456", "ops=12;drop", "ops=@ab"])
def test_malformed_allowlists_fail_without_echoing_a_destination(spec):
    with pytest.raises(DeliveryConfigurationError) as caught:
        RecipientAllowlist.parse(spec)
    assert "123" not in str(caught.value) and "456" not in str(caught.value)


def settings(**overrides):
    return Settings(_env_file=None, **overrides)


def test_disabled_telegram_needs_nothing_and_builds_nothing():
    assert delivery_config_from_settings(settings()) is None
    assert delivery_config_from_settings(settings(telegram_bot_token="t")) is None


@pytest.mark.parametrize("overrides", [
    dict(telegram_enabled=True),
    dict(telegram_enabled=True, telegram_bot_token="t"),
    dict(telegram_enabled=True, telegram_chat_id="123"),
    dict(telegram_enabled=True, telegram_bot_token="t", telegram_recipients="ops=bad"),
])
def test_enabled_but_incomplete_fails_at_startup(overrides):
    with pytest.raises(DeliveryConfigurationError):
        delivery_config_from_settings(settings(**overrides))


def test_chat_id_is_the_one_entry_default_and_recipients_override_it():
    one = delivery_config_from_settings(settings(telegram_enabled=True, telegram_bot_token="t",
                                                 telegram_chat_id="123"))
    assert set(one.allowlist.entries) == {"default"}
    many = delivery_config_from_settings(settings(
        telegram_enabled=True, telegram_bot_token="t", telegram_chat_id="123",
        telegram_recipients=ALLOWLIST_SPEC))
    assert set(many.allowlist.entries) == {"ops", "desk"}
    assert many.policy == DeliveryPolicy()


@pytest.mark.parametrize("overrides", [
    dict(delivery_max_attempts=0),
    dict(delivery_unknown_policy="resend_if_provider_confirms_absent"),
    dict(delivery_unknown_resend_after_seconds=0),
])
def test_delivery_settings_are_validated(overrides):
    with pytest.raises(Exception):  # noqa: B017 - pydantic ValidationError
        settings(**overrides)


def test_policy_requires_an_age_exactly_when_resending():
    with pytest.raises(DeliveryConfigurationError):
        DeliveryPolicy(unknown_policy="resend_after")
    with pytest.raises(DeliveryConfigurationError):
        DeliveryPolicy(unknown_policy="never_resend",
                       unknown_resend_after=__import__("datetime").timedelta(seconds=5))


# --- the Telegram adapter: every classification ------------------------------------------

def adapter(fake):
    allowlist = RecipientAllowlist.parse(ALLOWLIST_SPEC)
    return TelegramAdapter(token=SecretStr(TOKEN), allowlist=allowlist, client=fake.client()), \
        allowlist.get("ops")


@pytest.mark.parametrize("script,parts,status,error,confirmed", [
    (["ok"], 1, "CONFIRMED_SUCCESS", None, 1),
    (["ok", "ok", "ok"], 3, "CONFIRMED_SUCCESS", None, 3),
    (["connect"], 1, "FAILED", "transport_unavailable", 0),
    (["read_timeout"], 1, "UNKNOWN", "transport_timeout", 0),
    ([500], 1, "UNKNOWN", "transport_unavailable", 0),
    ([502], 1, "UNKNOWN", "transport_unavailable", 0),
    ([400], 1, "FAILED", "payload_rejected", 0),
    ([403], 1, "FAILED", "recipient_not_allowed", 0),
    ([429], 1, "FAILED", "transport_unavailable", 0),
    ([401], 1, "FAILED", "transport_unavailable", 0),
    (["garbled"], 1, "UNKNOWN", "response_unconfirmed", 0),
    (["ok_false"], 1, "UNKNOWN", "response_unconfirmed", 0),
    (["ok", "connect"], 2, "UNKNOWN", "transport_unavailable", 1),  # partial: never FAILED
    (["ok", 400], 2, "UNKNOWN", "payload_rejected", 1),
    (["ok", "read_timeout"], 2, "UNKNOWN", "transport_timeout", 1),
])
def test_transport_outcomes_are_classified_conservatively(script, parts, status, error, confirmed):
    fake = FakeTelegram(script)
    telegram, ops = adapter(fake)
    result = telegram.send(ops, [f"part {i}" for i in range(parts)])
    assert (result.status.value, result.error_class and result.error_class.value) == (status, error)
    assert result.parts_confirmed == confirmed
    assert len(fake.requests) == len(script)  # it stops at the first non-success


def test_requests_carry_only_destination_text_and_no_preview():
    fake = FakeTelegram()
    telegram, ops = adapter(fake)
    telegram.send(ops, ["hello"])
    assert fake.requests == [{"chat_id": DESTINATION, "text": "hello",
                              "disable_web_page_preview": True}]
    assert fake.urls[0].endswith("/sendMessage") and "getUpdates" not in fake.urls[0]


def test_adapter_rechecks_the_allowlist_at_its_own_boundary():
    fake = FakeTelegram()
    telegram, _ = adapter(fake)
    stranger = Recipient("ops", "999999")  # right name, wrong destination
    result = telegram.send(stranger, ["x"])
    assert result.status is DeliveryAttemptStatus.FAILED
    assert result.error_class is DeliveryErrorClass.RECIPIENT_NOT_ALLOWED
    assert fake.requests == []


def test_the_token_never_appears_in_repr_results_or_logs(caplog):
    fake = FakeTelegram(["connect"])
    telegram, ops = adapter(fake)
    with capture_logs() as logs, caplog.at_level(logging.DEBUG):
        result = telegram.send(ops, ["x"])
    assert TOKEN in fake.urls[0]  # only on the wire, to the provider
    for surface in (repr(telegram), repr(result), json.dumps(logs, default=str), caplog.text):
        assert TOKEN not in surface and "QA_STEP11" not in surface


def test_unexpected_client_errors_are_contained_and_undecidable():
    def explode(request):
        raise RuntimeError(f"boom {request.url}")  # the message contains the token
    fake = FakeTelegram([explode])
    telegram, ops = adapter(fake)
    result = telegram.send(ops, ["x"])
    assert result.status is DeliveryAttemptStatus.UNKNOWN


def test_the_null_adapter_sends_nothing_and_never_claims_success():
    result = NullAdapter().send(Recipient("ops", DESTINATION), ["x"])
    assert result.status is DeliveryAttemptStatus.FAILED


# --- composition limits -----------------------------------------------------------------------

def test_sqlite_refuses_delivery_before_writing(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'd.db'}")
    Base.metadata.create_all(engine)
    try:
        with pytest.raises(UnsupportedLockBackend):
            deliver_report(engine=engine, session_factory=sessionmaker(engine), report_id="r",
                           recipient="ops", config=config(FakeTelegram()))
        with Session(engine) as s:
            from app.database.models import Delivery, DeliveryAttempt
            assert s.scalar(select(func.count()).select_from(Delivery)) == 0
            assert s.scalar(select(func.count()).select_from(DeliveryAttempt)) == 0
    finally:
        engine.dispose()


def test_delivery_modules_import_no_evaluation_research_or_exchange_code():
    import ast
    import inspect

    import app.reporting.delivery as delivery
    for module in (delivery, outbound):
        tree = ast.parse(inspect.getsource(module))
        names = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not {m for m in names if m and m.startswith((
            "app.evaluation", "app.research", "app.collectors", "ccxt", "app.backtest"))}
    source = inspect.getsource(delivery).lower()
    for forbidden in ("getupdates", "setwebhook", "create_order", "withdraw"):
        assert forbidden not in source


# --- S16: a bot token cannot reach a log record ---------------------------------------------

@pytest.mark.parametrize("line", [
    f"HTTP Request: POST https://api.telegram.org/bot{TOKEN}/sendMessage \"HTTP/1.1 200 OK\"",
    "token 1234567890:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsawZ leaked",
])
def test_a_bot_token_in_any_log_line_is_redacted(line):
    import io

    from app.observability import configure_logging

    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        logging.getLogger("httpx").info(line)
        logging.getLogger("httpcore.http11").warning(line)
    finally:
        configure_logging(Settings(_env_file=None), force=True)
    out = stream.getvalue()
    assert out and TOKEN not in out and "AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsawZ" not in out
    assert "QA_STEP11" not in out
