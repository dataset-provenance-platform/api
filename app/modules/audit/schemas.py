import uuid
from datetime import date
from typing import Any

from pydantic import Field

from app.core.schemas import Body, Schema, UtcTime
from app.modules.audit.actions import Action


class AuditFilter(Body):
    date_from: date | None = None
    date_to: date | None = None
    actor: str | None = Field(default=None, max_length=12, description="Pseudonym of the actor")
    action: Action | None = None


class AuditEntryView(Schema):
    id: uuid.UUID
    occurred_at: UtcTime
    actor_pseudonym: str | None
    action: str
    target: str | None
    outcome: str
    source_ip: str | None
    reason: str | None
    correlation_id: str
    details: dict[str, Any]
