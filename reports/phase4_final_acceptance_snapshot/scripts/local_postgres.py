#!/usr/bin/env python
"""Manage a disposable local PostgreSQL cluster for the integration tests.

The integration suite needs a real PostgreSQL 16 server; SQLite cannot prove
JSONB, ``timestamptz``, server-side CHECK enforcement or pool recovery. This
script provisions one that is **disposable by construction**:

* its own data directory, created by ``initdb`` and thrown away by ``destroy``
* a non-default port, so it cannot collide with a real server
* a database named ``atlas_test``, used only by the tests

It never touches an existing cluster and never connects to a server it did
not start. That matters because the suite runs ``alembic downgrade base``,
which drops tables.

Usage:

    python scripts/local_postgres.py init      # create the cluster
    python scripts/local_postgres.py start
    python scripts/local_postgres.py url       # print the test DSN
    python scripts/local_postgres.py test      # start if needed, run the suite
    python scripts/local_postgres.py stop
    python scripts/local_postgres.py destroy   # stop and delete the data dir

Point it at an installation with ``ATLAS_PG_HOME`` (a directory containing
``bin/initdb``), or let it search the usual locations.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Deliberately not 5432: this cluster must never be mistaken for, or collide
# with, a real server on the default port.
PORT = int(os.getenv("ATLAS_PG_PORT", "55432"))
SUPERUSER = "atlas"
# Local-only, throwaway cluster on loopback. Not a secret to protect: it
# guards a database whose entire contents are created and dropped by tests.
PASSWORD = os.getenv("ATLAS_PG_PASSWORD", "atlas_local_test")
TEST_DATABASE = "atlas_test"

STATE_DIR = Path(os.getenv("ATLAS_PG_STATE", Path.home() / "pgtools" / "atlas-test-cluster"))
DATA_DIR = STATE_DIR / "data"
LOG_FILE = STATE_DIR / "server.log"
PASSWORD_FILE = STATE_DIR / "initdb-password.txt"

SEARCH_PATHS = [
    Path(os.getenv("ATLAS_PG_HOME", "")) if os.getenv("ATLAS_PG_HOME") else None,
    Path.home() / "pgtools" / "pgsql",
    Path("C:/Program Files/PostgreSQL/16"),
    Path("/usr/lib/postgresql/16"),
]


def find_home() -> Path:
    for candidate in SEARCH_PATHS:
        if candidate and (candidate / "bin").is_dir():
            for name in ("initdb.exe", "initdb"):
                if (candidate / "bin" / name).exists():
                    return candidate
    sys.exit(
        "No PostgreSQL installation found. Set ATLAS_PG_HOME to a directory "
        "containing bin/initdb, or install the portable binaries."
    )


HOME = find_home()


def tool(name: str) -> str:
    for suffix in (".exe", ""):
        candidate = HOME / "bin" / f"{name}{suffix}"
        if candidate.exists():
            return str(candidate)
    sys.exit(f"{name} not found under {HOME / 'bin'}")


def dsn(database: str = TEST_DATABASE) -> str:
    return f"postgresql+psycopg://{SUPERUSER}:{PASSWORD}@127.0.0.1:{PORT}/{database}"


def is_listening() -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", PORT)) == 0


def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
    print("$", " ".join(argv))
    return subprocess.run(argv, check=True, text=True, **kwargs)  # noqa: S603


def cmd_init() -> None:
    if (DATA_DIR / "PG_VERSION").exists():
        print(f"cluster already initialised at {DATA_DIR}")
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    PASSWORD_FILE.write_text(PASSWORD, encoding="utf-8")
    try:
        run(
            [
                tool("initdb"),
                "--pgdata", str(DATA_DIR),
                "--username", SUPERUSER,
                "--pwfile", str(PASSWORD_FILE),
                "--encoding", "UTF8",
                "--locale", "C",
                "--auth-local", "trust",
                "--auth-host", "scram-sha-256",
            ]
        )
    finally:
        PASSWORD_FILE.unlink(missing_ok=True)

    # Loopback only: this cluster must not be reachable from the network.
    with (DATA_DIR / "postgresql.conf").open("a", encoding="utf-8") as conf:
        conf.write(
            "\n# Atlas AI disposable test cluster\n"
            "listen_addresses = '127.0.0.1'\n"
            f"port = {PORT}\n"
            "timezone = 'UTC'\n"
            "log_timezone = 'UTC'\n"
            "fsync = off            # a test cluster; durability is not the point\n"
            "full_page_writes = off\n"
        )
    print(f"initialised {DATA_DIR}")


def cmd_start() -> None:
    if is_listening():
        print(f"already listening on 127.0.0.1:{PORT}")
        return
    cmd_init()
    run([tool("pg_ctl"), "--pgdata", str(DATA_DIR), "--log", str(LOG_FILE), "start", "-w"])
    for _ in range(30):
        if is_listening():
            break
        time.sleep(1)
    else:
        sys.exit(f"server did not start; see {LOG_FILE}")

    existing = subprocess.run(  # noqa: S603
        [tool("psql"), "--username", SUPERUSER, "--port", str(PORT), "--host", "127.0.0.1",
         "--dbname", "postgres", "--tuples-only", "--no-align",
         "--command", f"SELECT 1 FROM pg_database WHERE datname='{TEST_DATABASE}'"],
        capture_output=True, text=True, env={**os.environ, "PGPASSWORD": PASSWORD},
    )
    if existing.stdout.strip() != "1":
        run(
            [tool("createdb"), "--username", SUPERUSER, "--port", str(PORT),
             "--host", "127.0.0.1", TEST_DATABASE],
            env={**os.environ, "PGPASSWORD": PASSWORD},
        )
        print(f"created database {TEST_DATABASE}")
    print(f"ready: {dsn()}")


def cmd_stop() -> None:
    if not (DATA_DIR / "PG_VERSION").exists():
        print("no cluster to stop")
        return
    subprocess.run(  # noqa: S603
        [tool("pg_ctl"), "--pgdata", str(DATA_DIR), "stop", "-m", "fast", "-w"],
        text=True,
    )


def cmd_destroy() -> None:
    cmd_stop()
    if STATE_DIR.exists():
        shutil.rmtree(STATE_DIR, ignore_errors=True)
        print(f"removed {STATE_DIR}")


def cmd_url() -> None:
    print(dsn())


def cmd_test() -> None:
    cmd_start()
    environment = {**os.environ, "ATLAS_TEST_DATABASE_URL": dsn()}
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "-m", "integration", "-rs", *sys.argv[2:]],
        cwd=PROJECT_ROOT,
        env=environment,
    )
    raise SystemExit(result.returncode)


COMMANDS = {
    "init": cmd_init,
    "start": cmd_start,
    "stop": cmd_stop,
    "destroy": cmd_destroy,
    "url": cmd_url,
    "test": cmd_test,
}


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "start"
    handler = COMMANDS.get(action)
    if handler is None:
        sys.exit(f"unknown command {action!r}; one of {', '.join(COMMANDS)}")
    print(f"postgres home: {HOME}")
    handler()


if __name__ == "__main__":
    main()
