"""Request-scoped dependencies.

The application has exactly one source of settings: the `Settings` instance
the factory was built with, stored on `app.state`. Routes must read it from
there rather than calling the process-global `get_settings()`, otherwise an
app built with explicit settings serves a different configuration than it was
given - which is what QA-003 found, and what the original test suite hid by
monkeypatching the module-level accessor.
"""

from __future__ import annotations

from fastapi import Request

from app.config import Settings, get_settings


def settings_from_request(request: Request) -> Settings:
    """Return the settings this application instance was constructed with."""
    settings = getattr(request.app.state, "settings", None)
    if settings is None:  # pragma: no cover - only if create_app is bypassed
        return get_settings()
    return settings
