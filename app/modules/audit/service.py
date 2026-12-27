from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Select, select

from app.core.context import Context
from app.core.pagination import paginate
from app.core.schemas import Page
from app.modules.audit.actions import Action
from app.modules.audit.models import AuditLogEntry
from app.modules.audit.schemas import AuditEntryView, AuditFilter


def day_range(start: date | None, end: date | None) -> tuple[datetime | None, datetime | None]:
    """UTC instants that cover whole days, with the last day included."""
    first = datetime.combine(start, time.min, UTC) if start else None
    after = datetime.combine(end, time.min, UTC) + timedelta(days=1) if end else None
    return first, after


class AuditService:
    """Append-only: entries can be written and read, never changed (FR-076)."""

    def __init__(self, context: Context) -> None:
        self._context = context

    def record(
        self,
        action: Action,
        *,
        outcome: str = "Success",
        target: str | None = None,
        reason: str | None = None,
        actor_pseudonym: str | None = None,
        **details: Any,
    ) -> None:
        context = self._context
        actor = context.actor
        context.session.add(
            AuditLogEntry(
                occurred_at=context.now,
                actor_id=actor.account_id if actor else None,
                actor_pseudonym=actor_pseudonym or (actor.pseudonym if actor else None),
                action=action,
                target=target,
                outcome=outcome,
                source_ip=context.source_ip,
                reason=reason[:500] if reason else None,
                correlation_id=context.correlation_id,
                details=details,
            )
        )

    def record_refusal(self, action: Action, **entry: Any) -> None:
        """Write an entry that is kept although the current operation is rolled back."""
        with self._context.separate() as separate:
            separate.services.audit.record(action, outcome="Refused", **entry)

    def page(self, filters: AuditFilter, page: int) -> Page[AuditEntryView]:
        rows, total = paginate(self._context.session, self._query(filters), page)
        items = [AuditEntryView.model_validate(entry) for (entry,) in rows]
        return Page(items=items, page=page, total=total)

    def export(self, filters: AuditFilter) -> Iterable[AuditLogEntry]:
        self.record(Action.DATA_EXPORT, target="audit-log")
        return self._context.session.scalars(self._query(filters)).all()

    def refusals(self, action: Action) -> Iterable[AuditLogEntry]:
        query = select(AuditLogEntry).where(AuditLogEntry.action == action)
        return self._context.session.scalars(query.order_by(AuditLogEntry.occurred_at)).all()

    @staticmethod
    def _query(filters: AuditFilter) -> Select[tuple[AuditLogEntry]]:
        query = select(AuditLogEntry).order_by(
            AuditLogEntry.occurred_at.desc(), AuditLogEntry.id.desc()
        )
        first, after = day_range(filters.date_from, filters.date_to)
        if first:
            query = query.where(AuditLogEntry.occurred_at >= first)
        if after:
            query = query.where(AuditLogEntry.occurred_at < after)
        if filters.actor:
            query = query.where(AuditLogEntry.actor_pseudonym == filters.actor.strip().upper())
        if filters.action:
            query = query.where(AuditLogEntry.action == filters.action)
        return query
