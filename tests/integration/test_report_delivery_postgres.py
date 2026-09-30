"""Step 11 on real PostgreSQL: the S14.2 guarantees, allowlist, A-1 gate, independence."""
from __future__ import annotations

import io
import json
import multiprocessing
import threading
import time
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.config import Settings
from app.database.models import AnalysisReport, OhlcvCandle, ReportKind
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload, persist_report, verify_report
from app.observability import configure_logging
from app.reporting.delivery import DeliveryOutcome, deliver_report
from app.reporting.formatter import format_report
from app.reporting.outbound import (
    CUT,
    ENCODED_CREDENTIAL_UNVERIFIED,
    ENCODING_BUDGET_EXHAUSTED,
    MAX_ESCAPE_LAYERS,
    reassemble,
)
from tests.delivery_support import (
    DESTINATION,
    TOKEN,
    Clock,
    FakeTelegram,
    blocking_send_in_child,
    config,
)
from tests.integration.conftest import database_url
from tests.phase5_helpers import AS_OF, add_collection_run, pairs_for, research_history

pytestmark = pytest.mark.integration


@pytest.fixture
def engine(pg_schema):
    engine = create_engine(database_url(), pool_size=4, max_overflow=0, pool_timeout=5)
    yield engine
    assert engine.pool.checkedout() == 0
    engine.dispose()


@pytest.fixture
def observer(pg_schema):
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def make_report(pg_session, filters=None, report_id=None):
    history = research_history(pg_session)
    run = add_collection_run(pg_session)
    pg_session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    pg_session.commit()
    aggregate = aggregate_runs(pairs_for(pg_session, history["specification_hash"], "development"))
    payload = build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF,
                            filters=filters or {}, aggregates=[aggregate])
    row = persist_report(pg_session, payload, report_id=report_id)
    pg_session.commit()
    return row.report_id


def deliver(engine, report_id, cfg, recipient="ops", **kw):
    return deliver_report(engine=engine, session_factory=sessionmaker(engine),
                          report_id=report_id, recipient=recipient, config=cfg, **kw)


def rows(observer, table):
    with observer.connect() as c:
        return [dict(r) for r in c.execute(text(
            f"SELECT xmin::text AS _xmin, * FROM {table} ORDER BY id")).mappings()]


def reports(observer):
    with observer.connect() as c:
        return [tuple(r) for r in c.execute(text(
            "SELECT xmin::text, report_id, report_hash FROM analysis_reports ORDER BY id"))]


def clean(observer):
    with observer.connect() as c:
        open_tx = c.scalar(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND backend_type='client backend' AND pid<>pg_backend_pid() "
            "AND xact_start IS NOT NULL"))
        advisory = c.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype='advisory'"))
    assert (open_tx, advisory) == (0, 0)


# --- the happy path, and independence (S14.4) --------------------------------------------

def test_confirmed_delivery_records_one_attempt_and_changes_nothing_else(engine, observer,
                                                                        pg_session):
    report_id = make_report(pg_session)
    before = reports(observer)
    fake = FakeTelegram()
    result = deliver(engine, report_id, config(fake), correlation_id="step11-happy")
    assert result.outcome is DeliveryOutcome.CONFIRMED_SUCCESS and result.attempt == 1
    [delivery] = rows(observer, "deliveries")
    [attempt] = rows(observer, "delivery_attempts")
    assert delivery["report_id"] == report_id and delivery["channel"] == "telegram"
    assert len(delivery["recipient_key"]) == 64 and DESTINATION not in delivery["recipient_key"]
    assert (attempt["status"], attempt["error_class"]) == ("CONFIRMED_SUCCESS", None)
    assert attempt["correlation_id"] == "step11-happy"
    assert attempt["detail"]["parts_confirmed"] == attempt["detail"]["parts_total"] >= 1
    # Every outbound message carries the report's handles (S6).
    for part in fake.texts():
        assert f"report_id: {report_id}" in part and "report_hash: " in part and "as_of: " in part
    # Independence: the report, its hash and the job tables are untouched.
    assert reports(observer) == before
    with sessionmaker(engine)() as s:
        assert verify_report(s.query(AnalysisReport).filter_by(report_id=report_id).one())
    assert rows(observer, "job_attempts") == [] and rows(observer, "scheduled_jobs") == []
    clean(observer)


def test_a_long_report_is_sent_as_ordered_lossless_parts(engine, observer, pg_session):
    filters = {f"note_{i:03d}": f"public evidence line {i:03d} " + "e" * 60 for i in range(150)}
    report_id = make_report(pg_session, filters)
    fake = FakeTelegram()
    assert deliver(engine, report_id, config(fake)).outcome is DeliveryOutcome.CONFIRMED_SUCCESS
    texts = fake.texts()
    assert len(texts) >= 2
    assert [t.split("\n")[0] for t in texts] == [
        f"Atlas AI report part {i}/{len(texts)}" for i in range(1, len(texts) + 1)]
    with sessionmaker(engine)() as s:
        formatted = format_report(s.query(AnalysisReport).filter_by(report_id=report_id).one())
    assert reassemble(texts) == formatted.text  # exact: final newline included
    assert rows(observer, "delivery_attempts")[0]["detail"]["message_ids"] == list(
        range(101, 101 + len(texts)))
    clean(observer)


# --- S14.2 guarantees ----------------------------------------------------------------------

def test_confirmed_success_is_never_resent(engine, observer, pg_session):
    report_id = make_report(pg_session)
    fake = FakeTelegram()
    deliver(engine, report_id, config(fake, max_attempts=5))
    sent, attempts = len(fake.requests), rows(observer, "delivery_attempts")
    again = deliver(engine, report_id, config(fake, max_attempts=5))
    assert again.outcome is DeliveryOutcome.ALREADY_DELIVERED
    assert len(fake.requests) == sent and rows(observer, "delivery_attempts") == attempts
    clean(observer)


def test_failed_is_retried_only_within_the_bound_and_append_only(engine, observer, pg_session):
    report_id = make_report(pg_session)
    fake = FakeTelegram(["connect", "connect"])
    first = deliver(engine, report_id, config(fake))
    assert (first.outcome, first.error_class) == (DeliveryOutcome.FAILED, "transport_unavailable")
    one = rows(observer, "delivery_attempts")
    assert deliver(engine, report_id, config(fake)).outcome is DeliveryOutcome.ATTEMPTS_EXHAUSTED
    assert rows(observer, "delivery_attempts") == one and len(fake.requests) == 1
    second = deliver(engine, report_id, config(fake, max_attempts=3))
    assert second.outcome is DeliveryOutcome.FAILED and second.attempt == 2
    third = deliver(engine, report_id, config(FakeTelegram(), max_attempts=3))
    assert third.outcome is DeliveryOutcome.CONFIRMED_SUCCESS and third.attempt == 3
    attempts = rows(observer, "delivery_attempts")
    assert [a["attempt"] for a in attempts] == [1, 2, 3] and attempts[0] == one[0]
    assert len(rows(observer, "deliveries")) == 1
    clean(observer)


def test_unknown_is_not_resent_under_the_default_policy(engine, observer, pg_session):
    report_id = make_report(pg_session)
    fake = FakeTelegram(["read_timeout"])
    first = deliver(engine, report_id, config(fake, max_attempts=5))
    assert (first.outcome, first.error_class) == (DeliveryOutcome.UNKNOWN, "transport_timeout")
    for _ in range(3):
        again = deliver(engine, report_id, config(fake, max_attempts=5))
        assert again.outcome is DeliveryOutcome.UNKNOWN_NOT_RESENT
    assert len(fake.requests) == 1 and len(rows(observer, "delivery_attempts")) == 1
    clean(observer)


def test_resend_after_waits_for_the_configured_age(engine, observer, pg_session):
    report_id = make_report(pg_session)
    clock = Clock(datetime(2027, 1, 2, 12, 0, tzinfo=UTC))
    fake = FakeTelegram(["read_timeout", "ok"])
    cfg = config(fake, max_attempts=5, resend_after=600)
    assert deliver(engine, report_id, cfg, now=clock).outcome is DeliveryOutcome.UNKNOWN
    clock.advance(599)
    assert deliver(engine, report_id, cfg, now=clock).outcome is DeliveryOutcome.UNKNOWN_NOT_RESENT
    clock.advance(1)
    resent = deliver(engine, report_id, cfg, now=clock)
    assert resent.outcome is DeliveryOutcome.CONFIRMED_SUCCESS and resent.attempt == 2
    statuses = [a["status"] for a in rows(observer, "delivery_attempts")]
    assert statuses == ["UNKNOWN", "CONFIRMED_SUCCESS"]
    clean(observer)


def test_closed_attempts_are_immutable(engine, observer, pg_session):
    report_id = make_report(pg_session)
    deliver(engine, report_id, config(FakeTelegram(["connect"])))
    with pytest.raises(DBAPIError), observer.begin() as c:
        c.execute(text("UPDATE delivery_attempts SET status='CONFIRMED_SUCCESS', "
                       "error_class=NULL"))


# --- allowlist, gates -----------------------------------------------------------------------

def test_a_recipient_off_the_allowlist_is_refused_and_recorded(engine, observer, pg_session):
    report_id = make_report(pg_session)
    fake = FakeTelegram()
    result = deliver(engine, report_id, config(fake), recipient="stranger")
    assert (result.outcome, result.error_class) == (DeliveryOutcome.FAILED, "recipient_not_allowed")
    assert fake.requests == []
    assert len(rows(observer, "deliveries")) == 1
    clean(observer)


A1 = {
    "arrow_assignment": "'password' => 'QA11_HEAD QA11_MID'",
    "authorization_scheme": "Authorization: Token QA11_HEAD",
    "digest": 'Authorization: Digest username="u", response="QA11_HEAD"',
    "typographic_quote": "password=“QA11_HEAD QA11_MID”",
    "url_password_slash": "https://qa:QA11_HEAD/QA11_MID@example.invalid/x",
    # P6S11-01: forms whose delimiters the formatter would consume.
    "json_escaped_arrow": json.dumps('"password" => "QA11_HEAD QA11_MID QA11_TAIL"'),
    "right_double_curly": "password=”QA11_HEAD QA11_MID QA11_TAIL”",
    "right_single_curly": "password=’QA11_HEAD QA11_MID QA11_TAIL’",
    "unicode_escaped_curly": json.dumps("password=”QA11_HEAD QA11_MID QA11_TAIL”",
                                        ensure_ascii=True),
    "curly_quoted_name": '“password”: "QA11_HEAD QA11_MID QA11_TAIL"',
}
A1_REASONS = {"arrow_assignment", "authorization_scheme", "typographic_quote",
              "unmatched_quote", "url_password_slash", "encoding_budget_exhausted",
              "encoded_credential_unverified"}
FRAGMENTS = ("QA11_HEAD", "QA11_MID", "QA11_TAIL")


#: report_id is a 36-character column, so only shapes that fit can be stored there;
#: every shape is checked in report_id at row level by the unit tests.
A1_PLACEMENTS = [(case, "filters") for case in sorted(A1)] + [
    (case, "report_id") for case in sorted(A1) if len(A1[case]) <= 36]


A1_PLACEMENTS += [(case, "key") for case in sorted(A1)]


@pytest.mark.parametrize("case,where", A1_PLACEMENTS)
def test_a1_shapes_never_leave_the_process(engine, observer, pg_session, case, where):
    filters = {"note": A1[case]} if where == "filters" else \
        {A1[case]: "public"} if where == "key" else None
    report_id = make_report(pg_session, filters,
                            report_id=A1[case] if where == "report_id" else None)
    fake = FakeTelegram()
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        result = deliver(engine, report_id, config(fake))
    finally:
        configure_logging(Settings(_env_file=None), force=True)
    assert (result.outcome, result.error_class) == (DeliveryOutcome.FAILED, "payload_rejected")
    assert fake.requests == [] and fake.urls == []  # zero transport calls
    detail = rows(observer, "delivery_attempts")[0]["detail"]
    assert detail["reason"] in A1_REASONS
    for fragment in FRAGMENTS:  # no secret fragment in the record or the log
        assert fragment not in json.dumps(detail) and fragment not in stream.getvalue()
    clean(observer)


def layered_credential(depth):
    quote = "&" + "amp;" * (depth - 1) + "rdquo;"  # a right double quote, depth layers deep
    return f"password={quote}QA11_HEAD QA11_MID QA11_TAIL{quote}"


@pytest.mark.parametrize("depth", [MAX_ESCAPE_LAYERS, MAX_ESCAPE_LAYERS + 1, 32])
@pytest.mark.parametrize("where", ["value", "key", "final_chunk"])
def test_escape_layers_never_fail_open(engine, observer, pg_session, monkeypatch, depth, where):
    value = layered_credential(depth)
    filters = {"note": value} if where == "value" else {value: "public"} if where == "key" else None
    report_id = make_report(pg_session, filters)  # the Phase 5 path: aggregate, build, persist
    before = reports(observer)
    if where == "final_chunk":
        import app.reporting.delivery as delivery_module
        monkeypatch.setattr(delivery_module, "adapt", lambda message: (value,))
    fake = FakeTelegram()
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        result = deliver(engine, report_id, config(fake))
    finally:
        configure_logging(Settings(_env_file=None), force=True)
    assert (result.outcome, result.error_class) == (DeliveryOutcome.FAILED, "payload_rejected")
    assert fake.requests == [] and fake.urls == []
    detail = rows(observer, "delivery_attempts")[0]["detail"]
    assert detail["reason"] == ("typographic_quote" if depth <= MAX_ESCAPE_LAYERS
                                else ENCODING_BUDGET_EXHAUSTED)
    for fragment in FRAGMENTS:
        assert fragment not in json.dumps(detail) and fragment not in stream.getvalue()
    assert reports(observer) == before
    clean(observer)


BS = chr(92)  # built, never typed: tools that write this file decode backslash-u escapes
ENC = "QA11_HEAD QA11_MID QA11_TAIL"
R02 = {
    "unicode_name": f'{BS}u0070assword="{ENC}"',
    "html_name": f'&#112;assword="{ENC}"',
    "html_quotes": f"password=&quot;{ENC}&quot;",
    "unicode_quotes": f"password={BS}u0022{ENC}{BS}u0022",
    # the quoted-value boundary: punctuation opening a quoted value is content
    "semicolon_prefix": f'{BS}u0070assword=";{ENC}"',
    "comma_prefix": f'{BS}u0070assword=",{ENC}"',
    "brace_prefix": f'{BS}u0070assword="}}{ENC}"',
    "bracket_prefix": f'{BS}u0070assword="]{ENC}"',
}


@pytest.mark.parametrize("case", sorted(R02))
@pytest.mark.parametrize("where", ["value", "key", "final_chunk"])
def test_encoded_ordinary_credentials_never_leave(engine, observer, pg_session, monkeypatch,
                                                   case, where):
    value = R02[case]
    filters = {"note": value} if where == "value" else {value: "public"} if where == "key" else None
    report_id = make_report(pg_session, filters)  # the Phase 5 path: aggregate, build, persist
    before = reports(observer)
    if where == "final_chunk":
        import app.reporting.delivery as delivery_module
        monkeypatch.setattr(delivery_module, "adapt", lambda message: (value,))
    fake = FakeTelegram()
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        result = deliver(engine, report_id, config(fake))
    finally:
        configure_logging(Settings(_env_file=None), force=True)
    assert (result.outcome, result.error_class) == (DeliveryOutcome.FAILED, "payload_rejected")
    assert fake.requests == [] and fake.urls == []
    detail = rows(observer, "delivery_attempts")[0]["detail"]
    assert detail["reason"] == ENCODED_CREDENTIAL_UNVERIFIED
    for fragment in FRAGMENTS:
        assert fragment not in json.dumps(detail) and fragment not in stream.getvalue()
    assert reports(observer) == before
    clean(observer)


@pytest.mark.parametrize("where", ["value", "key"])
def test_the_unencoded_control_is_delivered_masked(engine, observer, pg_session, where):
    value = f'password="{ENC}"'
    report_id = make_report(pg_session, {"note": value} if where == "value" else {value: "p"})
    fake = FakeTelegram()
    assert deliver(engine, report_id, config(fake)).outcome is DeliveryOutcome.CONFIRMED_SUCCESS
    sent = "".join(fake.texts())
    assert not any(fragment in sent for fragment in FRAGMENTS)
    clean(observer)


def test_benign_text_encoded_past_the_budget_is_refused_not_sent(engine, observer, pg_session):
    report_id = make_report(pg_session, {"note": "&" + "amp;" * 20 + "lt; public tag"})
    fake = FakeTelegram()
    result = deliver(engine, report_id, config(fake))
    assert (result.outcome, result.error_class) == (DeliveryOutcome.FAILED, "payload_rejected")
    assert fake.requests == []
    assert rows(observer, "delivery_attempts")[0]["detail"]["reason"] == ENCODING_BUDGET_EXHAUSTED
    clean(observer)


@pytest.mark.parametrize("safe", [
    "https://example.invalid:443/path",
    "https://example.invalid:8443/path@dataset",
    '{"url":"https://example.invalid:443/path","citation":"c-safe@dataset"}',
    "https://[2001:db8::1]:8443/path@dataset",
    "https://a.invalid:443/p@x https://b.invalid:8443/q@y,https://c.invalid/r@z",
    "c-safe@dataset",
])
def test_a_phase5_report_with_public_urls_is_delivered(engine, observer, pg_session, safe):
    report_id = make_report(pg_session, {"public_citation": safe})
    before = reports(observer)
    fake = FakeTelegram()
    result = deliver(engine, report_id, config(fake))
    assert result.outcome is DeliveryOutcome.CONFIRMED_SUCCESS, result
    assert safe in reassemble(fake.texts()) and reports(observer) == before
    clean(observer)


def test_ordinary_url_userinfo_is_delivered_masked(engine, observer, pg_session):
    report_id = make_report(pg_session, {"source": "https://qa:QA11_HEAD@example.invalid/x"})
    fake = FakeTelegram()
    assert deliver(engine, report_id, config(fake)).outcome is DeliveryOutcome.CONFIRMED_SUCCESS
    assert "QA11_HEAD" not in "".join(fake.texts()) and "example.invalid/x" in fake.texts()[0]
    clean(observer)


@pytest.mark.parametrize("shift", [-1, 0, 1])
def test_literal_ellipses_at_a_real_part_boundary_survive_exactly(engine, observer, pg_session,
                                                                  shift):
    # Room for a part body when the report splits into single-digit parts:
    # a 36-character report_id, a 64-character hash and a canonical UTC as_of.
    as_of = AS_OF.astimezone(UTC).isoformat()
    room = 4096 - len(f"Atlas AI report part 2/2\nreport_id: {'r' * 36}\n"
                      f"report_hash: {'h' * 64}\nas_of: {as_of}\n\n")
    filters = {"a": "x" * (room - 5 + shift) + CUT, CUT + "z": "public citation"}
    report_id = make_report(pg_session, filters)
    fake = FakeTelegram()
    assert deliver(engine, report_id, config(fake)).outcome is DeliveryOutcome.CONFIRMED_SUCCESS
    with sessionmaker(engine)() as s:
        formatted = format_report(s.query(AnalysisReport).filter_by(report_id=report_id).one())
    assert CUT + "\n" + CUT + "z: public citation" in formatted.text
    assert len(fake.texts()) >= 2 and reassemble(fake.texts()) == formatted.text
    clean(observer)


def test_an_unverifiable_report_is_not_sent(engine, observer, pg_session):
    report_id = make_report(pg_session)
    with sessionmaker(engine)() as s:
        good = s.query(AnalysisReport).filter_by(report_id=report_id).one()
        forged = AnalysisReport(
            report_id=str(uuid.uuid4()), report_kind=good.report_kind,
            schema_version=good.schema_version, as_of=good.as_of, filters=good.filters,
            comparability_key=good.comparability_key, payload=good.payload,
            report_hash="0" * 64, aggregator_version=good.aggregator_version, simulated=True)
        s.add(forged)
        s.commit()
        forged_id = forged.report_id
    fake = FakeTelegram()
    result = deliver(engine, forged_id, config(fake))
    assert (result.outcome, result.error_class) == (DeliveryOutcome.FAILED, "payload_rejected")
    assert fake.requests == []
    assert rows(observer, "delivery_attempts")[0]["detail"]["reason"] == "unverified_report"


def test_an_oversized_report_is_refused_not_truncated(engine, observer, pg_session):
    filters = {f"k{i:05d}": "o" * 120 for i in range(1_600)}
    report_id = make_report(pg_session, filters)
    fake = FakeTelegram()
    result = deliver(engine, report_id, config(fake))
    assert (result.outcome, result.error_class) == (DeliveryOutcome.FAILED, "payload_rejected")
    assert fake.requests == []
    assert rows(observer, "delivery_attempts")[0]["detail"]["reason"] == "oversized"


def test_a_missing_report_writes_nothing(engine, observer):
    result = deliver(engine, str(uuid.uuid4()), config(FakeTelegram()))
    assert result.outcome is DeliveryOutcome.REPORT_NOT_FOUND
    assert rows(observer, "deliveries") == [] and rows(observer, "delivery_attempts") == []


# --- concurrency and crash safety --------------------------------------------------------------

def test_concurrent_senders_of_one_delivery_send_once(engine, observer, pg_session):
    report_id = make_report(pg_session)
    gate = threading.Event()
    first_fake, second_fake = FakeTelegram(block=gate), FakeTelegram()
    results = {}
    worker = threading.Thread(
        target=lambda: results.setdefault("first", deliver(engine, report_id, config(first_fake))))
    worker.start()
    try:
        assert first_fake.entered.wait(30)
        # While the first sender is inside the transport: no open transaction.
        with observer.connect() as c:
            assert c.scalar(text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                "AND backend_type='client backend' AND pid<>pg_backend_pid() "
                "AND xact_start IS NOT NULL")) == 0
        results["second"] = deliver(engine, report_id, config(second_fake))
    finally:
        gate.set()
        worker.join(60)
    assert results["second"].outcome is DeliveryOutcome.NOT_RUN and second_fake.requests == []
    assert results["first"].outcome is DeliveryOutcome.CONFIRMED_SUCCESS
    assert len(rows(observer, "deliveries")) == 1 and len(rows(observer, "delivery_attempts")) == 1
    clean(observer)


def test_two_recipients_are_two_logical_deliveries(engine, observer, pg_session):
    report_id = make_report(pg_session)
    fake = FakeTelegram()
    assert deliver(engine, report_id, config(fake), recipient="ops").outcome.value == (
        "confirmed_success")
    assert deliver(engine, report_id, config(fake), recipient="desk").outcome.value == (
        "confirmed_success")
    assert len({d["recipient_key"] for d in rows(observer, "deliveries")}) == 2
    assert [r["chat_id"] for r in fake.requests][:1] == [DESTINATION]


def test_a_sender_killed_mid_send_leaves_unknown_and_is_never_resent(engine, observer,
                                                                   pg_session):
    report_id = make_report(pg_session)
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=blocking_send_in_child, args=(database_url(), report_id, child))
    process.start()
    try:
        assert parent.poll(60), "child never reached the transport"
        lock_pid = parent.recv()["lock_pid"]
        assert rows(observer, "delivery_attempts")[0]["status"] == "RUNNING"
        process.kill()
        process.join(20)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with observer.connect() as c:
                if not c.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:p"),
                                {"p": lock_pid}):
                    break
            time.sleep(0.05)
        fake = FakeTelegram()
        result = deliver(engine, report_id, config(fake, max_attempts=5))
        assert result.outcome is DeliveryOutcome.UNKNOWN_NOT_RESENT and fake.requests == []
        [attempt] = rows(observer, "delivery_attempts")
        assert (attempt["status"], attempt["error_class"]) == ("UNKNOWN", "interrupted")
        clean(observer)
    finally:
        if process.is_alive():
            process.kill()
        process.join(20)
        parent.close()
        child.close()


# --- security ------------------------------------------------------------------------------------

def test_logs_carry_no_token_destination_or_report_text(engine, observer, pg_session):
    report_id = make_report(pg_session)
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        deliver(engine, report_id, config(FakeTelegram()))
        deliver(engine, report_id, config(FakeTelegram(["read_timeout"])), recipient="desk")
        deliver(engine, report_id, config(FakeTelegram()), recipient="stranger")
    finally:
        configure_logging(Settings(_env_file=None), force=True)
    out = stream.getvalue()
    for forbidden in (TOKEN, DESTINATION, "@qa_step11_desk", "Atlas AI research report",
                      "report_hash: "):
        assert forbidden not in out, forbidden
    events = [json.loads(line) for line in out.splitlines()]
    closed = [e for e in events if e.get("event") == "delivery.attempt_closed"]
    assert len(closed) == 3 and all(len(e["recipient_key"]) == 64 for e in closed)
    details = json.dumps([a["detail"] for a in rows(observer, "delivery_attempts")])
    assert TOKEN not in details and DESTINATION not in details
