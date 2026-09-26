"""Step 6: unattended permission is separate from the existing TEST budget."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import JobAttemptStatus, JobErrorClass
from app.evaluation.selection import TestBudgetExceeded as BudgetExceeded
from app.evaluation.selection import authorise_test_consultation
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.runner import JobContext, JobResult


@pytest.fixture
def context() -> JobContext:
    return JobContext(
        job_type="run_research", scheduled_for=datetime(2026, 9, 26, tzinfo=UTC),
        logical_job_key="key", scheduled_job_id="job", attempt=1,
        correlation_id="correlation", config={"allow_new_test_consultation": True},
    )


def test_default_permission_refuses_before_work_even_with_context_override(context):
    def forbidden(ctx):
        pytest.fail("TEST work must not be reached")

    result = HeldOutPolicy().guard(forbidden, requires_new_test_consultation=True)(context)
    assert result.status is JobAttemptStatus.SKIPPED
    assert result.error_class is JobErrorClass.TEST_CONSULTATION_NOT_AUTHORISED
    assert result.detail is None
    assert result.report_id is None


@pytest.mark.parametrize("operation", ["public_collection", "development", "validation",
                                      "report_without_new_test", "retrieve_persisted_test_report"])
@pytest.mark.parametrize("permission", [False, True])
def test_non_consulting_work_gets_original_context_and_result(context, operation, permission):
    seen = []
    result = JobResult.succeeded(detail={"report_kind": operation})

    def work(ctx):
        seen.append(ctx)
        return result

    guarded = HeldOutPolicy(permission).guard(work, requires_new_test_consultation=False)
    assert guarded(context) is result
    assert seen == [context]
    assert seen[0] is context


@pytest.mark.parametrize("failure_type", [RuntimeError, KeyboardInterrupt, SystemExit])
def test_allowed_work_exception_remains_identical(context, failure_type):
    failure = failure_type("SYNTHETIC-PRIVATE-MESSAGE")

    def work(ctx):
        raise failure

    with pytest.raises(failure_type) as caught:
        HeldOutPolicy(True).guard(work, requires_new_test_consultation=True)(context)
    assert caught.value is failure


@pytest.mark.parametrize("bad", [None, 0, 1, "false", "true", [], {}])
def test_non_boolean_classification_or_permission_is_refused(bad):
    with pytest.raises(TypeError, match="must be bool"):
        HeldOutPolicy(bad)
    policy = HeldOutPolicy()
    with pytest.raises(TypeError, match="must be bool"):
        policy.check(requires_new_test_consultation=bad)
    with pytest.raises(TypeError, match="must be bool"):
        policy.guard(lambda ctx: JobResult.succeeded(), requires_new_test_consultation=bad)


def test_requirement_cannot_be_omitted():
    with pytest.raises(TypeError):
        HeldOutPolicy().guard(lambda ctx: JobResult.succeeded())
    with pytest.raises(TypeError):
        HeldOutPolicy().check()
    with pytest.raises(TypeError, match="must be callable"):
        HeldOutPolicy().guard(None, requires_new_test_consultation=True)


def test_policy_is_frozen_settings_snapshot(context):
    settings = Settings(_env_file=None, atlas_allow_new_test_consultation=False)
    policy = HeldOutPolicy.from_settings(settings)
    settings.atlas_allow_new_test_consultation = True
    with pytest.raises(FrozenInstanceError):
        policy.allow_new_test_consultation = True
    assert policy.check(requires_new_test_consultation=True).status is JobAttemptStatus.SKIPPED


@pytest.mark.parametrize("raw, expected", [(None, False), ("false", False), ("true", True),
                                          ("0", False), ("1", True)])
def test_exact_configuration_variable(monkeypatch, raw, expected):
    monkeypatch.delenv("ATLAS_ALLOW_NEW_TEST_CONSULTATION", raising=False)
    # An unprefixed similarly named variable must not grant permission.
    monkeypatch.setenv("ALLOW_NEW_TEST_CONSULTATION", "true")
    if raw is not None:
        monkeypatch.setenv("ATLAS_ALLOW_NEW_TEST_CONSULTATION", raw)
    settings = Settings(_env_file=None)
    assert HeldOutPolicy.from_settings(settings).allow_new_test_consultation is expected


def test_invalid_environment_value_is_rejected(monkeypatch):
    monkeypatch.setenv("ATLAS_ALLOW_NEW_TEST_CONSULTATION", "sometimes")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_permission_cannot_override_phase5_derived_budget(context, db_session: Session):
    settings = Settings(_env_file=None, atlas_allow_new_test_consultation=True,
                        max_test_consultations_per_specification=0)

    def work(ctx):
        # Real accepted budget enforcement on the disposable SQLite ledger,
        # not a fake callback that merely pretends to reject an exhausted budget.
        authorise_test_consultation(db_session, "a" * 64, settings=settings)
        pytest.fail("scheduling permission must not bypass the budget")

    with pytest.raises(BudgetExceeded):
        HeldOutPolicy.from_settings(settings).guard(
            work, requires_new_test_consultation=True
        )(context)


def test_refusal_is_silent_and_does_not_render_context(context, capsys):
    context.config.update(password="SYNTHETIC-SECRET", token=b"SYNTHETIC-BYTES")
    HeldOutPolicy().guard(lambda ctx: pytest.fail("called"),
                         requires_new_test_consultation=True)(context)
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""
