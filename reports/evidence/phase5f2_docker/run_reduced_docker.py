"""Reduced-scope Docker verification of the four unproved Phase 5 gates.

This is **not** a replacement for the reviewer's full Docker acceptance, which
remains BLOCKED by host-memory pressure: two consecutive full runs were reaped
mid-flight. It runs only what that acceptance never reached, in one sequential
pass, in the same image and Compose context:

  1. the original Phase 5 matrices (independent + boundary)
  2. the trusted-edge matrix
  3. the reconstruction-boundary matrix
  4. the clean in-container smoke sequence
  5. Phase 5 restart / persistence
  6. the final credential and log leakage check

Deliberately excluded: the Phase 1-4 full independent corpora. They are heavy,
they are what the reaped runs died inside, and re-running them here would buy
nothing this round needs. The Phase 2 collector and Phase 3 determinism probes
from the reaped run are cited as historical evidence from this exact image, and
are **not** relabelled as full-suite passes.

Nothing here is parallel, nothing modifies the implementation or the tests, and
no host safety mechanism is touched. Every in-container pytest reports its own
exit code separately from the wrapper's: the inner script prints
``PYTEST_EXIT=<code>`` and exits 0, so a transport failure can never be read as
a test pass, nor the reverse.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SRC = ROOT / "reports/evidence/phase5_lineage_acceptance"
DOCKER = "C:/Program Files/Docker/Docker/resources/bin/docker.exe"

#: The image the reaped full run built --no-cache from this working tree. It is
#: verified below to carry the frozen implementation byte for byte; if it has
#: been pruned, it is rebuilt --no-cache from the same tree.
IMAGE = os.getenv("ATLAS_REDUCED_IMAGE", "atlas-p5g-frozen:p5g")
PROJECT = "atlas-p5g-red-" + uuid.uuid4().hex[:8]

#: A synthetic value that must never appear in a log or an HTTP response.
SECRET = "QA_REDUCED_P5G_DISPOSABLE"

results: list[dict[str, object]] = []
ports: list[int] = []
for _ in range(2):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        ports.append(sock.getsockname()[1])

env = os.environ.copy()
env["PATH"] = str(Path(DOCKER).parent) + os.pathsep + env.get("PATH", "")
env.update(
    POSTGRES_USER="atlas",
    POSTGRES_PASSWORD=SECRET,
    POSTGRES_DB="atlas_reduced",
    POSTGRES_PORT=str(ports[0]),
    API_PORT=str(ports[1]),
    ENVIRONMENT="test",
    LOG_FORMAT="json",
)
ENV_FILE = ROOT / ".env"
ENV_KEYS = [
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "POSTGRES_PORT",
    "API_PORT",
    "ENVIRONMENT",
    "LOG_FORMAT",
]

compose = [
    DOCKER,
    "compose",
    "--project-name",
    PROJECT,
    "--file",
    str(ROOT / "docker-compose.yml"),
]


def record(**row: object) -> None:
    results.append(row)
    (OUT / "reduced-docker.json").write_text(
        json.dumps(
            {
                "purpose": "reduced-scope Phase 5 Docker gates; the full "
                "acceptance remains BLOCKED by host-memory pressure",
                "image": IMAGE,
                "project": PROJECT,
                "postgres_port": ports[0],
                "api_port": ports[1],
                "steps": results,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def run(name: str, cmd: list[str], *, stdin: str | None = None, timeout: int = 900) -> str:
    """One step. The wrapper's exit code is recorded on its own."""
    log = OUT / f"reduced-{name}.log"
    with log.open("w", encoding="utf-8") as handle:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            input=stdin,
            text=True,
            stdout=handle,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
    output = log.read_text(encoding="utf-8", errors="replace")
    record(step=name, wrapper_exit=proc.returncode, log=log.name)
    if proc.returncode != 0:
        raise RuntimeError(f"{name}: wrapper exit {proc.returncode}; see {log.name}")
    return output


def pytest_gate(name: str, files: list[str], database: str, xml: str) -> dict[str, object]:
    """Run one pytest selection in the container, sequentially.

    The inner process's exit code is printed and parsed, so it is recorded
    separately from the wrapper's - the requirement that a transport success
    must never be mistaken for a test success.
    """
    selection = ",".join(repr(f"/tmp/qa/{name}") for name in files)
    script = (
        "import os,subprocess,sys\n"
        "from app.config import get_settings\n"
        "from sqlalchemy.engine import make_url\n"
        f"url=make_url(get_settings().database_url).set(database={database!r})"
        ".render_as_string(hide_password=False)\n"
        "env=os.environ.copy()\n"
        "env.update(ATLAS_TEST_DATABASE_URL=url,DATABASE_URL=url,PYTHONPATH='/app')\n"
        f"command=[sys.executable,'-m','pytest',{selection},'-p','no:randomly',"
        f"'-c','/app/pyproject.toml','--junitxml=/tmp/qa/{xml}']\n"
        "code=subprocess.run(command,env=env).returncode\n"
        "print('PYTEST_EXIT=%d' % code)\n"
    )
    output = run(f"gate-{name}", compose + ["exec", "-T", "api", "python", "-"], stdin=script)
    codes = [
        int(line.split("=", 1)[1])
        for line in output.splitlines()
        if line.startswith("PYTEST_EXIT=")
    ]
    pytest_exit = codes[-1] if codes else None
    run(
        f"gate-{name}-evidence",
        compose + ["cp", f"api:/tmp/qa/{xml}", str(OUT / xml)],
    )
    counts = junit_counts(OUT / xml)
    record(step=f"gate-{name}-result", pytest_exit=pytest_exit, **counts)
    return {"pytest_exit": pytest_exit, **counts}


def junit_counts(path: Path) -> dict[str, object]:
    root = ET.parse(path).getroot()
    suite = root if root.tag == "testsuite" else root[0]
    failures = [
        f"{case.get('classname', '').split('.')[-1]}::{case.get('name')}"
        for case in suite.iter("testcase")
        for child in case
        if child.tag in ("failure", "error")
    ]
    return {
        "tests": int(suite.get("tests") or 0),
        "failures": int(suite.get("failures") or 0),
        "errors": int(suite.get("errors") or 0),
        "skipped": int(suite.get("skipped") or 0),
        "failed_tests": failures[:20],
    }


def http(path: str) -> object:
    with urllib.request.urlopen(f"http://127.0.0.1:{ports[1]}{path}", timeout=10) as response:
        return json.load(response)


def wait_healthy(deadline: int = 180) -> None:
    started = time.monotonic()
    while time.monotonic() - started < deadline:
        try:
            if http("/health/ready").get("status") == "ok":  # type: ignore[union-attr]
                return
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
            pass
        time.sleep(3)
    raise RuntimeError("the API did not become ready")


started = False
try:
    ENV_FILE.write_text(
        "\n".join(f"{key}={env[key]}" for key in ENV_KEYS) + "\n", encoding="utf-8"
    )

    # The image must be the frozen implementation. Verified by comparing every
    # application file inside it against this working tree rather than trusting
    # the tag: a reused image is only evidence if it is the tree under test.
    inspect = subprocess.run(
        [DOCKER, "image", "inspect", IMAGE, "--format", "{{.Id}}"],
        capture_output=True,
        text=True,
        env=env,
    )
    if inspect.returncode != 0:
        run(
            "build",
            [DOCKER, "build", "--no-cache", "--progress=plain", "-t", IMAGE, "."],
            timeout=1800,
        )
        inspect = subprocess.run(
            [DOCKER, "image", "inspect", IMAGE, "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
            env=env,
        )
    image_id = inspect.stdout.strip()
    record(step="image-id", wrapper_exit=inspect.returncode, image_id=image_id)

    digest_script = (
        "import hashlib,pathlib\n"
        "acc=hashlib.sha256()\n"
        "for path in sorted(pathlib.Path('/app/app').rglob('*.py'))+"
        "sorted(pathlib.Path('/app/scripts').rglob('*.py')):\n"
        "    acc.update(path.as_posix().encode())\n"
        "    acc.update(hashlib.sha256(path.read_bytes()).hexdigest().encode())\n"
        "print('IMAGE_SOURCE_DIGEST=%s' % acc.hexdigest())\n"
    )
    proc = subprocess.run(
        [DOCKER, "run", "--rm", "-i", IMAGE, "python", "-"],
        input=digest_script,
        capture_output=True,
        text=True,
        env=env,
    )
    image_digest = next(
        (
            line.split("=", 1)[1].strip()
            for line in proc.stdout.splitlines()
            if line.startswith("IMAGE_SOURCE_DIGEST=")
        ),
        "",
    )
    import hashlib

    acc = hashlib.sha256()
    for path in sorted((ROOT / "app").rglob("*.py")) + sorted((ROOT / "scripts").rglob("*.py")):
        acc.update(path.relative_to(ROOT).as_posix().replace("app/", "/app/app/", 1).encode())
        acc.update(hashlib.sha256(path.read_bytes()).hexdigest().encode())
    # The path prefixes differ between host and image, so the comparison is on
    # the *contents* alone: same files, same bytes, in the same order.
    host_files = sorted((ROOT / "app").rglob("*.py")) + sorted((ROOT / "scripts").rglob("*.py"))
    content = hashlib.sha256()
    for path in host_files:
        content.update(hashlib.sha256(path.read_bytes()).hexdigest().encode())
    image_content_script = (
        "import hashlib,pathlib\n"
        "acc=hashlib.sha256()\n"
        "for path in sorted(pathlib.Path('/app/app').rglob('*.py'))+"
        "sorted(pathlib.Path('/app/scripts').rglob('*.py')):\n"
        "    acc.update(hashlib.sha256(path.read_bytes()).hexdigest().encode())\n"
        "print('IMAGE_CONTENT_DIGEST=%s' % acc.hexdigest())\n"
    )
    proc = subprocess.run(
        [DOCKER, "run", "--rm", "-i", IMAGE, "python", "-"],
        input=image_content_script,
        capture_output=True,
        text=True,
        env=env,
    )
    image_content = next(
        (
            line.split("=", 1)[1].strip()
            for line in proc.stdout.splitlines()
            if line.startswith("IMAGE_CONTENT_DIGEST=")
        ),
        "",
    )
    record(
        step="image-carries-frozen-implementation",
        wrapper_exit=0 if image_content == content.hexdigest() else 1,
        host_digest=content.hexdigest(),
        image_digest=image_content,
        match=image_content == content.hexdigest(),
    )
    if image_content != content.hexdigest():
        raise RuntimeError(
            "the image does not carry this working tree's implementation: "
            f"host {content.hexdigest()[:16]} vs image {image_content[:16]}"
        )

    run("compose-up", compose + ["up", "-d", "--wait", "--wait-timeout", "180"], timeout=600)
    started = True
    run("compose-ps", compose + ["ps"])
    wait_healthy()
    responses = {path: http(path) for path in ("/health", "/health/ready", "/info")}
    record(step="http-health", wrapper_exit=0, responses=responses)

    # Databases: one per concern, all inside this disposable cluster.
    for database in ("atlas_reduced_gates", "atlas_reduced_smoke", "atlas_reduced_restart"):
        run(
            f"createdb-{database}",
            compose + ["exec", "-T", "postgres", "createdb", "-U", "atlas", database],
        )

    run("qa-directory", compose + ["exec", "-T", "api", "mkdir", "-p", "/tmp/qa"])
    # The image ships only app/ and scripts/; the reviewer's suites import the
    # project's own tests.* helpers, so the package is copied in.
    run("copy-project-tests", compose + ["cp", str(ROOT / "tests"), "api:/app/tests"])
    suites = [
        "test_phase3_review.py",
        "test_phase5_independent.py",
        "test_phase5_boundary_matrix.py",
        "test_phase5_trusted_edges.py",
        "test_phase5_reconstruction_boundary.py",
        "test_phase5_soft_spots.py",
        "test_phase5_typed_claims.py",
        "test_phase5_final_contract.py",
        "test_phase5_union_contract.py",
        "test_phase5_frozen_scope.py",
        "test_phase5_freeze_trace.py",
        "test_phase5_lineage_acceptance.py",
        "phase5_restart_probe.py",
    ]
    for name in suites:
        run(f"copy-{name}", compose + ["cp", str(SRC / name), f"api:/tmp/qa/{name}"])

    # --- the four unproved matrices, one after another -------------------
    gates: dict[str, dict[str, object]] = {}
    gates["phase5-original"] = pytest_gate(
        "phase5-original",
        ["test_phase5_independent.py", "test_phase5_boundary_matrix.py"],
        "atlas_reduced_gates",
        "container-reduced-phase5-original.xml",
    )
    gates["trusted-edge"] = pytest_gate(
        "trusted-edge",
        ["test_phase5_trusted_edges.py"],
        "atlas_reduced_gates",
        "container-reduced-trusted-edges.xml",
    )
    gates["reconstruction-boundary"] = pytest_gate(
        "reconstruction-boundary",
        ["test_phase5_reconstruction_boundary.py"],
        "atlas_reduced_gates",
        "container-reduced-reconstruction.xml",
    )
    gates["soft-spots"] = pytest_gate(
        "soft-spots",
        ["test_phase5_soft_spots.py"],
        "atlas_reduced_gates",
        "container-reduced-soft-spots.xml",
    )
    gates["typed-claims"] = pytest_gate(
        "typed-claims",
        ["test_phase5_typed_claims.py"],
        "atlas_reduced_gates",
        "container-reduced-typed-claims.xml",
    )
    gates["final-contract"] = pytest_gate(
        "final-contract",
        ["test_phase5_final_contract.py"],
        "atlas_reduced_gates",
        "container-reduced-final-contract.xml",
    )
    gates["union-contract"] = pytest_gate(
        "union-contract",
        ["test_phase5_union_contract.py"],
        "atlas_reduced_gates",
        "container-reduced-union-contract.xml",
    )
    # P5E-01 must be demonstrated inside the image, so the frozen-scope matrix
    # and its freeze-boundary companion are gates of their own.
    gates["frozen-scope"] = pytest_gate(
        "frozen-scope",
        ["test_phase5_frozen_scope.py"],
        "atlas_reduced_gates",
        "container-reduced-frozen-scope.xml",
    )
    gates["freeze-trace"] = pytest_gate(
        "freeze-trace",
        ["test_phase5_freeze_trace.py"],
        "atlas_reduced_gates",
        "container-reduced-freeze-trace.xml",
    )
    gates["p5e-lineage"] = pytest_gate(
        "p5e-lineage",
        ["test_phase5_lineage_acceptance.py"],
        "atlas_reduced_gates",
        "container-reduced-p5e-lineage.xml",
    )

    phase5_project = "import os,subprocess,sys\nfrom app.config import get_settings\nfrom sqlalchemy.engine import make_url\nurl=make_url(get_settings().database_url).set(database='atlas_reduced_gates').render_as_string(hide_password=False)\nenv=os.environ.copy()\nenv.update(ATLAS_TEST_DATABASE_URL=url,DATABASE_URL=url,PYTHONPATH='/app')\ncommand=[sys.executable,'-m','pytest','/app/tests/unit/test_phase5_acceptance.py','/app/tests/unit/test_phase5_regressions.py','-c','/app/pyproject.toml','--junitxml=/tmp/qa/container-reduced-phase5-project.xml']\ncode=subprocess.run(command,env=env).returncode\nprint('PYTEST_EXIT=%d' % code)\n"
    output = run(
        "gate-phase5-project",
        compose + ["exec", "-T", "api", "python", "-"],
        stdin=phase5_project,
    )
    codes = [
        int(line.split("=", 1)[1])
        for line in output.splitlines()
        if line.startswith("PYTEST_EXIT=")
    ]
    run(
        "gate-phase5-project-evidence",
        compose
        + [
            "cp",
            "api:/tmp/qa/container-reduced-phase5-project.xml",
            str(OUT / "container-reduced-phase5-project.xml"),
        ],
    )
    project_counts = junit_counts(OUT / "container-reduced-phase5-project.xml")
    record(
        step="gate-phase5-project-result",
        pytest_exit=codes[-1] if codes else None,
        **project_counts,
    )
    gates["phase5-project"] = {
        "pytest_exit": codes[-1] if codes else None,
        **project_counts,
    }

    # The contract-alignment tests are the project's own and live at
    # /app/tests, not in the reviewer's /tmp/qa set, so this gate names them
    # directly. Same discipline: the inner exit code is printed and recorded
    # separately from the wrapper's.
    alignment_script = (
        "import os,subprocess,sys\n"
        "from app.config import get_settings\n"
        "from sqlalchemy.engine import make_url\n"
        "url=make_url(get_settings().database_url).set(database='atlas_reduced_gates')"
        ".render_as_string(hide_password=False)\n"
        "env=os.environ.copy()\n"
        "env.update(ATLAS_TEST_DATABASE_URL=url,DATABASE_URL=url,PYTHONPATH='/app')\n"
        "command=[sys.executable,'-m','pytest',"
        "'/app/tests/unit/test_phase5_contract_alignment.py',"
        "'/app/tests/unit/test_phase5_citation_union.py',"
        "'/app/tests/unit/test_phase5_lineage_citations.py',"
        "'-c','/app/pyproject.toml',"
        "'--junitxml=/tmp/qa/container-reduced-contract-alignment.xml']\n"
        "code=subprocess.run(command,env=env).returncode\n"
        "print('PYTEST_EXIT=%d' % code)\n"
    )
    output = run(
        "gate-contract-alignment",
        compose + ["exec", "-T", "api", "python", "-"],
        stdin=alignment_script,
    )
    codes = [
        int(line.split("=", 1)[1])
        for line in output.splitlines()
        if line.startswith("PYTEST_EXIT=")
    ]
    run(
        "gate-contract-alignment-evidence",
        compose
        + [
            "cp",
            "api:/tmp/qa/container-reduced-contract-alignment.xml",
            str(OUT / "container-reduced-contract-alignment.xml"),
        ],
    )
    alignment_counts = junit_counts(OUT / "container-reduced-contract-alignment.xml")
    record(
        step="gate-contract-alignment-result",
        pytest_exit=codes[-1] if codes else None,
        **alignment_counts,
    )
    gates["contract-alignment"] = {
        "pytest_exit": codes[-1] if codes else None,
        **alignment_counts,
    }

    # --- the clean smoke sequence, in order, on its own database ---------
    smoke_prefix = (
        "import os,sys\n"
        "from app.config import get_settings\n"
        "from sqlalchemy.engine import make_url\n"
        "os.environ['DATABASE_URL']=make_url(get_settings().database_url)"
        ".set(database='atlas_reduced_smoke').render_as_string(hide_password=False)\n"
        "get_settings.cache_clear()\n"
        "sys.path.insert(0,'/tmp/qa')\n"
    )
    run(
        "smoke-migrate",
        compose + ["exec", "-T", "api", "python", "-"],
        stdin=smoke_prefix + "import subprocess; subprocess.run(['alembic','upgrade','head'],check=True)\n",
    )
    smoke_exits: dict[str, int | None] = {}
    for script in ("backtest_smoke.py", "research_smoke.py", "evaluation_smoke.py"):
        body = (
            smoke_prefix
            + "import runpy,sys\n"
            + "code=0\n"
            + "try:\n"
            + f"    runpy.run_path('scripts/{script}',run_name='__main__')\n"
            + "except SystemExit as stop:\n"
            + "    code=int(stop.code or 0)\n"
            + "print('SCRIPT_EXIT=%d' % code)\n"
        )
        output = run(
            f"smoke-{script}", compose + ["exec", "-T", "api", "python", "-"], stdin=body
        )
        codes = [
            int(line.split("=", 1)[1])
            for line in output.splitlines()
            if line.startswith("SCRIPT_EXIT=")
        ]
        smoke_exits[script] = codes[-1] if codes else None
        record(step=f"smoke-{script}-result", script_exit=smoke_exits[script])

    # --- Phase 5 restart / persistence -----------------------------------
    restart_prefix = smoke_prefix.replace("atlas_reduced_smoke", "atlas_reduced_restart")
    run(
        "restart-migrate",
        compose + ["exec", "-T", "api", "python", "-"],
        stdin=restart_prefix + "import subprocess; subprocess.run(['alembic','upgrade','head'],check=True)\n",
    )
    run(
        "restart-seed",
        compose + ["exec", "-T", "api", "python", "-"],
        stdin=restart_prefix + "import phase5_restart_probe as p; p.seed()\n",
    )
    run("compose-restart", compose + ["restart", "api", "postgres"], timeout=600)
    wait_healthy()
    run(
        "restart-verify",
        compose + ["exec", "-T", "api", "python", "-"],
        stdin=restart_prefix + "import phase5_restart_probe as p; p.verify()\n",
    )

    # --- credential and log leakage --------------------------------------
    logs = run("compose-final-logs", compose + ["logs", "--no-color"], timeout=600)
    info = responses["/info"]
    leakage_clean = (
        SECRET not in logs
        and SECRET not in json.dumps(responses)
        and isinstance(info, dict)
        and info.get("dry_run_only") is True
        and info.get("live_trading_supported") is False
    )
    record(
        step="info-endpoint-contract",
        wrapper_exit=0
        if isinstance(info, dict)
        and info.get("dry_run_only") is True
        and info.get("live_trading_supported") is False
        else 1,
        dry_run_only=None if not isinstance(info, dict) else info.get("dry_run_only"),
        live_trading_supported=None
        if not isinstance(info, dict)
        else info.get("live_trading_supported"),
    )
    record(
        step="credential-leakage",
        wrapper_exit=0 if leakage_clean else 1,
        synthetic_secret_absent_from_logs=SECRET not in logs,
        synthetic_secret_absent_from_responses=SECRET not in json.dumps(responses),
        dry_run_only=None if not isinstance(info, dict) else info.get("dry_run_only"),
        live_trading_supported=None
        if not isinstance(info, dict)
        else info.get("live_trading_supported"),
        clean=leakage_clean,
    )

    verdict = (
        "PASS"
        if all(
            gate["pytest_exit"] == 0 and gate["failures"] == 0 and gate["errors"] == 0
            for gate in gates.values()
        )
        and all(code == 0 for code in smoke_exits.values())
        and leakage_clean
        else "FAIL"
    )
    record(step="reduced-verdict", wrapper_exit=0, verdict=verdict, gates=gates, smoke=smoke_exits)
    print(json.dumps({"reduced_phase5_docker": verdict, "gates": gates, "smoke": smoke_exits}, indent=2))
except Exception as error:  # noqa: BLE001 - the verdict has to survive any failure
    record(step="aborted", wrapper_exit=1, error_type=type(error).__name__, detail=str(error)[:500])
    print(f"ABORTED: {type(error).__name__}: {error}", file=sys.stderr)
finally:
    if started:
        try:
            run("compose-down", compose + ["down", "-v"], timeout=600)
        except Exception as error:  # noqa: BLE001
            record(step="compose-down-failed", wrapper_exit=1, detail=str(error)[:300])
    ENV_FILE.unlink(missing_ok=True)
    record(step="cleanup", wrapper_exit=0, env_file_removed=not ENV_FILE.exists())
