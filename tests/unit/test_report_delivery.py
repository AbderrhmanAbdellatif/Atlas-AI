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
    JOINT,
    MAX_PARTS,
    TELEGRAM_TEXT_LIMIT,
    OversizedMessage,
    adapt,
    reassemble,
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
    """Strip headers and undo slice markers, independently of :func:`reassemble`."""
    bodies = [part.split("\n", HEADER_LINES)[HEADER_LINES] for part in parts]
    return "\n".join(bodies).replace(CUT + "\n" + CUT, "")


# --- channel adaptation (S15.1: the adapter's job) -------------------------------------

@pytest.mark.parametrize("name", sorted(all_cases()))
def test_real_reports_adapt_losslessly_within_the_limit(name):
    message = format_report(row(all_cases()[name]))
    parts = adapt(message)
    assert parts == adapt(message)  # deterministic
    assert all(units(part) <= TELEGRAM_TEXT_LIMIT for part in parts)
    assert body_of(parts) == reassemble(parts) == message.text  # final newline included
    for index, part in enumerate(parts, start=1):
        head = part.split("\n")[:4]
        assert head == [f"Atlas AI report part {index}/{len(parts)}",
                        f"report_id: {message.report_id}", f"report_hash: {message.report_hash}",
                        f"as_of: {message.as_of}"]


def test_the_long_real_ranking_needs_more_than_one_ordered_part():
    message = format_report(row(load("selection_ranking")))
    parts = adapt(message)
    assert len(parts) >= 2
    assert body_of(parts) == message.text


@pytest.mark.parametrize("limit", [300, 1000, TELEGRAM_TEXT_LIMIT])
def test_over_long_lines_are_sliced_marked_and_never_dropped(limit):
    long_line = "evidence-" + "x" * 9000 + "-end"
    text = f"first line\n{long_line}\nlast line\n"
    parts = adapt(message_of(text), limit=limit, max_parts=100)
    assert all(units(part) <= limit for part in parts)
    assert body_of(parts) == text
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


# --- P6S11-02: splitting is exactly reversible and injective ------------------------------

def room_of(message, total=1):
    """Body units a part has, for a header numbering ``total`` parts."""
    head = (f"Atlas AI report part {total}/{total}\nreport_id: {message.report_id}\n"
            f"report_hash: {message.report_hash}\nas_of: {message.as_of}\n\n")
    return TELEGRAM_TEXT_LIMIT - units(head)


@pytest.mark.parametrize("text", [
    "", "\n", "a\n", "a\n\n", "a\n\n\n\n", "\n\na", "last line with no newline",
    CUT, CUT + "\n", "\n" + CUT, JOINT, JOINT + "\n", CUT + JOINT + "\n" + CUT,
    "…\n…\n…\n…", "……\n……", "x…\n…y\n", "\U0001F600" * 3000 + "\n\n",
], ids=lambda text: repr(text)[:40])
def test_edge_texts_reassemble_exactly(text):
    parts = adapt(message_of(text))
    assert reassemble(parts) == body_of(parts) == text


def test_random_texts_reassemble_exactly_at_every_split():
    import random
    rng = random.Random(20260928)
    alphabet = [CUT, "\n", "a", "\U0001F600", JOINT, "\n\n", "é"]
    message = message_of("")
    for _ in range(3_000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
        limit = TELEGRAM_TEXT_LIMIT - room_of(message, 100) + rng.randint(4, 14)
        parts = adapt(message_of(text), limit=limit, max_parts=10**6)
        assert all(units(part) <= limit for part in parts)
        assert reassemble(parts) == body_of(parts) == text


def test_distinct_texts_never_share_a_split():
    # The reviewer's collision: a long line, and the text its cut parts spell.
    long = message_of("a" * 5000)
    parts = adapt(long)
    spelled = message_of("\n".join(part.split("\n", HEADER_LINES)[HEADER_LINES]
                                   for part in parts))
    assert spelled.text != long.text
    assert adapt(spelled) != parts and reassemble(adapt(spelled)) == spelled.text


@pytest.mark.parametrize("extra", [0, 1])
def test_4096_and_4097_boundaries(extra):
    message = message_of("")
    message.text = "x" * (room_of(message) + extra)
    parts = adapt(message)
    assert len(parts) == 1 + extra and all(units(part) <= TELEGRAM_TEXT_LIMIT for part in parts)
    if not extra:
        assert units(parts[0]) == TELEGRAM_TEXT_LIMIT
    assert reassemble(parts) == message.text


@pytest.mark.parametrize("shift", range(-3, 4))
def test_a_literal_ellipsis_exactly_at_a_split_point(shift):
    message = message_of("")
    room = room_of(message, 2)
    # A long line whose literal "…" lands on, just before or just after a cut.
    message.text = "y" * (room - 2 + shift) + CUT + "z" * 50 + "\n" + CUT + "tail\n"
    parts = adapt(message)
    assert len(parts) >= 2 and reassemble(parts) == message.text


def test_literal_ellipses_on_an_actual_part_boundary():
    message = message_of("")
    room = room_of(message, 2)
    message.text = "a: " + "x" * (room - 4) + CUT + "\n" + CUT + "z: public citation\n"
    parts = adapt(message)
    assert len(parts) >= 2 and reassemble(parts) == message.text


def test_every_part_starts_with_its_header_and_the_split_is_deterministic():
    text = ("\U0001F600" * 2500 + "\n") * 3 + CUT * 10 + "\n\n"
    first, second = adapt(message_of(text)), adapt(message_of(text))
    assert first == second
    for index, part in enumerate(first, start=1):
        assert part.startswith(f"Atlas AI report part {index}/{len(first)}\n")
        part.encode("utf-16-le")  # no lone surrogate: a pair is never split
    assert reassemble(first) == text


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
    # P6S11-01: encoded and typographic forms whose syntax the formatter destroys.
    "json_escaped_arrow": json.dumps(f'"password" => "{H} {M}"'),
    "right_double_curly": f"password=”{H} {M}”",
    "right_single_curly": f"password=’{H} {M}’",
    "guillemets": f"secret: «{H} {M}»",
    "low9_quote": f"token=„{H} {M}“",
    "fullwidth_quote": f"password=＂{H} {M}＂",
    "unicode_escaped_curly": json.dumps(f"password=”{H} {M}”", ensure_ascii=True),
    "double_json_curly": json.dumps(json.dumps(f"password=“{H} {M}”")),
    "html_entity_arrow": f"&quot;password&quot; =&gt; &quot;{H} {M}&quot;",
    "curly_quoted_name": f'“password”: "{H} {M}"',
    "unopened_name_quote": f'password": "{H} {M}"',
    "escaped_authorization": json.dumps(f"Authorization: Token {H}"),
    "url_slash_password_ipv6": f"https://qa:{H}/{M}@[2001:db8::1]:8443/x",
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
    '"password": "two words"', "'secret': 'x y'", '\\"password\\": \\"x y\\"',
    "Tokens identify words; password policies are documented.",
])
def test_the_gate_does_not_flag_ordinary_or_already_masked_text(safe):
    assert residual_credential(safe) is None


# --- P6S11-03: a URL's port and path are not its password ---------------------------------

@pytest.mark.parametrize("safe", [
    "https://example.invalid:443/path",
    "https://example.invalid:8443/path@dataset",
    '{"url":"https://example.invalid:443/path","citation":"c-safe@dataset"}',
    '{\\"url\\":\\"https://example.invalid:443/p\\",\\"citation\\":\\"c@d\\"}',
    "https://example.invalid:443/path, c-safe@dataset",
    "citation c-safe@dataset",
    "https://[2001:db8::1]:8443/path@dataset",
    "https://[::1]/a@b",
    "https://a.invalid:443/p@x https://b.invalid:8443/q@y,https://c.invalid/r@z",
    "https://example.invalid:/path@x",
    "https://example.invalid/path?q=c-safe@dataset#frag@x",
    "https://qa:userinfo-password@example.invalid/x",  # ordinary userinfo: formatter masks it
])
def test_public_urls_and_adjacent_citations_pass_the_gate(safe):
    assert residual_credential(safe) is None


@pytest.mark.parametrize("credential", [
    f"https://qa:{H}/{M}@example.invalid/x",
    f"https://qa:{H}/{M}@example.invalid:8443/x",
    f"see https://a.invalid:443/p@x and https://qa:{H}/{M}@host/y",
    f"https://qa:99999/{M}@host/x",  # not a port: out of range
])
def test_a_url_password_with_a_raw_slash_is_refused(credential):
    assert residual_credential(credential) == "url_password_slash"


# --- P6S11-R01: decoding reaches a fixed point or the string is refused ---------------------

LAYERS = outbound.MAX_ESCAPE_LAYERS
EXHAUSTED = outbound.ENCODING_BUDGET_EXHAUSTED


def html_layers(depth):
    """A right double quote spelled as an HTML entity ``depth`` times over."""
    return "&" + "amp;" * (depth - 1) + "rdquo;"


@pytest.mark.parametrize("depth", [1, 2, LAYERS - 1, LAYERS, LAYERS + 1, LAYERS + 2, 16, 32, 64])
def test_an_encoded_credential_is_refused_at_every_depth(depth):
    quote = html_layers(depth)
    code = residual_credential(f"password={quote}{H} {M}{quote}")
    # Within the budget the shape itself is found; beyond it inspection is incomplete.
    assert code == ("typographic_quote" if depth <= LAYERS else EXHAUSTED)


@pytest.mark.parametrize("depth", [1, LAYERS, LAYERS + 1, 16, 32, 64])
def test_benign_text_encoded_beyond_the_budget_is_refused_not_passed(depth):
    benign = "note " + "&" + "amp;" * (depth - 1) + "lt; public tag"
    assert residual_credential(benign) == (None if depth <= LAYERS else EXHAUSTED)


@pytest.mark.parametrize("where", ["value", "key", "report_id"])
def test_an_exhausted_budget_refuses_the_row_on_every_surface(where):
    quote = html_layers(LAYERS + 1)
    value = f"password={quote}{H}{quote}"
    payload = {"filters": {"k": value} if where == "value" else {value: "v"}}
    fields = dict(report_id="r", report_kind="provenance", report_hash=report_hash(payload),
                  payload=payload)
    if where == "report_id":
        fields.update(report_id=value, payload={"filters": {}})
    assert scan_row(SimpleNamespace(**fields)) == EXHAUSTED


def test_mixed_encodings_of_a_credential_never_pass():
    import html
    import random
    encoders = [lambda s: html.escape(s, quote=False), lambda s: json.dumps(s)[1:-1],
                lambda s: json.dumps(s, ensure_ascii=True)[1:-1], html.escape]
    credentials = [f"password=”{H} {M}”", f'"password" => "{H} {M}"',
                   f"Authorization: Token {H}", f"password=«{H} {M}»"]
    rng = random.Random(20260929)
    for _ in range(1_000):
        value = rng.choice(credentials)
        for _ in range(rng.randint(0, 12)):
            value = rng.choice(encoders)(value)
        assert residual_credential(value) is not None


def test_the_work_budgets_fail_closed():
    long = "x" * (outbound.MAX_DECODE_WORK + 1)
    assert residual_credential(long) == EXHAUSTED  # a single string over its budget
    budget = outbound._Budget(limit=10)
    assert residual_credential("public text, fifteen+", budget) == EXHAUSTED  # row budget
    assert residual_credential("plain text") is None  # a fixed point on the first layer


# --- P6S11-R02: a credential found only after decoding needs positive proof ------------------

BS = chr(92)  # built, never typed: tools that write this file decode backslash-u escapes
UNVERIFIED = outbound.ENCODED_CREDENTIAL_UNVERIFIED
ENC = "ENC_HEAD ENC_MID ENC_TAIL"


def u_escape(ch):
    return f"{BS}u{ord(ch):04x}"


ENCODE_CHAR = {
    "unicode": u_escape,
    "json_unicode": lambda ch: BS + u_escape(ch),  # a doubled backslash: JSON inside JSON
    "html_decimal": lambda ch: f"&#{ord(ch)};",
    "html_hex": lambda ch: f"&#x{ord(ch):x};",
    "html_double": lambda ch: f"&amp;#{ord(ch)};",
}
ASTRA_R02 = [u_escape("p") + f'assword="{ENC}"', f'&#112;assword="{ENC}"',
             f"password=&quot;{ENC}&quot;", "password=" + u_escape('"') + ENC + u_escape('"')]


@pytest.mark.parametrize("value", ASTRA_R02, ids=["unicode-name", "html-name", "html-quotes",
                                                   "unicode-quotes"])
def test_astra_encoded_ordinary_credentials_are_refused_raw_and_final(value):
    assert residual_credential(value) == UNVERIFIED
    assert outbound.outbound_credential(value) == UNVERIFIED


def test_the_unencoded_control_is_still_masked_and_delivered():
    from app.reporting.formatter import display_text
    control = f'password="{ENC}"'
    assert residual_credential(control) is None
    assert display_text(control) == 'password="***"'
    assert outbound.outbound_credential(display_text(control)) is None


@pytest.mark.parametrize("name", ["password", "token", "api_key", "authorization", "secret",
                                  "credential", "passwd", "dsn"])
@pytest.mark.parametrize("encoding", sorted(ENCODE_CHAR))
@pytest.mark.parametrize("where", ["first", "middle", "last", "all"])
def test_an_encoded_sensitive_name_cannot_hide_a_credential(name, encoding, where):
    chosen = {"first": {0}, "middle": {len(name) // 2}, "last": {len(name) - 1},
              "all": set(range(len(name)))}[where]
    encoded = "".join(ENCODE_CHAR[encoding](ch) if i in chosen else ch
                      for i, ch in enumerate(name))
    for tail in (f'="{ENC}"', f": '{ENC}'", "=" + ENC.replace(" ", "_")):
        value = encoded + tail
        assert residual_credential(value) is not None, value
        assert outbound.outbound_credential(value) is not None, value


def test_an_html_named_entity_inside_a_name_cannot_hide_a_credential():
    assert residual_credential(f'api&lowbar;key="{ENC}"') == UNVERIFIED


QUOTE_ENCODINGS = {'"': [u_escape('"'), "&quot;", "&#34;", "&#x22;"],
                   "'": [u_escape("'"), "&#39;", "&apos;"],
                   "”": [u_escape("”"), "&rdquo;", "&#8221;"],
                   "“": [u_escape("“"), "&ldquo;"]}


@pytest.mark.parametrize("quote,encoded", [(q, e) for q, es in QUOTE_ENCODINGS.items()
                                           for e in es])
@pytest.mark.parametrize("which", ["open", "close", "both"])
def test_encoded_delimiters_never_let_a_fragment_out(quote, encoded, which):
    from app.reporting.formatter import display_text
    opening = encoded if which in ("open", "both") else quote
    closing = encoded if which in ("close", "both") else quote
    value = "password=" + opening + ENC + closing
    code = residual_credential(value)
    # Refused, or the formatter's actual rendering provably holds no fragment.
    assert code is not None or not any(p in display_text(value) for p in ENC.split())


@pytest.mark.parametrize("value", [
    "&#112;assword=" + u_escape('"') + ENC + u_escape('"'),        # HTML name, unicode quote
    u_escape("p") + f"assword=&quot;{ENC}&quot;",                   # unicode name, HTML quote
    f"&amp;#112;assword=&amp;quot;{ENC}&amp;quot;",                 # two HTML layers
    json.dumps(f'&#112;assword="{ENC}"'),                           # JSON around HTML
    u_escape("p") + "a&#115;sword=&#34;" + ENC + u_escape('"'),     # mixed inside one name
    json.dumps(json.dumps(u_escape("p") + f'assword="{ENC}"')),     # two JSON layers
    u_escape("p") + f'assword="{ENC}"',                             # encoded name, raw quotes
])
def test_mixed_name_and_delimiter_encodings_are_refused(value):
    assert residual_credential(value) is not None


@pytest.mark.parametrize("where", ["value", "key", "report_id"])
def test_an_encoded_ordinary_credential_refuses_the_row_on_every_surface(where):
    value = f'&#112;assword="{ENC}"'
    payload = {"filters": {"k": value} if where == "value" else {value: "v"}}
    fields = dict(report_id="r", report_kind="provenance", report_hash=report_hash(payload),
                  payload=payload)
    if where == "report_id":
        fields.update(report_id=value, payload={"filters": {}})
    assert scan_row(SimpleNamespace(**fields)) == UNVERIFIED


@pytest.mark.parametrize("safe", [
    'a &amp; b password="x y"', '&#112;assword="***"', "password=, next",
    BS + '"password' + BS + '": ' + BS + '"x y' + BS + '"', "Authorization: Bearer abc",
])
def test_masked_or_empty_credentials_still_pass(safe):
    assert residual_credential(safe) is None


# --- P6S11-R02 quoted-value boundary: the whole value must be the mask ----------------------

BOUNDARY = [";", ",", "}", "]", " ", "\t", ":", "@", "/", BS, "(", "[", "{", "***"]


@pytest.mark.parametrize("prefix", BOUNDARY + [";;", ",,"], ids=repr)
def test_quoted_punctuation_is_content_not_an_end(prefix):
    from app.reporting.formatter import display_text
    encoded = u_escape("p") + f'assword="{prefix}{ENC}"'
    assert residual_credential(encoded) == UNVERIFIED
    assert outbound.outbound_credential(encoded) == UNVERIFIED
    plain = f'password="{prefix}{ENC}"'  # the formatter masks the whole quoted value
    assert display_text(plain) == 'password="***"' and residual_credential(plain) is None
    assert outbound.outbound_credential(plain) == UNVERIFIED  # as sent, it is a secret


@pytest.mark.parametrize("inner", ["abc;def", "abc,def", "abc}def", "abc]def", "abc;", ";;;x",
                                   "a b", "x:y", "u@h"])
def test_punctuation_inside_or_at_the_end_of_a_quoted_value(inner):
    assert residual_credential(u_escape("p") + f'assword="{inner}"') == UNVERIFIED


@pytest.mark.parametrize("value", [
    'password="abc' + BS + '"def ENC_TAIL"',
    "password='abc" + BS + "'def ENC_TAIL'",
    "password=" + BS + '"abc' + BS * 3 + '"def ENC_TAIL' + BS + '"',
    u_escape("p") + 'assword="abc' + BS + '"def ENC_TAIL"',
    "&#112;assword=&quot;abc" + BS + "&quot;def ENC_TAIL&quot;",
])
def test_an_escaped_quote_never_closes_the_value(value):
    from app.reporting.formatter import display_text
    # Either refused, or the formatter's rendering provably holds nothing after it.
    assert residual_credential(value) is not None or "ENC_TAIL" not in display_text(value)


@pytest.mark.parametrize("text", ['password="***SECRET"', 'password="*** SECRET"',
                                  'password="SECRET***"', 'password="***;"', 'password="***,"',
                                  'password="***}"', 'password="***]"', "password=***SECRET",
                                  'password="unclosed ENC_TAIL'])
def test_the_mask_proof_is_exact_not_a_prefix(text):
    assert outbound.outbound_credential(text) == UNVERIFIED


@pytest.mark.parametrize("text", ['password="***"', "password=***", 'password=""', "password=, x",
                                  BS + '"password' + BS + '": ' + BS + '"***' + BS + '"',
                                  '"api_secret: ***' + BS + 'nlabel: ' + BS + '"x' + BS + '""'])
def test_exactly_masked_or_empty_values_pass(text):
    assert outbound.outbound_credential(text) is None


def test_formatter_masks_ordinary_userinfo_so_it_needs_no_refusal():
    from app.reporting.formatter import display_text
    assert H not in display_text(f"https://qa:{H}@example.invalid/x")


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
