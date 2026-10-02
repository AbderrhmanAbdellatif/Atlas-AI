#!/usr/bin/env bash
# Local development helper. Usage: scripts/dev.sh [install|migrate|run|test|lint|check]
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python}"
[ -x .venv/Scripts/python.exe ] && PY=.venv/Scripts/python.exe
[ -x .venv/bin/python ] && PY=.venv/bin/python

case "${1:-check}" in
  install) "$PY" -m pip install -e ".[dev]" ;;
  migrate) "$PY" -m alembic upgrade head ;;
  run)     "$PY" -m app.main ;;
  test)    "$PY" -m pytest -q ;;
  lint)    "$PY" -m ruff check . ;;
  check)   "$PY" -m ruff check . && "$PY" -m pytest -q && "$PY" -m alembic check ;;
  *) echo "usage: $0 [install|migrate|run|test|lint|check]" >&2; exit 2 ;;
esac
