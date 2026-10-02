"""Alembic environment.

Reads the connection URL from application settings (environment) rather than
alembic.ini, so no credentials are ever committed.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.config import get_settings
from app.database import models  # noqa: F401 - imported so metadata is populated
from app.database.base import Base

config = context.config

if config.config_file_name is not None:
    # disable_existing_loggers defaults to True, which silences every logger
    # already created in the process - including the whole application's.
    # A deploy that runs migrations and then serves in one process would lose
    # all of its logging, and therefore its audit trail, without any error.
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _database_url() -> str:
    """The URL these migrations run against.

    A URL supplied by the caller (tests, or a programmatic ``Config``) wins;
    otherwise fall back to the application settings. Overwriting it
    unconditionally would silently point a test run at the real database.

    The value never passes through ConfigParser: Alembic's config is an INI
    file, so a percent sign in a URL-encoded password (``fake%40pw``) is read
    as interpolation syntax and blows up with the whole DSN in the message
    (QA-006). It is handed to SQLAlchemy directly instead.
    """
    caller_url = config.get_main_option("sqlalchemy.url", None)
    if caller_url:
        return caller_url
    try:
        return get_settings().database_url
    except Exception as exc:  # pragma: no cover - configuration failure path
        # Never echo the offending value; the settings layer already redacts.
        raise RuntimeError(
            f"could not resolve the database URL from settings: {type(exc).__name__}"
        ) from None


DATABASE_URL = _database_url()

target_metadata = Base.metadata


def render_item(type_: str, obj: object, autogen_context: object) -> str | bool:
    """Render the custom UtcDateTime as plain sa.DateTime(timezone=True).

    Keeps migrations free of application imports: a migration must keep
    working even if the model layer is later refactored.
    """
    if type_ == "type" and type(obj).__name__ == "UtcDateTime":
        return "sa.DateTime(timezone=True)"
    if type_ == "type" and type(obj).__name__ == "SignedExactDecimal":
        # Same reasoning as ExactDecimal below, with the wider text column
        # its offset encoding needs on SQLite (21 integer digits + point +
        # 18 fractional). Checked before ExactDecimal because it is a
        # subclass of it.
        return (
            "sa.Numeric(precision=38, scale=18)"
            '.with_variant(sa.String(40), "sqlite")'
        )
    if type_ == "type" and type(obj).__name__ == "ExactDecimal":
        # Must mirror ExactDecimal.load_dialect_impl exactly. Rendering a
        # bare Numeric would give the SQLite column NUMERIC affinity, and
        # SQLite would then coerce the zero-padded decimal strings back into
        # floats - silently undoing the whole point of the type.
        return (
            'sa.Numeric(precision=38, scale=18)'
            '.with_variant(sa.String(39), "sqlite")'
        )
    return False


def run_migrations_offline() -> None:
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        render_item=render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # create_engine, not engine_from_config: the latter reads the URL back
    # through ConfigParser interpolation (see _database_url).
    #
    # A bounded connect timeout matters here: migrations run at container
    # startup, and an unreachable database must fail the deploy in seconds
    # rather than hanging the driver's default retry sequence for minutes.
    connect_args: dict[str, object] = {}
    if not DATABASE_URL.startswith("sqlite") and "connect_timeout" not in DATABASE_URL:
        connect_args["connect_timeout"] = 10
    connectable = create_engine(
        DATABASE_URL, poolclass=pool.NullPool, connect_args=connect_args
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_item=render_item,
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
