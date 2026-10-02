"""Step 12: the research job, the report job and the public Phase 5 report façade.

No database here: definitions, classification, the façade's surface and the
import rule of docs/phase-6.md S6/S6.1. The composition is proved on
PostgreSQL in tests/integration/test_scheduler_step12_postgres.py.
"""
from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.database.models import JobAttemptStatus, JobErrorClass, ResearchVerdict
from app.evaluation import report as phase5_report
from app.scheduler import research_jobs as jobs
from app.scheduler.research_jobs import (
    RESEARCH_REQUIRES_NEW_TEST_CONSULTATION,
    ReportJob,
    ResearchJob,
    ScheduledJobDefinitionError,
    research_result,
)

ROOT = Path(__file__).resolve().parents[2]
SPEC = "a" * 64


# --- definitions -------------------------------------------------------------------

@pytest.mark.parametrize("role", ["development", "validation"])
def test_a_research_job_runs_on_in_sample_roles(role):
    job = ResearchJob("spec-1", 1, role, 3600)
    assert job.config() == {"cadence_seconds": 3600, "specification_id": "spec-1",
                            "specification_version": 1, "split_role": role}


@pytest.mark.parametrize("role", ["test", "full", "", "TEST"])
def test_a_research_job_can_never_name_the_held_out_window(role):
    with pytest.raises(ScheduledJobDefinitionError):
        ResearchJob("spec-1", 1, role, 3600)


def test_research_never_requires_a_new_test_consultation():
    assert RESEARCH_REQUIRES_NEW_TEST_CONSULTATION is False


@pytest.mark.parametrize("fields", [
    dict(specification_id="", specification_version=1, split_role="development",
         cadence_seconds=1),
    dict(specification_id="s", specification_version=0, split_role="development",
         cadence_seconds=1),
    dict(specification_id="s", specification_version=True, split_role="development",
         cadence_seconds=1),
    dict(specification_id="s", specification_version=1, split_role="development",
         cadence_seconds=-1),
])
def test_research_job_fields_are_validated(fields):
    with pytest.raises(ScheduledJobDefinitionError):
        ResearchJob(**fields)


@pytest.mark.parametrize("role,requires", [("development", False), ("validation", False),
                                           ("test", True)])
def test_the_report_job_classifies_its_test_requirement_from_its_definition(role, requires):
    job = ReportJob(SPEC, role, 86400)
    assert job.requires_new_test_consultation is requires
    assert job.config()["split_role"] == role
    assert job.config()["report_kind"] == "walk_forward_summary"


@pytest.mark.parametrize("role", ["full", "", "Development"])
def test_an_unknown_report_role_is_refused(role):
    with pytest.raises(ScheduledJobDefinitionError):
        ReportJob(SPEC, role, 86400)


def test_a_changed_cadence_is_a_different_identity():
    assert ReportJob(SPEC, "development", 3600).config() != ReportJob(SPEC, "development",
                                                                      7200).config()


# --- classification ----------------------------------------------------------------

def test_research_result_succeeds_with_pointers_only():
    evaluation = SimpleNamespace(evaluation_id="e1", experiment_id="x1",
                                 verdict=ResearchVerdict.SUPPORTED_IN_SAMPLE.value)
    result = research_result(evaluation)
    assert result.status is JobAttemptStatus.SUCCEEDED
    assert result.detail == {"evaluation_id": "e1", "experiment_id": "x1"}


def test_research_that_could_not_judge_is_a_skip_not_a_fault():
    evaluation = SimpleNamespace(evaluation_id="e1", experiment_id=None,
                                 verdict=ResearchVerdict.INVALID_DATA.value)
    result = research_result(evaluation)
    assert result.status is JobAttemptStatus.SKIPPED
    assert result.error_class is JobErrorClass.NO_QUALIFYING_EVIDENCE


def test_every_refusal_category_has_a_s10_outcome():
    assert jobs._REFUSAL_OUTCOMES == {
        phase5_report.REFUSAL_NO_EVIDENCE: JobErrorClass.NO_QUALIFYING_EVIDENCE,
        phase5_report.REFUSAL_BUDGET: JobErrorClass.TEST_BUDGET_EXHAUSTED,
        phase5_report.REFUSAL_EVIDENCE: JobErrorClass.REPORT_EVIDENCE_REFUSED,
    }


# --- the façade (S6.1) ----------------------------------------------------------------

def test_the_facade_accepts_a_query_and_an_instant_never_evidence():
    parameters = set(inspect.signature(phase5_report.build_evaluation_report).parameters)
    assert parameters == {"session", "specification_hash", "split_role", "as_of", "exchange",
                          "symbol", "timeframe", "report_id", "reuse_identical", "settings"}
    for forbidden in ("metrics", "aggregates", "aggregate", "ranking", "citations",
                      "evidence", "payload", "suitability", "provenance"):
        assert forbidden not in parameters


def test_refusals_map_to_safe_codes_without_message_text():
    from app.evaluation.aggregate import AggregationError
    from app.evaluation.selection import SelectionReason, TestBudgetExceeded
    from app.evaluation.trusted import TrustedEvidenceError, TrustReason

    secret = "QA12_SECRET_IN_MESSAGE"
    cases = [
        (TestBudgetExceeded(SPEC, 1, 1), phase5_report.REFUSAL_BUDGET, "test_budget_exceeded"),
        (AggregationError("no_runs", secret), phase5_report.REFUSAL_NO_EVIDENCE, "no_runs"),
        (TrustedEvidenceError(TrustReason.METRICS_NOT_REPRODUCIBLE, secret),
         phase5_report.REFUSAL_EVIDENCE, "metrics_not_reproducible"),
        (phase5_report.ReportError(SelectionReason.AS_OF_PRECEDES_EVIDENCE.value, secret),
         phase5_report.REFUSAL_EVIDENCE, "as_of_precedes_evidence"),
        (phase5_report.IncompleteProvenanceError(("x",)), phase5_report.REFUSAL_EVIDENCE,
         "incomplete_provenance"),
        (phase5_report.ReportError("metric_not_exact", secret), phase5_report.REFUSAL_OTHER,
         "metric_not_exact"),
    ]
    for error, category, reason in cases:
        built = phase5_report._refusal(error)
        assert (built.status, built.category, built.reason) == (
            phase5_report.REPORT_REFUSED, category, reason)
        assert secret not in repr(built)


# --- the import rule (S6, S6.1) -------------------------------------------------------

FORBIDDEN = ("app.evaluation.aggregate", "app.evaluation.selection",
             "app.evaluation.suitability", "app.evaluation.trusted")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


@pytest.mark.parametrize("path", sorted((ROOT / "app" / "scheduler").glob("*.py")),
                         ids=lambda p: p.name)
def test_the_scheduler_imports_phase5_only_through_the_public_report_module(path):
    phase5 = {name for name in _imports(path) if name.startswith("app.evaluation")}
    assert not {name for name in phase5 if name.startswith(FORBIDDEN)}, path.name
    assert phase5 <= {"app.evaluation", "app.evaluation.report"}, (path.name, phase5)


@pytest.mark.parametrize("path", sorted((ROOT / "app" / "reporting").glob("*.py")),
                         ids=lambda p: p.name)
def test_reporting_imports_no_phase5_computation(path):
    assert not {name for name in _imports(path) if name.startswith(FORBIDDEN)}, path.name


def test_the_jobs_reach_the_facade_and_the_formatter_not_a_rebuild():
    source = inspect.getsource(jobs)
    assert "build_evaluation_report" in source and "format_report" in source
    for name in ("aggregate_runs", "build_payload", "persist_report", "judge_suitability",
                 "reconstruct_report", "authorise_test_consultation"):
        assert name not in source, name
