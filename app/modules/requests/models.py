import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp, choice
from app.core.states import RequestState, ResearchCategory, TrainingMode


class AccessRequest(Base):
    __tablename__ = "access_request"

    id: Mapped[PrimaryKey]
    researcher_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dataset.id"))
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dataset_version.id"))
    intended_use: Mapped[str] = mapped_column(Text)
    category: Mapped[ResearchCategory] = mapped_column(choice(ResearchCategory, "category"))
    training_mode: Mapped[TrainingMode] = mapped_column(choice(TrainingMode, "training_mode"))
    requested_days: Mapped[int] = mapped_column(Integer)
    approved_days: Mapped[int | None] = mapped_column(Integer)
    accepted_template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("license_template_version.id")
    )
    accepted_license_reference: Mapped[str] = mapped_column(String(64))
    license_accepted_at: Mapped[Timestamp]
    state: Mapped[RequestState] = mapped_column(
        choice(RequestState, "state"), default=RequestState.PENDING
    )
    # Reason for a rejection or a revocation, written by the owner.
    decision_reason: Mapped[str | None] = mapped_column(String(500))
    submitted_at: Mapped[Timestamp]
    decided_at: Mapped[Timestamp | None]
    expires_at: Mapped[Timestamp | None]

    __table_args__ = (
        CheckConstraint("requested_days BETWEEN 7 AND 90", name="requested_days_range"),
        CheckConstraint("approved_days BETWEEN 7 AND requested_days", name="approved_days_range"),
        CheckConstraint("char_length(intended_use) BETWEEN 100 AND 2000", name="use_length"),
        Index(
            "uq_access_request_open",
            "researcher_id",
            "dataset_id",
            unique=True,
            postgresql_where=text("state IN ('Pending', 'Approved')"),
        ),
        Index("ix_access_request_researcher", "researcher_id", "dataset_id", "state", "expires_at"),
        Index("ix_access_request_dataset", "dataset_id", "state", "submitted_at"),
    )
