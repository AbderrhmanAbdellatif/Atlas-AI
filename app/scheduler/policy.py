"""The unattended held-out permission from phase-6.md section 2, as data.

This gate does not read evidence, spend a budget, write attempts or run jobs.
It precedes the callback that uses the accepted Phase 4/5 public services;
their derived-budget enforcement still applies, even when this gate permits.
Retrieving an already-persisted TEST report is not a new consultation.
Rebuilding a TEST-dependent report can be one: its evidence must be classified
by the concrete job, not by a caller-controlled payload flag.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.database.models import JobErrorClass
from app.scheduler.runner import JobCallable, JobContext, JobResult


def _require_bool(value: bool) -> None:
    # In particular, "false" must not become a truthy permission. Environment
    # parsing belongs to Settings; this small policy accepts typed data only.
    if type(value) is not bool:
        raise TypeError("held-out policy flags must be bool")


@dataclass(frozen=True)
class HeldOutPolicy:
    """An immutable snapshot of the additional scheduling permission.

    A permitted decision says nothing about the remaining Phase 4/5 budget.
    Neither this object nor a JobContext may authorise or bypass that budget.
    """

    allow_new_test_consultation: bool = False

    def __post_init__(self) -> None:
        _require_bool(self.allow_new_test_consultation)

    @classmethod
    def from_settings(cls, settings: Settings) -> HeldOutPolicy:
        return cls(allow_new_test_consultation=settings.atlas_allow_new_test_consultation)

    def check(self, *, requires_new_test_consultation: bool) -> JobResult | None:
        """Return a terminal skip when refused, otherwise no refusal.

        The required argument is the operation's requirement, not whether
        TEST evidence happens to appear in a retrieved persisted report.
        Omitting or supplying a non-boolean classification fails closed.
        """
        _require_bool(requires_new_test_consultation)
        if requires_new_test_consultation and not self.allow_new_test_consultation:
            return JobResult.skipped(JobErrorClass.TEST_CONSULTATION_NOT_AUTHORISED)
        return None

    def guard(
        self, work: JobCallable, *, requires_new_test_consultation: bool
    ) -> JobCallable:
        """Wrap work for ``run_scheduled_job(work=...)`` without changing it.

        The concrete job must classify its operation before binding this
        callback. Do not derive permission from JobContext.config or from
        report-payload declarations. The runner alone owns locks, attempts,
        transactions and error handling; a refusal follows its normal SKIPPED
        lifecycle. Allowed work receives the original context unchanged.

        This is a composition boundary for later jobs, not a sandbox for
        arbitrary Python callbacks. Step 6 adds no concrete research jobs.
        """
        _require_bool(requires_new_test_consultation)
        if not callable(work):
            raise TypeError("held-out policy work must be callable")

        def guarded(context: JobContext) -> JobResult:
            refused = self.check(requires_new_test_consultation=requires_new_test_consultation)
            if refused is not None:
                return refused
            return work(context)

        return guarded
