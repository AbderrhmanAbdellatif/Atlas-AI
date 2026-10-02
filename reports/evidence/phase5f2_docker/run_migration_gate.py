"""The in-container migration cycle the reduced runner never gated.

The reduced acceptance ran ``alembic upgrade head`` per disposable database,
which proves the schema can be created but not that the chain is reversible.
The completion brief names "migrations up/check/down/up" as its own gate, so
it is run here against the same frozen image, in its own Compose project, and
its four exit codes are recorded separately from the wrapper's.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import uuid
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
DOCKER = "C:/Program Files/Docker/Docker/resources/bin/docker.exe"
IMAGE = os.getenv("ATLAS_REDUCED_IMAGE", "atlas-p5g-frozen:p5g")
PROJECT = "atlas-p5g-mig-" + uuid.uuid4().hex[:8]
SECRET = "QA_MIGRATION_GATE_DISPOSABLE"

ports = []
for _ in range(2):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        ports.append(sock.getsockname()[1])

env = os.environ.copy()
env["PATH"] = str(Path(DOCKER).parent) + os.pathsep + env.get("PATH", "")
env.update(
    POSTGRES_USER="atlas",
    POSTGRES_PASSWORD=SECRET,
    POSTGRES_DB="atlas_migration_gate",
    POSTGRES_PORT=str(ports[0]),
    API_PORT=str(ports[1]),
    ENVIRONMENT="test",
    LOG_FORMAT="json",
)
ENV_FILE = ROOT / ".env"
compose = [
    DOCKER,
    "compose",
    "--project-name",
    PROJECT,
    "--file",
    str(ROOT / "docker-compose.yml"),
]

steps: list[dict[str, object]] = []


def record(**row: object) -> None:
    steps.append(row)
    (OUT / "migration-gate.json").write_text(
        json.dumps({"image": IMAGE, "project": PROJECT, "steps": steps}, indent=2),
        encoding="utf-8",
    )


def run(name: str, cmd: list[str], *, stdin: str | None = None, timeout: int = 600) -> str:
    log = OUT / f"migration-{name}.log"
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.run(
            cmd, cwd=str(ROOT), env=env, input=stdin, text=True,
            stdout=handle, stderr=subprocess.STDOUT, timeout=timeout,
        )
    record(step=name, wrapper_exit=proc.returncode, log=log.name)
    if proc.returncode != 0:
        raise RuntimeError(f"{name}: wrapper exit {proc.returncode}")
    return log.read_text(encoding="utf-8", errors="replace")


started = False
try:
    ENV_FILE.write_text(
        "\n".join(
            f"{key}={env[key]}"
            for key in (
                "POSTGRES_USER",
                "POSTGRES_PASSWORD",
                "POSTGRES_DB",
                "POSTGRES_PORT",
                "API_PORT",
                "ENVIRONMENT",
                "LOG_FORMAT",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    run("compose-up", compose + ["up", "-d", "--wait", "--wait-timeout", "180"])
    started = True

    # Each alembic command reports its own exit code, printed by the inner
    # process and parsed here, so a transport success cannot be read as a
    # migration success.
    script = (
        "import subprocess,sys\n"
        "for name,args in (('upgrade-head',['upgrade','head']),('check',['check']),"
        "('downgrade-base',['downgrade','base']),('upgrade-head-again',['upgrade','head']),"
        "('current',['current'])):\n"
        "    code=subprocess.run([sys.executable,'-m','alembic',*args]).returncode\n"
        "    print('ALEMBIC_EXIT %s=%d' % (name,code))\n"
    )
    output = run("cycle", compose + ["exec", "-T", "api", "python", "-"], stdin=script)
    results = {}
    for line in output.splitlines():
        if line.startswith("ALEMBIC_EXIT "):
            name, _, code = line[len("ALEMBIC_EXIT ") :].partition("=")
            results[name] = int(code)
    record(step="alembic-cycle-result", alembic_exits=results)
    verdict = "PASS" if results and all(code == 0 for code in results.values()) else "FAIL"
    record(step="verdict", wrapper_exit=0, verdict=verdict)
    print(json.dumps({"migration_gate": verdict, "alembic_exits": results}, indent=2))
except Exception as error:  # noqa: BLE001
    record(step="aborted", wrapper_exit=1, error=f"{type(error).__name__}: {error}"[:300])
    print(f"ABORTED: {type(error).__name__}: {error}")
finally:
    if started:
        try:
            run("compose-down", compose + ["down", "-v"])
        except Exception as error:  # noqa: BLE001
            record(step="compose-down-failed", wrapper_exit=1, detail=str(error)[:200])
    ENV_FILE.unlink(missing_ok=True)
    record(step="cleanup", wrapper_exit=0, env_file_removed=not ENV_FILE.exists())
