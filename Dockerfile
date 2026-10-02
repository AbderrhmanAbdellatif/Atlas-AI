# Atlas AI application image (API + scheduler).
# Freqtrade runs in its own container from the official image (Phase 3) so the
# research app and the simulator keep separate dependency trees.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Build-time only; psycopg[binary] needs no compiler, but curl is used by the
# container healthcheck.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# Dependencies are installed from the lock file, not resolved from the
# version ranges in pyproject.toml, so a rebuild months from now produces the
# same image as today (QA-010). Copied first: this layer is cached until the
# lock file itself changes.
COPY requirements.lock.txt ./
# --require-hashes is a flag, not a key=value option: the previous form made
# pip exit 2 before installing anything, so the image never built (F-04).
# The lock file carries no hashes today, so hash checking stays off and that
# limitation is recorded in docs/QA_HANDOFF.md rather than papered over.
RUN pip install --no-cache-dir -r requirements.lock.txt

COPY pyproject.toml ./
COPY app ./app
# --no-deps: every dependency is already pinned above; pip must not silently
# re-resolve one of them to a different version here.
RUN pip install --no-cache-dir --no-deps . \
    && pip check

# Non-root runtime user.
RUN useradd --create-home --uid 10001 atlas
COPY alembic.ini ./
COPY scripts ./scripts
RUN chown -R atlas:atlas /app
USER atlas

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

CMD ["python", "-m", "app.main"]
