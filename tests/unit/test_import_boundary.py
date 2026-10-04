"""Tests for the import-graph analyser that guards the Phase 6 boundary.

`tests/unit/test_phase5_acceptance.py::test_criterion_16_phase_1_to_5_never_depends_on_phase_6`
asserts a property of this repository. These tests assert that the *checker* - the
checker itself — would actually notice if that property broke, which is the
part a passing green test cannot tell you.

The negative cases are synthetic graphs rather than real files: a test that
proved the detector works by adding a forbidden import to `app/` would leave
the violation behind if it failed halfway.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tests.import_graph import (
    build_import_graph,
    descendants_of,
    find_cycle,
    find_path,
)

PHASE_6_PACKAGES = ("app.scheduler", "app.reporting")


# --- the detector notices what it must ------------------------------------


def test_a_direct_phase_6_import_is_detected() -> None:
    """Phase5Module -> app.scheduler.runner."""
    graph = {
        "app.evaluation.report": frozenset({"app.scheduler.runner"}),
        "app.scheduler.runner": frozenset(),
    }
    trail = find_path(graph, "app.evaluation.report", {"app.scheduler.runner"})
    assert trail == ["app.evaluation.report", "app.scheduler.runner"]


def test_an_indirect_phase_6_import_is_detected_with_its_chain() -> None:
    """Phase5Module -> SharedHelper -> app.scheduler.runner.

    The case the emptiness proxy could never have caught, and the reason this
    check walks a graph instead of grepping for a string.
    """
    graph = {
        "app.evaluation.report": frozenset({"app.shared.helper"}),
        "app.shared.helper": frozenset({"app.scheduler.runner"}),
        "app.scheduler.runner": frozenset(),
    }
    trail = find_path(graph, "app.evaluation.report", {"app.scheduler.runner"})
    assert trail == [
        "app.evaluation.report",
        "app.shared.helper",
        "app.scheduler.runner",
    ]


def test_a_four_hop_chain_is_still_detected() -> None:
    graph = {
        "app.api.routes.health": frozenset({"app.a"}),
        "app.a": frozenset({"app.b"}),
        "app.b": frozenset({"app.c"}),
        "app.c": frozenset({"app.reporting.delivery"}),
        "app.reporting.delivery": frozenset(),
    }
    trail = find_path(graph, "app.api.routes.health", {"app.reporting.delivery"})
    assert trail is not None and trail[0] == "app.api.routes.health"
    assert trail[-1] == "app.reporting.delivery"


# --- and stays quiet about what is allowed --------------------------------


def test_phase_6_importing_phase_1_to_5_is_allowed() -> None:
    """The rule is directional. Phase 6 may stand on Phase 1-5."""
    graph = {
        "app.scheduler.runner": frozenset({"app.collectors.service", "app.evaluation.report"}),
        "app.collectors.service": frozenset(),
        "app.evaluation.report": frozenset(),
    }
    is_phase_6 = descendants_of(PHASE_6_PACKAGES)
    phase_1_to_5 = [module for module in graph if not is_phase_6(module)]
    phase_6_nodes = {module for module in graph if is_phase_6(module)}
    offenders = [
        module for module in phase_1_to_5 if find_path(graph, module, phase_6_nodes)
    ]
    assert offenders == []


def test_a_package_re_exporting_its_own_submodule_is_not_a_cycle() -> None:
    """`app/collectors/__init__.py` imports `service`; `service` needs the package.

    Python resolves this every day. Calling it a cycle would bury real ones.
    """
    graph = {
        "app.collectors": frozenset({"app.collectors.service"}),
        "app.collectors.service": frozenset({"app.collectors"}),
    }
    assert find_cycle(graph) is None


def test_a_real_cycle_is_still_reported() -> None:
    graph = {
        "app.one": frozenset({"app.two"}),
        "app.two": frozenset({"app.three"}),
        "app.three": frozenset({"app.one"}),
    }
    cycle = find_cycle(graph)
    assert cycle is not None and cycle[0] == cycle[-1]
    assert set(cycle) == {"app.one", "app.two", "app.three"}


# --- the resolver handles the import forms this repository uses ------------


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("import app.evaluation.report", "app.evaluation.report"),
        ("from app.evaluation.report import build_payload", "app.evaluation.report"),
        ("from app.evaluation import report", "app.evaluation.report"),
        ("from . import sibling", "app.pkg.sibling"),
        ("from .sibling import thing", "app.pkg.sibling"),
        ("from ..evaluation import report", "app.evaluation.report"),
    ],
)
def test_import_forms_resolve(tmp_path: Path, statement: str, expected: str) -> None:
    """Absolute, relative and `from package import module`, all resolved."""
    (tmp_path / "app" / "pkg").mkdir(parents=True)
    (tmp_path / "app" / "evaluation").mkdir(parents=True)
    for path in (
        tmp_path / "app" / "__init__.py",
        tmp_path / "app" / "pkg" / "__init__.py",
        tmp_path / "app" / "pkg" / "sibling.py",
        tmp_path / "app" / "evaluation" / "__init__.py",
        tmp_path / "app" / "evaluation" / "report.py",
    ):
        path.write_text("", encoding="utf-8")
    (tmp_path / "app" / "pkg" / "importer.py").write_text(statement + "\n", encoding="utf-8")

    graph = build_import_graph(tmp_path, scope="all")
    assert expected in graph["app.pkg.importer"], graph["app.pkg.importer"]


def test_a_function_level_import_counts_for_layering_but_not_for_cycles(
    tmp_path: Path,
) -> None:
    """A deferred import is still a dependency; it is just not an import-time one.

    `app/evaluation/trusted.py` defers its `report` import on purpose to break
    a cycle. The layering graph must see it (Phase 5 reaching Phase 6 lazily is
    still Phase 5 reaching Phase 6); the cycle graph must not.
    """
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "target.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "deferred.py").write_text(
        textwrap.dedent(
            """
            def later():
                from app.target import thing
                return thing
            """
        ),
        encoding="utf-8",
    )

    assert "app.target" in build_import_graph(tmp_path, scope="all")["app.deferred"]
    assert build_import_graph(tmp_path, scope="module")["app.deferred"] == frozenset()


def test_a_type_checking_import_is_not_an_import_time_edge(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "target.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "typed.py").write_text(
        textwrap.dedent(
            """
            from typing import TYPE_CHECKING

            if TYPE_CHECKING:
                from app.target import Thing
            """
        ),
        encoding="utf-8",
    )

    assert "app.target" in build_import_graph(tmp_path, scope="all")["app.typed"]
    assert build_import_graph(tmp_path, scope="module")["app.typed"] == frozenset()


# --- the real repository, as the analyser sees it -------------------------


def test_the_repository_graph_is_non_trivial() -> None:
    """A checker that found nothing to check would pass silently forever."""
    root = Path(__file__).resolve().parents[2]
    graph = build_import_graph(root, scope="all")
    assert len(graph) > 50, len(graph)
    assert sum(len(edges) for edges in graph.values()) > 100
    assert "app.api.routes.health" in graph
    assert "app.database.models" in graph
    # The reserved Phase 6 namespaces exist and, for now, import nothing.
    for package in PHASE_6_PACKAGES:
        assert package in graph
        assert graph[package] == frozenset()


# --- Step 9: the /health read model (docs/phase-6.md S17) --------------------


def test_the_api_reaches_no_phase_6_module_and_reads_status_through_persistence() -> None:
    """S17, asserted exactly on the real repository graph.

    ``app.api.*`` imports no ``app.scheduler.*`` and no ``app.reporting.*``,
    transitively, counting deferred imports. And the route that reports
    scheduler status does so through the shared read model, which itself sits
    outside the Phase 6 packages - so the status is read, not imported.
    """
    root = Path(__file__).resolve().parents[2]
    graph = build_import_graph(root, scope="all")
    is_phase_6 = descendants_of(PHASE_6_PACKAGES)
    phase_6_nodes = {module for module in graph if is_phase_6(module)}
    api = sorted(module for module in graph if module.startswith("app.api"))
    assert "app.api.routes.health" in api

    offenders = [" -> ".join(trail) for module in api
                 if (trail := find_path(graph, module, phase_6_nodes)) is not None]
    assert offenders == [], "app.api.* reaches Phase 6:\n" + "\n".join(offenders)

    read_model = "app.database.scheduler_status"
    assert not is_phase_6(read_model)
    assert find_path(graph, read_model, phase_6_nodes) is None
    assert find_path(graph, "app.api.routes.health", {read_model}) is not None


# --- Phase 7 step 5B1b: the one mutation records, it never executes ------------

#: Packages whose code executes research, jobs, reports, deliveries or exchange
#: calls. The actions router must not reach any of them, even transitively -
#: and with no exception: the timeframe table it validates settings with is the
#: neutral app.timeframes, outside app.collectors (P7S5B1B-01).
EXECUTION_PACKAGES = (
    "app.scheduler", "app.reporting", "app.research", "app.evaluation", "app.backtest",
    "app.tracking", "app.strategies", "app.browser", "app.collectors",
)
#: Everything the actions router reaches, exactly. A new transitive import
#: changes this set and must be reviewed, not absorbed.
ACTIONS_REACH = frozenset({
    "app.api.dependencies", "app.api.routes.actions", "app.api.routes.operations",
    "app.config", "app.config.settings", "app.database.base",
    "app.database.identity", "app.database.manual_research_read",
    "app.database.manual_research_write", "app.database.market_data_read",
    "app.database.models", "app.database.operations_read", "app.database.session",
    "app.errors", "app.observability", "app.redaction", "app.timeframes",
})


def _reach(graph: dict[str, frozenset[str]], start: str) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        module = stack.pop()
        if module not in seen:
            seen.add(module)
            stack.extend(graph.get(module, ()))
    return seen


def test_the_actions_router_reaches_no_execution_code() -> None:
    root = Path(__file__).resolve().parents[2]
    graph = build_import_graph(root, scope="all")
    assert "app.api.routes.actions" in graph
    forbidden = {
        module for module in graph
        if module.startswith(tuple(f"{package}." for package in EXECUTION_PACKAGES))
        or module in EXECUTION_PACKAGES
    }
    for start in ("app.api.routes.actions", "app.database.manual_research_write",
                  "app.config.settings"):
        trail = find_path(graph, start, forbidden)
        assert trail is None, " -> ".join(trail or [])
    reached = {module for module in _reach(graph, "app.api.routes.actions")
               if module.startswith("app")}
    assert reached == ACTIONS_REACH


# --- the same boundary, observed at runtime ---------------------------------------
#
# The static graph above records the module a ``from a.b.c import x`` names, but
# Python also executes ``a/__init__.py`` and ``a/b/__init__.py`` first. That gap
# hid P7S5B1B-01: Settings imported app.collectors.timeframes, and executing
# app/collectors/__init__.py loaded the exchange client and ccxt into every API
# process. These tests run a fresh interpreter and read sys.modules, so package
# __init__ side effects are observed, not inferred.

_EXCHANGE_CODE = ("app.collectors", "ccxt")
_NEVER_IN_THE_API = ("app.collectors", "ccxt", "app.scheduler", "app.reporting", "app.research")
#: What serving the action may load at all: API plumbing, config and persistence.
_ACTIONS_RUNTIME = frozenset({
    "app.api", "app.config", "app.database", "app.errors", "app.observability",
    "app.redaction", "app.timeframes",
})


def _fresh_interpreter(code: str) -> dict:
    import json
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]
    env = {key: value for key, value in __import__("os").environ.items()
           if key not in ("DATABASE_URL", "ATLAS_TEST_DATABASE_URL")}
    env["PYTHONPATH"] = str(root)
    result = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=root, env=env,
                            capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def _matching(modules: list[str], prefixes: tuple[str, ...]) -> list[str]:
    return sorted(m for m in modules
                  if any(m == p or m.startswith(p + ".") for p in prefixes))


def test_the_api_application_loads_no_exchange_scheduler_or_reporting_code() -> None:
    loaded = _fresh_interpreter("""
        import json, sys
        import app.api.app
        from app.config import Settings
        app.api.app.create_app(Settings(_env_file=None))
        print(json.dumps(sorted(sys.modules)))
    """)
    assert _matching(loaded, _NEVER_IN_THE_API) == []


def test_a_real_submission_loads_only_api_config_and_persistence_code(tmp_path: Path) -> None:
    """The action route alone, serving an accepted request end to end."""
    out = _fresh_interpreter(f"""
        import json, sys, hashlib
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.routes import actions
        from app.config import Settings
        from app.database import session as session_module
        from app.database.base import Base
        from app.database.models import HypothesisRecord, SpecificationRecord

        settings = Settings(_env_file=None, environment="test",
                            database_url=r"sqlite+pysqlite:///{tmp_path / 'runtime.sqlite3'}",
                            research_run_requests_enabled=True)
        Base.metadata.create_all(session_module.get_engine(settings))
        with session_module.session_scope(settings) as db:
            db.add(HypothesisRecord(hypothesis_id="h", version=1, content_hash="0" * 64,
                   title="t", statement="s", rationale="r", content={{}},
                   symbol_list="BTC/USDT", timeframe="1h", status="validated",
                   author_type="human"))
            db.flush()
            db.add(SpecificationRecord(specification_id="s", version=1,
                   specification_hash=hashlib.sha256(b"s").hexdigest(), hypothesis_id="h",
                   hypothesis_version=1, name="n", declared_version="1", schema_version="1",
                   timeframe="1h", symbol_list="BTC/USDT", document={{}}, status="accepted",
                   validator_version="v", author_type="human"))
        app = FastAPI()
        app.state.settings = settings
        app.include_router(actions.router)
        response = TestClient(app, base_url="http://127.0.0.1:8000").post(
            "/actions/research-runs",
            content=json.dumps({{"specification_id": "s", "specification_version": 1,
                                "split_role": "validation"}}),
            headers={{"content-type": "application/json",
                     "idempotency-key": "runtime-boundary-0001"}})
        print(json.dumps({{"status": response.status_code, "modules": sorted(sys.modules)}}))
    """)
    assert out["status"] == 202
    app_packages = {".".join(m.split(".")[:2]) for m in out["modules"] if m.startswith("app.")}
    assert app_packages <= _ACTIONS_RUNTIME, sorted(app_packages - _ACTIONS_RUNTIME)
    assert _matching(out["modules"], _EXCHANGE_CODE) == []
