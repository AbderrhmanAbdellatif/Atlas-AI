"""Phase 1 research-database schema.

Only the audit table exists at this stage. Market data, research findings,
strategy proposals and experiment tables arrive in Phases 2, 4 and 5 as
separate Alembic revisions - the schema grows by migration, never by
hand-editing a live database.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, validates
from sqlalchemy.types import JSON

from app.database.base import Base, TimestampMixin, UtcDateTime, utcnow

# JSONB on PostgreSQL, plain JSON on SQLite (used by the local test suite).
JSONVariant = JSON().with_variant(JSONB(), "postgresql")


class EventSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class SystemEvent(TimestampMixin, Base):
    """Append-only audit trail of everything the system does.

    Used by the scheduler, collectors and the research agent so that any
    report can be traced back to the run that produced it. Rows are never
    updated or deleted by application code.
    """

    __tablename__ = "system_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, nullable=False, index=True
    )
    component: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[EventSeverity] = mapped_column(
        String(16), default=EventSeverity.INFO, nullable=False
    )
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # Free-form context. Must never contain secrets - see app.observability.
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)

    # Two layers, on purpose. The annotation is only a type hint: SQLAlchemy
    # stores whatever string it is given, so an out-of-range severity used to
    # land in the audit trail silently (QA-008). The validator rejects it in
    # the application, and the CHECK constraint rejects it at the database -
    # including for writers that never go through this class.
    __table_args__ = (
        Index("ix_system_events_component_occurred_at", "component", "occurred_at"),
        CheckConstraint(
            "severity IN ('info', 'warning', 'error')",
            name="severity_allowed_values",
        ),
    )

    @validates("severity")
    def _validate_severity(self, _key: str, value: object) -> str:
        """Reject any severity outside EventSeverity, before it is flushed."""
        if isinstance(value, EventSeverity):
            return value.value
        try:
            return EventSeverity(value).value
        except ValueError:
            raise ValueError(
                f"invalid severity {value!r}; allowed values are {EventSeverity.values()}"
            ) from None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<SystemEvent id={self.id} component={self.component!r} "
            f"type={self.event_type!r} severity={self.severity}>"
        )
