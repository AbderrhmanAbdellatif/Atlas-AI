"""Engine/session management for the research database.

The engine is created lazily so that importing the app (e.g. in unit tests)
never opens a socket. ``dispose_engine`` is called on shutdown so the pool is
released cleanly.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.observability import get_logger

logger = get_logger(__name__)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _engine_kwargs(settings: Settings) -> dict[str, object]:
    kwargs: dict[str, object] = {
        "echo": settings.database_echo,
        "future": True,
        "pool_pre_ping": True,  # survive a Postgres restart without app restart
    }
    # SQLite (test/local fallback) has no server-side pool to size.
    if not settings.database_url.startswith("sqlite"):
        kwargs["pool_size"] = settings.database_pool_size
        kwargs["pool_timeout"] = settings.database_pool_timeout_seconds
        # A connect timeout spelled out in the DSN is the operator's explicit
        # choice and must win; connect_args would otherwise silently override
        # it, since SQLAlchemy applies them after the URL query.
        if "connect_timeout" not in settings.database_url:
            kwargs["connect_args"] = {"connect_timeout": settings.database_connect_timeout_seconds}
    return kwargs


def get_engine(settings: Settings | None = None) -> Engine:
    """Return the process-wide engine, creating it on first use."""
    global _engine
    if _engine is None:
        settings = settings or get_settings()
        _engine = create_engine(settings.database_url, **_engine_kwargs(settings))
        logger.info("database_engine_created", dialect=_engine.dialect.name)
    return _engine


def get_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(settings), autoflush=False, expire_on_commit=False
        )
    return _session_factory


@contextmanager
def session_scope(settings: Settings | None = None) -> Iterator[Session]:
    """Transactional scope: commit on success, roll back on any exception."""
    session = get_session_factory(settings)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a request-scoped session."""
    with session_scope() as session:
        yield session


def check_database_connection(settings: Settings | None = None) -> tuple[bool, str | None]:
    """Cheap liveness probe. Returns (ok, error_message)."""
    try:
        with get_engine(settings).connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, None
    except Exception as exc:  # noqa: BLE001 - health check must never raise
        logger.warning("database_health_check_failed", error=type(exc).__name__)
        return False, f"{type(exc).__name__}: {exc}"


def dispose_engine() -> None:
    """Release pooled connections (graceful shutdown / test teardown)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
        logger.info("database_engine_disposed")
    _engine = None
    _session_factory = None
