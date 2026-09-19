import importlib.metadata as metadata
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
sys.path.insert(0, str(ROOT))
from app.config import get_settings

settings = get_settings()
info = {
    "platform": platform.platform(), "python": platform.python_version(),
    "packages": {name: metadata.version(name) for name in [
        "pip", "pytest", "fastapi", "SQLAlchemy", "alembic", "structlog", "pydantic", "psycopg", "ruff"]},
    "docker": shutil.which("docker"), "psql": shutil.which("psql"),
    "postgres_test_url_present": bool(os.getenv("ATLAS_TEST_DATABASE_URL")),
    "telegram_enabled": settings.telegram_enabled,
    "telegram_configured": settings.telegram_configured,
}
(OUT / "environment.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
results = []
for cmd in [["docker", "compose", "build"], ["docker", "compose", "up", "-d"]]:
    if shutil.which("docker") is None:
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except FileNotFoundError:
            results.append(dict(command=cmd, status="BLOCKED", reason="docker executable not found; no build or startup executed"))
    else:
        raise RuntimeError("Environment changed: inspect Docker before choosing isolated Compose run")
(OUT / "docker-availability.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
lock = ROOT / "requirements.lock.txt"
differences = []
for line in lock.read_text().splitlines():
    if "==" in line:
        name, version = line.split("==", 1)
        try:
            actual = metadata.version(name)
        except metadata.PackageNotFoundError:
            actual = None
        if version != actual:
            differences.append(dict(package=name, locked=version, installed=actual))
(OUT / "lock-installed-comparison.json").write_text(json.dumps(differences, indent=2))
print(json.dumps(info))
print("Docker checks:", json.dumps(results))
print("Lock differences:", len(differences))
