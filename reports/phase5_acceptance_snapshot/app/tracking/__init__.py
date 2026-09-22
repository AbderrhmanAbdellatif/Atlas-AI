"""Phase 5: a read-only registry over the records Phases 2-4 wrote.

Nothing in this package writes. It exists because the system could produce
evidence long before it could *read* its own evidence back: until Phase 5 the
only readers were tests and smoke scripts, and a result nobody can query is
a result nobody can check.

Re-exported lazily (PEP 562) for the reason ``app/backtest`` is: importing
one submodule must not pull in the rest, and an eager package import is what
made ``import app.strategies`` fail on a clean interpreter before Phase 4
repaired it (docs/phase-4.md §12).
"""

from __future__ import annotations

from typing import Any

#: Public name -> the submodule that defines it. One table, so the surface
#: and the lazy loader cannot drift apart.
_EXPORTS: dict[str, str] = {
    "EvaluationFilter": "app.tracking.repository",
    "ExperimentFilter": "app.tracking.repository",
    "evaluations": "app.tracking.repository",
    "experiment_by_id": "app.tracking.repository",
    "experiments": "app.tracking.repository",
    "held_out_consultations": "app.tracking.repository",
    "ProvenanceChain": "app.tracking.provenance",
    "ProvenanceLink": "app.tracking.provenance",
    "resolve_provenance": "app.tracking.provenance",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    return getattr(import_module(_EXPORTS[name]), name)


def __dir__() -> list[str]:
    return __all__
