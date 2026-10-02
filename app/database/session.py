"""Engine/session management for the research database.

Engines are created lazily - importing the app (e.g. in unit tests) never
opens a socket - and are **keyed by the configuration that produced them**.

That keying is the whole point. A single process-wide engine meant the first
application to start decided which database every later application talked
to: a second app configured with a different DSN silently inherited the
first one's connection, and its readiness probe reported the *other*
database's health (F-03). Connection pooling is still shared where it should
be - two applications with identical settings reuse one engine and one pool -
but never where the settings differ.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.errors import classify_database_error, error_context
from app.observability import get_logger
from app.redaction import safe_url_summary

logger = get_logger(__name__)

# Keyed by the engine-affecting settings, not just the URL: two apps pointing
# at the same database with different pool sizes are different engines.
EngineKey = tuple[str, bool, int, int, int]

_engines: dict[EngineKey, Engine] = {}
_session_factories: dict[EngineKey, sessionmaker[Session]] = {}


def _engine_key(settings: Settings) -> EngineKey:
    return (
        settings.database_url,
        settings.database_echo,
        settings.database_pool_size,
        settings.database_pool_timeout_seconds,
        settings.database_connect_timeout_seconds,
    )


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
    """Return the engine for these settings, creating it on first use."""
    settings = settings or get_settings()
    key = _engine_key(settings)
    engine = _engines.get(key)
    if engine is None:
        engine = create_engine(settings.database_url, **_engine_kwargs(settings))
        _engines[key] = engine
        logger.info("database_engine_created", **safe_url_summary(settings.database_url))
    return engine


def get_session_factory(settings: Settings | None = None) -> sessionmaker[Session]:
    """Return the session factory bound to these settings' engine."""
    settings = settings or get_settings()
    key = _engine_key(settings)
    factory = _session_factories.get(key)
    if factory is None:
        factory = sessionmaker(
            bind=get_engine(settings), autoflush=False, expire_on_commit=False
        )
        _session_factories[key] = factory
    return factory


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


def check_database_connection(settings: Settings | None = None) -> tuple[bool, str | None]:
    """Cheap liveness probe for one configuration.

    Returns ``(ok, error_code)``. The second element is a stable
    :class:`~app.errors.ErrorCode`, never the driver's exception message: a
    psycopg or SQLAlchemy message embeds the full DSN, so returning it made
    this function a credential source that downstream redaction then had to
    clean up (R-01 root cause).
    """
    try:
        with get_engine(settings).connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, None
    except Exception as exc:  # noqa: BLE001 - health check must never raise
        code = classify_database_error(exc)
        logger.warning("database_health_check_failed", **error_context(exc, code))
        return False, str(code)


def dispose_engine(settings: Settings | None = None) -> None:
    """Release pooled connections.

    With ``settings``, only that configuration's engine is disposed - an
    application shutting down must not close the pool another application in
    the same process is still using. Without, every engine is disposed
    (process shutdown, test teardown).
    """
    if settings is not None:
        key = _engine_key(settings)
        engine = _engines.pop(key, None)
        _session_factories.pop(key, None)
        if engine is not None:
            engine.dispose()
            logger.info("database_engine_disposed", **safe_url_summary(settings.database_url))
        return

    for engine in list(_engines.values()):
        engine.dispose()
    if _engines:
        logger.info("database_engine_disposed", engines=len(_engines))
    _engines.clear()
    _session_factories.clear()


def active_engine_count() -> int:
    """Number of live engines. Used by tests to assert isolation."""
    return len(_engines)
