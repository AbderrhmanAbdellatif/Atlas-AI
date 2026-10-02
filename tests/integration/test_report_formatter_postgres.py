"""Step 10 on real PostgreSQL: format a persisted Phase 5 report, read nothing else."""
from __future__ import annotations

import pytest
from sqlalchemy import event, text, update
from sqlalchemy.orm import Session

from app.database.identity import canonical_utc
from app.database.models import OhlcvCandle, ReportKind
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload, persist_report, report_by_id, verify_report
from app.reporting.formatter import format_report
from app.tracking.provenance import resolve_provenance
from tests.phase5_helpers import AS_OF, add_collection_run, pairs_for, research_history

pytestmark = pytest.mark.integration


def persisted_reports(session: Session) -> list[str]:
    history = research_history(session)
    run = add_collection_run(session)
    session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    session.commit()
    aggregate = aggregate_runs(pairs_for(session, history["specification_hash"], "development"))
    chain = resolve_provenance(session, evaluation_id=history["results"][0].evaluation_id)
    ids = []
    for payload in (
        build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF, filters={},
                      aggregates=[aggregate]),
        build_payload(kind=ReportKind.PROVENANCE, as_of=AS_OF, filters={}, provenance=[chain],
                      require_complete_provenance=True),
    ):
        ids.append(persist_report(session, payload).report_id)
    session.commit()
    return ids


def recorder(sink: list):
    def listen(conn, cursor, statement, *args):
        sink.append(statement)
    return listen


def snapshot(connection) -> list:
    return [tuple(r) for r in connection.execute(text(
        "SELECT xmin::text, report_id, report_hash FROM analysis_reports ORDER BY id"))]


def test_a_persisted_report_formats_verified_deterministically_and_read_only(pg_session):
    report_ids = persisted_reports(pg_session)
    engine = pg_session.get_bind()
    with engine.connect() as c:
        before = snapshot(c)

    for report_id in report_ids:
        with Session(engine) as first, Session(engine) as second:
            a = report_by_id(first, report_id)
            b = report_by_id(second, report_id)
            statements = []
            listener = recorder(statements)
            event.listen(engine, "before_cursor_execute", listener)
            try:
                message = format_report(a)
                again = format_report(b)
            finally:
                event.remove(engine, "before_cursor_execute", listener)
            # Formatting issued no SQL at all: it cannot query or write.
            assert statements == []
            assert message == again and message.integrity_verified
            assert message.report_id == report_id and message.report_hash == a.report_hash
            assert message.as_of == canonical_utc(AS_OF)
            assert verify_report(a)

    with engine.connect() as c:
        assert snapshot(c) == before  # Phase 5 rows untouched, incl. xmin


def test_an_expired_row_is_never_lazily_loaded(pg_session):
    [report_id, _] = persisted_reports(pg_session)
    engine = pg_session.get_bind()
    with Session(engine) as session:
        row = report_by_id(session, report_id)
        session.expire(row)  # every attribute now needs a SELECT to read
        statements = []
        listener = recorder(statements)
        event.listen(engine, "before_cursor_execute", listener)
        try:
            message = format_report(row)
        finally:
            event.remove(engine, "before_cursor_execute", listener)
    assert statements == []
    # Nothing loaded means nothing claimed: absent and unverified, not invented.
    assert message.report_id == "not available" and not message.integrity_verified
