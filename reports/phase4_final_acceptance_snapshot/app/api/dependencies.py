"""Request-scoped dependencies.

The application has exactly one source of settings: the `Settings` instance
the factory was built with, stored on `app.state`. Routes must read it from
there rather than calling the process-global `get_settings()`, otherwise an
app built with explicit settings serves a different configuration than it was
given - which is what QA-003 found, and what the original test suite hid by
monkeypatching the module-level accessor.
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database.session import session_scope


def settings_from_request(request: Request) -> Settings:
    """Return the settings this application instance was constructed with."""
    settings = getattr(request.app.state, "settings", None)
    if settings is None:  # pragma: no cover - only if create_app is bypassed
        return get_settings()
    return settings


def get_db(settings: Settings = Depends(settings_from_request)) -> Iterator[Session]:
    """Request-scoped session on the database *this* application configures.

    Previously a process-global session factory, which meant a second
    application in the same process wrote to the first one's database (F-03).
    """
    with session_scope(settings) as session:
        yield session
