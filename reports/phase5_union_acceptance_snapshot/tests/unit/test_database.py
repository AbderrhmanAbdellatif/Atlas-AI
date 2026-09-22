"""Database layer: engine lifecycle, session scope, audit model."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

import app.database.session as session_module
from app.config import Settings
from app.database.models import EventSeverity, SystemEvent


def test_engine_is_lazily_created_and_reused(test_settings: Settings) -> None:
    session_module.dispose_engine()
    first = session_module.get_engine(test_settings)
    assert first is session_module.get_engine(test_settings)
    session_module.dispose_engine()


def test_health_check_reports_ok_for_reachable_database(test_settings: Settings) -> None:
    ok, error = session_module.check_database_connection(test_settings)
    assert ok is True
    assert error is None


def test_health_check_reports_error_for_unreachable_database() -> None:
    session_module.dispose_engine()
    broken = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://atlas:atlas@127.0.0.1:1/nonexistent",
    )
    ok, error = session_module.check_database_connection(broken)
    assert ok is False
    assert error
    # The failure must be reported without leaking the password.
    assert "atlas:atlas" not in error
    session_module.dispose_engine()


def test_system_event_roundtrip(db_session: Session) -> None:
    db_session.add(
        SystemEvent(
            component="collector",
            event_type="ohlcv_fetched",
            severity=EventSeverity.INFO,
            message="fetched 100 candles",
            details={"symbol": "BTC/USDT", "candles": 100},
        )
    )
    db_session.flush()

    stored = db_session.execute(select(SystemEvent)).scalar_one()
    assert stored.id is not None
    assert stored.component == "collector"
    assert stored.details == {"symbol": "BTC/USDT", "candles": 100}
    assert stored.occurred_at.tzinfo is not None
    assert stored.created_at is not None


def test_session_scope_rolls_back_on_error(db_engine: None, test_settings: Settings) -> None:
    with pytest.raises(SQLAlchemyError), session_module.session_scope(test_settings) as session:
        session.add(
            SystemEvent(
                component="test",
                event_type="bad_row",
                message=None,  # violates NOT NULL
            )
        )
        session.flush()

    with session_module.session_scope(test_settings) as session:
        assert session.execute(select(SystemEvent)).all() == []


def test_naive_datetimes_are_rejected(db_session: Session) -> None:
    """Every stored timestamp must be UTC-aware; naive input is a bug."""
    from datetime import datetime

    db_session.add(
        SystemEvent(
            occurred_at=datetime(2026, 1, 1, 12, 0, 0),  # naive - no tzinfo
            component="test",
            event_type="naive_timestamp",
            message="should not be stored",
        )
    )
    with pytest.raises(Exception, match="naive datetime rejected"):
        db_session.flush()
    # Leave the session usable for fixture teardown.
    db_session.rollback()


def test_timestamps_come_back_utc_aware(db_session: Session) -> None:
    """A +03:00 input must read back as the same instant, normalised to UTC."""
    from datetime import datetime, timedelta, timezone

    istanbul = timezone(timedelta(hours=3))
    original = datetime(2026, 1, 1, 15, 0, 0, tzinfo=istanbul)

    db_session.add(
        SystemEvent(
            occurred_at=original,
            component="test",
            event_type="offset_timestamp",
            message="stored with a +03:00 offset",
        )
    )
    db_session.flush()
    db_session.expire_all()

    stored = db_session.execute(select(SystemEvent)).scalar_one()
    assert stored.occurred_at.tzinfo is not None
    assert stored.occurred_at.utcoffset() == timedelta(0)
    assert stored.occurred_at == original
    assert stored.occurred_at.hour == 12  # 15:00+03:00 == 12:00Z
