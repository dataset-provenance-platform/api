import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp, choice
from app.core.states import JobState, TrainingMode
from app.modules.jobs.templates import OWN_DESIGN


class TrainingTemplate(Base):
    """Training code that is already installed on the nodes. Researchers cannot add any."""

    __tablename__ = "training_template"

    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    version: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(String(500))
    modes: Mapped[list[str]] = mapped_column(JSONB)
    # Per hyperparameter: minimum, maximum and default value.
    bounds: Mapped[dict[str, dict[str, float]]] = mapped_column(JSONB)
    active: Mapped[bool] = mapped_column(default=True)

    @property
    def needs_model(self) -> bool:
        """True for the template that builds its network from a researcher's design."""
        return self.id == OWN_DESIGN


class TrainingJob(Base):
    __tablename__ = "training_job"

    id: Mapped[PrimaryKey]
    researcher_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    mode: Mapped[TrainingMode] = mapped_column(choice(TrainingMode, "mode"))
    template_id: Mapped[str] = mapped_column(ForeignKey("training_template.id"))
    template_version: Mapped[str] = mapped_column(String(20))
    # The researcher's own model, for the template that trains a design
    own_model_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("own_model.id"), index=True)
    hyperparameters: Mapped[dict[str, float]] = mapped_column(JSONB)
    state: Mapped[JobState] = mapped_column(choice(JobState, "state"), default=JobState.QUEUED)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    progress_total: Mapped[int] = mapped_column(Integer)
    max_runtime_minutes: Mapped[int] = mapped_column(Integer)
    queued_at: Mapped[Timestamp]
    started_at: Mapped[Timestamp | None]
    ended_at: Mapped[Timestamp | None]
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    # Dispatch retries while a node does not respond.
    first_dispatch_failure_at: Mapped[Timestamp | None]
    next_dispatch_at: Mapped[Timestamp | None]
    last_contact_at: Mapped[Timestamp | None]
    # Set until the aggregation server has confirmed that it stopped (FL jobs).
    stop_pending: Mapped[bool] = mapped_column(default=False)
    # Final aggregate results; filled only for Completed jobs.
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result_hash: Mapped[str | None] = mapped_column(String(64))
    model_file: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        CheckConstraint("max_runtime_minutes BETWEEN 10 AND 240", name="runtime_range"),
        CheckConstraint(
            "(state = 'Completed') = (result_hash IS NOT NULL)", name="result_only_when_completed"
        ),
        Index("ix_training_job_queue", "state", "mode", "queued_at"),
        Index("ix_training_job_researcher", "researcher_id", "queued_at"),
    )


class TrainingJobRequest(Base):
    """An approved request, and the node that serves it, used by a job."""

    __tablename__ = "training_job_request"

    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("training_job.id"), primary_key=True)
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("access_request.id"), primary_key=True)
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("owner_node.id"), index=True)
    participant_status: Mapped[str] = mapped_column(String(300), default="Waiting")
    # Set until the node has confirmed that it stopped working on the job.
    stop_pending: Mapped[bool] = mapped_column(default=False)


class TrainingMetric(Base):
    """Aggregate measurements of one epoch or round. Never an individual client update."""

    __tablename__ = "training_metric"

    id: Mapped[PrimaryKey]
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("training_job.id"))
    step: Mapped[int] = mapped_column(Integer)
    client_count: Mapped[int | None] = mapped_column(Integer)
    # Request IDs of the clients that returned an update in this round.
    responding_requests: Mapped[list[str] | None] = mapped_column(JSONB)
    example_count: Mapped[int] = mapped_column(Integer)
    accuracy: Mapped[float] = mapped_column(Float)
    macro_f1: Mapped[float] = mapped_column(Float)
    loss: Mapped[float] = mapped_column(Float)
    duration_seconds: Mapped[float] = mapped_column(Float)
    bytes_sent: Mapped[int | None] = mapped_column(BigInteger)
    bytes_received: Mapped[int | None] = mapped_column(BigInteger)
    recorded_at: Mapped[Timestamp]

    __table_args__ = (UniqueConstraint("job_id", "step"),)
