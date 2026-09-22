"""Process entry point.

    python -m app.main            # run the API with graceful shutdown
    uvicorn app.main:app          # equivalent, uvicorn-managed
"""

from __future__ import annotations

import uvicorn

from app.api.app import create_app
from app.config import get_settings

app = create_app()


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.debug,
        log_config=None,  # logging is configured by app.observability
        timeout_graceful_shutdown=20,
    )


if __name__ == "__main__":
    run()
