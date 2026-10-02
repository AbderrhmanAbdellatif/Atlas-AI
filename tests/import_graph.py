"""A static import graph of the ``app`` package, built without importing it.

Phase 6 introduces `app/scheduler/` and `app/reporting/`, and the architectural
rule is one-way: Phase 1-5 must never depend on them. A grep for the string
``app.scheduler`` cannot prove that, because the dependency that matters is the
one nobody wrote on purpose:

    app.evaluation.report  ->  some shared helper  ->  app.scheduler.runner

So the graph is built from the **AST**: every module under ``app/`` is parsed,
its import statements are resolved to module names, and reachability is a
breadth-first walk. Nothing is imported at runtime - importing the application
to inspect it would execute module-level code (settings construction, logger
configuration, SQLAlchemy model registration) and make the analysis depend on
the very thing it is auditing.

What the resolver handles:

* absolute imports - ``import app.evaluation.report``, ``from app.x import y``;
* relative imports - ``from . import x``, ``from ..tracking import y``, at any
  level, resolved against the importing module's package;
* package ``__init__`` - ``app/scheduler/__init__.py`` is the module
  ``app.scheduler``, so importing the package is an edge to it;
* ``from package import module`` - the imported name may be a submodule or an
  attribute. Both readings are recorded as candidates and then filtered to the
  ones that are really modules, so ``from app.scheduler import runner`` is an
  edge even while ``runner`` does not exist yet (it resolves to the package).

**Intentionally not detected**, and excluded by design rather than oversight:

* ``importlib.import_module(name)`` and ``__import__(name)`` where the name is
  computed at runtime. A static analyser cannot resolve a string it cannot
  see, and pretending otherwise would be worse than saying so.
* Imports performed by third-party machinery on our behalf - entry points,
  plugin discovery, ``pkgutil.walk_packages``. Phase 6 adds none of these; if
  it ever does, the rule is that the *registration site* must be a module this
  graph can see.

Two scopes, because two different questions are being asked:

``scope="all"`` (the default)
    Every import statement anywhere in the file, including inside functions and
    inside ``if TYPE_CHECKING:``. This is the right graph for a **layering**
    rule: a deferred import of the scheduler from Phase 5 would still be Phase 5
    depending on Phase 6, whatever line it sits on.

``scope="module"``
    Only the imports Python actually executes when the module is first
    imported - top-level statements, excluding ``if TYPE_CHECKING:`` blocks.
    This is the right graph for a **cycle** rule, because a cycle is only a
    cycle if the interpreter has to resolve it. This codebase breaks cycles on
    purpose with function-level imports (``app/evaluation/trusted.py`` imports
    ``build_payload`` inside the function that needs it), and a checker that
    called those cycles would be reporting the fix as the fault.
"""

from __future__ import annotations

import ast
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

#: The package under audit.
ROOT_PACKAGE = "app"


def _module_name(path: Path, root: Path) -> str:
    """The dotted name of the module a file defines.

    ``app/scheduler/__init__.py`` is ``app.scheduler`` - the package itself -
    so an import of the package is an edge to that node rather than to nothing.
    """
    relative = path.relative_to(root).with_suffix("")
    parts = list(relative.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _iter_modules(root: Path) -> Iterator[tuple[str, Path, bool]]:
    """Every module, its file, and whether it *is* a package."""
    for path in sorted((root / ROOT_PACKAGE).rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        yield _module_name(path, root), path, path.name == "__init__.py"


def _resolve_relative(
    module: str, *, is_package: bool, level: int, tail: str | None
) -> str | None:
    """Resolve ``from ..x import y`` against the importing module's package.

    One dot means "the package this file belongs to". For an ordinary module
    that is its parent (``app.pkg.importer`` -> ``app.pkg``); for a package's
    own ``__init__`` it is the package itself (``app.pkg`` -> ``app.pkg``),
    because the file *is* the package. Getting this backwards silently
    misdirects every relative import by one level.
    """
    parts = module.split(".")
    drop = level - 1 if is_package else level
    base = parts[: len(parts) - drop] if drop <= len(parts) else []
    if not base:
        return None
    if tail:
        base = [*base, *tail.split(".")]
    return ".".join(base)


def _targets(
    module: str,
    node: ast.Import | ast.ImportFrom,
    known: frozenset[str],
    *,
    is_package: bool,
) -> Iterator[str]:
    """The modules an import statement actually depends on.

    ``from X import y`` is resolved to the **most specific** module it names.
    When ``X.y`` is a submodule that is the dependency, and the edge to ``X``
    is an artefact of how Python loads packages rather than something the
    author expressed - counting it turns every package that re-exports its own
    submodule into a false cycle. When ``X.y`` is an attribute (a class, a
    function), the dependency is ``X`` itself.
    """
    if isinstance(node, ast.Import):
        for alias in node.names:
            resolved = _nearest_known(alias.name, known)
            if resolved is not None:
                yield resolved
        return

    target = (
        _resolve_relative(
            module, is_package=is_package, level=node.level, tail=node.module
        )
        if node.level
        else node.module
    )
    if not target:
        return
    specific = [
        f"{target}.{alias.name}" for alias in node.names if alias.name != "*"
    ]
    submodules = [name for name in specific if name in known]
    if submodules:
        yield from submodules
        return
    resolved = _nearest_known(target, known)
    if resolved is not None:
        yield resolved


def _nearest_known(name: str, known: frozenset[str]) -> str | None:
    """Map a reference onto the closest module that actually exists.

    ``app.database.models.SystemEvent`` is an attribute of
    ``app.database.models``; walking up the dotted name finds the module the
    reference really reaches.
    """
    parts = name.split(".")
    while parts:
        candidate = ".".join(parts)
        if candidate in known:
            return candidate
        parts.pop()
    return None


def _is_type_checking_guard(node: ast.stmt) -> bool:
    """``if TYPE_CHECKING:`` - syntactically top level, never executed."""
    if not isinstance(node, ast.If):
        return False
    test = node.test
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def _import_nodes(tree: ast.Module, scope: str) -> Iterator[ast.Import | ast.ImportFrom]:
    if scope == "all":
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                yield node
        return
    if scope != "module":
        raise ValueError(f"scope must be 'all' or 'module', got {scope!r}")
    for node in tree.body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            yield node
        elif _is_type_checking_guard(node):
            continue


def build_import_graph(root: Path, *, scope: str = "all") -> dict[str, frozenset[str]]:
    """Map every ``app`` module to the ``app`` modules it imports.

    ``scope="all"`` for layering questions, ``scope="module"`` for cycles; the
    module docstring explains why the distinction is load-bearing.
    """
    modules = {name: (path, is_package) for name, path, is_package in _iter_modules(root)}
    known = frozenset(modules)
    graph: dict[str, frozenset[str]] = {}
    for module, (path, is_package) in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        edges: set[str] = set()
        for node in _import_nodes(tree, scope):
            for target in _targets(module, node, known, is_package=is_package):
                if target != module:
                    edges.add(target)
        graph[module] = frozenset(edges)
    return graph


def find_path(
    graph: dict[str, frozenset[str]], start: str, targets: Iterable[str]
) -> list[str] | None:
    """The shortest import chain from ``start`` into ``targets``, if any.

    A path rather than a boolean, because "something reaches the scheduler" is
    not an actionable failure message and "report -> helper -> runner" is.
    """
    wanted = set(targets)
    seen = {start}
    queue: deque[list[str]] = deque([[start]])
    while queue:
        trail = queue.popleft()
        for edge in sorted(graph.get(trail[-1], frozenset())):
            if edge in wanted:
                return [*trail, edge]
            if edge not in seen:
                seen.add(edge)
                queue.append([*trail, edge])
    return None


def _is_ancestor(parent: str, child: str) -> bool:
    return child.startswith(f"{parent}.")


def find_cycle(graph: dict[str, frozenset[str]]) -> list[str] | None:
    """Any import cycle, as the cycle itself.

    Edges between a package and its own descendants are skipped. Importing
    ``app.collectors.repository`` necessarily runs ``app/collectors/__init__.py``
    and that file necessarily re-exports its submodules; Python resolves this
    every day without trouble, and reporting it as a cycle would bury the real
    ones under structural noise.
    """
    WHITE, GREY, BLACK = 0, 1, 2
    colour = dict.fromkeys(graph, WHITE)

    def walk(node: str, trail: list[str]) -> list[str] | None:
        colour[node] = GREY
        for edge in sorted(graph.get(node, frozenset())):
            if _is_ancestor(edge, node) or _is_ancestor(node, edge):
                continue
            if colour.get(edge, BLACK) == GREY:
                return [*trail[trail.index(edge) :], edge] if edge in trail else [edge, node, edge]
            if colour.get(edge, BLACK) == WHITE:
                found = walk(edge, [*trail, edge])
                if found:
                    return found
        colour[node] = BLACK
        return None

    for node in sorted(graph):
        if colour[node] == WHITE:
            found = walk(node, [node])
            if found:
                return found
    return None


def descendants_of(packages: Iterable[str]) -> Callable[[str], bool]:
    """A predicate: is this module inside one of ``packages``?"""
    prefixes = tuple(packages)

    def inside(module: str) -> bool:
        return any(module == p or module.startswith(f"{p}.") for p in prefixes)

    return inside
