import uuid

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp, choice
from app.core.states import ModelRequestState, StartingPoint


class OwnModel(Base):
    """A model that a researcher designed (OM-06, OM-07). It never changes after it is saved.

    The design and the starting weights are only in the encrypted package. The other columns are
    what the owner of a dataset is told.
    """

    __tablename__ = "own_model"

    id: Mapped[PrimaryKey]
    researcher_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    name: Mapped[str] = mapped_column(String(80))
    purpose: Mapped[str] = mapped_column(String(500))
    # SHA-256 hash of the package before encryption. Owners approve it, and the chain keeps it.
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    layer_count: Mapped[int] = mapped_column(Integer)
    learned_numbers: Mapped[int] = mapped_column(Integer)
    starts_from: Mapped[StartingPoint] = mapped_column(choice(StartingPoint, "starts_from"))
    # Encrypted. Loaded only when it is needed, and erased when the researcher deletes the model.
    package: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[Timestamp]
    deleted_at: Mapped[Timestamp | None]

    __table_args__ = (
        CheckConstraint("(package IS NULL) = (deleted_at IS NOT NULL)", name="erased_when_deleted"),
        Index("ix_own_model_researcher", "researcher_id", "created_at"),
        Index(
            "uq_own_model_name",
            "researcher_id",
            "name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class ModelRequest(Base):
    """A researcher asks to train one own model under one access request (OM-09, OM-10)."""

    __tablename__ = "model_request"

    id: Mapped[PrimaryKey]
    access_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("access_request.id"))
    own_model_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("own_model.id"), index=True)
    state: Mapped[ModelRequestState] = mapped_column(
        choice(ModelRequestState, "state"), default=ModelRequestState.PENDING
    )
    # Why the owner does not allow the model
    reason: Mapped[str | None] = mapped_column(String(500))
    asked_at: Mapped[Timestamp]
    decided_at: Mapped[Timestamp | None]

    __table_args__ = (
        Index("ix_model_request_access", "access_request_id", "asked_at"),
        # The owner has one question at a time, and answers each model once.
        Index(
            "uq_model_request_pending",
            "access_request_id",
            unique=True,
            postgresql_where=text("state = 'Pending'"),
        ),
        Index(
            "uq_model_request_approved",
            "access_request_id",
            "own_model_id",
            unique=True,
            postgresql_where=text("state = 'Approved'"),
        ),
    )
