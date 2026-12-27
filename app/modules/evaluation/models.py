import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp


class BaselineEvaluation(Base):
    """A centralized baseline compared with one Federated Learning job (FR-105)."""

    __tablename__ = "baseline_evaluation"

    id: Mapped[PrimaryKey]
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("training_job.id"), index=True)
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    state: Mapped[str] = mapped_column(String(20), default="Queued")
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[Timestamp]
    completed_at: Mapped[Timestamp | None]

    __table_args__ = (
        CheckConstraint("state IN ('Queued', 'Running', 'Completed', 'Failed')", name="state"),
    )
