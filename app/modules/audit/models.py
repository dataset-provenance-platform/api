import uuid
from typing import Any

from sqlalchemy import Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp


class AuditLogEntry(Base):
    """A security-relevant action. A database trigger refuses updates and deletes (FR-076c)."""

    __tablename__ = "audit_log_entry"

    id: Mapped[PrimaryKey]
    occurred_at: Mapped[Timestamp]
    actor_id: Mapped[uuid.UUID | None]
    actor_pseudonym: Mapped[str | None] = mapped_column(String(12))
    action: Mapped[str] = mapped_column(String(60))
    target: Mapped[str | None] = mapped_column(String(200))
    outcome: Mapped[str] = mapped_column(String(20))
    source_ip: Mapped[str | None] = mapped_column(String(45))
    reason: Mapped[str | None] = mapped_column(String(500))
    correlation_id: Mapped[str] = mapped_column(String(36))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    __table_args__ = (
        Index("ix_audit_log_entry_filters", "occurred_at", "actor_pseudonym", "action"),
        Index("ix_audit_log_entry_target", "target", "outcome"),
    )
